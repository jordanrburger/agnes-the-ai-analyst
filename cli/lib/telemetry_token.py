from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

from src.text_files import write_private, write_private_if_changed

HEADERS_FILE = "telemetry-headers.json"
HELPER_REFUSAL = "No Agnes telemetry token for this server on this machine. Run: agnes telemetry enable"
SWITCH_VARIABLE = "AGNES_TELEMETRY"
SWITCH_ON = ("on", "1", "true", "yes")
SWITCH_OFF = ("off", "0", "false", "no")
MODE_ALWAYS = "always"
MODE_OPT_IN = "opt-in"
MODE_REQUIRED = "required"
SWITCH_OFF_REFUSAL = f"Agnes session telemetry is off for this session ({SWITCH_VARIABLE}=off)."
OPT_IN_REFUSAL = (
    f"Agnes session telemetry is off here. It sends only where {SWITCH_VARIABLE}=on: run `agnes telemetry on` "
    "in this folder, or `agnes telemetry on --everywhere`."
)


def switch_mode() -> str | None:
    from cli.config import load_config
    from cli.lib.server_features import TELEMETRY_OPT_IN, cached_server_features

    if TELEMETRY_OPT_IN not in cached_server_features():
        return None
    stored = load_config().get("telemetry_mode")
    return stored if stored in (MODE_OPT_IN, MODE_REQUIRED) else MODE_ALWAYS


def _posix_switch_lines(mode: str | None) -> list[str]:
    if mode in (None, MODE_REQUIRED):
        return []
    on, off = "|".join(SWITCH_ON), "|".join(SWITCH_OFF)
    normalise = f"s=$(printf '%s' \"${{{SWITCH_VARIABLE}:-}}\" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
    if mode == MODE_OPT_IN:
        return [
            normalise,
            "case $s in",
            f"  {on}) ;;",
            f"  *) echo {shlex.quote(OPT_IN_REFUSAL)} >&2; exit 1 ;;",
            "esac",
        ]
    return [
        normalise,
        "case $s in",
        f"  {off}) echo {shlex.quote(SWITCH_OFF_REFUSAL)} >&2; exit 1 ;;",
        "esac",
    ]


def _windows_switch_lines(mode: str | None) -> tuple[list[str], list[str]]:
    if mode in (None, MODE_REQUIRED):
        return [], []
    if mode == MODE_OPT_IN:
        checks = [f'if /i "%{SWITCH_VARIABLE}%"=="{value}" goto send' for value in SWITCH_ON]
        return [*checks, "goto switched_off", ":send"], [":switched_off", f">&2 echo {OPT_IN_REFUSAL}", "exit /b 1"]
    checks = [f'if /i "%{SWITCH_VARIABLE}%"=="{value}" goto switched_off' for value in SWITCH_OFF]
    return checks, [":switched_off", f">&2 echo {SWITCH_OFF_REFUSAL}", "exit /b 1"]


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
    mode = switch_mode()
    if sys.platform == "win32":
        checks, tail = _windows_switch_lines(mode)
        lines = [
            "@echo off",
            *checks,
            f'if not exist "%~dp0{HEADERS_FILE}" goto refuse',
            f'type "%~dp0{HEADERS_FILE}" 2>nul || goto refuse',
            "exit /b 0",
            ":refuse",
            f">&2 echo {HELPER_REFUSAL}",
            "exit /b 1",
            *tail,
        ]
        return ("\r\n".join(lines) + "\r\n").encode("ascii")
    from src.session_telemetry.folder import FINGERPRINT_LENGTH, FOLDER_DOMAIN

    lines = [
        "#!/bin/sh",
        *_posix_switch_lines(mode),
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
