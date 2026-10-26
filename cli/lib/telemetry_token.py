from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

from src.text_files import write_private, write_private_if_changed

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


def save(record: dict) -> None:
    write_private(_path(), json.dumps(record, indent=2).encode("utf-8"), 0o600)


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
    from src.session_telemetry.folder import FINGERPRINT_LENGTH, FOLDER_DOMAIN

    lines = [
        "#!/bin/sh",
        f"f={shlex.quote(str(headers_path()))}",
        'if ! h=$(cat "$f" 2>/dev/null); then',
        f"  echo {shlex.quote(HELPER_REFUSAL)} >&2",
        "  exit 1",
        "fi",
        "fp=unknown",
        "d=$(pwd -P 2>/dev/null)",
        "case $d in */) d=/ ;; esac",
        'if [ -n "$d" ]; then',
        "  for t in sha256sum 'shasum -a 256' 'openssl dgst -sha256 -r'; do",
        f"    v=$(printf '{FOLDER_DOMAIN}%s' \"$d\" | $t 2>/dev/null | cut -c1-{FINGERPRINT_LENGTH} 2>/dev/null)",
        f"    case $v in {'[0-9a-f]' * FINGERPRINT_LENGTH}) fp=$v; break ;; esac",
        "  done",
        "fi",
        "case $h in",
        """  '{"'*) printf '{"X-Agnes-Folder": "%s", %s\\n' "$fp" "${h#?}" ;;""",
        "  *) printf '%s\\n' \"$h\" ;;",
        "esac",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def write_script() -> None:
    write_private_if_changed(helper_path(), helper_body(), 0o700)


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
    write_private_if_changed(headers_path(), header.encode("utf-8"), 0o600)
    return True


def clear_helper() -> None:
    headers_path().unlink(missing_ok=True)
    helper_path().unlink(missing_ok=True)


def clear() -> None:
    _path().unlink(missing_ok=True)
    headers_path().unlink(missing_ok=True)
