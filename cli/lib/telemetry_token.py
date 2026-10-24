from __future__ import annotations

import json
import os
import shlex
import sys
import tempfile
from pathlib import Path

HEADERS_FILE = "telemetry-headers.json"
HELPER_REFUSAL = "No Agnes telemetry token for this server on this machine. Run: agnes telemetry enable"


def _path() -> Path:
    from cli.config import _config_dir

    return _config_dir() / "telemetry.json"


def headers_path() -> Path:
    from cli.config import _config_dir

    return _config_dir() / HEADERS_FILE


def helper_path() -> Path:
    from cli.config import _config_dir

    return _config_dir() / ("telemetry-headers.cmd" if sys.platform == "win32" else "telemetry-headers.sh")


def load() -> dict | None:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and data.get("token") else None


def _write_private(target: Path, data: bytes, mode: int) -> None:
    fd, tmp_str = tempfile.mkstemp(prefix=f".{target.stem}.", dir=str(target.parent))
    tmp_path = Path(tmp_str)
    try:
        try:
            os.write(fd, data)
            try:
                os.fchmod(fd, mode)
            except (AttributeError, NotImplementedError, OSError):
                pass
        finally:
            os.close(fd)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _write_if_changed(target: Path, data: bytes, mode: int) -> None:
    try:
        same = target.read_bytes() == data and (sys.platform == "win32" or target.stat().st_mode & 0o777 == mode)
    except OSError:
        same = False
    if not same:
        _write_private(target, data, mode)


def save(record: dict) -> None:
    _write_private(_path(), json.dumps(record, indent=2).encode("utf-8"), 0o600)


def helper_body() -> bytes:
    if sys.platform == "win32":
        lines = [
            "@echo off",
            f'if not exist "%~dp0{HEADERS_FILE}" goto refuse',
            f'type "%~dp0{HEADERS_FILE}" 2>nul || goto refuse',
            "exit /b 0",
            ":refuse",
            f">&2 echo {HELPER_REFUSAL}",
            "exit /b 1",
        ]
        return ("\r\n".join(lines) + "\r\n").encode("ascii")
    lines = [
        "#!/bin/sh",
        f"f={shlex.quote(str(headers_path()))}",
        'if [ -r "$f" ] && cat "$f" 2>/dev/null; then',
        "  exit 0",
        "fi",
        f"echo {shlex.quote(HELPER_REFUSAL)} >&2",
        "exit 1",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def write_script() -> None:
    _write_if_changed(helper_path(), helper_body(), 0o700)


def _opens(path: Path) -> bool:
    try:
        with path.open("rb"):
            return True
    except OSError:
        return False


def header_ready() -> bool:
    helper = helper_path()
    runnable = sys.platform == "win32" or os.access(helper, os.X_OK)
    return _opens(headers_path()) and _opens(helper) and runnable


def write_header(server: str) -> bool:
    record = load()
    if record is None or str(record.get("server") or "").rstrip("/") != server.rstrip("/"):
        headers_path().unlink(missing_ok=True)
        return False
    header = json.dumps({"Authorization": f"Bearer {record['token']}"}) + "\n"
    _write_if_changed(headers_path(), header.encode("utf-8"), 0o600)
    return True


def clear_helper() -> None:
    headers_path().unlink(missing_ok=True)
    helper_path().unlink(missing_ok=True)


def clear() -> None:
    _path().unlink(missing_ok=True)
    headers_path().unlink(missing_ok=True)
