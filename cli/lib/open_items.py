from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

CACHE_FILE = "open_items.json"
LIST_PATH = "/api/decision-offers"
SHOWN_PATH = "/api/decision-offers/claude-code/shown"
STOP_PATH = "/api/decision-offers/stop"
STALE_AFTER = timedelta(hours=1)
CLOSED_STATUSES = (401, 403, 404)
QUIET_FOR = timedelta(days=7)
SESSIONS_KEPT = 200
TRANSCRIPT_TAIL_BYTES = 1_000_000
STATEMENT_MAX = 100
KIND_LABELS = {
    "two_answers": "Two answers",
    "rule_vs_definition": "Rule and definition differ",
    "not_confirmed": "Not confirmed",
}


def kind_label(kind: object) -> str:
    return KIND_LABELS.get(str(kind), str(kind))


def _now() -> datetime:
    return datetime.now(UTC)


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def cache_path() -> Path:
    from cli.profile import active_profile, profile_config_dir

    return profile_config_dir(active_profile(), create=True) / CACHE_FILE


def load_cache(path: Path | None = None) -> dict[str, Any] | None:
    try:
        data = json.loads((path or cache_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def clear_cache(path: Path | None = None) -> None:
    try:
        (path or cache_path()).unlink(missing_ok=True)
    except OSError:
        return


def current_account() -> dict[str, str] | None:
    from cli.config import base_token, get_server_url, get_token

    token = base_token(get_token())
    if not token:
        return None
    return {
        "account": hashlib.sha256(token.encode("utf-8")).hexdigest()[:16],
        "base_url": get_server_url().rstrip("/"),
    }


def cache_belongs_to(cache: dict[str, Any] | None, account: dict[str, str]) -> bool:
    return (
        cache is not None
        and cache.get("account") == account["account"]
        and cache.get("base_url") == account["base_url"]
    )


def save_cache(cache: dict[str, Any], path: Path | None = None) -> None:
    from cli.profile import atomic_write_text

    target = path or cache_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, json.dumps(cache, indent=2) + "\n", mode=0o600)


def _shown(cache: dict[str, Any]) -> dict[str, dict[str, str]]:
    shown = cache.get("shown")
    if not isinstance(shown, dict):
        shown = {}
    sessions = shown.get("sessions")
    items = shown.get("items")
    result = {
        "sessions": sessions if isinstance(sessions, dict) else {},
        "items": items if isinstance(items, dict) else {},
    }
    cache["shown"] = result
    return result


def needs_refresh(cache: dict[str, Any] | None, now: datetime | None = None) -> bool:
    if cache is None:
        return True
    fetched = _parse_time(cache.get("fetched_at"))
    return fetched is None or (now or _now()) - fetched > STALE_AFTER


def write_fetched(
    items: list[dict[str, Any]] | None, *, weekly_left: int, account: dict[str, str], path: Path | None = None
) -> dict:
    previous = load_cache(path)
    cache: dict[str, Any] = {
        "disabled": items is None,
        "account": account["account"],
        "base_url": account["base_url"],
        "fetched_at": _now().isoformat(),
        "weekly_left": weekly_left,
        "items": items or [],
        "shown": ((previous or {}).get("shown") or {}) if cache_belongs_to(previous, account) else {},
    }
    _shown(cache)
    save_cache(cache, path)
    return cache


def term_found(term: str, text: str) -> bool:
    term = term.strip()
    if not term:
        return False
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE) is not None


def item_matches(item: dict[str, Any], texts: Iterable[str]) -> bool:
    terms = [t for t in item.get("terms") or [] if isinstance(t, str)]
    return any(term_found(term, text) for text in texts if text for term in terms)


def pick_item(cache: dict[str, Any], texts: list[str], now: datetime | None = None) -> dict[str, Any] | None:
    now = now or _now()
    shown_items = _shown(cache)["items"]
    for item in cache.get("items") or []:
        if not isinstance(item, dict) or not isinstance(item.get("item_id"), str):
            continue
        last = _parse_time(shown_items.get(item["item_id"]))
        if last is not None and now - last < QUIET_FOR:
            continue
        if item_matches(item, texts):
            return item
    return None


