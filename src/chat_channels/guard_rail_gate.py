from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from src.chat_channels import contributions as cc
from src.chat_channels.guard_rail_classifier import ClassifierUnavailable, UseRequest, classify
from src.repositories.collaborative_sessions_pg import QUESTION_ALLOWED as QUESTION_ALLOWED_STATUS
from src.repositories.collaborative_sessions_pg import QUESTION_REFUSED as QUESTION_REFUSED_STATUS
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
DECIDED_BY_CLASSIFIER = "classifier"
DECIDED_BY_STORED_ALLOW = "classifier_allow"
STORED_ALLOWS_MAX = 50
LENDER_WORKERS_MAX = 8
ENGINE_STORED_ALLOW = "stored_allow"
MODEL_VALUE_MAX_CHARS = 6000


@dataclass(frozen=True)
class Verdict:
    decision: str
    reason: str
    proposal: str | None = None
    question_id: str | None = None
    engine: str | None = None


ENGINE_RULE = "rule"
ENGINE_OWN_SESSION = "own_session"
DENIED_TOOL_WORDS = re.compile(
    r"(?:^|[_\-.])(delete|drop|destroy|remove|revoke|grant|admin|purge|wipe|truncate|transfer|send)(?:$|[_\-.])"
)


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


def _trigger(principal: Any) -> dict | None:
    from src.repositories import chat_channel_repo

    turn_id = getattr(principal, "turn_id", None)

    def read() -> dict | None:
        turn = chat_channel_repo().get_turn(turn_id) if turn_id else None
        if not turn or not turn.get("message_id"):
            return None
        return chat_channel_repo().get_message(turn["message_id"])

    return memoized(("gate_trigger", turn_id), read)


def _asker_id(principal: Any) -> str | None:
    trigger = _trigger(principal)
    if trigger and trigger.get("from_thread_id"):
        return trigger.get("on_behalf_of_user_id")
    return principal.actor_user_id


def _asking(principal: Any) -> tuple[str, str]:
    from src.repositories import users_repo

    asker_id = _asker_id(principal)
    if asker_id is None:
        name = "The main session"
    else:
        name = cc.display_name(memoized(("gate_user", asker_id), lambda: users_repo().get_by_id(asker_id)))
    trigger = _trigger(principal) or {}
    return name, cc._clean(str(trigger.get("body") or ""))[:MESSAGE_MAX_CHARS]


def _in_member_session(principal: Any) -> bool:
    from src.repositories import chat_channel_repo

    thread_id = getattr(principal, "thread_id", None)
    if not thread_id:
        return False
    thread = memoized(("gate_thread", thread_id), lambda: chat_channel_repo().get_thread(thread_id))
    return bool(thread and thread.get("member_session_user_id"))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _canonical(arguments: dict | None) -> str:
    try:
        return json.dumps(arguments or {}, default=str, sort_keys=True)
    except (TypeError, ValueError):
        return str(arguments)


def arguments_hash(arguments: dict | None) -> str:
    return hashlib.sha256(_canonical(arguments).encode()).hexdigest()


def rails_hash(rails: str) -> str:
    return hashlib.sha256(" ".join(rails.split()).encode()).hexdigest()


def _for_model(value: Any) -> tuple[Any, bool]:
    if isinstance(value, str):
        return value[:MODEL_VALUE_MAX_CHARS], len(value) > MODEL_VALUE_MAX_CHARS
    if isinstance(value, dict):
        out: dict = {}
        cut = False
        for k, v in list(value.items())[:50]:
            out[str(k)[:100]], c = _for_model(v)
            cut = cut or c
        return out, cut
    if isinstance(value, (list, tuple)):
        items = [_for_model(v) for v in list(value)[:50]]
        return [i[0] for i in items], any(i[1] for i in items)
    return value, False


def request_summary(tool: str, arguments: dict | None) -> str:
    try:
        text = json.dumps(cc._cut(arguments or {}), default=str, sort_keys=True)
    except (TypeError, ValueError):
        text = str(arguments)
    return f"{tool} {text}"[:SUMMARY_MAX_CHARS]


def _stored_allows(channel_id: str, lender_id: str) -> list[dict]:
    from src.repositories.collaborative_sessions_pg import QUESTION_ALLOWED

    rows = cc._repo().list_questions(
        channel_id,
        lender_user_id=lender_id,
        statuses=(QUESTION_ALLOWED,),
        limit=STORED_ALLOWS_MAX,
        include_decided=True,
        stored_allows=True,
    )
    return [
        {
            "decision": DECISION_ALLOW,
            "key": (row.get("request") or {}).get("precedent_key") or (row.get("request") or {}).get("tool"),
            "arguments_hash": (row.get("request") or {}).get("arguments_hash"),
            "rails_hash": (row.get("request") or {}).get("rails_hash"),
            "decided_by": DECIDED_BY_STORED_ALLOW,
            "asking_digest": (row.get("request") or {}).get("asking_digest"),
            "asker_user_id": row.get("asker_user_id"),
        }
        for row in rows
    ]


