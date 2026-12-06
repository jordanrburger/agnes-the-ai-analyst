"""Run the GoogleSQL scaling benchmark once per local machine and set of inputs."""

from __future__ import annotations

import argparse
import ast
import fcntl
import hashlib
import json
import os
import platform
import resource
import signal
import subprocess
import sys
import sysconfig
import tempfile
import time
from pathlib import Path

INPUTS = (
    "src/__init__.py",
    "src/duckdb_sql_lexer.py",
    "src/googlesql_lexer.py",
    "src/googlesql_reading.py",
    "scripts/benchmarks/googlesql.py",
)
ALLOWED_IMPORTS = {
    "__future__",
    "collections.abc",
    "functools",
    "gc",
    "re",
    "time",
    "typing",
    *(name[:-3].replace("/", ".") for name in INPUTS if name.startswith("src/")),
}
MAX_AGE = 24 * 60 * 60
TIMEOUT = 300
ENTRY = """
import signal
import sys
import time

signal.signal(signal.SIGALRM, signal.SIG_DFL)
signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
remaining = float(sys.argv[1]) - time.monotonic()
if remaining <= 0:
    raise SystemExit(124)
signal.setitimer(signal.ITIMER_REAL, remaining)

import runpy
sys.path.append('.')
runpy.run_module('scripts.benchmarks.googlesql', run_name='__main__')
"""


class BenchmarkTimeout(TimeoutError):
    pass


def cache_directory() -> Path:
    default = Path.home() / ("Library/Caches" if sys.platform == "darwin" else ".cache")
    configured = Path(os.environ.get("XDG_CACHE_HOME", ""))
    return (configured if configured.is_absolute() else default) / "agnes" / "googlesql-benchmark"


def boot_identity() -> str:
    if sys.platform == "darwin":
        return subprocess.check_output(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], text=True).strip()
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def snapshot(root: Path) -> dict[str, bytes]:
    return {name: (root / name).read_bytes() for name in INPUTS}


def check_inputs(files: dict[str, bytes]) -> None:
    for name, content in files.items():
        for node in ast.walk(ast.parse(content, filename=name)):
            if isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imports = ["." * node.level + (node.module or "")]
            else:
                imports = []
            if unavailable := set(imports) - ALLOWED_IMPORTS:
                raise ValueError(f"{name} imports outside the benchmark inputs: {sorted(unavailable)}")
            if isinstance(node, ast.Name) and node.id in {"open", "__import__", "eval", "exec", "compile"}:
                raise ValueError(f"{name} uses {node.id} outside the benchmark input contract")


def cache_key(files: dict[str, bytes]) -> str:
    executable = Path(sys.executable).resolve()
    library = Path(sysconfig.get_config_var("LIBDIR") or executable.parent) / (
        sysconfig.get_config_var("LDLIBRARY") or ""
    )
    binaries = [executable]
    if library.is_file() and library.resolve() != executable:
        binaries.append(library.resolve())
    materials = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    materials["driver"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    for path in binaries:
        with path.open("rb") as stream:
            materials[str(path)] = hashlib.file_digest(stream, "sha256").hexdigest()
    host = boot_identity()
    if not host:
        raise ValueError("could not identify this machine's boot session")
    affinity = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else []
    identity = (
        materials,
        sys.version,
        sys.base_prefix,
        platform.uname(),
        host,
        affinity,
        os.getpriority(os.PRIO_PROCESS, 0),
    )
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def current_receipt(path: Path, key: str) -> bool:
    try:
        record = json.loads(path.read_bytes())
        return (
            isinstance(record, dict)
            and record.get("key") == key
            and isinstance(record.get("finished"), (int, float))
            and 0 <= time.time() - record["finished"] < MAX_AGE
        )
    except (FileNotFoundError, UnicodeDecodeError, ValueError, OverflowError):
        return False


def acquire(lock_fd: int, deadline: float) -> None:
    while True:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BenchmarkTimeout("GoogleSQL benchmark timed out waiting for another local worker") from None
            time.sleep(min(remaining, 0.1))


def execute(files: dict[str, bytes], lock_fd: int, deadline: float) -> tuple[int, float, float]:
    with tempfile.TemporaryDirectory(prefix="agnes-googlesql-") as work:
        directory = Path(work)
        for name, data in files.items():
            dest = directory / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        env = {"HOME": work, "TMPDIR": work, "LC_ALL": "C", "TZ": "UTC"}
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c", ENTRY, str(deadline)],
                cwd=directory,
                env=env,
                pass_fds=(lock_fd,),
                timeout=max(0.0, deadline - time.monotonic()),
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise BenchmarkTimeout("GoogleSQL benchmark exceeded its local execution deadline") from None
        if result.returncode in {-signal.SIGALRM, 124}:
            raise BenchmarkTimeout("GoogleSQL benchmark exceeded its local execution deadline")
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        return result.returncode, after.ru_utime - before.ru_utime, after.ru_stime - before.ru_stime


def run(root: Path, cache: Path, fresh: bool = False, *, timeout: float = TIMEOUT) -> int:
    started = time.monotonic()
    deadline = started + timeout
    files = snapshot(root)
    check_inputs(files)
    key = cache_key(files)
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    receipt = cache / f"{key}.json"
    with (cache / f"{key}.lock").open("a") as lock:
        acquire(lock.fileno(), deadline)
        reused = not fresh and current_receipt(receipt, key)
        code, user_cpu, system_cpu = 0, 0.0, 0.0
        if not reused:
            receipt.unlink(missing_ok=True)
            code, user_cpu, system_cpu = execute(files, lock.fileno(), deadline)
        if code == 0 and snapshot(root) != files:
            print("GoogleSQL benchmark inputs changed during this request. Run again.", file=sys.stderr)
            code = 1
        if code == 0 and not reused:
            pending = receipt.with_suffix(".pending")
            pending.write_text(json.dumps({"key": key, "finished": time.time()}))
            pending.replace(receipt)
    print(
        json.dumps(
            {
                "result": "failed" if code else "reused" if reused else "executed",
                "key": key,
                "elapsed_seconds": round(time.monotonic() - started, 4),
                "worker_user_seconds": round(user_cpu, 4),
                "worker_system_seconds": round(system_cpu, 4),
            }
        ),
        flush=True,
    )
    return 128 - code if code < 0 else code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fresh", action="store_true", help="Run again even when a recent success exists.")
    parser.add_argument(
        "--cache-dir", type=Path, default=cache_directory(), help="Private local directory shared by worktrees."
    )
    args = parser.parse_args()
    try:
        return run(Path(__file__).resolve().parents[2], args.cache_dir, args.fresh)
    except BenchmarkTimeout as error:
        print(f"{error} ({TIMEOUT} s limit)", file=sys.stderr)
        return 124
    except (OSError, SyntaxError, ValueError, subprocess.SubprocessError) as error:
        print(f"GoogleSQL benchmark could not complete: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