def _short(text: object, limit: int = STATEMENT_MAX) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def settle_url(base_url: str, settle_path: object) -> str:
    return base_url.rstrip("/") + str(settle_path or "")


def note_text(item: dict[str, Any], base_url: str) -> str:
    lines = [f"Agnes · {_short(item.get('subject'), 80)}: nobody has settled this."]
    readings = [r for r in item.get("readings") or [] if isinstance(r, dict)]
    if item.get("kind") == "not_confirmed" or not readings:
        lines.append(f"  {_short(item.get('question'))}")
    else:
        lines.extend(f"  {_short(r.get('label'), 12)}  {_short(r.get('statement'))}" for r in readings[:3])
    lines.append(f"Which is right? {settle_url(base_url, item.get('settle_path'))}")
    lines.append("Not now: ignore this. Never: agnes open-items off")
    return "\n".join(lines)


def _entry_text(entry: dict[str, Any]) -> str | None:
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
        return None
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    if any(isinstance(part, dict) and part.get("type") == "tool_result" for part in content):
        return None
    texts = [part.get("text") for part in content if isinstance(part, dict) and part.get("type") == "text"]
    joined = "\n".join(t for t in texts if isinstance(t, str))
    return joined or None


def last_user_prompt(transcript_path: object) -> str:
    if not isinstance(transcript_path, str) or not transcript_path:
        return ""
    try:
        with open(transcript_path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
            raw = handle.read()
    except OSError:
        return ""
    for line in reversed(raw.decode("utf-8", errors="replace").splitlines()):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            text = _entry_text(entry)
            if text:
                return text
    return ""


def _agnes_launcher() -> str | None:
    found = shutil.which("agnes")
    if found:
        return found
    argv0 = Path(sys.argv[0])
    return str(argv0.resolve()) if argv0.name.startswith("agnes") else None


def spawn_agnes(args: list[str]) -> None:
    from cli.profile import active_profile

    launcher = _agnes_launcher()
    if not launcher:
        return
    try:
        subprocess.Popen(
            [launcher, "--profile", active_profile(), *args],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError:
        return


def _withholds_content(cwd: object) -> bool:
    from cli.lib.content_export import governing_workspace, read_policy, withholds_content

    workspace = governing_workspace(Path(cwd if isinstance(cwd, str) and cwd else os.getcwd()))
    return workspace is not None and withholds_content(read_policy(workspace))


def stop_hook_message(
    payload: dict[str, Any],
    *,
    path: Path | None = None,
    spawn: Callable[[list[str]], None] | None = None,
    now: datetime | None = None,
) -> str | None:
    spawn = spawn or spawn_agnes
    if payload.get("stop_hook_active"):
        return None
    session_id = payload.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None
    signed_in = current_account()
    if signed_in is None:
        return None
    now = now or _now()
    cache = load_cache(path)
    if not cache_belongs_to(cache, signed_in) or needs_refresh(cache, now):
        spawn(["open-items", "refresh"])
        return None
    assert cache is not None
    if cache.get("disabled") or not cache.get("items"):
        return None
    weekly_left = cache.get("weekly_left")
    if not isinstance(weekly_left, int) or weekly_left <= 0:
        return None
    shown = _shown(cache)
    if session_id in shown["sessions"]:
        return None
    if _withholds_content(payload.get("cwd")):
        return None
    texts = [last_user_prompt(payload.get("transcript_path")), str(payload.get("last_assistant_message") or "")]
    item = pick_item(cache, texts, now)
    if item is None:
        return None
    shown["sessions"][session_id] = item["item_id"]
    while len(shown["sessions"]) > SESSIONS_KEPT:
        shown["sessions"].pop(next(iter(shown["sessions"])))
    shown["items"][item["item_id"]] = now.isoformat()
    cache["weekly_left"] = weekly_left - 1
    save_cache(cache, path)
    spawn(["open-items", "shown", item["item_id"], "--session", session_id])
    return json.dumps({"systemMessage": note_text(item, str(cache.get("base_url") or ""))})


def run_stop_hook() -> None:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            return
        line = stop_hook_message(payload)
    except Exception:  # noqa: BLE001
        return
    if line:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
