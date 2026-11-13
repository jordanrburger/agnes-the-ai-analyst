from __future__ import annotations

import asyncio
import hmac
import io
import json
import logging
import re
import secrets
import time
import zipfile
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import yaml

from src.computers import logins
from src.computers.errors import ComputerError

logger = logging.getLogger(__name__)

MAX_MINUTES = 15
MAX_STEPS = 200
MAX_BATCH = 50
SNAPSHOT_MAX_CHARS = 2000
TEXT_MAX_CHARS = 500
URL_MAX_CHARS = 500
FIELD_MAX_CHARS = 200
POLL_WAIT_SECONDS = 20.0
TICK_SECONDS = 0.5
SEEN_TTL_SECONDS = 90
STEP_WAIT_SECONDS = 40.0
TEST_BUDGET_SECONDS = 900
STALE_TEST_SECONDS = 120
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
KINDS = ("navigate", "click", "type", "sign_in")


def _recordings() -> Any:
    from src.repositories import computer_recordings_repo

    return computer_recordings_repo()


def _coordination() -> Any:
    from app.coordination import coordination

    return coordination()


def _key(kind: str, name: str) -> str:
    return f"computer_teach/{kind}/{name}"


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _raw(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def origin_of(url: Any) -> str | None:
    try:
        parts = urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        return None
    host = f"[{host}]" if ":" in host else host
    default = 443 if parts.scheme == "https" else 80
    return f"{parts.scheme}://{host}" if port in (None, default) else f"{parts.scheme}://{host}:{port}"


def clean_step(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
        return None
    kind = str(raw["kind"])
    url = _text(raw.get("url"), URL_MAX_CHARS)
    origin = origin_of(url)
    if origin is None:
        return None
    step: dict[str, Any] = {"kind": kind, "url": url, "origin": origin}
    if kind == "sign_in":
        step["title"] = _text(raw.get("title"), FIELD_MAX_CHARS)
        return step
    step["title"] = _text(raw.get("title"), FIELD_MAX_CHARS)
    snapshot = str(raw.get("snapshot") or "")[:SNAPSHOT_MAX_CHARS]
    step["snapshot"] = snapshot
    if kind != "navigate":
        step["role"] = _text(raw.get("role"), 40)
        step["name"] = _text(raw.get("name"), FIELD_MAX_CHARS)
        step["css"] = _text(raw.get("css"), 300)
        step["aria"] = _text(raw.get("aria"), FIELD_MAX_CHARS)
    if kind == "type":
        step["text"] = _raw(raw.get("text"), TEXT_MAX_CHARS)
    return step


def describe(step: dict[str, Any]) -> str:
    kind = step.get("kind")
    target = f'the {step.get("role") or "element"} "{step.get("name") or ""}"'
    if kind == "navigate":
        return f"Go to {step.get('url')}"
    if kind == "click":
        return f"Click {target}"
    if kind == "type":
        return f'Type "{step.get("text") or ""}" into {target}'
    return f"Sign in to {step.get('origin')} with the saved login"


def _age_seconds(stamp: str | None) -> float:
    if not stamp:
        return 0.0
    return max(0.0, (datetime.now(UTC) - datetime.fromisoformat(stamp)).total_seconds())


def public(row: dict[str, Any], *, steps: bool = False) -> dict[str, Any]:
    out = {
        "id": row["id"],
        "computer_id": row["computer_id"],
        "status": row["status"],
        "stop_reason": row.get("stop_reason"),
        "step_count": len(row.get("steps") or []),
        "max_steps": MAX_STEPS,
        "max_minutes": MAX_MINUTES,
        "started_at": row["started_at"],
        "stopped_at": row.get("stopped_at"),
        "skill_name": row.get("skill_name"),
        "skill_entity_id": row.get("skill_entity_id"),
        "test_status": effective_test_status(row),
        "test_report": row.get("test_report") or [],
    }
    if steps:
        out["steps"] = [
            {**{k: v for k, v in s.items() if k != "snapshot"}, "description": describe(s)}
            for s in row.get("steps") or []
        ]
    return out


def effective_test_status(row: dict[str, Any]) -> str:
    if row.get("test_status") == "running" and _age_seconds(row.get("updated_at")) > STALE_TEST_SECONDS:
        return "failed"
    return str(row.get("test_status") or "none")


def current(computer_id: str) -> dict[str, Any] | None:
    row = _recordings().open_for_computer(computer_id)
    if row is None:
        return None
    if _age_seconds(row["started_at"]) > MAX_MINUTES * 60:
        _stop(row, "time_cap")
        return None
    return row


def _stop(row: dict[str, Any], reason: str) -> dict[str, Any] | None:
    stopped = _recordings().stop(row["id"], reason)
    coordination = _coordination()
    coordination.kv_delete(_key("recording", row["computer_id"]))
    coordination.kv_delete(_key("key_out", row["computer_id"]))
    coordination.kv_delete(_key("ingest_key", row["id"]))
    return stopped


def state(computer: dict[str, Any]) -> dict[str, Any]:
    row = current(computer["id"])
    latest = _recordings().latest_unsaved(computer["id"])
    unsaved = latest["id"] if latest else None
    return {
        "recording_id": row["id"] if row else None,
        "started_at": row["started_at"] if row else None,
        "unsaved_recording_id": unsaved,
    }


def extension_connected(computer_id: str) -> bool:
    return _coordination().kv_get(_key("seen", computer_id)) is not None


def start(computer: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    if computer.get("held_by_user_id") != str(user["id"]):
        raise ComputerError(409, "screen_not_held", "Take control of the screen first; teaching records your hands.")
    from src.computers import hand

    if hand.held_profile(computer):
        raise ComputerError(
            409,
            "teach_needs_own_screen",
            "Teach a task records your own screen, not an agent's. Hand the agent's screen back first.",
        )
    if current(computer["id"]) is not None:
        raise ComputerError(409, "recording_in_progress", "This computer is already recording.")
    row = _recordings().create(computer["id"], str(user["id"]))
    coordination = _coordination()
    ttl = MAX_MINUTES * 60 + 60
    coordination.kv_set(_key("recording", computer["id"]), row["id"], ttl_s=ttl)
    recording_key = secrets.token_urlsafe(24)
    coordination.kv_set(_key("ingest_key", row["id"]), recording_key, ttl_s=ttl)
    coordination.kv_set(_key("key_out", computer["id"]), recording_key, ttl_s=ttl)
    return row


def stop_for_hand_back(computer_id: str) -> str | None:
    row = _recordings().open_for_computer(computer_id)
    if row is None:
        return None
    _stop(row, "hand_back")
    return row["id"]


def stoppable(computer: dict[str, Any], recording_id: str | None) -> dict[str, Any]:
    if recording_id:
        row = get_for(computer, recording_id)
    else:
        found = current(computer["id"])
        if found is None:
            offered = _recordings().latest_unsaved(computer["id"])
            if offered is None:
                raise ComputerError(404, "recording_not_found", "There is no recording to save on this computer.")
            raise ComputerError(
                409,
                "recording_required",
                f"No recording is open; name the stopped one to save, for example {offered['id']}.",
            )
        row = found
    if row["status"] == "drafted":
        raise ComputerError(409, "already_saved", "That recording is already saved as a draft skill.")
    return row


def finish(row: dict[str, Any], reason: str = "owner") -> dict[str, Any]:
    if not row.get("steps"):
        raise ComputerError(409, "nothing_recorded", "Nothing was recorded; do the task on the screen and stop again.")
    if row["status"] == "recording":
        row = _stop(row, reason) or _recordings().get(row["id"]) or row
    return row


def mark_drafted(recording_id: str, skill_name: str, entity_id: str) -> dict[str, Any] | None:
    return _recordings().set_draft(recording_id, skill_name, entity_id)


def get_for(computer: dict[str, Any], recording_id: str) -> dict[str, Any]:
    row = _recordings().get(recording_id)
    if row is None or row["computer_id"] != computer["id"]:
        raise ComputerError(404, "recording_not_found", "No such recording on this computer.")
    return row


def list_for(computer: dict[str, Any]) -> list[dict[str, Any]]:
    return [public(r) for r in _recordings().list_for_computer(computer["id"])]


def saved_login_origins(computer_id: str) -> set[str]:
    from src.repositories import computer_logins_repo

    return {row["origin"] for row in computer_logins_repo().list_for_computer(computer_id)}


def sites_of(steps: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    sites = list(dict.fromkeys(s["origin"] for s in steps))
    needs = list(dict.fromkeys(s["origin"] for s in steps if s["kind"] == "sign_in"))
    return sites, needs


def build_bundle(row: dict[str, Any], name: str, description: str, computer_id: str) -> dict[str, Any]:
    steps = row["steps"]
    sites, needs = sites_of(steps)
    saved = saved_login_origins(computer_id)
    front = yaml.safe_dump(
        {"name": name, "description": description, "boundaries": sites, "needs_logins": needs},
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
    )
    lines = [f"{i}. {describe(s)}" for i, s in enumerate(steps, 1)]
    body = (
        f"# {name}\n\n"
        "Taught on a computer's browser. Do the steps below in order, in the computer's browser, and report each "
        "step as done or failed. A sign-in step is done with the computer's saved login for that site "
        "(`computer_fill_login`); never type a password. The exact steps, with the accessibility snapshot of each "
        "page, are in `steps.json` next to this file.\n\n" + "\n".join(lines) + "\n"
    )
    skill_md = f"---\n{front}---\n\n{body}"
    steps_json = json.dumps({"version": 1, "recording_id": row["id"], "steps": steps}, indent=1, ensure_ascii=False)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{name}/SKILL.md", skill_md)
        zf.writestr(f"{name}/steps.json", steps_json)
    return {
        "zip": buf.getvalue(),
        "skill_md": skill_md,
        "boundaries": sites,
        "needs_logins": [{"origin": o, "saved": o in saved} for o in needs],
    }


async def next_command(computer_id: str, token: str, recording: bool) -> dict[str, Any]:
    logins.check_token(computer_id, token)
    deadline = time.monotonic() + POLL_WAIT_SECONDS
    coordination = _coordination()
    while True:
        coordination.kv_set(_key("seen", computer_id), str(time.time()), ttl_s=SEEN_TTL_SECONDS)
        rid = coordination.kv_get(_key("recording", computer_id))
        raw = coordination.kv_get(_key("command", computer_id))
        command = None
        if raw:
            try:
                command = json.loads(raw)
            except ValueError:
                command = None
        if command is not None or bool(rid) != recording or time.monotonic() >= deadline:
            delivered = coordination.kv_delete(_key("key_out", computer_id)) if rid else None
            return {"recording": bool(rid), "recording_id": rid, "command": command, "recording_key": delivered}
        await asyncio.sleep(TICK_SECONDS)


def ingest(computer_id: str, token: str, recording_key: str, steps: list[Any]) -> dict[str, Any]:
    logins.check_token(computer_id, token)
    row = current(computer_id)
    if row is None:
        return {"recording": False, "accepted": 0}
    expected = _coordination().kv_get(_key("ingest_key", row["id"]))
    if not expected or not recording_key or not hmac.compare_digest(recording_key.encode(), expected.encode()):
        raise ComputerError(403, "recording_key_invalid", "That is not the key of this recording.")
    from src.repositories import computers_repo

    computer = computers_repo().get(computer_id) or {}
    if computer.get("held_by_user_id") != row["owner_user_id"]:
        raise ComputerError(409, "screen_not_held", "The owner no longer holds the screen.")
    secrets_to_hide = logins.scrub_values(computer_id)
    accepted = 0

    def append(stored: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nonlocal accepted
        accepted = 0
        for raw in steps[:MAX_BATCH]:
            if len(stored) >= MAX_STEPS:
                break
            step = clean_step(raw)
            if step is None:
                continue
            step = logins.scrub_data(step, secrets_to_hide)
            if step["kind"] == "sign_in":
                if stored and stored[-1]["kind"] == "type" and stored[-1]["origin"] == step["origin"]:
                    stored.pop()
                if stored and stored[-1]["kind"] == "sign_in" and stored[-1]["origin"] == step["origin"]:
                    continue
            stored.append(step)
            accepted += 1
        return stored

    updated = _recordings().mutate_steps(row["id"], append, MAX_STEPS)
    if updated is not None and len(updated["steps"]) >= MAX_STEPS:
        _stop(updated, "step_cap")
        return {"recording": False, "accepted": accepted}
    return {"recording": updated is not None, "accepted": accepted}


def report_result(
    computer_id: str, token: str, recording_id: str, nonce: str, index: int, ok: bool, error: str | None
) -> None:
    logins.check_token(computer_id, token)
    coordination = _coordination()
    coordination.kv_set(
        _key("result", f"{recording_id}/{nonce}/{index}"),
        json.dumps({"ok": bool(ok), "error": (error or "")[:64] or None}),
        ttl_s=120,
    )
    coordination.kv_delete(_key("command", computer_id))


def begin_test(computer: dict[str, Any], row: dict[str, Any]) -> tuple[dict[str, Any], str]:
    if row["status"] == "recording":
        raise ComputerError(409, "recording_in_progress", "Stop the recording before testing it.")
    if computer.get("status") != "running":
        raise ComputerError(409, "computer_not_running", "The computer is not running.")
    if not extension_connected(computer["id"]):
        raise ComputerError(
            409,
            "extension_not_connected",
            "The computer's browser is not answering; open its browser in a conversation first.",
        )
    nonce = secrets.token_hex(16)
    if not _coordination().lease_acquire(_key("lease", computer["id"]), nonce, ttl_s=TEST_BUDGET_SECONDS + 60):
        raise ComputerError(409, "test_in_progress", "A test run is already going on this computer.")
    updated = _recordings().set_test(row["id"], "running", [])
    return updated or row, nonce


async def run_test(computer: dict[str, Any], row: dict[str, Any], user_id: str, nonce: str) -> None:
    coordination = _coordination()
    report: list[dict[str, Any]] = []
    status = "passed"
    started = time.monotonic()
    steps = row["steps"]
    try:
        for index, step in enumerate(steps):
            entry = {"index": index, "kind": step["kind"], "description": describe(step)}
            if status == "failed":
                report.append({**entry, "status": "skipped", "error": None})
                continue
            error = None
            if time.monotonic() - started > TEST_BUDGET_SECONDS:
                error = "test_timed_out"
            else:
                error = await _perform(computer, row, user_id, nonce, index, step)
            report.append({**entry, "status": "failed" if error else "passed", "error": error})
            if error:
                status = "failed"
            await asyncio.to_thread(_recordings().set_test, row["id"], "running", report)
    except Exception:
        logger.warning("teach test of %s stopped on an error", row["id"], exc_info=True)
        status = "failed"
    finally:
        await asyncio.to_thread(_recordings().set_test, row["id"], status, report)
        coordination.lease_release(_key("lease", computer["id"]), nonce)
        coordination.kv_delete(_key("command", computer["id"]))


async def _perform(
    computer: dict[str, Any], row: dict[str, Any], user_id: str, nonce: str, index: int, step: dict[str, Any]
) -> str | None:
    if not logins.allowed_by_sites(computer, step["origin"]):
        return "site_not_allowed"
    if step["kind"] == "sign_in":
        from src.computers.config import logins_enabled, screens_enabled
        from src.computers.screens import OWNER_PROFILE

        if not logins_enabled():
            return "logins_disabled"
        try:
            extra = {"profile": OWNER_PROFILE} if screens_enabled() else {}
            await logins.fill(computer, user_id, None, step["origin"], "", **extra)
        except ComputerError as exc:
            return exc.code
        return None
    coordination = _coordination()
    command = {k: v for k, v in step.items() if k != "snapshot"}
    result_key = _key("result", f"{row['id']}/{nonce}/{index}")
    coordination.kv_delete(result_key)
    coordination.kv_set(
        _key("command", computer["id"]),
        json.dumps({"recording_id": row["id"], "nonce": nonce, "index": index, "step": command}),
        ttl_s=int(STEP_WAIT_SECONDS) + 10,
    )
    deadline = time.monotonic() + STEP_WAIT_SECONDS
    while time.monotonic() < deadline:
        raw = coordination.kv_get(result_key)
        if raw:
            coordination.kv_delete(result_key)
            result = json.loads(raw)
            return None if result.get("ok") else (result.get("error") or "step_failed")
        await asyncio.sleep(TICK_SECONDS)
    coordination.kv_delete(_key("command", computer["id"]))
    return "step_timed_out"
