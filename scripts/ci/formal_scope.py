from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import PurePosixPath

FORMAL_ROOT = "formal"
WORKFLOW = ".github/workflows/formal-models.yml"
SELECTOR = "scripts/ci/formal_scope.py"
CHECK_EVERYTHING = frozenset({WORKFLOW, SELECTOR, f"{FORMAL_ROOT}/run_tlc.sh"})
LEAN_MARKERS = ("lean-toolchain", "lakefile.toml", "lake-manifest.json")


@dataclass
class Decision:
    dirs: list[str]
    lean: bool
    reasons: list[str] = field(default_factory=list)
    reminders: list[str] = field(default_factory=list)


def is_lean(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return "lean" in parts[2:-1] or path.endswith(".lean") or parts[-1] in LEAN_MARKERS


def everything(spec_dirs: list[str], reason: str) -> Decision:
    return Decision(dirs=sorted(spec_dirs), lean=True, reasons=[reason])


def decide(event: str, changed: list[str], spec_dirs: list[str], model_texts: dict[str, str]) -> Decision:
    if event != "pull_request":
        return everything(spec_dirs, f"{event} run checks every model")
    hit = sorted(set(changed) & CHECK_EVERYTHING)
    if hit:
        return everything(spec_dirs, f"{', '.join(hit)} changed")
    known = set(spec_dirs)
    dirs: set[str] = set()
    lean = False
    reasons: list[str] = []
    code: list[str] = []
    for path in changed:
        parts = PurePosixPath(path).parts
        if parts[0] != FORMAL_ROOT:
            code.append(path)
            continue
        if path.endswith(".md"):
            continue
        if is_lean(path):
            lean = True
            reasons.append(f"{path} is part of a Lean proof")
            continue
        if len(parts) < 3:
            return everything(spec_dirs, f"{path} is shared by every model")
        spec_dir = f"{FORMAL_ROOT}/{parts[1]}"
        if spec_dir in known:
            dirs.add(spec_dir)
            reasons.append(f"{path} changed")
        else:
            reasons.append(f"{path} belongs to no model that still has a config")
    reminders = []
    for path in code:
        name = PurePosixPath(path).name
        mapped = sorted(d for d, text in model_texts.items() if path in text or name in text)
        if mapped:
            reminders.append(f"{path} is mapped by {', '.join(mapped)}")
    if not dirs and not lean:
        reasons.append("no model or proof changed, so the checks would repeat main's result")
    return Decision(dirs=sorted(dirs), lean=lean, reasons=reasons, reminders=reminders)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def spec_dirs_at_head() -> list[str]:
    out = git("ls-files", "--", f"{FORMAL_ROOT}/*/*.cfg")
    return sorted({str(PurePosixPath(line).parent) for line in out.splitlines() if line})


def model_texts(spec_dirs: list[str]) -> dict[str, str]:
    texts = {}
    for spec_dir in spec_dirs:
        files = git("ls-files", "--", f"{spec_dir}/*.tla").splitlines()
        texts[spec_dir] = "\n".join(git("show", f"HEAD:{path}") for path in files)
    return texts


def render(decision: Decision) -> str:
    lines = [f"dirs={json.dumps(decision.dirs)}", f"lean={'true' if decision.lean else 'false'}"]
    lines += [f"# reason: {reason}" for reason in decision.reasons]
    lines += [f"# remind: {reminder}" for reminder in decision.reminders]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Choose the formal models a change can affect.")
    parser.add_argument("--event", required=True)
    parser.add_argument("range", nargs="*", metavar="BASE HEAD")
    args = parser.parse_args(argv)
    dirs = spec_dirs_at_head()
    changed: list[str] = []
    if args.event == "pull_request":
        if len(args.range) != 2:
            parser.error("a pull_request run needs BASE and HEAD")
        base, head = args.range
        out = git("diff", "--no-renames", "--name-only", f"{base}...{head}", "--")
        changed = [line for line in out.splitlines() if line]
    sys.stdout.write(render(decide(args.event, changed, dirs, model_texts(dirs))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