def _precedents(channel_id: str, lender_id: str) -> list[dict]:
    from src.repositories.collaborative_sessions_pg import QUESTION_ALLOWED, QUESTION_REFUSED

    rows = cc._repo().list_questions(
        channel_id,
        lender_user_id=lender_id,
        statuses=(QUESTION_ALLOWED, QUESTION_REFUSED),
        limit=PRECEDENTS_MAX,
        include_decided=True,
    )
    out = []
    for row in rows:
        request = row.get("request") or {}
        decided = request.get("decided_by") == DECIDED_BY_CLASSIFIER and not request.get("overturned")
        who = "the decision function refused" if decided else f"{request.get('asker_name') or 'someone'} asked"
        out.append(
            {
                "request": f"{who}: {request_summary(str(request.get('tool') or ''), request.get('arguments'))}",
                "decision": DECISION_ALLOW if row["status"] == QUESTION_ALLOWED else DECISION_REFUSE,
                "note": row.get("note"),
                "tool": request.get("tool"),
                "key": request.get("precedent_key") or request.get("tool"),
                "arguments_hash": request.get("arguments_hash"),
                "rails_hash": request.get("rails_hash"),
                "decided_by": request.get("decided_by") if decided else None,
                "asking_digest": request.get("asking_digest"),
                "asker_user_id": row.get("asker_user_id"),
            }
        )
    return out


def _exact_precedent(
    precedents: list[dict],
    key: str,
    args_digest: str,
    rails_digest: str,
    *,
    asker_user_id: str | None,
    asking_message: str = "",
) -> dict | None:
    for p in precedents:
        if p.get("key") != key or p.get("arguments_hash") != args_digest or p.get("rails_hash") != rails_digest:
            continue
        if p["decision"] == DECISION_ALLOW and p.get("asker_user_id") != asker_user_id:
            continue
        decided_by = p.get("decided_by")
        if decided_by in (DECIDED_BY_CLASSIFIER, DECIDED_BY_STORED_ALLOW) and p.get("asking_digest") != _digest(
            asking_message
        ):
            continue
        return p
    return None


def _request_record(
    *,
    tool: str,
    arguments: dict | None,
    args_digest: str,
    rails_digest: str,
    description: str,
    mutating: bool,
    how: str,
    asker_name: str,
    asking_message: str,
    private: bool = False,
    decided_by: str | None = None,
    precedent_key: str | None = None,
) -> dict:
    record = {
        "tool": tool,
        "precedent_key": precedent_key or tool,
        "arguments": cc._cut(arguments or {}),
        "arguments_hash": args_digest,
        "rails_hash": rails_digest,
        "description": description[:SUMMARY_MAX_CHARS],
        "mutating": mutating,
        "how": how,
        "asker_name": asker_name,
        "asking_message": "" if private else asking_message[:SUMMARY_MAX_CHARS],
        "asking_digest": _digest(asking_message),
    }
    if decided_by:
        record["decided_by"] = decided_by
    return record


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


def fixed_rule(tool: str, mutating: bool) -> str | None:
    if mutating:
        return "A lent harness only reads: this call would change something."
    if DENIED_TOOL_WORDS.search(tool.lower()):
        return "A lent harness never runs a tool that deletes, grants, sends or administers anything."
    return None


