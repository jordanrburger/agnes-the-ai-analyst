from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

OWNER_PROFILE = "owner"
DEFAULT_PROFILE = "default"
MAX_SCREENS = 8
OWNER_DISPLAY = ":99"
VIEW_SEGMENT_RE = re.compile(r"^screen-([1-8])$")
PROFILE_UNSAFE_RE = re.compile(r"[^A-Za-z0-9_-]")
GUEST_SCREENS_URL = "http://127.0.0.1:8900/screens"
OWNER_BROWSER_SCRIPT = "/opt/agnes-computer/owner-browser.py"
OWNER_CONFIG_PATH = "/home/agent/.agnes-owner-extension.json"
OWNER_PROXY_PATH = "/home/agent/.agnes-owner-browser-proxy"
LIST_TIMEOUT_SECONDS = 6
LAUNCH_TIMEOUT_SECONDS = 30


def profile_key(agent_id: str | None) -> str:
    if not agent_id:
        return DEFAULT_PROFILE
    key = PROFILE_UNSAFE_RE.sub("_", str(agent_id))[:60]
    return f"agent-{key}" if key else DEFAULT_PROFILE


def profile_for_session(session_id: str | None) -> str:
    if not session_id:
        return DEFAULT_PROFILE
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    return profile_key(getattr(session, "agent_id", None) if session is not None else None)


def view_port_index(path: str) -> tuple[int | None, str]:
    head, _, rest = path.lstrip("/").partition("/")
    match = VIEW_SEGMENT_RE.match(head)
    if match is None:
        return None, path
    return int(match.group(1)), rest


def view_path(computer_id: str, index: int | None = None) -> str:
    base = f"/computers/{computer_id}/view/" + (f"screen-{index}/" if index else "")
    return f"{base}vnc.html?autoconnect=1&resize=scale&path={base[1:]}websockify"


def _guest(computer: dict, cmd: list[str], timeout: int) -> tuple[int, bytes, bytes]:
    from src.computers.runner_client import runner_client

    return runner_client().exec(computer["incus_name"], cmd, timeout)


def live_screens(computer: dict) -> list[dict[str, Any]]:
    if computer.get("status") != "running":
        return []
    try:
        code, out, _ = _guest(
            computer,
            ["curl", "-fsS", "--max-time", str(LIST_TIMEOUT_SECONDS), GUEST_SCREENS_URL],
            LIST_TIMEOUT_SECONDS + 4,
        )
        if code != 0:
            return []
        items = json.loads(out.decode(errors="replace") or "[]")
    except Exception:
        logger.warning("computer %s: the screens could not be listed", computer.get("id"), exc_info=True)
        return []
    return [item for item in items if isinstance(item, dict) and isinstance(item.get("index"), int)]


def screens_for(computer: dict) -> list[dict[str, Any]]:
    from src.repositories import agents_repo

    result = []
    for item in live_screens(computer):
        agent_id = item.get("agent_id")
        agent = agents_repo().get_by_id(agent_id, include_managed=True) if agent_id else None
        result.append(
            {
                "agent_id": agent_id,
                "agent_name": agent["name"] if agent else None,
                "session_id": item.get("session_id"),
                "display": str(item.get("display") or ""),
                "view_path": view_path(computer["id"], item["index"]),
            }
        )
    return result


BROWSER_CHECK_TTL_SECONDS = 30.0
BROWSER_PRESENT_TTL_SECONDS = 600.0
AGENT_NOT_ANSWERING = 75
_browser_checks: dict[tuple[str, str, bool, bool], tuple[bool, float]] = {}


def browser_check_command() -> list[str]:
    from src.computers.config import logins_enabled, screens_enabled

    parts = ["{ command -v playwright-mcp || command -v mcp-server-playwright; } >/dev/null"]
    if logins_enabled():
        parts.append("test -d /usr/local/lib/agnes-vault-extension")
    script = " && ".join(parts)
    if screens_enabled():
        script = (
            f"{{ {script}; }} || exit 1; "
            f"curl -fsS --max-time 3 {GUEST_SCREENS_URL} >/dev/null || exit {AGENT_NOT_ANSWERING}"
        )
    return ["/bin/sh", "-c", script]


def forget_browser_check(computer_id: str) -> None:
    for key in [key for key in _browser_checks if key[0] == str(computer_id)]:
        _browser_checks.pop(key, None)


def image_has_browser(computer: dict) -> bool | None:
    import time

    from src.computers.config import browser_enabled, logins_enabled, screens_enabled

    if not browser_enabled() or computer.get("status") != "running":
        return None
    key = (str(computer["id"]), str(computer.get("image") or ""), screens_enabled(), logins_enabled())
    cached = _browser_checks.get(key)
    now = time.monotonic()
    if cached is not None:
        ttl = BROWSER_PRESENT_TTL_SECONDS if cached[0] else BROWSER_CHECK_TTL_SECONDS
        if now - cached[1] < ttl:
            return cached[0]
    try:
        code, _, _ = _guest(computer, browser_check_command(), LIST_TIMEOUT_SECONDS + 4)
    except Exception:
        logger.warning("computer %s: the image's browser could not be checked", computer.get("id"), exc_info=True)
        return None
    if code == AGENT_NOT_ANSWERING:
        return None
    present = code == 0
    _browser_checks[key] = (present, now)
    return present


def start_owner_browser(computer: dict) -> bool:
    from app.chat.config import sandbox_rails_url
    from src.computers.config import logins_enabled, teach_enabled
    from src.computers.logins import extension_token
    from src.computers.runner_client import runner_client

    if computer.get("status") != "running":
        return False
    try:
        config = {
            "agnesUrl": sandbox_rails_url(""),
            "computerId": str(computer["id"]),
            "token": extension_token(computer["id"]),
            "logins": logins_enabled(),
            "teach": teach_enabled(),
            "store": True,
            "role": "owner",
            "profile": OWNER_PROFILE,
        }
        runner_client().write_file(computer["incus_name"], OWNER_CONFIG_PATH, json.dumps(config).encode(), "0600")
        cmd = ["python3", OWNER_BROWSER_SCRIPT, _proxy()]
        code, _, err = _guest(computer, cmd, LAUNCH_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("computer %s: the owner's browser did not start", computer.get("id"), exc_info=True)
        return False
    if code != 0:
        logger.warning("computer %s: the owner's browser did not start: %s", computer.get("id"), err[:200])
    return code == 0


def forget_owner_browser(computer: dict) -> bool:
    if computer.get("status") != "running":
        return False
    try:
        code, _, _ = _guest(computer, ["rm", "-f", OWNER_CONFIG_PATH, OWNER_PROXY_PATH], LIST_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("computer %s: the owner's browser config was not removed", computer.get("id"), exc_info=True)
        return False
    return code == 0


def _proxy() -> str:
    from urllib.request import getproxies

    return getproxies().get("https", "") or ""
