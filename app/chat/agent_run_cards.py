from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from src.agent_runs import ACTIVE_STATUSES, ATTENTION_STATUSES, attention_text, end_reason, fix_for, run_report

logger = logging.getLogger(__name__)

ERROR_TEXT_MAX_CHARS = 300
BODY_MAX_CHARS = 6000
FIRST_WINDOW_LOOKBACK = timedelta(days=60)

_FILE_KINDS = {
    "table": {".csv", ".tsv", ".xlsx", ".xls", ".parquet"},
    "pdf": {".pdf"},
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"},
    "page": {".html", ".htm"},
    "document": {".md", ".txt", ".docx", ".doc", ".pptx"},
}

AI_SETUP_FIX = "Ask an admin to connect an AI model"
INSTANCE_RUN_BUDGET_FIX = "Ask an admin to raise the spending limits for background runs in Instance settings"
INSTANCE_RUN_BUDGET_REASON = "It hit the spending limit for background runs, set in Instance settings"

_KNOWN_ERRORS: dict[str, tuple[str, str]] = {
    "kai_integration_not_configured": ("The AI service isn't set up on this workspace.", "ai_setup"),
    "run_budget_exhausted": ("It hit its per-run budget.", "limit"),
    "budget_exhausted": ("It used up its monthly budget.", "limit"),
    "wait_exhausted": ("It gave up waiting for an answer.", "limit"),
    "start_deadline_passed": ("It waited too long to start and didn't run.", "unavailable"),
}
_AUTH = re.compile(r"unauthori[sz]ed|forbidden|invalid[ _-]?token|\bcredentials?\b|\b40[13]\b", re.I)
_UNREACHABLE = re.compile(
    r"couldn'?t reach|could not reach|not reachable|unreachable|connection (refused|reset|error|failed)"
    r"|econnrefused|enotfound|getaddrinfo|network error|name resolution",
    re.I,
)
_MACHINE_LEAD = re.compile(r"^([a-z][\w.-]*:\s*[^.]*\b[45]\d\d\b[^.]*\.)\s+(\S.+)$", re.I | re.S)
_STATUS_IN_TEXT = re.compile(r"(?:^|:\s*|\bHTTP\s*|\bstatus(?: code)?\s*)([45]\d\d)\b", re.I)
_GENERIC_FAILURE = "Something went wrong while it ran."


def _to_you(text: str) -> str:
    yours = re.sub(r"\bthis user's\b", "your", text, flags=re.IGNORECASE)
    return re.sub(r"\bthis user\b", "you", yours, flags=re.IGNORECASE)


def _looks_machine(text: str) -> bool:
    return bool(
        re.search(r"\b[a-z0-9]+_[a-z0-9_]+\b", text)
        or "__" in text
        or re.match(r"^[a-z][\w .-]*:\s", text, re.I)
        or re.search(r"\b[A-Z]\w*(Error|Exception):", text)
        or re.search(r"traceback|exception|\berror:", text, re.I)
        or not re.search(r"\s", text)
    )


def _by_status(status: int, ai: bool) -> tuple[str, str]:
    who = "The AI service" if ai else "A service it uses"
    if status in (401, 403):
        fix = "An admin needs to check its key." if ai else "Sign in to it again."
        return f"{who} refused access. {fix}", "auth"
    if status in (408, 504):
        return f"{who} took too long to answer.", "unavailable"
    if status == 429:
        return f"{who} was busy.", "unavailable"
    if status < 500:
        return f"{who} rejected its request.", "rejected"
    return f"{who} didn't answer.", "unavailable"


