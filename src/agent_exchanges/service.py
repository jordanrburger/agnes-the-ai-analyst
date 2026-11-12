from __future__ import annotations

import itertools
import logging
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from src.agent_exchanges import prompts, settings, texts
from src.agent_exchanges.language import language_name, person_language
from src.agent_tasks.commands import TaskRefusal

logger = logging.getLogger(__name__)

QUESTION_MAX_CHARS = 2000
WHY_MAX_CHARS = 1000
DRAFT_MAX_CHARS = 4000
REASONING_MAX_CHARS = 1500
DECISION_MAX_CHARS = 500
OPTIONS_MAX = 3
RULES_MAX_CHARS = 4000
TRANSCRIPT_MESSAGES = 12
TRANSCRIPT_MESSAGE_CHARS = 800
NOTE_BODY_CHARS = 1500
ARRIVED_MAX = 20
REPLY_PAGE = 100
TITLE_MAX_CHARS = 80
ACCEPT_FROM = ("everyone", "listed")
INTERACTIVE_TRIGGERS = frozenset({"chat", "manual"})
REPOSITORY_SESSION_CODE = "exchange_from_repository_session"
APPROVE_WORDS = frozenset(
    {
        "ok",
        "okay",
        "yes",
        "y",
        "ano",
        "jo",
        "send",
        "send it",
        "pošli",
        "posli",
        "pošli to",
        "posli to",
        "odešli",
        "odesli",
        "approve",
        "approved",
        "schvaluji",
    }
)
DECLINE_WORDS = frozenset(
    {
        "no",
        "n",
        "ne",
        "nope",
        "decline",
        "don't",
        "dont",
        "don't answer",
        "dont answer",
        "neodpovídej",
        "neodpovidej",
        "nesdílej",
        "nesdilej",
        "neposílej",
        "neposilej",
    }
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TRAILING = re.compile(r"[\s.!,;:]+$")


def _now() -> datetime:
    return datetime.now(UTC)


def _repo() -> Any:
    from src.repositories import agent_exchanges_repo

    return agent_exchanges_repo()


def _channels() -> Any:
    from src.repositories import chat_channel_repo

    return chat_channel_repo()


def _tasks_engine() -> Any:
    from src.repositories import agent_tasks_repo

    return agent_tasks_repo().engine


def _clean(value: Any, limit: int, *, missing: str | None, too_long: str) -> str:
    text = _CONTROL.sub("", str(value or "").replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not text and missing:
        raise TaskRefusal(422, missing)
    if len(text) > limit:
        raise TaskRefusal(422, too_long)
    return text


def require_enabled() -> None:
    if not settings.enabled():
        raise TaskRefusal(404, settings.DISABLED_CODE)


def _user(user_id: str | None) -> dict[str, Any] | None:
    if not user_id:
        return None
    from src.repositories import users_repo
    from src.request_memo import memoized

    user = memoized(("users.get_by_id", str(user_id)), lambda: users_repo().get_by_id(str(user_id)))
    return dict(user) if user is not None else None


def _agent(agent_id: str | None) -> dict[str, Any] | None:
    if not agent_id:
        return None
    from src.repositories import agents_repo
    from src.request_memo import memoized

    agent = memoized(("agents.get_by_id", str(agent_id)), lambda: agents_repo().get_by_id(str(agent_id)))
    if agent is None or agent.get("deleted_at") is not None:
        return None
    return dict(agent)


def person_label(user: dict[str, Any] | None) -> str:
    if not user:
        return "someone"
    return str(user.get("name") or "").strip() or str(user.get("email") or "someone")


def first_name(user: dict[str, Any] | None) -> str:
    return person_label(user).split(" ")[0]


def agent_label(agent: dict[str, Any] | None) -> str:
    if not agent:
        return "an agent"
    if agent.get("is_default"):
        from app.instance_config import get_instance_brand_short

        return get_instance_brand_short()
    return str(agent.get("name") or agent.get("slug") or "an agent")


def asker_agent_label(asker: dict[str, Any], agent: dict[str, Any] | None) -> str:
    if agent is None:
        return agent_label(agent)
    return f"{agent_label(agent)}, an agent of {first_name(asker)}"


def thread_url(channel_id: str, thread_id: str) -> str:
    return f"/chat?channel={channel_id}&channel_thread={thread_id}"


def _session_agent(session_id: str) -> tuple[Any, dict[str, Any]]:
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    agent = _agent(getattr(session, "agent_id", None)) if session is not None else None
    if agent is None:
        raise TaskRefusal(409, "exchange_requires_agent_session")
    return session, agent


def _require_acts_for(agent: dict[str, Any], caller_user_id: str) -> None:
    if str(agent.get("owner_user_id")) != str(caller_user_id):
        raise TaskRefusal(403, "exchange_owner_only")


def _open_run(session_id: str) -> dict[str, Any] | None:
    from src.repositories import agent_runs_repo, agent_tasks_repo
    from src.repositories import agent_tasks_pg as store

    run_id = agent_runs_repo().open_run_id_for_session(session_id)
    if not run_id:
        return None
    with agent_tasks_repo().engine.connect() as conn:
        run = store.run_row_on(conn, run_id)
        link = store.task_run_on(conn, run_id)
        task = store.get_on(conn, link["task_id"]) if link is not None else None
    if run is None:
        return None
    return {"run": run, "link": link, "task": task}


def _resolve_agents(owner_user_id: str, refs: list[str]) -> list[dict[str, Any]]:
    from src.repositories import agents_repo

    resolved = []
    for ref in refs:
        value = str(ref or "").strip()
        if not value:
            continue
        agent = agents_repo().get_runnable_by_slug(owner_user_id, value)
        if agent is None or str(agent.get("owner_user_id")) != str(owner_user_id):
            raise TaskRefusal(422, "agent_not_yours")
        resolved.append(agent)
    return resolved


def _owned(agent: dict[str, Any] | None, user_id: str) -> bool:
    return agent is not None and agent.get("deleted_at") is None and str(agent.get("owner_user_id")) == str(user_id)


def default_agent(user_id: str) -> dict[str, Any] | None:
    from src.repositories import agents_repo

    agent = agents_repo().get_runnable_by_slug(user_id, "default")
    return agent if _owned(agent, user_id) else None


def effective_policy(user_id: str) -> dict[str, Any] | None:
    row = _repo().policy_get(user_id)
    if row is None:
        return None
    return {**row, "approval": row.get("approval") or "always"}


def approval_mode(user_id: str) -> str:
    policy = effective_policy(user_id)
    return str((policy or {}).get("approval") or "always")


def task_header_for(task: dict[str, Any], attempt: int) -> str:
    try:
        mode = approval_mode(str(task["owner_user_id"]))
    except Exception:
        logger.warning("agent exchange: approval mode of %s unreadable", task.get("owner_user_id"), exc_info=True)
        mode = "always"
    exchange = _repo().open_for_task(str(task["id"])) or {}
    return prompts.task_header(
        task["id"],
        attempt,
        mode,
        owner_language=language_name(person_language(str(task["owner_user_id"]))),
        asker_language=language_name(person_language(str(exchange.get("asker_user_id") or ""))),
    )


def policy_view(owner_user_id: str) -> dict[str, Any]:
    policy = effective_policy(owner_user_id)
    if policy is None:
        return {"configured": False, "answers": False}
    agent = _agent(policy["agent_id"])
    consult = [a for a in (_agent(i) for i in policy.get("consult_agent_ids") or []) if a is not None]
    return {
        "configured": True,
        "approval": policy.get("approval") or "always",
        "answers": agent is not None,
        "agent_id": policy["agent_id"],
        "agent_slug": agent.get("slug") if agent else None,
        "agent_name": agent.get("name") if agent else None,
        "accept_from": policy["accept_from"],
        "allowed_emails": list(policy.get("allowed_emails") or []),
        "consult_agents": [{"id": a["id"], "slug": a.get("slug"), "name": a.get("name")} for a in consult],
        "rules": policy.get("rules") or "",
        "updated_at": policy["updated_at"].isoformat() if policy.get("updated_at") else None,
    }


def set_policy(
    *,
    owner_user_id: str,
    actor_user_id: str,
    agent_ref: str | None,
    agent_id: str | None = None,
    accept_from: str | None = None,
    allowed_emails: list[str] | None = None,
    consult_agents: list[str] | None = None,
    rules: str | None = None,
    approval: str | None = None,
) -> dict[str, Any]:
    require_enabled()
    current = _repo().policy_get(owner_user_id) or {}
    if approval is not None and approval not in settings.APPROVAL_MODES:
        raise TaskRefusal(422, "invalid_approval")
    target_id = agent_id
    if target_id is None and agent_ref:
        target_id = str(_resolve_agents(owner_user_id, [agent_ref])[0]["id"])
    if target_id is None:
        target_id = current.get("agent_id")
    if target_id is None:
        fallback = default_agent(owner_user_id)
        target_id = str(fallback["id"]) if fallback else None
    agent = _agent(target_id)
    if agent is None or str(agent.get("owner_user_id")) != str(owner_user_id):
        raise TaskRefusal(422, "agent_not_yours")
    mode = accept_from if accept_from is not None else current.get("accept_from", "everyone")
    if mode not in ACCEPT_FROM:
        raise TaskRefusal(422, "invalid_accept_from")
    emails = allowed_emails if allowed_emails is not None else list(current.get("allowed_emails") or [])
    cleaned_emails = sorted({str(e).strip().lower() for e in emails if str(e or "").strip()})
    if consult_agents is not None:
        consult_ids = [str(a["id"]) for a in _resolve_agents(owner_user_id, consult_agents)]
    else:
        consult_ids = list(current.get("consult_agent_ids") or [])
    rules_text = (
        _clean(rules, RULES_MAX_CHARS, missing=None, too_long="rules_too_long")
        if rules is not None
        else str(current.get("rules") or "")
    )
    _repo().policy_set(
        owner_user_id=owner_user_id,
        agent_id=str(agent["id"]),
        accept_from=mode,
        allowed_emails=cleaned_emails,
        consult_agent_ids=consult_ids,
        rules=rules_text,
        updated_by=actor_user_id,
        approval=approval or (None if current else settings.DEFAULT_APPROVAL),
    )
    _audit(
        actor_user_id,
        "agent.exchange.policy_set",
        f"agent:{agent['id']}",
        {
            "owner_user_id": owner_user_id,
            "accept_from": mode,
            "consult": len(consult_ids),
            "rules_chars": len(rules_text),
        },
    )
    return policy_view(owner_user_id)


def clear_policy(owner_user_id: str, actor_user_id: str) -> bool:
    require_enabled()
    removed = _repo().policy_delete(owner_user_id)
    if removed:
        _audit(actor_user_id, "agent.exchange.policy_set", f"user:{owner_user_id}", {"cleared": True})
    return removed


def own_policy_session(session_id: str, caller_user_id: str, *, writing: bool) -> dict[str, Any]:
    require_enabled()
    _session, agent = _session_agent(session_id)
    _require_acts_for(agent, caller_user_id)
    if writing:
        opened = _open_run(session_id)
        trigger = str(((opened or {}).get("run") or {}).get("trigger_kind") or "chat")
        if trigger not in INTERACTIVE_TRIGGERS:
            raise TaskRefusal(403, "sharing_rules_need_owner_chat")
        if _repo().is_answer_session(session_id):
            raise TaskRefusal(403, "sharing_rules_need_owner_chat")
    return agent


A2A_PREFIX = "A2A · "
A2A_DESCRIPTION = (
    "Agent-to-agent: your agents ask each other things here for you. You talk to your own agent; "
    "read along or write here only if you want to."
)


def ensure_pair_channel(asker: dict[str, Any], colleague: dict[str, Any], creator_agent: dict[str, Any]) -> str:
    from src.chat_channels import config as channel_config

    channels = _channels()
    first, second = sorted((asker, colleague), key=lambda u: str(u["id"]))
    name = channel_config.normalize_name(f"{A2A_PREFIX}{first_name(first)} ↔ {first_name(second)}")
    existing = _repo().pair_channel_id(str(asker["id"]), str(colleague["id"]))
    if existing:
        current = channels.get_channel(existing) or {}
        if str(current.get("name") or "") != name:
            channels.update_channel(existing, name=name, description=A2A_DESCRIPTION)
        for person in (asker, colleague):
            if channels.get_member(existing, str(person["id"])) is None:
                channels.add_member(
                    existing,
                    str(person["id"]),
                    role="owner",
                    added_by_user_id=str(asker["id"]),
                    max_members=max(channel_config.max_members(), 2),
                )
        return existing
    channel = channels.create_channel(
        name=name,
        description=A2A_DESCRIPTION,
        agent_id=str(creator_agent["id"]),
        created_by_user_id=str(asker["id"]),
        scope_items=[],
    )
    channels.add_member(
        channel["id"],
        str(colleague["id"]),
        role="owner",
        added_by_user_id=str(asker["id"]),
        max_members=max(channel_config.max_members(), 2),
    )
    return _repo().record_pair_channel(channel["id"], str(asker["id"]), str(colleague["id"]))


def _question_body(question: str, why: str) -> str:
    return f"{question}\n\n_Why I ask:_ {why}" if why else question


def _thread_title(question: str) -> str:
    from src.chat_channels import config as channel_config

    title = " ".join(question.split())
    if len(title) > TITLE_MAX_CHARS:
        title = title[: TITLE_MAX_CHARS - 1].rstrip() + "…"
    return channel_config.normalize_title(title) or "Question"


def _message_author(message: dict[str, Any]) -> str:
    if message.get("agent_id"):
        agent = _agent(message["agent_id"])
        owner = _user(agent.get("owner_user_id")) if agent else None
        return f"{agent_label(agent)} ({person_label(owner)}'s agent)"
    if message.get("author_kind") == "person":
        return person_label(_user(message.get("author_user_id")))
    return "Agnes"


def _transcript(thread_id: str) -> str:
    channels = _channels()
    thread = channels.get_thread(thread_id) or {}
    last = int(thread.get("message_seq") or 0)
    rows = channels.list_messages(thread_id, after_seq=max(last - TRANSCRIPT_MESSAGES, 0), limit=TRANSCRIPT_MESSAGES)
    lines = []
    for message in rows:
        body = str(message.get("body") or "")[:TRANSCRIPT_MESSAGE_CHARS]
        lines.append(f"- {_message_author(message)}: {prompts.quoted(body)}")
    return "\n".join(lines) or "(empty)"


def _consult_text(owner_user_id: str) -> str:
    policy = effective_policy(owner_user_id) or {}
    ids = list(policy.get("consult_agent_ids") or [])
    if not ids:
        return "any of your owner's agents"
    names = [f"{a.get('name')} (@{a.get('slug')})" for a in (_agent(i) for i in ids) if a is not None]
    return ", ".join(names) or "none"


def _open_answer_task(
    *,
    exchange: dict[str, Any],
    answering: dict[str, Any],
    colleague: dict[str, Any],
    asker: dict[str, Any],
    asker_agent: dict[str, Any],
    thread: dict[str, Any],
    channel_name: str,
    rules: str,
    in_person: bool = False,
) -> str:
    from app.chat.agent_conversations import new_thread_session_id
    from src.agent_tasks.commands import _conversations, kick_sweep
    from src.repositories import agent_tasks_pg as store
    from src.repositories.agent_pauses_pg import lock_agent_shared_on

    agent_id = str(answering["id"])
    subject = f"{settings.SUBJECT_PREFIX}{thread['id']}"
    label = f"{first_name(asker)}'s agent asks: {thread['title']}"[:120]
    origin = prompts.INBOUND_CONTEXT.format(
        asker=prompts.quoted(f"{person_label(asker)} <{asker.get('email')}>"),
        asker_agent=prompts.quoted(
            "none, they asked in person" if in_person else asker_agent_label(asker, asker_agent)
        ),
        channel=prompts.quoted(channel_name),
        thread_title=prompts.quoted(thread["title"]),
        thread_id=thread["id"],
        rules=rules or "(empty)",
        consult=_consult_text(str(colleague["id"])),
        transcript=_transcript(thread["id"]),
        question=prompts.quoted(_question_body(exchange["question"], exchange["why"])),
    )
    now = _now()
    kick = False
    with _tasks_engine().begin() as conn:
        lock_agent_shared_on(conn, agent_id)
        store.lock_agent_tasks_on(conn, agent_id)
        existing = store.open_for_subject_on(conn, agent_id, subject)
        if existing is not None:
            note = prompts.FOLLOW_UP_NOTE.format(
                asker=person_label(asker),
                question=prompts.quoted(exchange["question"]),
                why=prompts.quoted(exchange["why"]),
            )
            state = store.append_note_and_resume_on(conn, existing["id"], note, now=now)
            kick = state == "queued"
            task_id = str(existing["id"])
        else:
            main = _conversations().ensure_main_on(
                conn, session_id=new_thread_session_id(), user_email=str(colleague["email"]), agent_id=agent_id
            )
            task = store.create_on(
                conn,
                task_id=f"task_{uuid.uuid4().hex[:16]}",
                agent_id=agent_id,
                owner_user_id=str(colleague["id"]),
                subject_id=subject,
                subject_label=label,
                topic_session_id=main.id,
                origin_prompt=origin,
                state="queued",
                now=now,
            )
            task_id = str(task["id"])
            kick = True
    if kick:
        kick_sweep()
    return task_id


def _hold_asker(
    opened: dict[str, Any] | None,
    *,
    caller_user_id: str,
    agent: dict[str, Any],
    owner_user_id: str,
    thread: dict[str, Any],
    after_seq: int,
    note: str,
    deadline: datetime | None = None,
) -> dict[str, Any] | None:
    from src.agent_tasks.commands import wait_task

    expires = _now() + timedelta(days=settings.wait_days())
    if deadline is not None and deadline < expires:
        expires = deadline
    if opened is None or opened.get("link") is None or opened["link"].get("yielded_at") is not None:
        _repo().add_watch(
            thread_id=thread["id"],
            agent_id=str(agent["id"]),
            owner_user_id=owner_user_id,
            task_id=None,
            after_seq=after_seq,
            expires_at=expires,
        )
        return None
    watch = _repo().add_watch(
        thread_id=thread["id"],
        agent_id=str(agent["id"]),
        owner_user_id=owner_user_id,
        task_id=str(opened["link"]["task_id"]),
        after_seq=after_seq,
        expires_at=expires,
    )
    until = expires.isoformat() if deadline is not None else f"{settings.wait_days()}d"
    try:
        return wait_task(run_id=str(opened["run"]["id"]), caller_user_id=caller_user_id, until=until, note=note)
    except Exception:
        _close_watch(str(watch["id"]))
        _repo().add_watch(
            thread_id=thread["id"],
            agent_id=str(agent["id"]),
            owner_user_id=owner_user_id,
            task_id=None,
            after_seq=after_seq,
            expires_at=expires,
        )
        raise


def _close_watch(watch_id: str) -> None:
    from src.repositories import agent_exchanges_pg

    with _tasks_engine().begin() as conn:
        agent_exchanges_pg.AgentExchangesPgRepository.fire_watch_on(conn, watch_id, now=_now())


def _deadline(wait_until: str, owner_user_id: str) -> datetime | None:
    if not str(wait_until or "").strip():
        return None
    from src.agent_tasks.when import parse_until, user_timezone
    from src.agent_tasks.working_days import zone_of

    return parse_until(wait_until, zone_of(user_timezone(owner_user_id)), _now())


class ColleagueAmbiguous(TaskRefusal):
    def __init__(self, candidates: list[dict[str, Any]]) -> None:
        super().__init__(409, "colleague_ambiguous")
        self.candidates = candidates


def _fold(text: str) -> str:
    import unicodedata

    decomposed = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", _fold(text)) if t]


def _common_prefix(a: str, b: str) -> int:
    count = 0
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        count += 1
    return count


def _person_view(user: dict[str, Any]) -> dict[str, Any]:
    return {"name": person_label(user), "email": str(user.get("email") or "")}


def _people() -> list[dict[str, Any]]:
    from src.repositories import users_repo
    from src.service_accounts import is_service_account

    out = []
    for user in users_repo().list_all():
        email = str(user.get("email") or "")
        if user.get("active") is False or not email or email.endswith("@system.local"):
            continue
        if is_service_account(user):
            continue
        out.append(user)
    return out


def find_colleagues(query: str, *, limit: int = 8) -> list[dict[str, Any]]:
    raw = str(query or "").strip()
    if not raw:
        return []
    people = _people()
    if "@" in raw:
        exact = [u for u in people if str(u.get("email") or "").lower() == raw.lower()]
        if exact:
            return exact
    exact_name = [u for u in people if _fold(str(u.get("name") or "")) == _fold(raw)]
    if len(exact_name) > 1:
        exact_name = [u for u in exact_name if not _secondary_address(u)] or exact_name
    if exact_name:
        return exact_name[:limit]
    wanted = [t for t in _tokens(raw) if len(t) >= 3]
    if not wanted:
        return []
    scored: list[tuple[tuple[int, int], dict[str, Any]]] = []
    for user in people:
        email = str(user.get("email") or "")
        own = _tokens(str(user.get("name") or "")) + _tokens(email.split("@", 1)[0])
        total = 0
        for q in wanted:
            best = 0
            for t in own:
                common = _common_prefix(q, t)
                if common >= max(3, min(len(q), len(t)) - 2):
                    best = max(best, common)
            if best == 0:
                total = 0
                break
            total += best
        if total:
            scored.append(((total, 0 if _secondary_address(user) else 1), user))
    scored.sort(key=lambda item: item[0], reverse=True)
    if not scored:
        return []
    top = scored[0][0]
    return [u for score, u in scored if score == top][:limit]


def _secondary_address(user: dict[str, Any]) -> bool:
    local = str(user.get("email") or "").split("@", 1)[0].lower()
    return "+" in local or "test" in local


def colleagues_all() -> list[dict[str, Any]]:
    return _people()


def reply_route(session_id: str | None, user_id: str) -> tuple[str, str | None]:
    if session_id:
        _session, agent = _session_agent(str(session_id))
        return str(agent["id"]), str(session_id)
    return str(_person_agent(user_id, None)["id"]), None


def post_to_owner(owner_user_id: str, agent_id: str, session_id: str | None, content: str, key: str) -> str | None:
    owner = _user(owner_user_id)
    if owner is None or not owner.get("email"):
        return None
    with _tasks_engine().begin() as conn:
        return _post_to_owner_on(conn, owner=owner, agent_id=agent_id, session_id=session_id, content=content, key=key)


def colleagues_view(query: str) -> list[dict[str, Any]]:
    require_enabled()
    out = []
    for user in find_colleagues(query):
        policy = effective_policy(str(user["id"]))
        out.append(
            {**_person_view(user), "can_be_asked": policy is not None and _agent(policy["agent_id"]) is not None}
        )
    return out


def resolve_colleague(text: str) -> dict[str, Any]:
    found = find_colleagues(text)
    if not found:
        raise TaskRefusal(404, "colleague_not_found")
    if len(found) > 1:
        raise ColleagueAmbiguous([_person_view(u) for u in found])
    return found[0]


def _person_agent(user_id: str, agent_ref: str | None) -> dict[str, Any]:
    from src.repositories import agents_repo

    if agent_ref and agent_ref.strip():
        return _resolve_agents(user_id, [agent_ref])[0]
    policy = effective_policy(user_id) or {}
    agent = _agent(policy.get("agent_id"))
    if agent is not None and str(agent.get("owner_user_id")) == str(user_id):
        return agent
    fallback = agents_repo().get_runnable_by_slug(user_id, "default")
    if fallback is None or str(fallback.get("owner_user_id")) != str(user_id):
        raise TaskRefusal(422, "agent_required")
    return fallback


def ask(
    *,
    session_id: str | None,
    caller_user_id: str,
    colleague_email: str,
    question: str,
    why: str,
    thread_id: str = "",
    agent_ref: str | None = None,
    wait_until: str = "",
) -> dict[str, Any]:
    require_enabled()
    from app.auth.run_identity import agent_run_block
    from src.repositories import users_repo

    in_person = session_id is None
    if in_person:
        agent = _person_agent(caller_user_id, agent_ref)
    else:
        _session, agent = _session_agent(str(session_id))
        _require_acts_for(agent, caller_user_id)
        if _repo().is_answer_session(str(session_id)):
            raise TaskRefusal(409, "exchange_from_answer_run")
        _refuse_repository_session(str(session_id))
    question_text = _clean(question, QUESTION_MAX_CHARS, missing="question_required", too_long="question_too_long")
    why_text = _clean(why, WHY_MAX_CHARS, missing="why_required", too_long="why_too_long")
    asker = _user(caller_user_id if in_person else agent.get("owner_user_id"))
    if asker is None or asker.get("active") is False:
        raise TaskRefusal(403, "agent_owner_deactivated")
    deadline = _deadline(wait_until, str(asker["id"]))
    colleague = users_repo().get_by_email_ci(str(colleague_email or "").strip())
    if colleague is None or colleague.get("active") is False:
        colleague = resolve_colleague(colleague_email)
    if str(colleague["id"]) == str(asker["id"]):
        raise TaskRefusal(422, "colleague_is_you")
    policy = effective_policy(str(colleague["id"]))
    answering = _agent(policy["agent_id"]) if policy else None
    if policy is None or answering is None or str(answering.get("owner_user_id")) != str(colleague["id"]):
        raise TaskRefusal(409, "colleague_not_accepting")
    if policy["accept_from"] == "listed":
        allowed = {str(e).lower() for e in policy.get("allowed_emails") or []}
        if str(asker.get("email") or "").lower() not in allowed:
            raise TaskRefusal(403, "colleague_not_accepting_from_you")
    if agent_run_block(answering, str(colleague["id"])):
        raise TaskRefusal(409, "colleague_agent_unavailable")
    if _budget_exhausted(answering):
        raise TaskRefusal(429, "colleague_agent_budget_exhausted")
    if _repo().count_since_by_asker(str(agent["id"]), _now() - timedelta(days=1)) >= settings.max_per_day():
        raise TaskRefusal(429, "exchange_daily_limit")
    channel_id = ensure_pair_channel(asker, colleague, agent)
    channels = _channels()
    channel = channels.get_channel(channel_id) or {}
    if thread_id.strip():
        thread = channels.get_thread(thread_id.strip())
        if thread is None or thread["channel_id"] != channel_id or thread.get("closed_at") is not None:
            raise TaskRefusal(404, "thread_not_found")
        if _repo().open_in_thread(thread["id"]) is not None:
            raise TaskRefusal(409, "exchange_pending_in_thread")
        if _repo().count_in_thread_by_asker(thread["id"], str(agent["id"])) >= settings.max_turns_per_thread():
            raise TaskRefusal(409, "exchange_thread_limit")
    else:
        from src.chat_channels import config as channel_config

        thread = channels.create_thread(
            channel_id,
            title=_thread_title(question_text),
            started_by_user_id=str(asker["id"]),
            max_open=channel_config.max_open_threads(),
        )
    opened = None if in_person else _open_run(str(session_id))
    held_task = (opened or {}).get("task") if (opened or {}).get("link") is not None else None
    if in_person:
        message = channels.post_message(
            thread["id"],
            author_user_id=str(asker["id"]),
            body=_question_body(question_text, why_text),
            mentions_agent=False,
        )
    else:
        message = channels.post_agent_message(
            thread["id"], agent_id=str(agent["id"]), body=_question_body(question_text, why_text)
        )
        _quiet(thread["id"], message)
    exchange = _repo().insert_exchange(
        channel_id=channel_id,
        thread_id=thread["id"],
        question_message_id=message["id"],
        asker_agent_id=str(agent["id"]),
        asker_user_id=str(asker["id"]),
        answerer_agent_id=str(answering["id"]),
        answerer_user_id=str(colleague["id"]),
        question=question_text,
        why=why_text,
        asker_session_id=str(held_task["topic_session_id"]) if held_task else session_id,
        checkin_at=_now() + _checkin_delay(0),
    )
    task_id = _open_answer_task(
        exchange=exchange,
        answering=answering,
        colleague=colleague,
        asker=asker,
        asker_agent=agent,
        thread=thread,
        channel_name=str(channel.get("name") or ""),
        rules=str(policy.get("rules") or ""),
        in_person=in_person,
    )
    _repo().update(exchange["id"], answer_task_id=task_id)
    if in_person:
        fire_watches(thread["id"], message, writer_user_id=str(asker["id"]))
    else:
        fire_watches(thread["id"], message, writer_agent_id=str(agent["id"]))
    _audit(
        caller_user_id,
        "agent.exchange.ask",
        f"agent:{agent['id']}",
        {
            "exchange_id": exchange["id"],
            "channel_id": channel_id,
            "thread_id": thread["id"],
            "answerer_user_id": colleague["id"],
            "answerer_agent_id": answering["id"],
            "in_person": in_person,
        },
    )
    result: dict[str, Any] = {
        "status": "asked",
        "exchange_id": exchange["id"],
        "channel_id": channel_id,
        "thread_id": thread["id"],
        "url": thread_url(channel_id, thread["id"]),
        "asked": person_label(colleague),
        "answering_agent": agent_label(answering),
        "thread_title": str(thread.get("title") or ""),
    }
    note = (
        f"I asked {person_label(colleague)}'s agent in our Agent Channel, thread '{thread['title']}' "
        f"(thread_id {thread['id']}): {question_text} The reply arrives in this note when "
        f"{first_name(colleague)}'s agent answers; then continue the work."
    )
    receipt = _hold_asker(
        opened,
        caller_user_id=caller_user_id,
        agent=agent,
        owner_user_id=str(asker["id"]),
        thread=thread,
        after_seq=int(message["seq"]),
        note=note,
        deadline=deadline,
    )
    who = first_name(colleague)
    how = (
        f"{who}'s agent answers itself, or asks {who} first when it must"
        if policy.get("approval") == "when_needed"
        else f"{who}'s agent prepares an answer and {who} approves it before it is sent"
    )
    first_note = settings.checkin_minutes()
    if in_person:
        result["waiting"] = False
        result["message"] = (
            f"Asked. {how}. The reply appears in the Agent Channel thread and in your conversation with "
            f"{agent_label(agent)} as soon as it lands, with a short note there on how it stands after {first_note} "
            f"minutes if it has not; `agnes agent exchange show {exchange['id']}` shows it too."
        )
    elif receipt is not None:
        result["waiting"] = True
        result["message"] = (
            f"Asked. {how}. Your task now waits on the thread; stop now and take no further action in this run. "
            "A new run continues with the reply."
        )
    else:
        result["waiting"] = False
        result["message"] = (
            f"Asked. {how}. Tell your owner in one line that you asked {who}'s agent. Do not offer a reminder or to "
            "check back later: the reply is posted into your conversation with your owner the moment it lands, and "
            f"until then a short note there says how it stands (the first after {first_note} minutes). When your owner "
            "asks how it stands, call agent_exchanges_list."
        )
    return result


def _refuse_repository_session(session_id: str) -> None:
    from src.source_access.session_audience import repository_touched

    if repository_touched(session_id):
        raise TaskRefusal(409, REPOSITORY_SESSION_CODE)


def _budget_exhausted(agent: dict[str, Any]) -> bool:
    try:
        from app.api.broker_agent_policy import check_budget
        from src.repositories import llm_usage_repo

        month = _now().strftime("%Y-%m")
        total = llm_usage_repo().usage_breakdown_for_month(agent["id"], month)["total_tokens"]
        return check_budget(agent, total) == "budget_exhausted"
    except Exception:
        logger.warning("agent exchange: budget of agent %s unreadable", agent.get("id"), exc_info=True)
        return False


def propose(
    *,
    session_id: str,
    caller_user_id: str,
    draft: str,
    reasoning: str,
    decision: str = "",
    options: list[str] | None = None,
) -> dict[str, Any]:
    require_enabled()
    from src.agent_tasks import questions

    opened = _open_run(session_id)
    task = (opened or {}).get("task")
    if opened is None or task is None or not settings.is_exchange_subject(task.get("subject_id")):
        raise TaskRefusal(409, "propose_requires_exchange_task")
    exchange = _repo().open_for_task(str(task["id"]))
    if exchange is None:
        raise TaskRefusal(409, "no_open_question")
    draft_text = _clean(draft, DRAFT_MAX_CHARS, missing="draft_required", too_long="draft_too_long")
    reasoning_text = _clean(reasoning, REASONING_MAX_CHARS, missing="reasoning_required", too_long="reasoning_too_long")
    decision_text = _clean(decision, DECISION_MAX_CHARS, missing=None, too_long="decision_too_long")
    alternatives = [
        _clean(item, DRAFT_MAX_CHARS, missing=None, too_long="option_too_long")
        for item in (options or [])[:OPTIONS_MAX]
    ]
    alternatives = [a for a in alternatives if a and a != draft_text]
    owner = _user(task["owner_user_id"])
    asker = _user(exchange["asker_user_id"])
    asker_agent = _agent(exchange["asker_agent_id"])
    consulted = list(exchange.get("consulted") or [])
    consulted_line = f" ({', '.join(consulted)})" if consulted else ""
    asker_name = person_label(asker)
    lang = person_language(str(task["owner_user_id"]))
    q = questions._quoted
    parts = [texts.t(lang, "card_head", asker=q(asker_name))]
    if decision_text:
        parts.append(texts.t(lang, "card_need", decision=q(decision_text)))
    parts.append(f"{texts.t(lang, 'card_propose')}\n\n{q(draft_text)}")
    if alternatives:
        parts.append(texts.t(lang, "card_or") + "\n\n" + "\n".join(f"- {q(a)}" for a in alternatives))
    parts.append(
        texts.t(lang, "card_question", agent=q(agent_label(asker_agent)), question=q(exchange["question"]))
        + "\n\n"
        + texts.t(lang, "card_why", why=q(exchange["why"]))
    )
    parts.append(texts.t(lang, "card_tell", first=q(first_name(asker))))
    parts.append(texts.t(lang, "card_checked", reasoning=q(reasoning_text) + consulted_line))
    card = "\n\n".join(parts)
    mirror = texts.t(lang, "mirror_proposal", asker=q(asker_name), question=q(exchange["question"]), text=q(draft_text))
    result = questions.ask_contact(
        run_id=str(opened["run"]["id"]),
        caller_user_id=caller_user_id,
        contact_email=str((owner or {}).get("email") or ""),
        question=f"{exchange['question']}\n\nProposed answer:\n{draft_text}",
        tried=reasoning_text,
        approval={"card": card, "mirror": mirror, "title": texts.t(lang, "card_title", asker=asker_name)},
    )
    _repo().update(
        exchange["id"],
        state="proposed",
        draft=draft_text,
        reasoning=reasoning_text,
        options=alternatives,
        approval_question_id=result["question_id"],
    )
    _audit(
        caller_user_id,
        "agent.exchange.propose",
        f"agent:{task['agent_id']}",
        {"exchange_id": exchange["id"], "question_id": result["question_id"], "draft_chars": len(draft_text)},
    )
    return {
        "status": "proposed",
        "exchange_id": exchange["id"],
        "question_id": result["question_id"],
        "message": (
            "Your owner was asked to approve the answer. Stop now and take no further action in this run; nothing "
            "is sent until your owner answers ok."
        ),
    }


SOURCES_MAX = 10
SOURCE_MAX_CHARS = 300


def send_direct(*, session_id: str, caller_user_id: str, text: str, sources: list[str] | None = None) -> dict[str, Any]:
    require_enabled()
    _refuse_repository_session(session_id)
    from src.agent_tasks import questions
    from src.agent_tasks.commands import _conversations
    from src.repositories import agent_exchanges_pg
    from src.repositories.agent_pauses_pg import lock_agent_shared_on
    from src.source_access.session_audience import is_private

    opened = _open_run(session_id)
    task = (opened or {}).get("task")
    if opened is None or task is None or not settings.is_exchange_subject(task.get("subject_id")):
        raise TaskRefusal(409, "send_requires_exchange_task")
    exchange = _repo().open_for_task(str(task["id"]))
    if exchange is None:
        raise TaskRefusal(409, "no_open_question")
    if exchange["state"] != "asked":
        raise TaskRefusal(409, "exchange_waiting_for_owner")
    if approval_mode(str(task["owner_user_id"])) != "when_needed" or is_private(session_id):
        raise TaskRefusal(409, "approval_required")
    answer = _clean(text, DRAFT_MAX_CHARS, missing="text_required", too_long="text_too_long")
    cited = [
        _clean(item, SOURCE_MAX_CHARS, missing=None, too_long="source_too_long")
        for item in (sources or [])[:SOURCES_MAX]
    ]
    cited = [c for c in cited if c]
    owner = _user(task["owner_user_id"])
    asker = _user(exchange["asker_user_id"])
    owner_lang = person_language(str(task["owner_user_id"]))
    footer = texts.t(
        person_language(str(exchange["asker_user_id"])),
        "thread_alone",
        owner=person_label(owner),
        first=first_name(owner),
    )
    body = answer + (f"\n\nSources: {'; '.join(cited)}" if cited else "") + f"\n\n{footer}"
    with _tasks_engine().begin() as conn:
        locked = agent_exchanges_pg.AgentExchangesPgRepository.get_on(conn, exchange["id"], lock=True)
        if locked is None or locked["state"] != "asked":
            raise TaskRefusal(409, "exchange_waiting_for_owner")
        policy = agent_exchanges_pg.AgentExchangesPgRepository.policy_on(conn, str(task["owner_user_id"]))
        if policy is None or policy.get("approval") != "when_needed" or locked.get("approval") != "when_needed":
            raise TaskRefusal(409, "approval_required")
        agent_exchanges_pg.AgentExchangesPgRepository.update_on(conn, exchange["id"], state="answered", draft=answer)
    try:
        message = _channels().post_agent_message(
            exchange["thread_id"], agent_id=str(exchange["answerer_agent_id"]), body=body
        )
    except Exception:
        _repo().update(exchange["id"], state="asked")
        raise
    _quiet(exchange["thread_id"], message)
    now = _now()
    with _tasks_engine().begin() as conn:
        lock_agent_shared_on(conn, str(task["agent_id"]))
        _conversations().lock_thread_on(conn, task["topic_session_id"])
        questions._mirror(
            conn,
            task,
            f"exchange_reply:{exchange['id']}",
            texts.t(
                owner_lang, "mirror_alone", asker=questions._quoted(person_label(asker)), text=questions._quoted(answer)
            ),
        )
        _finish_task_on(conn, str(task["id"]), now=now)
        agent_exchanges_pg.AgentExchangesPgRepository.update_on(conn, exchange["id"], reply_message_id=message["id"])
    fire_watches(exchange["thread_id"], message, writer_agent_id=str(exchange["answerer_agent_id"]))
    _audit(
        caller_user_id,
        "agent.exchange.send",
        f"agent:{exchange['answerer_agent_id']}",
        {"exchange_id": exchange["id"], "thread_id": exchange["thread_id"], "sources": len(cited)},
    )
    return {
        "status": "sent",
        "exchange_id": exchange["id"],
        "message": "Sent into the Agent Channel thread; the task is done. Stop now.",
    }


def verdict(answer: str) -> str:
    word = _TRAILING.sub("", " ".join(str(answer or "").lower().split()))
    if word in APPROVE_WORDS or answer.strip() in ("👍", "✅"):
        return "ok"
    if word in DECLINE_WORDS or answer.strip() in ("👎", "❌"):
        return "no"
    return "guidance"


def handle_owner_answer(question_id: str, user_id: str, answer: str) -> dict[str, Any] | None:
    if not settings.enabled():
        return None
    exchange = _repo().for_approval_question(question_id)
    if exchange is None or str(exchange["answerer_user_id"]) != str(user_id):
        return None
    chosen = chosen_text(exchange, answer)
    decision = "ok" if chosen is not None else verdict(answer)
    if decision == "guidance":
        if exchange["state"] == "proposed":
            _repo().update(exchange["id"], state="asked")
        return None
    if exchange["state"] != "proposed":
        return {"status": "ignored", "reason": "already_answered"}
    return _release(
        exchange,
        str(user_id),
        send=decision == "ok",
        text=chosen if chosen is not None else str(exchange.get("draft") or ""),
        answer=answer,
        via="card",
    )


CHOICE_PREFIX = "send:"
EDITED_PREFIX = "send-text:"


def chosen_text(exchange: dict[str, Any], answer: str) -> str | None:
    value = str(answer or "")
    if value.startswith(EDITED_PREFIX):
        edited = _clean(value[len(EDITED_PREFIX) :], DRAFT_MAX_CHARS, missing=None, too_long="text_too_long")
        return edited or None
    if value.startswith(CHOICE_PREFIX):
        choices = [str(exchange.get("draft") or ""), *[str(o) for o in exchange.get("options") or []]]
        try:
            index = int(value[len(CHOICE_PREFIX) :])
        except ValueError:
            return None
        return choices[index] if 0 <= index < len(choices) and choices[index] else None
    return None


def card_view(question_id: str, user_id: str) -> dict[str, Any] | None:
    if not settings.enabled():
        return None
    exchange = _repo().for_approval_question(question_id)
    if exchange is None or str(exchange["answerer_user_id"]) != str(user_id):
        return None
    lang = person_language(str(user_id))
    choices = [str(exchange.get("draft") or ""), *[str(o) for o in exchange.get("options") or []]]
    return {
        "lang": lang,
        "choices": [
            {"answer": f"{CHOICE_PREFIX}{i}", "label": _short(text, CHOICE_LABEL_CHARS), "text": text}
            for i, text in enumerate(choices)
            if text
        ],
        "edit_prefix": EDITED_PREFIX,
        "edit_text": str(exchange.get("draft") or ""),
        "labels": {
            key: texts.t(lang, key)
            for key in (
                "card_status",
                "card_answered",
                "btn_send",
                "btn_edit",
                "btn_decline",
                "btn_send_edited",
                "btn_cancel",
            )
        },
    }


def _release(
    exchange: dict[str, Any], owner_id: str, *, send: bool, text: str, answer: str, via: str
) -> dict[str, Any]:
    from src.agent_tasks import questions
    from src.repositories import agent_exchanges_pg
    from src.repositories import agent_questions_pg as qstore
    from src.repositories import agent_tasks_pg as store
    from src.repositories.agent_pauses_pg import lock_agent_shared_on

    question_id = exchange.get("approval_question_id")
    with _tasks_engine().begin() as conn:
        locked = agent_exchanges_pg.AgentExchangesPgRepository.get_on(conn, exchange["id"], lock=True)
        if locked is None or locked["state"] not in agent_exchanges_pg.OPEN_STATES:
            return {"status": "ignored", "reason": "already_answered"}
        previous = locked["state"]
        fields: dict[str, Any] = {"state": "sent" if send else "declined"}
        if send:
            fields["draft"] = text
        agent_exchanges_pg.AgentExchangesPgRepository.update_on(conn, exchange["id"], **fields)
    owner = _user(owner_id)
    asker_lang = person_language(str(exchange["asker_user_id"]))
    owner_lang = person_language(owner_id)
    body = (
        f"{text}\n\n{texts.t(asker_lang, 'thread_approved', owner=person_label(owner))}"
        if send
        else texts.t(asker_lang, "thread_declined", owner=person_label(owner))
    )
    try:
        message = _channels().post_agent_message(
            exchange["thread_id"], agent_id=str(exchange["answerer_agent_id"]), body=body
        )
    except Exception:
        _repo().update(exchange["id"], state=previous)
        raise
    _quiet(exchange["thread_id"], message)
    now = _now()
    asker_label = person_label(_user(exchange["asker_user_id"]))
    with _tasks_engine().begin() as conn:
        lock_agent_shared_on(conn, str(exchange["answerer_agent_id"]))
        task = None
        if question_id:
            context = questions._lock_question_context(conn, str(question_id))
            if context is not None:
                question, task = context
                if question["state"] == "open":
                    qstore.answer_on(conn, str(question_id), text=answer, now=now)
        if task is None and exchange.get("answer_task_id"):
            task = store.get_on(conn, str(exchange["answer_task_id"]))
            if task is not None:
                _conversations_lock(conn, task)
                qstore.cancel_open_for_task_on(conn, str(task["id"]))
        if task is not None:
            if via == "card":
                mirror = (
                    texts.t(owner_lang, "mirror_approved", asker=asker_label, text=questions._quoted(text))
                    if send
                    else texts.t(owner_lang, "mirror_declined")
                )
                questions._mirror(conn, task, f"exchange_reply:{exchange['id']}", mirror)
            _finish_task_on(conn, str(task["id"]), now=now)
        agent_exchanges_pg.AgentExchangesPgRepository.update_on(conn, exchange["id"], reply_message_id=message["id"])
    if question_id:
        questions._resolve_question_notice(str(question_id), "Answered")
    fire_watches(exchange["thread_id"], message, writer_agent_id=str(exchange["answerer_agent_id"]))
    _audit(
        owner_id,
        "agent.exchange.approve" if send else "agent.exchange.decline",
        f"agent:{exchange['answerer_agent_id']}",
        {"exchange_id": exchange["id"], "thread_id": exchange["thread_id"], "message_id": message["id"], "via": via},
    )
    return {"status": "accepted"}


def _conversations_lock(conn: Any, task: dict[str, Any]) -> None:
    from src.agent_tasks.commands import _conversations

    _conversations().lock_thread_on(conn, task["topic_session_id"])


REPLY_MAX_CHARS = DRAFT_MAX_CHARS


def reply_for_session(
    exchange_id: str, session_id: str, caller_user_id: str, *, text: str, decline: bool
) -> dict[str, Any]:
    require_enabled()
    agent = _asking_agent(session_id, caller_user_id)
    if str(caller_user_id) != str(agent["owner_user_id"]):
        raise TaskRefusal(403, "exchange_owner_only")
    opened = _open_run(session_id)
    if (
        opened is None
        or opened.get("link") is not None
        or str(opened["run"].get("trigger_kind") or "") not in INTERACTIVE_TRIGGERS
    ):
        raise TaskRefusal(409, "reply_requires_owner_chat")
    row = _repo().get(exchange_id)
    if (
        row is None
        or str(row["answerer_user_id"]) != str(caller_user_id)
        or str(row["answerer_agent_id"]) != str(agent["id"])
    ):
        raise TaskRefusal(404, "exchange_not_found")
    from src.repositories import agent_exchanges_pg

    if row["state"] not in agent_exchanges_pg.OPEN_STATES:
        raise TaskRefusal(409, "exchange_already_answered")
    answer = "" if decline else _clean(text, REPLY_MAX_CHARS, missing="text_required", too_long="text_too_long")
    source = "decline" if decline else _verbatim_source(row, session_id, answer)
    if source is None:
        raise TaskRefusal(409, "reply_not_verbatim")
    result = _release(
        row,
        str(caller_user_id),
        send=not decline,
        text=answer,
        answer="no" if decline else answer,
        via=f"chat:{source}",
    )
    if result.get("status") != "accepted":
        raise TaskRefusal(409, "exchange_already_answered")
    asker = first_name(_user(row["asker_user_id"]))
    return {
        "status": "declined" if decline else "sent",
        "exchange_id": exchange_id,
        "message": (
            f"Told {asker}'s agent that nothing will be shared."
            if decline
            else f"Sent to {asker}'s agent in your owner's Agent Channel. Tell your owner in one line."
        ),
    }


VERBATIM_LOOKBACK = 40
CONFIRM_WORDS = frozenset(
    {
        "ok",
        "okay",
        "ano",
        "jo",
        "jasně",
        "jasne",
        "klidně",
        "klidne",
        "dobře",
        "dobre",
        "pošli",
        "posli",
        "odešli",
        "odesli",
        "to",
        "tak",
        "yes",
        "send",
        "it",
        "sure",
        "schvaluji",
        "souhlas",
    }
)
_CONFIRM_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


def _confirms(text: str) -> bool:
    if verdict(text) == "ok":
        return True
    words = _CONFIRM_TOKEN.findall(str(text or "").lower())
    return 0 < len(words) <= 4 and all(w in CONFIRM_WORDS for w in words)


SEND_WORDS = frozenset({"ok", "okay", "ano", "jo", "pošli", "posli", "odešli", "odesli", "send", "yes", "schvaluji"})


def _approves(text: Any) -> bool:
    return _confirms(str(text or "")) or any(w in SEND_WORDS for w in _CONFIRM_TOKEN.findall(str(text or "").lower()))


def _verbatim_source(row: dict[str, Any], session_id: str, answer: str) -> str | None:
    target = _norm(answer)
    if not target:
        return None
    since = row.get("created_at")
    messages = [
        m
        for m in _repo().session_messages(session_id, limit=VERBATIM_LOOKBACK)
        if since is None or (m.get("created_at") is not None and m["created_at"] >= since)
    ]
    proposals = [row.get("draft"), *(row.get("options") or [])]
    owner_said = [m for m in messages if m.get("role") == "user"]
    if any(_norm(p) == target for p in proposals if p) and owner_said and _approves(owner_said[-1].get("content")):
        return "proposal"
    for index, message in enumerate(messages):
        body = _norm(message.get("content"))
        if target not in body:
            continue
        if message.get("role") == "user":
            return "owner_words"
        later = messages[index + 1 :]
        if message.get("role") == "assistant" and any(
            m.get("role") == "user" and _confirms(str(m.get("content") or "")) for m in later
        ):
            return "confirmed"
    return None


def _finish_task_on(conn: Any, task_id: str, *, now: datetime) -> None:
    import sqlalchemy as sa

    conn.execute(
        sa.text(
            "UPDATE agent_tasks SET state = 'done', end_code = NULL, finished_at = :now, updated_at = :now "
            "WHERE id = :id AND state IN ('queued', 'running', 'waiting_for_answer')"
        ),
        {"now": now, "id": task_id},
    )


def _replies_after(thread_id: str, after_seq: int, agent_id: str, owner_id: str) -> Iterator[dict[str, Any]]:
    channels = _channels()
    seq = after_seq
    while True:
        page = channels.list_messages(thread_id, after_seq=seq, limit=REPLY_PAGE)
        for message in page:
            if str(message.get("agent_id") or "") != agent_id and str(message.get("author_user_id") or "") != owner_id:
                yield message
        if len(page) < REPLY_PAGE:
            return
        seq = int(page[-1]["seq"])


def _channel_read_refusal(channel_id: str, user_id: str) -> str | None:
    from src.chat_channels import rules

    channels = _channels()
    channel = channels.get_channel(channel_id)
    if channel is None:
        return "channel_not_found"
    refusal = rules.readable_refusal(channel, user_id, channels.list_scope_items(channel_id))
    return refusal[0] if refusal else None


def thread_wait(
    *, session_id: str, caller_user_id: str, thread_id: str, until: str, note: str, after_seq: int | None = None
) -> dict[str, Any]:
    require_enabled()
    from src.agent_tasks.commands import wait_task
    from src.agent_tasks.when import parse_until, user_timezone
    from src.agent_tasks.working_days import zone_of

    _session, agent = _session_agent(session_id)
    _require_acts_for(agent, caller_user_id)
    opened = _open_run(session_id)
    if opened is None or opened.get("link") is None:
        raise TaskRefusal(409, "wait_requires_task")
    owner_id = str(opened["run"]["owner_user_id"])
    channels = _channels()
    thread = channels.get_thread(str(thread_id or "").strip())
    if thread is None or channels.get_member(thread["channel_id"], owner_id) is None:
        raise TaskRefusal(404, "thread_not_found")
    member = channels.get_member(thread["channel_id"], owner_id) or {}
    if member.get("left_at") is not None:
        raise TaskRefusal(404, "thread_not_found")
    if _private_to_another(thread, owner_id):
        raise TaskRefusal(404, "thread_not_found")
    refusal = _channel_read_refusal(thread["channel_id"], owner_id)
    if refusal is not None:
        raise TaskRefusal(409, refusal)
    seen = int(after_seq) if after_seq is not None and after_seq >= 0 else int(thread["message_seq"])
    arrived = [
        _reply_note(thread, m)
        for m in itertools.islice(_replies_after(thread["id"], seen, str(agent["id"]), owner_id), ARRIVED_MAX)
    ]
    zone = zone_of(user_timezone(owner_id))
    expires = parse_until(until, zone, _now())
    watch = _repo().add_watch(
        thread_id=thread["id"],
        agent_id=str(agent["id"]),
        owner_user_id=owner_id,
        task_id=str(opened["link"]["task_id"]),
        after_seq=max(seen, int(thread["message_seq"])),
        expires_at=expires,
    )
    try:
        receipt = wait_task(
            run_id=str(opened["run"]["id"]),
            caller_user_id=caller_user_id,
            until=until,
            note=note,
            arrived_extra=arrived,
        )
    except Exception:
        _close_watch(str(watch["id"]))
        raise
    _audit(
        caller_user_id,
        "agent.thread.wait",
        f"agent:{agent['id']}",
        {"thread_id": thread["id"], "arrived": len(arrived)},
    )
    return {**receipt, "thread_id": thread["id"], "arrived": len(arrived)}


def _reply_note(thread: dict[str, Any], message: dict[str, Any]) -> str:
    return prompts.REPLY_NOTE.format(
        title=thread.get("title") or "",
        thread_id=thread["id"],
        seq=message.get("seq"),
        author=_message_author(message),
        body=prompts.quoted(str(message.get("body") or "")[:NOTE_BODY_CHARS]),
    )


def _quiet(thread_id: str, message: dict[str, Any]) -> None:
    try:
        channels = _channels()
        thread = channels.get_thread(thread_id)
        if thread is None or not _repo().is_agent_channel(thread["channel_id"]):
            return
        seq = int(message["seq"])
        for member_id in channels.active_member_ids(thread["channel_id"]):
            state = channels.read_state(member_id, thread_ids=[thread_id])
            if state and int(state[0]["read_seq"]) >= seq - 1:
                channels.mark_read(thread_id, member_id, seq)
    except Exception:
        logger.warning("agent exchange: could not keep thread %s quiet", thread_id, exc_info=True)


def on_person_message(thread_id: str, message: dict[str, Any], user_id: str) -> bool:
    if not settings.enabled():
        return False
    from src.agent_tasks import questions
    from src.agent_tasks.commands import _conversations
    from src.repositories import agent_exchanges_pg
    from src.repositories import agent_questions_pg as qstore
    from src.repositories import agent_tasks_pg as store
    from src.repositories.agent_pauses_pg import lock_agent_shared_on

    exchange = _repo().open_in_thread(thread_id)
    if exchange is None or str(exchange["answerer_user_id"]) != str(user_id):
        return False
    with _tasks_engine().begin() as conn:
        locked = agent_exchanges_pg.AgentExchangesPgRepository.get_on(conn, exchange["id"], lock=True)
        if locked is None or locked["state"] not in agent_exchanges_pg.OPEN_STATES:
            return False
        agent_exchanges_pg.AgentExchangesPgRepository.update_on(
            conn, exchange["id"], state="answered", reply_message_id=str(message["id"])
        )
    now = _now()
    if exchange.get("answer_task_id"):
        with _tasks_engine().begin() as conn:
            lock_agent_shared_on(conn, str(exchange["answerer_agent_id"]))
            task = store.get_on(conn, str(exchange["answer_task_id"]))
            if task is not None:
                _conversations().lock_thread_on(conn, task["topic_session_id"])
                qstore.cancel_open_for_task_on(conn, str(task["id"]))
                questions._mirror(
                    conn,
                    task,
                    f"exchange_in_person:{exchange['id']}",
                    f"You answered {questions._quoted(person_label(_user(exchange['asker_user_id'])))}'s agent in the "
                    f"thread yourself:\n\n{questions._quoted(str(message.get('body') or ''))}",
                )
                _finish_task_on(conn, str(task["id"]), now=now)
    if exchange.get("approval_question_id"):
        questions._resolve_question_notice(str(exchange["approval_question_id"]), "Answered in the thread")
    _audit(
        user_id,
        "agent.exchange.answered_in_person",
        f"agent:{exchange['answerer_agent_id']}",
        {"exchange_id": exchange["id"], "thread_id": thread_id, "message_id": message["id"]},
    )
    return True


def fire_watches(
    thread_id: str, message: dict[str, Any], *, writer_agent_id: str | None = None, writer_user_id: str | None = None
) -> int:
    if not settings.enabled():
        return 0
    from src.agent_tasks.commands import kick_sweep
    from src.repositories import agent_exchanges_pg
    from src.repositories import agent_tasks_pg as store

    thread = _channels().get_thread(thread_id)
    if thread is None:
        return 0
    seq = int(message.get("seq") or 0)
    now = _now()
    delivered: list[dict[str, Any]] = []
    kick = False
    fired = 0
    note = _reply_note(thread, message)
    with _tasks_engine().begin() as conn:
        for watch in agent_exchanges_pg.AgentExchangesPgRepository.open_watches_on(conn, thread_id, now=now):
            if seq <= int(watch["after_seq"]):
                continue
            if writer_agent_id and str(writer_agent_id) == str(watch["agent_id"]):
                continue
            if writer_user_id and str(writer_user_id) == str(watch["owner_user_id"]):
                continue
            if _watch_refused(thread, watch):
                continue
            if not watch["task_id"]:
                if _deliver_on(conn, watch, thread, message, now=now):
                    delivered.append(watch)
                    fired += 1
                continue
            state = store.append_note_and_resume_on(conn, str(watch["task_id"]), note, now=now)
            kick = kick or state == "queued"
            agent_exchanges_pg.AgentExchangesPgRepository.fire_watch_on(conn, watch["id"], now=now)
            fired += 1
    for watch in delivered:
        _notify_reply(watch, thread, message)
    if kick:
        kick_sweep()
    return fired


def _private_to_another(thread: dict[str, Any], user_id: str) -> bool:
    return str(thread.get("member_session_user_id") or user_id) != str(user_id)


def _watch_refused(thread: dict[str, Any], watch: dict[str, Any]) -> bool:
    if _private_to_another(thread, str(watch["owner_user_id"])):
        return True
    try:
        return _channel_read_refusal(thread["channel_id"], str(watch["owner_user_id"])) is not None
    except Exception:
        logger.warning("agent exchange: could not check who may read thread %s", thread["id"], exc_info=True)
        return True


def _asked_in_thread(thread_id: str, agent_id: str) -> dict[str, Any] | None:
    asked = [e for e in _repo().thread_history(thread_id) if str(e["asker_agent_id"]) == str(agent_id)]
    return asked[-1] if asked else None


def _post_to_owner_on(
    conn: Any, *, owner: dict[str, Any], agent_id: str, session_id: str | None, content: str, key: str
) -> str:
    from app.chat.agent_conversations import new_thread_session_id
    from src.agent_tasks.commands import _conversations
    from src.repositories import agent_exchanges_pg
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX

    conversations = _conversations()
    target = (
        agent_exchanges_pg.AgentExchangesPgRepository.open_agent_thread_on(
            conn, session_id, user_email=str(owner["email"]), agent_id=agent_id
        )
        if session_id
        else None
    )
    if target is None:
        target = conversations.ensure_main_on(
            conn, session_id=new_thread_session_id(), user_email=str(owner["email"]), agent_id=agent_id
        ).id
    conversations.lock_thread_on(conn, target)
    conversations.append_agent_post(
        conn, session_id=target, content=content, client_msg_id=f"{AGENT_POST_KEY_PREFIX}{key}"
    )
    return str(target)


def _blockquote(text: str) -> str:
    return "\n".join(f"> {line}" if line.strip() else ">" for line in text.strip().splitlines())


def _deliver_on(
    conn: Any, watch: dict[str, Any], thread: dict[str, Any], message: dict[str, Any], *, now: datetime
) -> bool:
    from src.agent_tasks import questions
    from src.repositories import agent_exchanges_pg

    try:
        with conn.begin_nested():
            owner = _user(watch["owner_user_id"])
            if owner is not None and owner.get("email"):
                exchange = _asked_in_thread(thread["id"], str(watch["agent_id"])) or {}
                lang = person_language(str(watch["owner_user_id"]))
                short = _short(exchange.get("question") or thread.get("title") or "")
                content = (
                    texts.t(
                        lang,
                        "reply_delivered",
                        author=questions._quoted(_message_author(message)),
                        question=questions._quoted(prompts.quoted(short)),
                        body=_blockquote(str(message.get("body") or "")),
                    )
                    + "\n\n"
                    + texts.t(lang, "open_thread", url=thread_url(thread["channel_id"], thread["id"]))
                )
                _post_to_owner_on(
                    conn,
                    owner=owner,
                    agent_id=str(watch["agent_id"]),
                    session_id=exchange.get("asker_session_id"),
                    content=content,
                    key=f"exchange_reply:{watch['id']}",
                )
            agent_exchanges_pg.AgentExchangesPgRepository.fire_watch_on(conn, watch["id"], now=now)
    except Exception:
        logger.warning("agent exchange: delivering reply to %s failed", watch["owner_user_id"], exc_info=True)
        return False
    return True


def _notify_reply(watch: dict[str, Any], thread: dict[str, Any], message: dict[str, Any]) -> None:
    from app.notifications import clip_text, publish_notification

    try:
        publish_notification(
            str(watch["owner_user_id"]),
            {
                "kind": "agent_exchange_reply",
                "title": clip_text(f"{_message_author(message)} replied to your agent", 200),
                "body": clip_text(str(message.get("body") or ""), 300),
                "url": thread_url(thread["channel_id"], thread["id"]),
                "event_key": f"agent_exchange_reply:{watch['id']}",
                "target_type": "chat_channel_thread",
                "target_id": thread["id"],
            },
        )
    except Exception:
        logger.warning("agent exchange: reply notification to %s failed", watch["owner_user_id"], exc_info=True)


def redeliver_replies(now: datetime | None = None) -> int:
    if not settings.enabled():
        return 0
    from src.repositories import agent_exchanges_pg

    when = now or _now()
    channels = _channels()
    delivered: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    with _tasks_engine().begin() as conn:
        rows = agent_exchanges_pg.AgentExchangesPgRepository.undelivered_watches_on(conn, now=when, limit=CHECKIN_BATCH)
        for watch in rows:
            thread = channels.get_thread(str(watch["thread_id"]))
            if thread is None or _watch_refused(thread, watch):
                continue
            message = next(
                _replies_after(
                    thread["id"], int(watch["after_seq"]), str(watch["agent_id"]), str(watch["owner_user_id"])
                ),
                None,
            )
            if message is not None and _deliver_on(conn, watch, thread, message, now=when):
                delivered.append((watch, thread, message))
    for watch, thread, message in delivered:
        _notify_reply(watch, thread, message)
    return len(delivered)


CHECKIN_BATCH = 50
CHOICE_LABEL_CHARS = 120
QUOTE_MAX_CHARS = 90
CLOSED_STATUSES = frozenset({"answered", "declined", "cancelled"})
STEADY_STATUSES = frozenset({"waiting_for_approval", "stalled"})


def _short(text: str, limit: int = QUOTE_MAX_CHARS) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _checkin_delay(count: int) -> timedelta:
    minutes = settings.checkin_minutes() * (2 ** min(max(count, 0), 10))
    return timedelta(minutes=min(minutes, settings.CHECKIN_MAX_MINUTES))


def _zone(user_id: str) -> Any:
    from src.agent_tasks.working_days import zone_of
    from src.personal_agent.settings import instance_timezone, user_timezone

    try:
        name = user_timezone(user_id)
    except Exception:
        logger.warning("agent exchange: time zone of %s unreadable", user_id, exc_info=True)
        name = None
    return zone_of(name or instance_timezone())


def _clock(moment: datetime | None, zone: Any, now: datetime) -> str:
    if moment is None:
        return ""
    local = moment.astimezone(zone)
    if local.date() == now.astimezone(zone).date():
        return local.strftime("%H:%M %Z")
    return local.strftime("%a %d %b %H:%M %Z")


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


def progress(
    row: dict[str, Any], task: dict[str, Any] | None, *, now: datetime, zone: Any, lang: str = "en"
) -> dict[str, Any]:
    name = first_name(_user(row["answerer_user_id"]))
    out: dict[str, Any] = {
        "status": row["state"],
        "status_text": "",
        "waiting_since": None,
        "next_try_at": None,
        "next_checkin_at": _iso(row.get("checkin_at")),
        "reply": None,
        "answered_at": None,
        "answered_by": None,
    }
    state = row["state"]
    if state in ("sent", "answered"):
        message = _channels().get_message(row["reply_message_id"]) if row.get("reply_message_id") else None
        if message is not None and not message.get("agent_id"):
            by = "person"
        else:
            by = "agent_alone" if state == "answered" else "approved"
        when = (message or {}).get("created_at") or row["updated_at"]
        key = {"person": "st_person", "approved": "st_approved", "agent_alone": "st_alone"}[by]
        out.update(
            status="answered",
            status_text=texts.t(lang, key, name=name, at=_clock(when, zone, now)),
            reply=str((message or {}).get("body") or row.get("draft") or ""),
            answered_at=_iso(when),
            answered_by=by,
        )
        return out
    if state == "declined":
        out.update(status_text=texts.t(lang, "st_declined", name=name))
        return out
    if state == "cancelled":
        out.update(status_text=texts.t(lang, "st_cancelled"))
        return out
    if state == "proposed":
        since = row["updated_at"]
        out.update(
            status="waiting_for_approval",
            waiting_since=_iso(since),
            status_text=texts.t(lang, "st_waiting", name=name, since=_clock(since, zone, now)),
        )
    else:
        task_state = (task or {}).get("state")
        failures = int((task or {}).get("failures") or 0)
        if task_state in ("running", "waiting_for_answer"):
            out.update(status="running", status_text=texts.t(lang, "st_running", name=name))
        elif task_state == "queued" and failures:
            retry = (task or {}).get("next_attempt_at")
            busy = "max_total_sandboxes" in str((task or {}).get("run_error") or "").lower()
            reason = texts.t(lang, "st_busy" if busy else "st_failed_attempt")
            out.update(
                status="retrying",
                next_try_at=_iso(retry),
                status_text=texts.t(lang, "st_retrying", name=name, reason=reason, at=_clock(retry, zone, now)),
            )
        elif task_state in ("done", "failed", "cancelled"):
            out.update(status="stalled", status_text=texts.t(lang, "st_stalled", name=name))
        else:
            out.update(status="queued", status_text=texts.t(lang, "st_queued", name=name))
    deadline = row["created_at"] + timedelta(days=settings.wait_days())
    if deadline <= now:
        out.update(
            status="expired",
            status_text=texts.t(lang, "st_expired", name=name, days=settings.wait_days(), status=out["status_text"]),
        )
    return out


def checkin_sweep(now: datetime | None = None) -> int:
    if not settings.enabled():
        return 0
    from src.repositories import agent_exchanges_pg

    when = now or _now()
    posted = 0
    with _tasks_engine().begin() as conn:
        rows = agent_exchanges_pg.AgentExchangesPgRepository.due_checkins_on(conn, now=when, limit=CHECKIN_BATCH)
        tasks = _repo().task_progress([str(r["answer_task_id"]) for r in rows if r.get("answer_task_id")])
        for row in rows:
            try:
                with conn.begin_nested():
                    posted += _checkin_on(conn, row, tasks.get(str(row.get("answer_task_id"))), now=when)
            except Exception:
                logger.warning("agent exchange: check-in for %s failed", row["id"], exc_info=True)
                agent_exchanges_pg.AgentExchangesPgRepository.set_checkin_on(
                    conn,
                    row["id"],
                    checkin_at=when + _checkin_delay(int(row["checkins"]) + 1),
                    checkins=row["checkins"],
                )
    return posted


def _checkin_on(conn: Any, row: dict[str, Any], task: dict[str, Any] | None, *, now: datetime) -> int:
    from src.agent_tasks import questions
    from src.repositories import agent_exchanges_pg

    store = agent_exchanges_pg.AgentExchangesPgRepository
    count = int(row["checkins"])
    owner = _user(row["asker_user_id"])
    zone = _zone(str(row["asker_user_id"]))
    lang = person_language(str(row["asker_user_id"]))
    info = progress(row, task, now=now, zone=zone, lang=lang)
    topic_closed = bool(row.get("asker_session_id")) and store.topic_closed_on(conn, str(row["asker_session_id"]))
    if (
        topic_closed
        or info["status"] in CLOSED_STATUSES
        or owner is None
        or not owner.get("email")
        or owner.get("active") is False
    ):
        store.set_checkin_on(conn, row["id"], checkin_at=None, checkins=count)
        return 0
    name = first_name(_user(row["answerer_user_id"]))
    url = thread_url(row["channel_id"], row["thread_id"])
    asked = questions._quoted(prompts.quoted(_short(row["question"])))
    link = texts.t(lang, "open_thread", url=url)
    if info["status"] == "expired":
        content = f"{texts.t(lang, 'checkin_expired', name=name, question=asked, status=info['status_text'])}\n\n{link}"
        next_at = None
    else:
        deadline = row["created_at"] + timedelta(days=settings.wait_days())
        steady = info["status"] in STEADY_STATUSES
        next_at = deadline if steady else min(now + _checkin_delay(count + 1), deadline)
        opening = texts.t(
            lang,
            "checkin_quiet" if steady else "checkin_open",
            name=name,
            question=asked,
            status=info["status_text"],
            at=_clock(next_at, zone, now),
        )
        content = f"{opening}\n\n{link}"
    _post_to_owner_on(
        conn,
        owner=owner,
        agent_id=str(row["asker_agent_id"]),
        session_id=row.get("asker_session_id"),
        content=content,
        key=f"exchange_checkin:{row['id']}:{count}",
    )
    store.set_checkin_on(conn, row["id"], checkin_at=next_at, checkins=count + 1)
    return 1


def consult_verdict(chat_id: str, target_slug: str, caller_user_id: str) -> str | None:
    from src.repositories import agents_repo, use_pg

    if not use_pg():
        return None
    task = _repo().answer_task_for_session(chat_id)
    if task is None:
        return None
    if not settings.enabled():
        return settings.DISABLED_CODE
    exchange = _repo().open_for_task(str(task["task_id"]))
    if exchange is None:
        return "no_open_question"
    target = agents_repo().get_runnable_by_slug(caller_user_id, target_slug)
    if target is None:
        return None
    if str(target.get("owner_user_id")) != str(task["owner_user_id"]):
        return "consult_own_agents_only"
    if str(target["id"]) == str(task["agent_id"]):
        return "consult_self"
    policy = effective_policy(str(task["owner_user_id"])) or {}
    allowed = {str(i) for i in policy.get("consult_agent_ids") or []}
    if allowed and str(target["id"]) not in allowed:
        return "consult_not_allowed"
    count = _repo().add_consult(exchange["id"], agent_label(target), limit=settings.max_consults_per_run())
    return "ok" if count is not None else "consult_limit_reached"


def exchange_view(
    row: dict[str, Any], viewer_id: str, *, task: dict[str, Any] | None = None, zone: Any = None
) -> dict[str, Any]:
    asker = _user(row["asker_user_id"])
    answerer = _user(row["answerer_user_id"])
    now = _now()
    return {
        "id": row["id"],
        "direction": "asked" if str(row["asker_user_id"]) == str(viewer_id) else "answered",
        "state": row["state"],
        "channel_id": row["channel_id"],
        "thread_id": row["thread_id"],
        "url": thread_url(row["channel_id"], row["thread_id"]),
        "asker": person_label(asker),
        "asker_agent": agent_label(_agent(row["asker_agent_id"])),
        "answerer": person_label(answerer),
        "answerer_agent": agent_label(_agent(row["answerer_agent_id"])),
        "question": row["question"],
        "why": row["why"],
        "consulted": list(row.get("consulted") or []),
        "awaiting_your_answer": row["state"] == "proposed" and str(row["answerer_user_id"]) == str(viewer_id),
        "draft": row.get("draft")
        if row["state"] == "proposed" and str(row["answerer_user_id"]) == str(viewer_id)
        else None,
        "options": list(row.get("options") or [])
        if row["state"] == "proposed" and str(row["answerer_user_id"]) == str(viewer_id)
        else [],
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
        **progress(row, task, now=now, zone=zone if zone is not None else _zone(viewer_id)),
    }


def _views(rows: list[dict[str, Any]], viewer_id: str) -> list[dict[str, Any]]:
    tasks = _repo().task_progress([str(r["answer_task_id"]) for r in rows if r.get("answer_task_id")])
    zone = _zone(viewer_id)
    return [exchange_view(r, viewer_id, task=tasks.get(str(r.get("answer_task_id"))), zone=zone) for r in rows]


def _asking_agent(session_id: str, caller_user_id: str) -> dict[str, Any]:
    _session, agent = _session_agent(session_id)
    _require_acts_for(agent, caller_user_id)
    return agent


def list_for_session(session_id: str, caller_user_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
    require_enabled()
    agent = _asking_agent(session_id, caller_user_id)
    owner_id = str(agent["owner_user_id"])
    rows = _repo().list_for_agent(owner_user_id=owner_id, agent_id=str(agent["id"]), limit=limit)
    return _views(rows, owner_id)


def get_for_session(exchange_id: str, session_id: str, caller_user_id: str) -> dict[str, Any]:
    require_enabled()
    agent = _asking_agent(session_id, caller_user_id)
    owner_id = str(agent["owner_user_id"])
    row = _repo().get(exchange_id)
    mine = row is not None and (
        (str(row["asker_agent_id"]) == str(agent["id"]) and str(row["asker_user_id"]) == owner_id)
        or (str(row["answerer_agent_id"]) == str(agent["id"]) and str(row["answerer_user_id"]) == owner_id)
    )
    if row is None or not mine:
        raise TaskRefusal(404, "exchange_not_found")
    view = _views([row], owner_id)[0]
    if view["awaiting_your_answer"]:
        view["reasoning"] = row.get("reasoning")
    return view


def get_for_user(exchange_id: str, user_id: str) -> dict[str, Any]:
    require_enabled()
    row = _repo().get(exchange_id)
    if row is None or str(user_id) not in (str(row["asker_user_id"]), str(row["answerer_user_id"])):
        raise TaskRefusal(404, "exchange_not_found")
    view = _views([row], user_id)[0]
    if view["awaiting_your_answer"]:
        view["draft"] = row.get("draft")
        view["reasoning"] = row.get("reasoning")
    return view


def answer_for_user(exchange_id: str, user_id: str, text: str) -> dict[str, Any]:
    require_enabled()
    from src.agent_tasks import questions

    row = _repo().get(exchange_id)
    if row is None or str(row["answerer_user_id"]) != str(user_id):
        raise TaskRefusal(404, "exchange_not_found")
    if row["state"] != "proposed" or not row.get("approval_question_id"):
        raise TaskRefusal(409, "exchange_not_waiting_for_you")
    outcome = questions.answer_question(str(row["approval_question_id"]), user_id, text)
    _audit(
        user_id,
        "agent.exchange.answer",
        f"agent:{row['answerer_agent_id']}",
        {"exchange_id": exchange_id, "decision": verdict(text), "status": outcome.get("status")},
    )
    return {**outcome, "exchange_id": exchange_id, "decision": verdict(text)}


def withdraw_for_session(exchange_id: str, session_id: str, caller_user_id: str) -> dict[str, Any]:
    require_enabled()
    agent = _asking_agent(session_id, caller_user_id)
    owner_id = str(agent["owner_user_id"])
    row = _repo().get(exchange_id)
    if row is None or str(row["asker_agent_id"]) != str(agent["id"]) or str(row["asker_user_id"]) != owner_id:
        raise TaskRefusal(404, "exchange_not_found")
    return _withdraw(row, owner_id, actor_user_id=str(caller_user_id), via="agent")


def withdraw_for_user(exchange_id: str, user_id: str) -> dict[str, Any]:
    require_enabled()
    row = _repo().get(exchange_id)
    if row is None or str(row["asker_user_id"]) != str(user_id):
        raise TaskRefusal(404, "exchange_not_found")
    return _withdraw(row, str(user_id), actor_user_id=str(user_id), via="person")


def _withdraw(row: dict[str, Any], owner_id: str, *, actor_user_id: str, via: str) -> dict[str, Any]:
    from src.agent_tasks import questions
    from src.repositories import agent_exchanges_pg
    from src.repositories import agent_questions_pg as qstore
    from src.repositories import agent_tasks_pg as store

    exchanges = agent_exchanges_pg.AgentExchangesPgRepository
    now = _now()
    with _tasks_engine().begin() as conn:
        locked = exchanges.get_on(conn, row["id"], lock=True)
        if locked is None or locked["state"] not in agent_exchanges_pg.OPEN_STATES:
            raise TaskRefusal(409, "exchange_already_closed")
        exchanges.update_on(conn, row["id"], state="cancelled")
        exchanges.set_checkin_on(conn, row["id"], checkin_at=None, checkins=int(locked["checkins"]))
        task = store.get_on(conn, str(locked["answer_task_id"])) if locked.get("answer_task_id") else None
        if task is not None:
            _conversations_lock(conn, task)
            qstore.cancel_open_for_task_on(conn, str(task["id"]))
            answerer_lang = person_language(str(locked["answerer_user_id"]))
            mirror = texts.t(
                answerer_lang,
                "mirror_withdrawn",
                asker=person_label(_user(owner_id)),
                question=questions._quoted(prompts.quoted(_short(locked["question"]))),
            )
            questions._mirror(conn, task, f"exchange_withdrawn:{row['id']}", mirror)
            _finish_task_on(conn, str(task["id"]), now=now)
        note = "Your owner withdrew this question, so no answer will come; continue without it."
        kick = False
        for watch in exchanges.open_watches_on(conn, str(locked["thread_id"]), now=now):
            if str(watch["agent_id"]) != str(locked["asker_agent_id"]):
                continue
            if watch["task_id"]:
                kick = store.append_note_and_resume_on(conn, str(watch["task_id"]), note, now=now) == "queued" or kick
            exchanges.fire_watch_on(conn, watch["id"], now=now)
    if kick:
        from src.agent_tasks.commands import kick_sweep

        kick_sweep()
    if locked.get("approval_question_id"):
        questions._resolve_question_notice(str(locked["approval_question_id"]), "Withdrawn")
    asker_lang = person_language(owner_id)
    try:
        message = _channels().post_agent_message(
            locked["thread_id"],
            agent_id=str(locked["asker_agent_id"]),
            body=texts.t(asker_lang, "thread_withdrawn", owner=person_label(_user(owner_id))),
        )
        _quiet(locked["thread_id"], message)
    except Exception:
        logger.warning("agent exchange: could not mark %s withdrawn in its thread", row["id"], exc_info=True)
    _audit(
        actor_user_id,
        "agent.exchange.withdraw",
        f"agent:{locked['asker_agent_id']}",
        {"exchange_id": row["id"], "thread_id": locked["thread_id"], "via": via},
    )
    who = first_name(_user(locked["answerer_user_id"]))
    return {
        "status": "withdrawn",
        "exchange_id": row["id"],
        "message": f"Withdrew the question to {who}'s agent; no more notes about it. Tell your owner in one line.",
    }


def cancel_for_closed_topic(session_id: str) -> int:
    if not settings.enabled():
        return 0
    cancelled = 0
    for row in _repo().open_for_asker_session(session_id):
        owner_id = str(row["asker_user_id"])
        try:
            _withdraw(row, owner_id, actor_user_id=owner_id, via="topic_closed")
            cancelled += 1
        except TaskRefusal:
            continue
    return cancelled


def list_for_user(user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    require_enabled()
    return _views(_repo().list_for_user(user_id, limit=limit), user_id)


def _audit(user_id: str, action: str, resource: str, params: dict[str, Any]) -> None:
    try:
        from src.audit_helpers import log_safe

        log_safe(user_id=user_id, action=action, resource=resource, params=params, client_kind="agent")
    except Exception:
        logger.warning("agent exchange: audit %s failed", action, exc_info=True)
