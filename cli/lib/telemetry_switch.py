from __future__ import annotations

import json
import os
from pathlib import Path

from cli.lib.telemetry_token import SWITCH_OFF, SWITCH_ON, SWITCH_VARIABLE


def folder_settings_path(folder: Path) -> Path:
    return folder / ".claude" / "settings.local.json"


def user_settings_file() -> Path:
    from cli.lib.session_paths import user_settings_path

    return user_settings_path()


def _load(path: Path) -> dict | None:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("env", {}), dict):
        return None
    return data


def read_value(path: Path) -> str | None:
    data = _load(path)
    if not data:
        return None
    value = data.get("env", {}).get(SWITCH_VARIABLE)
    return value if isinstance(value, str) else None


def state(value: str | None) -> str | None:
    if value is None:
        return None
    lowered = value.strip().lower()
    if lowered in SWITCH_ON:
        return "on"
    if lowered in SWITCH_OFF:
        return "off"
    return None


def write_value(path: Path, value: str) -> str:
    from cli.lib.user_scope import _atomic_write

    data = _load(path)
    if data is None:
        return "skipped_malformed"
    env = data.setdefault("env", {})
    if env.get(SWITCH_VARIABLE) == value:
        return "unchanged"
    env[SWITCH_VARIABLE] = value
    mode = path.stat().st_mode & 0o777 if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, json.dumps(data, indent=2) + "\n")
    if mode is not None:
        os.chmod(path, mode)
    return "installed"


def effective_for(folder: Path) -> tuple[str | None, str]:
    for path in (folder_settings_path(folder), folder / ".claude" / "settings.json", user_settings_file()):
        value = state(read_value(path))
        if value is not None:
            return value, str(path)
    inherited = state(os.environ.get(SWITCH_VARIABLE))
    if inherited is not None:
        return inherited, "environment"
    return None, ""
