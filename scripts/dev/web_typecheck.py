#!/usr/bin/env python3

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple

STATE_NAME = "agnes-web-typecheck"
WEB_PATHSPECS = (
    ":(glob)web/**/*.ts",
    ":(glob)web/**/*.tsx",
    "web/tsconfig.json",
    "web/package.json",
    "web/pnpm-lock.yaml",
)
TSC_TIMEOUT_SECONDS = 540
GEN_TIMEOUT_SECONDS = 120
SHOWN_ERROR_LINES = 20
DIAGNOSTIC = re.compile(r"error TS\d+:")
MANUAL = "pnpm --dir web typecheck"

Runner = Callable[..., subprocess.CompletedProcess]


class Paths(NamedTuple):
    pending: Path
    state: Path
    build_info: Path


def run_process(
    command: Sequence[str], cwd: Path, timeout: float | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(list(command), cwd=cwd, capture_output=True, text=True, check=False, timeout=timeout, env=env)


def git_out(run: Runner, root: Path, *args: str) -> str:
    result = run(["git", "-C", str(root), *args], cwd=root)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(result.stderr or '').strip()}")
    return result.stdout


def state_paths(run: Runner, root: Path) -> Paths:
    def resolve(suffix: str) -> Path:
        raw = git_out(run, root, "rev-parse", "--git-path", f"{STATE_NAME}{suffix}").strip()
        path = Path(raw)
        return path if path.is_absolute() else root / path

    return Paths(resolve(".pending"), resolve(".json"), resolve(".tsbuildinfo"))


def web_fingerprint(run: Runner, root: Path) -> str:
    digest = hashlib.sha256()
    digest.update(git_out(run, root, "rev-parse", "HEAD").encode())
    digest.update(git_out(run, root, "diff", "HEAD", "--no-ext-diff", "--binary", "--", *WEB_PATHSPECS).encode())
    listed = git_out(run, root, "ls-files", "-z", "-o", "--exclude-standard", "--", *WEB_PATHSPECS)
    for rel in sorted(name for name in listed.split("\0") if name):
        digest.update(rel.encode())
        file = root / rel
        if file.is_file():
            digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def read_state(path: Path) -> dict:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def required_node_major(web: Path) -> int:
    engines = json.loads((web / "package.json").read_text(encoding="utf-8")).get("engines", {})
    found = re.search(r"\d+", str(engines.get("node", "")))
    if found is None:
        raise ValueError("web/package.json declares no engines.node")
    return int(found.group())


