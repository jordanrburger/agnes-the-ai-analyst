from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from src.agent_messages import limits
from src.agent_runnable import agent_candidates, fold_agent_ref, matching_agents, usable_agents

logger = logging.getLogger(__name__)

MESSAGE_MAX_CHARS = 20000
KIND_REPLY = "reply"
KIND_OWN = "own"
KIND_COLLEAGUE = "colleague"
COLLEAGUE_CANDIDATES_LIMIT = 8


class MessageRefused(Exception):
    def __init__(self, code: str, message: str, *, status: int = 409, extra: dict[str, Any] | None = None):
        super().__init__(code)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra or {}

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "hint": self.message, **self.extra}


@dataclass(frozen=True)
class Target:
    kind: str
    agent: dict[str, Any]
    owner_user_id: str
    owner_email: str
    session: Any = None
    leaves_person: bool = False
    policy: dict[str, Any] | None = field(default=None, compare=False)


def agent_label(agent: dict[str, Any] | None) -> str:
    if not agent:
        return "an agent"
    return str(agent.get("name") or agent.get("slug") or agent.get("id") or "an agent")


def agent_by_id(agent_id: str | None) -> dict[str, Any] | None:
    if not agent_id:
        return None
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(str(agent_id))
    if agent is None or agent.get("deleted_at") is not None:
        return None
    return dict(agent)


def _same(a: Any, b: Any) -> bool:
    return bool(a) and bool(b) and str(a).strip().lower() == str(b).strip().lower()


def sender_agent_view(agent_id: str) -> dict[str, str]:
    return {"id": str(agent_id), "name": agent_label(agent_by_id(str(agent_id)))}


def user_by_email(email: str) -> dict[str, Any] | None:
    from src.repositories import users_repo

    found = users_repo().get_by_email_ci(email)
    return dict(found) if found else None


def _exact_ref(agent: dict[str, Any], ref: str) -> bool:
    wanted = fold_agent_ref(ref)
    if not wanted:
        return False
    return str(agent.get("id") or "") == ref.strip() or wanted in (
        fold_agent_ref(agent.get("name") or ""),
        fold_agent_ref(agent.get("slug") or ""),
    )


def opened_by_other_person(session: Any) -> bool:
    from src.repositories import chat_session_repo

    repo = chat_session_repo()
    current = session
    seen = {str(getattr(session, "id", ""))}
    for _ in range(limits.max_depth() + 1):
        parent_id = getattr(current, "delegated_from", None)
        if not parent_id or str(parent_id) in seen:
            return False
        seen.add(str(parent_id))
        parent = repo.get_session(parent_id)
        if parent is None:
            return False
        if not _same(parent.user_email, session.user_email):
            return True
        current = parent
    return False


def own_pool(session: Any | None, person_id: str, agent_id: str | None) -> list[dict[str, Any]]:
    from src.source_access import session_audience

    excluded = {str(agent_id or ""), str(getattr(session, "agent_id", None) or "")}
    pool = [a for a in usable_agents(person_id) if str(a["id"]) not in excluded]
    if session is None:
        return pool
    if session_audience.is_private(session.id):
        pool = [a for a in pool if str(a.get("owner_user_id")) == str(person_id)]
    if opened_by_other_person(session):
        pool = _consult_filter(person_id, pool)
    return pool


