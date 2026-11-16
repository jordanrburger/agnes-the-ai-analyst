from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from src.artifacts.sheets.errors import (
    LIMIT,
    SheetEngineKilled,
    SheetEngineUnavailable,
    SheetInputError,
)

logger = logging.getLogger(__name__)

WORKER_MODULE = "src._sheet_engine_worker"
EXIT_OK = 0
EXIT_INPUT = 3
EXIT_LIMITS = 4
EXIT_NO_ENGINE = 5
EXIT_MEMORY = 6
DIAGNOSTICS_BYTES = 64 * 1024
STARTUP_SECONDS = 1.0
OPEN_FILES = 64
RESOURCE_LIMITS = frozenset({"RLIMIT_CORE", "RLIMIT_AS", "RLIMIT_CPU", "RLIMIT_FSIZE", "RLIMIT_NOFILE"})
_REPO_ROOT = Path(__file__).resolve().parents[3]
_warned_unlimited = False


@dataclass(frozen=True)
class WorkerOutput:
    result: dict
    files: dict[str, bytes]


@dataclass(frozen=True)
class OutputSpec:
    name: str
    cap: int
    limit: str


def _env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "PYTHONPATH": str(_REPO_ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "TZ": "UTC",
    }


def rlimits_for(limits: dict, file_cap: int) -> dict[str, int]:
    return {
        "as": int(limits["sheet_calc_memory_mb"]) * 1024 * 1024,
        "cpu": max(1, int(limits["sheet_calc_seconds"])) + 1,
        "fsize": file_cap,
        "nofile": OPEN_FILES,
    }


def _tail(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - DIAGNOSTICS_BYTES))
            return handle.read(DIAGNOSTICS_BYTES).decode("utf-8", "replace")
    except OSError:
        return ""


def _read_capped(path: Path, cap: int, limit: str) -> bytes:
    size = path.stat().st_size
    if size > cap:
        raise SheetInputError(LIMIT, f"The engine output is larger than {cap} bytes.", limit=limit)
    return path.read_bytes()


def _failed_limit(path: Path) -> str | None:
    try:
        result = json.loads(_read_capped(path, DIAGNOSTICS_BYTES, "max_sheet_workbook_bytes"))
    except (OSError, ValueError, SheetInputError):
        return None
    name = result.get("limit") if isinstance(result, dict) else None
    return name if name in RESOURCE_LIMITS else None


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass


def run_worker(
    op: str,
    request: dict,
    inputs: dict[str, bytes],
    outputs: list[OutputSpec],
    limits: dict,
    *,
    rlimits: dict[str, int] | None = None,
) -> WorkerOutput:
    global _warned_unlimited
    result_cap = int(limits["max_sheet_workbook_bytes"]) + 1024 * 1024
    file_cap = max([result_cap, *(spec.cap for spec in outputs)]) + 64 * 1024
    payload = {**request, "limits": limits, "rlimits": rlimits or rlimits_for(limits, file_cap)}
    deadline = max(1, int(limits["sheet_calc_seconds"])) + STARTUP_SECONDS
    workdir = Path(tempfile.mkdtemp(prefix="agnes-sheet-"))
    proc: subprocess.Popen | None = None
    try:
        (workdir / "request.json").write_text(json.dumps(payload), encoding="utf-8")
        for name, data in inputs.items():
            (workdir / name).write_bytes(data)
        stdout_path = workdir / "stdout.log"
        stderr_path = workdir / "stderr.log"
        started = time.monotonic()
        with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
            try:
                proc = subprocess.Popen(
                    [sys.executable, "-P", "-s", "-m", WORKER_MODULE, op],
                    cwd=str(workdir),
                    env=_env(),
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                    close_fds=True,
                    start_new_session=True,
                )
            except OSError as exc:
                raise SheetEngineUnavailable("The sheet engine could not be started.") from exc
        try:
            code = proc.wait(timeout=deadline)
        except subprocess.TimeoutExpired:
            _kill(proc)
            proc.wait()
            logger.warning("sheet engine %s killed at the %.1fs deadline", op, deadline)
            raise SheetEngineKilled("The workbook took too long to calculate.") from None
        elapsed = time.monotonic() - started
        if code < 0 or code == EXIT_MEMORY:
            logger.warning("sheet engine %s ended by signal or memory (exit %s, %.2fs)", op, code, elapsed)
            raise SheetEngineKilled("The workbook needs more memory or time than a sheet may use.")
        if code == EXIT_LIMITS:
            logger.error("sheet engine %s could not install its resource limits: %s", op, _tail(stderr_path))
            failed = _failed_limit(workdir / "result.json")
            raise SheetEngineUnavailable(
                f"The sheet engine cannot run safely on this server: the {failed} limit could not be installed."
                if failed
                else "The sheet engine cannot run safely on this server."
            )
        if code == EXIT_NO_ENGINE:
            logger.error("sheet engine %s is not available: %s", op, _tail(stderr_path))
            raise SheetEngineUnavailable("The sheet engine is not installed on this server.")
        result_path = workdir / "result.json"
        if code not in (EXIT_OK, EXIT_INPUT) or not result_path.exists():
            logger.error("sheet engine %s failed (exit %s): %s", op, code, _tail(stderr_path))
            raise SheetEngineUnavailable("The sheet engine failed.")
        try:
            result = json.loads(_read_capped(result_path, result_cap, "max_sheet_workbook_bytes"))
        except ValueError as exc:
            logger.error("sheet engine %s wrote an unreadable result", op)
            raise SheetEngineUnavailable("The sheet engine failed.") from exc
        if not isinstance(result, dict):
            raise SheetEngineUnavailable("The sheet engine failed.")
        if code == EXIT_INPUT or not result.get("ok"):
            raise SheetInputError(
                str(result.get("code") or ""),
                str(result.get("message") or "The engine refused the workbook.")[:500],
                limit=result.get("limit") if isinstance(result.get("limit"), str) else None,
            )
        if not result.get("limited") and not _warned_unlimited:
            _warned_unlimited = True
            logger.warning("sheet engine runs without resource limits on %s (Linux only)", sys.platform)
        files = {}
        for spec in outputs:
            path = workdir / spec.name
            if not path.exists():
                logger.error("sheet engine %s did not write %s", op, spec.name)
                raise SheetEngineUnavailable("The sheet engine failed.")
            files[spec.name] = _read_capped(path, spec.cap, spec.limit)
        return WorkerOutput(result=result, files=files)
    finally:
        if proc is not None and proc.poll() is None:
            _kill(proc)
            proc.wait()
        shutil.rmtree(workdir, ignore_errors=True)