def node_major(run: Runner, node: str, root: Path) -> int:
    result = run([node, "-p", "process.versions.node.split('.')[0]"], cwd=root)
    return int(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip().isdigit() else 0


def fnm_nodes(run: Runner, root: Path) -> list[str]:
    if shutil.which("fnm") is None:
        return []
    listed = run(["fnm", "list"], cwd=root).stdout
    versions = sorted(
        set(re.findall(r"v(\d+\.\d+\.\d+)", listed)),
        key=lambda v: tuple(int(part) for part in v.split(".")),
        reverse=True,
    )
    found = []
    for version in versions:
        result = run(["fnm", "exec", f"--using=v{version}", "node", "-p", "process.execPath"], cwd=root)
        if result.returncode == 0 and result.stdout.strip():
            found.append(result.stdout.strip())
    return found


def find_node(run: Runner, root: Path, need: int) -> str | None:
    on_path = shutil.which("node")
    if on_path and node_major(run, on_path, root) >= need:
        return on_path
    return next((node for node in fnm_nodes(run, root) if node_major(run, node, root) >= need), None)


def errors_of(output: str) -> list[str]:
    return [line for line in output.splitlines() if DIAGNOSTIC.search(line)]


def did_not_run(why: str) -> str:
    return f"Web typecheck did not run: {why}. Nothing was checked; run `{MANUAL}` before finishing."


def typecheck(run: Runner, root: Path, build_info: Path) -> tuple[str, str]:
    web = root / "web"
    bins = web / "node_modules" / ".bin"
    if not (bins / "tsc").exists() or not (bins / "tsr").exists():
        return "not-run", did_not_run("web/node_modules has no tsc or tsr (run `pnpm --dir web install`)")
    try:
        need = required_node_major(web)
    except (OSError, ValueError) as error:
        return "not-run", did_not_run(f"cannot read the node version web/package.json requires ({error})")
    node = find_node(run, root, need)
    if node is None:
        return "not-run", did_not_run(f"no node >= {need} on PATH or in fnm")
    env = {**os.environ, "PATH": os.pathsep.join([str(Path(node).parent), os.environ.get("PATH", "")])}
    try:
        generated = run([str(bins / "tsr"), "generate"], cwd=web, timeout=GEN_TIMEOUT_SECONDS, env=env)
    except subprocess.TimeoutExpired:
        return "not-run", did_not_run(f"route generation did not finish in {GEN_TIMEOUT_SECONDS} s")
    if generated.returncode != 0:
        tail = "\n".join(((generated.stderr or "") + (generated.stdout or "")).strip().splitlines()[-5:])
        return "not-run", did_not_run(f"`tsr generate` failed:\n{tail}")
    command = [str(bins / "tsc"), "--noEmit", "--incremental", "--tsBuildInfoFile", str(build_info)]
    started = time.monotonic()
    try:
        result = run(command, cwd=web, timeout=TSC_TIMEOUT_SECONDS, env=env)
    except subprocess.TimeoutExpired:
        return "not-run", did_not_run(f"tsc did not finish in {TSC_TIMEOUT_SECONDS} s")
    took = round(time.monotonic() - started)
    output = (result.stdout or "") + (result.stderr or "")
    errors = errors_of(output)
    if result.returncode == 0 and not errors:
        return "clean", f"Web typecheck clean ({took} s)."
    if not errors:
        tail = "\n".join(output.strip().splitlines()[-5:]) or "(no output)"
        return "not-run", did_not_run(f"tsc exited {result.returncode} without a type error:\n{tail}")
    shown = "\n".join(errors[:SHOWN_ERROR_LINES])
    more = f"\n... and {len(errors) - SHOWN_ERROR_LINES} more" if len(errors) > SHOWN_ERROR_LINES else ""
    return "errors", (
        f"Web typecheck found {len(errors)} type error(s) ({took} s, advisory; CI's `Web` job blocks on them):\n"
        f"{shown}{more}"
    )


def stop(root: Path, run: Runner = run_process) -> str | None:
    paths = state_paths(run, root)
    if not paths.pending.exists():
        return None
    fingerprint = web_fingerprint(run, root)
    state = read_state(paths.state)
    if state.get("clean") == fingerprint:
        paths.pending.unlink(missing_ok=True)
        return None
    outcome, message = typecheck(run, root, paths.build_info)
    if outcome == "not-run":
        return message
    if outcome == "clean":
        state["clean"] = fingerprint
    paths.state.write_text(json.dumps(state), encoding="utf-8")
    paths.pending.unlink(missing_ok=True)
    return message


def repo_root(cwd: str) -> Path | None:
    result = run_process(["git", "-C", cwd, "rev-parse", "--show-toplevel"], cwd=Path(cwd))
    top = result.stdout.strip()
    return Path(top) if result.returncode == 0 and top else None


def in_own_checkout(root: Path, project_dir: str | None) -> bool:
    project_root = repo_root(project_dir) if project_dir and os.path.isdir(project_dir) else None
    return project_root is not None and project_root.resolve() != root.resolve()


def stop_output(payload: dict, event: str = "stop", project_dir: str | None = None) -> str:
    cwd = payload.get("cwd")
    try:
        root = repo_root(cwd if isinstance(cwd, str) and cwd else os.getcwd())
        checked = root is not None and (event == "stop" or in_own_checkout(root, project_dir))
        message = stop(root) if root is not None and checked else None
    except Exception as error:  # noqa: BLE001
        message = did_not_run(f"the stop-time check failed: {error!r}")
    return json.dumps({"systemMessage": message}) if message else ""


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("stop", "subagent-stop"):
        sys.stderr.write("usage: web_typecheck.py stop|subagent-stop < hook-input.json\n")
        return 1
    try:
        raw = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        raw = {}
    payload = raw if isinstance(raw, dict) else {}
    sys.stdout.write(stop_output(payload, argv[1], os.environ.get("CLAUDE_PROJECT_DIR")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