def plain_error(message: str | None, code: str | None = None) -> dict[str, str] | None:
    raw = (message or "").strip() or (code or "").strip()
    if not raw:
        return None
    known = _KNOWN_ERRORS.get(code or "") or _KNOWN_ERRORS.get(raw)
    if known is None:
        known = next((v for k, v in _KNOWN_ERRORS.items() if k in raw), None)
    if known is not None:
        return {"text": known[0], "cause": known[1], "raw": raw}
    engine = bool(re.match(r"(?:the )?(?:chat )?engine\b", raw, re.I))
    explained = _MACHINE_LEAD.match(raw)
    if explained and not _looks_machine(explained.group(2)):
        return {
            "text": _to_you(explained.group(2)),
            "cause": "auth" if _AUTH.search(explained.group(1)) else "other",
            "raw": raw,
        }
    status = _STATUS_IN_TEXT.search(raw)
    if status:
        text, cause = _by_status(int(status.group(1)), engine)
        return {"text": text, "cause": cause, "raw": raw}
    machine = _looks_machine(raw)
    if _AUTH.search(raw) and machine:
        text, cause = _by_status(401, engine)
        return {"text": text, "cause": cause, "raw": raw}
    if _UNREACHABLE.search(raw) and machine:
        return {"text": "It couldn't reach a service it needs.", "cause": "connection", "raw": raw}
    if not machine:
        cause = "connection" if _UNREACHABLE.search(raw) else ("auth" if _AUTH.search(raw) else "other")
        return {"text": _to_you(raw), "cause": cause, "raw": raw}
    return {"text": _GENERIC_FAILURE, "cause": "other", "raw": raw}


Window = tuple[datetime | None, datetime | None]


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def conversation_windows(conversations: Sequence[Any]) -> dict[str, Window]:
    ordered = sorted(conversations, key=lambda c: (_aware(c.started_at), c.id))
    windows: dict[str, Window] = {}
    for index, conv in enumerate(ordered):
        start = _aware(conv.started_at) - FIRST_WINDOW_LOOKBACK if index == 0 else _aware(conv.started_at)
        following = _aware(ordered[index + 1].started_at) if index + 1 < len(ordered) else None
        windows[conv.id] = (start, following)
    return windows


def window_containing(windows: Mapping[str, Window], moment: datetime) -> str | None:
    for conv_id, (start, end) in windows.items():
        if (start is None or moment >= start) and (end is None or moment < end):
            return conv_id
    return None


def run_moment(row: Mapping[str, Any]) -> datetime:
    return _aware(row.get("finished_at") or row["started_at"])


def file_kind(name: str) -> str:
    suffix = os.path.splitext(name.lower())[1]
    for kind, suffixes in _FILE_KINDS.items():
        if suffix in suffixes:
            return kind
    return "file"


def run_files(session_id: str | None, entries: Iterable[Mapping[str, Any]]) -> list[dict[str, str]]:
    if not session_id:
        return []
    from urllib.parse import quote

    from app.chat.artifact_harvest import is_helper_script_name

    base = f"/api/chat/sessions/{quote(session_id, safe='')}/files/download?path="
    visible = [e for e in entries if not is_helper_script_name(str(e.get("name") or ""))]
    return [
        {"name": str(e["name"]), "url": base + quote(str(e["path"]), safe=""), "kind": file_kind(str(e["name"]))}
        for e in visible
    ]


def run_body(session_id: str | None, turn_id: str | None) -> str | None:
    """The run's final answer as the person would read it: the answer of its
    turn with the machine-readable trailers removed."""
    if not session_id or not turn_id:
        return None
    from app.chat.answer_views import views_to_markdown
    from app.chat.sources import strip_block, strip_next_actions_block, strip_run_report_block
    from src.repositories import chat_message_repo
    from src.source_access import session_audience

    if session_audience.is_private(session_id):
        return None
    message = chat_message_repo().assistant_message_for_turn(session_id, turn_id)
    content = getattr(message, "content", None) if message is not None else None
    if not isinstance(content, str):
        return None
    text = views_to_markdown(strip_run_report_block(strip_next_actions_block(strip_block(content)))).strip()
    return text[:BODY_MAX_CHARS] or None


def _copilot_background_run(run_id: Any) -> bool:
    from sqlalchemy.exc import SQLAlchemyError

    from src.repositories import copilot_background_runs_repo, use_pg

    if not isinstance(run_id, str) or not use_pg():
        return False
    try:
        return copilot_background_runs_repo().get_for_run(run_id) is not None
    except (SQLAlchemyError, RuntimeError):
        logger.warning("Background run lookup for the run budget fix failed", exc_info=True)
        return False


