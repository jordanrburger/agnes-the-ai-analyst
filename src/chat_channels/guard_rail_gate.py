from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from src.chat_channels import contributions as cc
from src.chat_channels.guard_rail_classifier import ClassifierUnavailable, UseRequest, classify
from src.request_memo import memoized

logger = logging.getLogger(__name__)

DECISION_ALLOW = "allow"
DECISION_REFUSE = "refuse"
DECISION_ASK = "ask"
PRECEDENTS_MAX = 12
MESSAGE_MAX_CHARS = 2000
REASON_MAX_CHARS = 500
SUMMARY_MAX_CHARS = 300
CODE_PENDING = "contribution_guard_rail_pending"
CODE_REFUSED = "contribution_guard_rail"
CODE_UNAVAILABLE = "guard_rail_classifier_unavailable"
NOTE_QUESTION = "guard_rail_question"


@dataclass(frozen=True)
class Verdict:
    decision: str
    reason: str
    proposal: str | None = None
    question_id: str | None = None
    engine: str | None = None


class GateRefused(cc.ContributionError):
    def __init__(self, status: int, code: str, verdict: Verdict, **detail: Any) -> None:
        super().__init__(status, code, **detail)
        self.verdict = verdict


def applies(r: cc.Resolved, channel: dict) -> bool:
    return r.kind == cc.KIND_HARNESS and cc.is_collaborative(channel)


def record_fields(exc: Exception | None, verdict: Verdict | None) -> dict:
    v = getattr(exc, "verdict", None) if exc is not None else verdict
    if v is None:
        return {}
    return {"classifier_decision": v.decision, "classifier_reason": v.reason, "question_id": v.question_id}


def call_status(exc: cc.ContributionError) -> str:
    if exc.code == CODE_PENDING:
        return "pending"
    return "error" if exc.status >= 500 else "blocked"


def _rails_document(r: cc.Resolved) -> str:
    for rail in r.guard_rails:
        if rail.get("document"):
            return str(rail.get("text") or "")
    return cc.rails_text(r)


def _asking(principal: Any) -> tuple[str, str]:
    from src.repositories import chat_channel_repo, users_repo

    asker = memoized(("gate_user", principal.actor_user_id), lambda: users_repo().get_by_id(principal.actor_user_id))
    name = cc.display_name(asker)

    def message() -> str:
        turn = chat_channel_repo().get_turn(principal.turn_id) if principal.turn_id else None
        if not turn or not turn.get("message_id"):
            return ""
        row = chat_channel_repo().get_message(turn["message_id"])
        return cc._clean(str((row or {}).get("body") or ""))[:MESSAGE_MAX_CHARS]

    return name, memoized(("gate_message", principal.turn_id), message)


def request_summary(tool: str, arguments: dict | None) -> str:
    try:
        text = json.dumps(cc._cut(arguments or {}), default=str, sort_keys=True)
    except (TypeError, ValueError):
        text = str(arguments)
    return f"{tool} {text}"[:SUMMARY_MAX_CHARS]


def _precedents(channel_id: str, lender_id: str) -> list[dict]:
    from src.repositories.collaborative_sessions_pg import QUESTION_ALLOWED, QUESTION_REFUSED

    rows = cc._repo().list_questions(
        channel_id, lender_user_id=lender_id, statuses=(QUESTION_ALLOWED, QUESTION_REFUSED), limit=PRECEDENTS_MAX
    )
    out = []
    for row in rows:
        request = row.get("request") or {}
        out.append(
            {
                "request": f"{request.get('asker_name') or 'someone'} asked: {request_summary(str(request.get('tool') or ''), request.get('arguments'))}",
                "decision": DECISION_ALLOW if row["status"] == QUESTION_ALLOWED else DECISION_REFUSE,
                "note": row.get("note"),
                "tool": request.get("tool"),
                "arguments": request.get("arguments"),
            }
        )
    return out


def _exact_precedent(precedents: list[dict], tool: str, arguments: dict) -> dict | None:
    wanted = json.dumps(cc._cut(arguments or {}), default=str, sort_keys=True)
    for p in precedents:
        if p.get("tool") == tool and json.dumps(p.get("arguments") or {}, default=str, sort_keys=True) == wanted:
            return p
    return None


def _notify_lender(channel: dict, r: cc.Resolved, question: dict, asker_name: str, tool: str) -> None:
    from app.notifications import clip_text, publish_notification
    from src.repositories import chat_channel_repo

    lender_id = str(r.contribution["contributed_by_user_id"])
    thread_id = next(
        (
            t["id"]
            for t in chat_channel_repo().list_threads(channel["id"], include_closed=True)
            if t.get("member_session_user_id") == lender_id
        ),
        channel.get("main_thread_id"),
    )
    url = f"/chat?channel={channel['id']}&channel_thread={thread_id or ''}&question={question['id']}"
    try:
        publish_notification(
            lender_id,
            {
                "kind": "collaborative_session_question",
                "title": clip_text(f"May «{channel.get('name')}» use your {tool} for {asker_name}?", 200),
                "body": clip_text(f"{question.get('reason') or ''} Proposed answer: {question.get('proposal')}.", 500),
                "url": url,
                "event_key": f"collaborative_session_question:{question['id']}",
                "target_type": "chat_channel",
                "target_id": channel["id"],
            },
        )
    except Exception:
        logger.warning("guard rail question notice failed for %s", question["id"], exc_info=True)
    if thread_id:
        try:
            chat_channel_repo().post_system_message(thread_id, body=f"{NOTE_QUESTION}:{question['id']}")
        except Exception:
            logger.warning("guard rail question note failed for %s", question["id"], exc_info=True)