def _consult_filter(owner_user_id: str, pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from src.sharing_rules import service as sharing

    policy = sharing.effective_policy(owner_user_id)
    consult = {str(i) for i in (policy or {}).get("consult_agent_ids") or []}
    if policy is None:
        return []
    owned = [a for a in pool if str(a.get("owner_user_id")) == str(owner_user_id)]
    return [a for a in owned if not consult or str(a["id"]) in consult]


def _colleague_target(caller_email: str, person: dict[str, Any]) -> Target:
    from src.sharing_rules import service as sharing

    name = sharing.person_label(person)
    policy = sharing.effective_policy(str(person["id"]))
    if policy is None:
        raise MessageRefused(
            "colleague_not_accepting",
            f"{name} has not allowed other people's agents to message theirs.",
        )
    if policy["accept_from"] == "listed" and caller_email.strip().lower() not in {
        str(e).lower() for e in policy.get("allowed_emails") or []
    }:
        raise MessageRefused("colleague_not_accepting", f"{name} accepts messages only from people on their list.")
    agent = agent_by_id(policy["agent_id"])
    if agent is None:
        raise MessageRefused("colleague_not_accepting", f"{name} has no agent that can answer right now.")
    return Target(
        kind=KIND_COLLEAGUE,
        agent=agent,
        owner_user_id=str(person["id"]),
        owner_email=str(person["email"]),
        policy=policy,
    )


def _colleague_agent_target(caller_email: str, agent: dict[str, Any]) -> Target | None:
    from src.repositories import users_repo

    owner = users_repo().get_by_id(str(agent.get("owner_user_id") or ""))
    if owner is None or owner.get("active") is False:
        return None
    try:
        target = _colleague_target(caller_email, dict(owner))
    except MessageRefused:
        return None
    policy = target.policy or {}
    consult = {str(i) for i in policy.get("consult_agent_ids") or []}
    if str(agent["id"]) != str(policy.get("agent_id")) and consult and str(agent["id"]) not in consult:
        return None
    return Target(
        kind=KIND_COLLEAGUE,
        agent=agent,
        owner_user_id=str(owner["id"]),
        owner_email=str(owner["email"]),
        policy=policy,
    )


def resolve(session: Any, caller_user_id: str, caller_email: str, ref: str) -> Target:
    from src.repositories import agents_repo, chat_session_repo
    from src.sharing_rules import service as sharing

    value = str(ref or "").strip()
    if not value:
        raise MessageRefused("to_required", "Say which agent or person to message.", status=422)

    repo = chat_session_repo()
    parent_id = getattr(session, "delegated_from", None)
    parent = repo.get_session(parent_id) if parent_id else None
    reply: Target | None = None
    if parent is not None and not getattr(parent, "archived", False):
        parent_agent = agent_by_id(getattr(parent, "agent_id", None))
        if parent_agent is not None and _exact_ref(parent_agent, value):
            owner = user_by_email(parent.user_email)
            if owner is not None:
                reply = Target(
                    kind=KIND_REPLY,
                    agent=parent_agent,
                    owner_user_id=str(owner["id"]),
                    owner_email=str(owner["email"]),
                    session=parent,
                    leaves_person=not _same(parent.user_email, session.user_email),
                )

    pool = own_pool(session, caller_user_id, getattr(session, "agent_id", None))
    exact = agents_repo().get_runnable_by_slug(caller_user_id, value)
    matches = [exact] if exact is not None and any(str(a["id"]) == str(exact["id"]) for a in pool) else []
    matches = [dict(a) for a in matches] or matching_agents(value, pool)
    if reply is not None:
        named = [a for a in matches if str(a["id"]) != str(reply.agent["id"]) and _exact_ref(a, value)]
        if not named:
            return reply
        matches = named
    if len(matches) == 1:
        agent = matches[0]
        return Target(
            kind=KIND_OWN,
            agent=dict(agent),
            owner_user_id=str(caller_user_id),
            owner_email=caller_email,
        )
    if len(matches) > 1:
        raise MessageRefused(
            "agent_not_runnable",
            f"More than one agent matches '{value}'. Message again with the id of one of the candidates, or ask the "
            "person which one they meant.",
            extra={"candidates": agent_candidates(matches)},
        )

    by_id = agent_by_id(value)
    if (
        by_id is not None
        and str(by_id.get("owner_user_id")) != str(caller_user_id)
        and (by_id.get("status") or "") not in ("draft", "scratch")
        and all(str(a["id"]) != str(by_id["id"]) for a in usable_agents(caller_user_id))
    ):
        target = _colleague_agent_target(caller_email, by_id)
        if target is not None:
            return target

    people = [p for p in sharing.find_colleagues(value) if not _same(p.get("email"), caller_email)]
    if len(people) > 1:
        raise MessageRefused(
            "colleague_ambiguous",
            f"More than one person matches '{value}'. Ask the person which one they meant, or use the email.",
            extra={
                "candidates": [
                    {"name": sharing.person_label(p), "email": p.get("email")}
                    for p in people[:COLLEAGUE_CANDIDATES_LIMIT]
                ]
            },
        )
    if len(people) == 1:
        return _colleague_target(caller_email, people[0])

    usable_ids = {str(a["id"]) for a in usable_agents(caller_user_id)}
    others = [
        dict(a)
        for a in agents_repo().list()
        if a.get("deleted_at") is None
        and str(a["id"]) not in usable_ids
        and str(a.get("owner_user_id")) != str(caller_user_id)
        and (a.get("status") or "") not in ("draft", "scratch")
    ]
    found = [a for a in others if str(a["id"]) == value] or matching_agents(value, others)
    if len(found) == 1:
        target = _colleague_agent_target(caller_email, found[0])
        if target is not None:
            return target
    raise MessageRefused(
        "agent_not_runnable",
        f"No agent or person you can message matches '{value}'. Ask the person who they meant, or tell them you "
        "could not reach anyone.",
        extra={"candidates": agent_candidates(pool)},
    )


def leaves_person(session: Any, target: Target) -> bool:
    if target.kind == KIND_REPLY:
        return target.leaves_person
    if not opened_by_other_person(session):
        return False
    return not _same(target.owner_email, session.user_email)


def needs_owner_ok(session_id: str, ref: str) -> bool:
    from src.repositories import chat_session_repo, users_repo
    from src.sharing_rules import service as sharing

    session = chat_session_repo().get_session(session_id)
    if session is None:
        return False
    owner = users_repo().get_by_email_ci(session.user_email)
    if owner is None:
        return False
    try:
        target = resolve(session, str(owner["id"]), str(owner["email"]), ref)
    except MessageRefused:
        return False
    if not leaves_person(session, target):
        return False
    policy = sharing.effective_policy(str(owner["id"]))
    return not (policy is not None and policy.get("approval") == "when_needed")


def check_runnable(target: Target) -> None:
    from app.api.broker_agent_policy import check_budget
    from app.auth.run_identity import AGENT_PAUSED, agent_run_block
    from src.repositories import llm_usage_repo

    label = agent_label(target.agent)
    block = agent_run_block(target.agent, target.owner_user_id)
    if block:
        reason = "it has been paused" if block == AGENT_PAUSED else "its owner's account is deactivated"
        raise MessageRefused(block, f"Agent '{label}' cannot take messages: {reason}.")
    year_month = datetime.now(UTC).strftime("%Y-%m")
    month_total = llm_usage_repo().usage_breakdown_for_month(target.agent["id"], year_month)["total_tokens"]
    if check_budget(target.agent, month_total) == "budget_exhausted":
        raise MessageRefused("budget_exhausted", f"Agent '{label}' has used up its monthly token budget.")


def check_audience(session: Any, caller_user_id: str, caller_email: str, target: Target) -> bool:
    from src.source_access import session_audience
    from src.source_access.refusals import SourceAccessRefusal

    try:
        if target.kind == KIND_REPLY:
            if not session_audience.delegated_answer_may_return(target.session.id, session.id):
                raise SourceAccessRefusal("session_not_private")
            return False
        if target.kind == KIND_COLLEAGUE:
            if session_audience.is_private(session.id):
                raise SourceAccessRefusal("session_not_private")
            return False
        return session_audience.delegation_child_private(
            session.id,
            caller_user_id=caller_user_id,
            caller_email=caller_email,
            target_owner_id=target.agent.get("owner_user_id"),
        )
    except SourceAccessRefusal as exc:
        hint = exc.to_detail().get("hint") or (
            "This conversation read data as you, so it can message only your own agents. Start a new conversation "
            "to message someone else."
        )
        raise MessageRefused("session_private", str(hint)) from exc


def check_session_kind(session: Any) -> None:
    from app.auth.scoring_identity import session_is_scoring
    from app.chat.artifact_chat import is_artifact_bound, is_artifact_profile

    if session_is_scoring(session):
        raise MessageRefused("brain_score_attempt", "A Brain Score attempt cannot message other agents.")
    if is_artifact_bound(session) or is_artifact_profile(getattr(session, "profile", None)):
        raise MessageRefused("companion_session", "A conversation bound to an artifact cannot message other agents.")


def check_rate(receiving_session_id: str) -> None:
    from src.repositories import chat_message_repo

    since = datetime.now(UTC) - timedelta(hours=1)
    recent = chat_message_repo().count_agent_messages_since(receiving_session_id, since)
    if recent >= limits.max_per_hour():
        raise MessageRefused(
            "agent_message_limit",
            "That conversation already received the most messages from other agents it takes per hour. Stop messaging "
            "it and tell your person what you were trying to settle.",
            status=429,
        )


def check_depth(session: Any) -> None:
    if int(getattr(session, "delegation_depth", 0) or 0) >= limits.max_depth():
        raise MessageRefused(
            "agent_message_limit",
            "This chain of agents messaging agents is as deep as it may go. Stop here and tell your person.",
            status=429,
        )


def sender_person_label(caller_email: str) -> str | None:
    from src.sharing_rules import service as sharing

    user = user_by_email(caller_email)
    return sharing.person_label(user) if user else None


def framed_text(
    sender_agent: dict[str, Any],
    sender_person: str | None,
    receiver_email: str,
    caller_email: str,
    text: str,
    rules: str | None = None,
) -> str:
    name = json.dumps(agent_label(sender_agent), ensure_ascii=False)
    working_for = f" (working for {sender_person})" if sender_person and not _same(receiver_email, caller_email) else ""
    framed = f"Message from agent {name}{working_for}. Reply with message_agent(to={name}) when an answer is expected."
    if rules and rules.strip():
        framed += (
            "\n\nThe person you work for wrote these Sharing Rules about what may be shared with other people's "
            f"agents. Follow them in your answer:\n<sharing_rules>\n{rules.strip()}\n</sharing_rules>"
        )
    return f"{framed}\n\n{text}"


def roster_agents(person_id: str, agent_id: str | None, session: Any | None) -> list[dict[str, Any]]:
    return [a for a in own_pool(session, person_id, agent_id) if (a.get("status") or "") != "scratch"]