def run_fix(row: Mapping[str, Any], agent_id: str | None = None) -> dict[str, Any] | None:
    fix = fix_for(row, agent_id)
    if not fix or row.get("error_code") != "run_budget_exhausted" or fix.get("kind") != "section":
        return fix
    from app.agent_execution_policy import load_effective_profile

    budget = (load_effective_profile(agent_id or row.get("agent_id")) or {}).get("run_budget_usd")
    if budget is None:
        if _copilot_background_run(row.get("id")):
            return {
                "kind": "admin",
                "label": INSTANCE_RUN_BUDGET_FIX,
                "href": None,
                "reason": INSTANCE_RUN_BUDGET_REASON,
            }
        return fix
    return {**fix, "label": f"{fix['label']} (now ${float(budget):,.2f} a run)"}


def run_error(
    row: Mapping[str, Any],
    report_kind: str | None,
    connection_issue: Callable[[], Mapping[str, Any] | None] | None = None,
) -> dict[str, Any] | None:
    if report_kind not in ("problem", "question") or row.get("status") not in ATTENTION_STATUSES:
        return None
    question = str(attention_text(row) or "").strip() if report_kind == "question" else ""
    plain = None if question else plain_error(attention_text(row) or row.get("error_message"), row.get("error_code"))
    text = question or (plain["text"] if plain else "")
    if len(text) > ERROR_TEXT_MAX_CHARS:
        text = text[: ERROR_TEXT_MAX_CHARS - 1].rstrip() + "…"
    cause = plain["cause"] if plain else None
    fix: dict[str, Any] | None = None
    if cause == "ai_setup":
        fix = {"label": AI_SETUP_FIX, "href": None}
    elif report_kind == "problem" and cause in (None, "auth", "connection") and connection_issue is not None:
        issue = connection_issue()
        if issue:
            verb = "Reconnect" if issue.get("kind") == "expired" else "Connect"
            fix = {"label": f"{verb} {issue['name']}", "href": issue["href"]}
    if fix is None:
        section = run_fix(row)
        if section and section.get("href") and section["kind"] == "section":
            fix = {"label": section["label"], "href": section["href"], "reason": section.get("reason")}
        elif section and section["label"] == INSTANCE_RUN_BUDGET_FIX:
            fix = {"label": section["label"], "href": None}
    return {
        "text": text or None,
        "code": row.get("error_code"),
        "cause": cause,
        "raw": plain["raw"] if plain else None,
        "fix": fix,
    }


YIELD_OUTCOMES = {"deliver": "delivered", "ask": "asked"}


def task_link(link: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if link is None:
        return None
    return {
        "task_id": link["task_id"],
        "state": link["state"],
        "subject_label": link["subject_label"],
        "topic_id": link["topic_session_id"],
        "topic_title": link.get("topic_title"),
        "outcome": YIELD_OUTCOMES.get(link.get("yield_kind") or ""),
    }


def card_item(
    row: Mapping[str, Any],
    *,
    schedule_name: str | None,
    files: list[dict[str, str]],
    superseded_by: str | None,
    body: str | None = None,
    connection_issue: Callable[[], Mapping[str, Any] | None] | None = None,
    task: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    report_kind, headline = run_report(row)
    moment = row.get("finished_at") or row.get("started_at")
    return {
        "run_id": row["id"],
        "schedule_id": row.get("trigger_ref"),
        "schedule_name": schedule_name,
        "run_now": bool(row.get("triggered_by_user_id")),
        "status": row["status"],
        "live": row["status"] in ACTIVE_STATUSES,
        "report_kind": report_kind,
        "end_reason": end_reason(row),
        "headline": headline,
        "summary": row.get("summary"),
        "body": body,
        "task": task_link(task),
        "started_at": row["started_at"].isoformat() if row.get("started_at") else None,
        "finished_at": row["finished_at"].isoformat() if row.get("finished_at") else None,
        "moment": moment.isoformat() if moment else None,
        "error": run_error(row, report_kind, connection_issue),
        "superseded_by_run_id": superseded_by,
        "files": files,
        "session_id": row.get("session_id"),
    }