def own_member_session(principal: Any, lender_id: str) -> bool:
    from src.repositories import chat_channel_repo

    actor = str(getattr(principal, "actor_user_id", "") or "")
    thread_id = getattr(principal, "thread_id", None)
    if not actor or actor != lender_id or not thread_id:
        return False
    thread = memoized(("gate_thread", thread_id), lambda: chat_channel_repo().get_thread(thread_id))
    if not thread or str(thread.get("member_session_user_id") or "") != actor:
        return False
    trigger = _trigger(principal) or {}
    return (
        trigger.get("author_kind") == "person"
        and str(trigger.get("author_user_id") or "") == actor
        and not trigger.get("from_thread_id")
    )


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
    precedent_key: str | None = None,
) -> Verdict | None:
    if not applies(r, channel):
        return None
    lender_id = str(r.contribution["contributed_by_user_id"])
    rails = _rails_document(r)
    ruled = fixed_rule(tool, mutating)
    if ruled is not None:
        verdict = Verdict(DECISION_REFUSE, ruled, engine=ENGINE_RULE)
        raise GateRefused(
            403,
            CODE_REFUSED,
            verdict,
            tool=tool,
            guard_rail=rails[:REASON_MAX_CHARS],
            guard_rail_reason=ruled,
            contributed_by=r.contributor_name,
        )
    if own_member_session(principal, lender_id):
        return Verdict(DECISION_ALLOW, "Your own harness in your own member session.", engine=ENGINE_OWN_SESSION)
    asker_name, asking_message = _asking(principal)
    precedents = _precedents(channel["id"], lender_id)
    args_digest = arguments_hash(arguments)
    rails_digest = rails_hash(rails)
    key = precedent_key or tool
    match = _exact_precedent(
        precedents + _stored_allows(channel["id"], lender_id),
        key,
        args_digest,
        rails_digest,
        asker_user_id=_asker_id(principal),
        asking_message=asking_message,
    )
    if match is not None:
        stored = match.get("decided_by") == DECIDED_BY_STORED_ALLOW
        if stored:
            who = "The decision function allowed"
        elif match.get("decided_by") == DECIDED_BY_CLASSIFIER:
            who = "The decision function refused"
        else:
            who = f"{r.contributor_name} answered"
        verdict = Verdict(
            match["decision"],
            f"{who} this exact request before in this session: {match['decision']}."
            if stored
            else f"{who} this exact request before: {match['decision']}.",
            engine=ENGINE_STORED_ALLOW if stored else "precedent",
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
    model_arguments, truncated = _for_model(arguments or {})
    shown = description + (
        " The arguments shown to you were cut; treat what you cannot see as unknown." if truncated else ""
    )
    request = UseRequest(
        lender_name=r.contributor_name,
        lender_guard_rails=rails,
        session_title=str(channel.get("name") or ""),
        session_goal=str(channel.get("description") or channel.get("name") or ""),
        asker_name=asker_name,
        asking_message=asking_message,
        tool=tool,
        tool_description=shown,
        mutating=mutating,
        arguments=model_arguments,
        precedents=[{"request": p["request"], "decision": p["decision"], "note": p.get("note")} for p in precedents],
        channel_id=channel["id"],
        asker_user_id=_asker_id(principal),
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
        try:
            cc._repo().create_question(
                channel_id=channel["id"],
                lender_user_id=lender_id,
                asker_user_id=_asker_id(principal),
                contribution_id=r.id,
                turn_id=principal.turn_id,
                thread_id=getattr(principal, "thread_id", None),
                request=_request_record(
                    tool=tool,
                    arguments=arguments,
                    args_digest=args_digest,
                    rails_digest=rails_digest,
                    description=description,
                    mutating=mutating,
                    how=how,
                    asker_name=asker_name,
                    asking_message=asking_message,
                    private=_in_member_session(principal),
                    decided_by=DECIDED_BY_STORED_ALLOW,
                    precedent_key=key,
                ),
                reason=reason,
                proposal=DECISION_ALLOW,
                status=QUESTION_ALLOWED_STATUS,
            )
        except Exception:
            logger.warning("classifier allow not stored for %s", r.id, exc_info=True)
        return Verdict(DECISION_ALLOW, reason, engine=decision.engine)
    if decision.decision == DECISION_REFUSE:
        question_id = None
        try:
            recorded = cc._repo().create_question(
                channel_id=channel["id"],
                lender_user_id=lender_id,
                asker_user_id=_asker_id(principal),
                contribution_id=r.id,
                turn_id=principal.turn_id,
                thread_id=getattr(principal, "thread_id", None),
                request=_request_record(
                    tool=tool,
                    arguments=arguments,
                    args_digest=args_digest,
                    rails_digest=rails_digest,
                    description=description,
                    mutating=mutating,
                    how=how,
                    asker_name=asker_name,
                    asking_message=asking_message,
                    private=_in_member_session(principal),
                    decided_by=DECIDED_BY_CLASSIFIER,
                    precedent_key=key,
                ),
                reason=reason,
                proposal=DECISION_REFUSE,
                status=QUESTION_REFUSED_STATUS,
            )
            question_id = recorded["id"]
        except Exception:
            logger.warning("classifier refusal not recorded for %s", r.id, exc_info=True)
        verdict = Verdict(DECISION_REFUSE, reason, question_id=question_id, engine=decision.engine)
        raise GateRefused(
            403,
            CODE_REFUSED,
            verdict,
            tool=tool,
            guard_rail=rails[:REASON_MAX_CHARS],
            guard_rail_reason=reason,
            contributed_by=r.contributor_name,
            question_id=question_id,
        )
    question = cc._repo().create_question(
        channel_id=channel["id"],
        lender_user_id=lender_id,
        asker_user_id=_asker_id(principal),
        contribution_id=r.id,
        turn_id=principal.turn_id,
        thread_id=getattr(principal, "thread_id", None),
        request=_request_record(
            tool=tool,
            arguments=arguments,
            args_digest=args_digest,
            rails_digest=rails_digest,
            description=description,
            mutating=mutating,
            how=how,
            asker_name=asker_name,
            asking_message=asking_message,
            private=_in_member_session(principal),
            precedent_key=key,
        ),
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


SQL_INSPECTION_LIMIT_BYTES = 1 << 20


def relation_names(sql: str) -> set[str] | None:
    from src.sql_gate import Refusal, parse_sql

    parsed = parse_sql(sql, max_bytes=SQL_INSPECTION_LIMIT_BYTES)
    if isinstance(parsed, Refusal):
        return None
    return {r.name.lower() for r in parsed.relations}


def lenders_for_item(ctx: cc.ChannelContext, tool: str, arguments: dict, asker_user_id: str) -> list[cc.Resolved]:
    harnesses = [r for r in ctx.usable() if r.kind == cc.KIND_HARNESS and cc.uses_item(r, tool, arguments)]
    harnesses.sort(
        key=lambda r: (
            str(r.contribution["contributed_by_user_id"]) != asker_user_id,
            r.contribution.get("created_at") or 0,
        )
    )
    return harnesses[:1]


def gate_data_tool(user: Any, tool: str, arguments: dict, *, description: str) -> None:
    from fastapi import HTTPException

    from app.auth.session_principal import ChannelPrincipal
    from src.repositories import chat_channel_repo

    if not isinstance(user, ChannelPrincipal):
        return
    channel = chat_channel_repo().get_channel(user.channel_id)
    if channel is None or not cc.is_collaborative(channel):
        return
    ctx = cc.cached_context(channel)
    if tool == "query":
        lenders = lenders_for_query(ctx, str(arguments.get("sql") or ""), _asker_id(user) or "")
        if lenders is None:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": CODE_REFUSED,
                    "guard_rail_reason": "The statement could not be read, so no lender's guard rails could decide it.",
                },
            )
    elif tool == "collections_search" and not arguments.get("collection_id"):
        lenders = [r for r in ctx.usable() if r.kind == cc.KIND_HARNESS and r.collections]
    else:
        lenders = lenders_for_item(ctx, tool, arguments, _asker_id(user) or "")

    def run(r: cc.Resolved) -> Verdict | GateRefused | None:
        try:
            return decide(
                r,
                channel=channel,
                principal=user,
                tool=tool,
                arguments=arguments,
                description=description,
                mutating=False,
                how=f"data:{tool}",
            )
        except GateRefused as exc:
            return exc

    if len(lenders) > 1:
        with ThreadPoolExecutor(max_workers=min(len(lenders), LENDER_WORKERS_MAX)) as pool:
            futures = [pool.submit(contextvars.copy_context().run, run, r) for r in lenders]
            outcomes = [f.result() for f in futures]
    else:
        outcomes = [run(r) for r in lenders]
    refusals = [(r, exc) for r, exc in zip(lenders, outcomes) if isinstance(exc, GateRefused)]
    if not refusals:
        for r, verdict in zip(lenders, outcomes):
            if isinstance(verdict, Verdict):
                cc.record_call(
                    r,
                    channel_id=channel["id"],
                    turn_id=user.turn_id,
                    actor_user_id=_asker_id(user),
                    tool=tool,
                    arguments=arguments,
                    status="done",
                    result=f"allowed by {verdict.engine or 'the decision function'}",
                    **record_fields(None, verdict),
                )
        return
    for r, exc in refusals:
        cc.record_call(
            r,
            channel_id=channel["id"],
            turn_id=user.turn_id,
            actor_user_id=_asker_id(user),
            tool=tool,
            arguments=arguments,
            status=call_status(exc),
            blocked_by=str(exc.detail.get("guard_rail_reason") or exc.detail.get("reason") or exc.code),
            **record_fields(exc, None),
        )
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, **exc.detail}) from exc


def _referenced_tables(r: cc.Resolved, names: set[str]) -> set[str]:
    return {t for t in r.tables if t.lower() in names or cc._table_name(t).lower() in names}


def lenders_for_query(ctx: cc.ChannelContext, sql: str, asker_user_id: str) -> list[cc.Resolved] | None:
    names = relation_names(sql)
    if names is None:
        return None
    harnesses = [r for r in ctx.usable() if r.kind == cc.KIND_HARNESS and _referenced_tables(r, names)]
    harnesses.sort(
        key=lambda r: (
            str(r.contribution["contributed_by_user_id"]) != asker_user_id,
            r.contribution.get("created_at") or 0,
        )
    )
    covered: set[str] = set()
    chosen: list[cc.Resolved] = []
    for r in harnesses:
        fresh = _referenced_tables(r, names) - covered
        if fresh:
            chosen.append(r)
            covered |= fresh
    return chosen