def decide(
    r: cc.Resolved,
    *,
    channel: dict,
    principal: Any,
    tool: str,
    arguments: dict | None,
    description: str,
    mutating: bool,
    how: str,
) -> Verdict | None:
    if not applies(r, channel):
        return None
    lender_id = str(r.contribution["contributed_by_user_id"])
    asker_name, asking_message = _asking(principal)
    precedents = _precedents(channel["id"], lender_id)
    rails = _rails_document(r)
    match = _exact_precedent(precedents, tool, arguments or {})
    if match is not None:
        verdict = Verdict(
            match["decision"],
            f"{r.contributor_name} answered this request before: {match['decision']}.",
            engine="precedent",
        )
        if match["decision"] == DECISION_ALLOW:
            return verdict
        raise GateRefused(
            403,
            CODE_REFUSED,
            verdict,
            tool=tool,
            guard_rail=rails[:REASON_MAX_CHARS],
            guard_rail_reason=verdict.reason,
            contributed_by=r.contributor_name,
        )
    request = UseRequest(
        lender_name=r.contributor_name,
        lender_guard_rails=rails,
        session_title=str(channel.get("name") or ""),
        session_goal=str(channel.get("description") or channel.get("name") or ""),
        asker_name=asker_name,
        asking_message=asking_message,
        tool=tool,
        tool_description=description,
        mutating=mutating,
        arguments=cc._cut(arguments or {}),
        precedents=[{"request": p["request"], "decision": p["decision"], "note": p.get("note")} for p in precedents],
        channel_id=channel["id"],
        asker_user_id=principal.actor_user_id,
    )
    try:
        decision = classify(request)
    except ClassifierUnavailable as exc:
        verdict = Verdict(DECISION_REFUSE, f"The decision could not be made ({exc.code}).", engine=exc.engine)
        raise GateRefused(
            403, CODE_UNAVAILABLE, verdict, tool=tool, reason=exc.code, contributed_by=r.contributor_name
        ) from exc
    reason = cc._clean(decision.reason)[:REASON_MAX_CHARS]
    if decision.decision == DECISION_ALLOW:
        return Verdict(DECISION_ALLOW, reason, engine=decision.engine)
    if decision.decision == DECISION_REFUSE:
        verdict = Verdict(DECISION_REFUSE, reason, engine=decision.engine)
        raise GateRefused(
            403,
            CODE_REFUSED,
            verdict,
            tool=tool,
            guard_rail=rails[:REASON_MAX_CHARS],
            guard_rail_reason=reason,
            contributed_by=r.contributor_name,
        )
    question = cc._repo().create_question(
        channel_id=channel["id"],
        lender_user_id=lender_id,
        asker_user_id=principal.actor_user_id,
        contribution_id=r.id,
        turn_id=principal.turn_id,
        thread_id=getattr(principal, "thread_id", None),
        request={
            "tool": tool,
            "arguments": cc._cut(arguments or {}),
            "description": description[:SUMMARY_MAX_CHARS],
            "mutating": mutating,
            "how": how,
            "asker_name": asker_name,
            "asking_message": asking_message[:SUMMARY_MAX_CHARS],
        },
        reason=reason,
        proposal=decision.proposal or DECISION_REFUSE,
    )
    verdict = Verdict(
        DECISION_ASK,
        reason,
        proposal=decision.proposal or DECISION_REFUSE,
        question_id=question["id"],
        engine=decision.engine,
    )
    _notify_lender(channel, r, question, asker_name, tool)
    raise GateRefused(
        409,
        CODE_PENDING,
        verdict,
        tool=tool,
        lender=r.contributor_name,
        question_id=question["id"],
        proposal=verdict.proposal,
        reason=reason,
    )


_TABLE_REF = re.compile(r"[\w.]+")


def _referenced_tables(r: cc.Resolved, sql: str) -> set[str]:
    lowered = sql.lower()
    out: set[str] = set()
    for t in r.tables:
        names = {t.lower(), cc._table_name(t).lower()}
        if any(re.search(rf"(?<![\w.]){re.escape(n)}(?![\w])", lowered) for n in names if n):
            out.add(t)
    return out


def lenders_for_query(ctx: cc.ChannelContext, sql: str, asker_user_id: str) -> list[cc.Resolved]:
    harnesses = [r for r in cc.data_uses(ctx, "query", {"sql": sql}) if r.kind == cc.KIND_HARNESS]
    harnesses.sort(
        key=lambda r: (
            str(r.contribution["contributed_by_user_id"]) != asker_user_id,
            r.contribution.get("created_at") or 0,
        )
    )
    covered: set[str] = set()
    chosen: list[cc.Resolved] = []
    for r in harnesses:
        fresh = _referenced_tables(r, sql) - covered
        if fresh:
            chosen.append(r)
            covered |= fresh
    return chosen
