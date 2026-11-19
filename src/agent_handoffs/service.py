from __future__ import annotations

import logging
import unicodedata
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from src.agent_exchanges import texts
from src.agent_exchanges.language import person_language
from src.agent_handoffs import prompts, settings
from src.agent_tasks.commands import TaskRefusal

logger = logging.getLogger(__name__)

GOAL_MAX_CHARS = 4000
CONTEXT_MAX_CHARS = 4000
LABEL_MAX_CHARS = 110
DELIVERY_BATCH = 50
RESULT_NOTE_CHARS = 6000
INTERACTIVE_TRIGGERS = frozenset({"chat", "manual"})
PERMISSION_KEY = "handoff_permission"
STOPPED_CODE = "chain_stopped"


class HandoffAgentNotFound(TaskRefusal):
    def __init__(self, candidates: list[dict[str, Any]]) -> None:
        super().__init__(404, "handoff_agent_not_found")
        self.candidates = candidates


class HandoffNeedsPermission(TaskRefusal):
    def __init__(self, result: dict[str, Any]) -> None:
        super().__init__(409, "handoff_needs_permission")
        self.result = result


def _now() -> datetime:
    return datetime.now(UTC)


def _repo() -> Any:
    from src.repositories import agent_handoffs_repo

    return agent_handoffs_repo()


def _engine() -> Any:
    from src.repositories import agent_tasks_repo

    return agent_tasks_repo().engine


def require_enabled() -> None:
    if not settings.enabled():
        raise TaskRefusal(404, settings.DISABLED_CODE)


def require_chains() -> None:
    require_enabled()
    if not settings.chains_enabled():
        raise TaskRefusal(404, settings.CHAINS_DISABLED_CODE)


def _clean(value: Any, limit: int, *, missing: str | None, too_long: str) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    text = "".join(ch for ch in text if ch == "\n" or ch == "\t" or ch.isprintable())
    if not text and missing:
        raise TaskRefusal(422, missing)
    if len(text) > limit:
        raise TaskRefusal(422, too_long)
    return text


def _agent(agent_id: str | None) -> dict[str, Any] | None:
    if not agent_id:
        return None
    from src.repositories import agents_repo
    from src.request_memo import memoized

    agent = memoized(("agents.get_by_id", str(agent_id)), lambda: agents_repo().get_by_id(str(agent_id)))
    return dict(agent) if agent and agent.get("deleted_at") is None else None


def _user(user_id: str | None) -> dict[str, Any] | None:
    if not user_id:
        return None
    from src.repositories import users_repo
    from src.request_memo import memoized

    user = memoized(("users.get_by_id", str(user_id)), lambda: users_repo().get_by_id(str(user_id)))
    return dict(user) if user is not None else None


def agent_label(agent: dict[str, Any] | None) -> str:
    if not agent:
        return "an agent"
    if agent.get("is_default"):
        from app.instance_config import get_instance_brand_short

        return get_instance_brand_short()
    return str(agent.get("name") or agent.get("slug") or "an agent")


def _conversation_url(session_id: str) -> str:
    from urllib.parse import quote

    from app.auth.public_url import shareable_origin

    path = f"/chat?session={quote(session_id, safe='')}"
    origin = shareable_origin()
    return f"{origin}{path}" if origin else path


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip()


def _short(text: str, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _session_agent(session_id: str) -> tuple[Any, dict[str, Any]]:
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    agent = _agent(getattr(session, "agent_id", None)) if session is not None else None
    if agent is None:
        raise TaskRefusal(409, "handoff_requires_agent_session")
    return session, agent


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


def _caller_is_owner(agent: dict[str, Any], caller_user_id: str) -> bool:
    return str(caller_user_id) == str(agent.get("owner_user_id"))


def _owner_agents(owner_id: str) -> list[dict[str, Any]]:
    from src.repositories import agents_repo

    return [a for a in agents_repo().list_for_user(owner_id) if a.get("deleted_at") is None]


def _usable_agents(person_id: str) -> list[dict[str, Any]]:
    from src.agent_runnable import granted_agent_ids

    owned = _owner_agents(person_id)
    seen = {str(a["id"]) for a in owned}
    shared = [_agent(agent_id) for agent_id in sorted(granted_agent_ids(person_id) - seen)]
    return owned + [a for a in shared if a is not None and (a.get("status") or "") not in ("draft", "scratch")]


def may_open(person_id: str, agent: dict[str, Any] | None) -> bool:
    if agent is None:
        return False
    from src.agent_runnable import runnable_agent_ids

    return bool(runnable_agent_ids(str(person_id), {str(agent["id"]): agent}))


def _same_owner(agent: dict[str, Any] | None, other: dict[str, Any] | None) -> bool:
    if agent is None or other is None:
        return False
    return str(agent.get("owner_user_id")) == str(other.get("owner_user_id"))


def _reaches(person_id: str, from_agent: dict[str, Any], target: dict[str, Any]) -> bool:
    return _same_owner(target, from_agent) or _caller_is_owner(from_agent, person_id)


def _pairable(person_id: str, from_agent: dict[str, Any], target: dict[str, Any]) -> bool:
    if settings.chains_enabled():
        return _reaches(person_id, from_agent, target)
    return _same_owner(from_agent, target)


def _pool(person_id: str, from_agent: dict[str, Any], *, chains: bool) -> list[dict[str, Any]]:
    if not chains:
        return _owner_agents(person_id)
    return [a for a in _usable_agents(person_id) if _reaches(person_id, from_agent, a)]


def _resolve_target(owner_id: str, ref: str, from_agent: dict[str, Any], *, chains: bool = False) -> dict[str, Any]:
    from src.repositories import agents_repo

    value = str(ref or "").strip()
    if not value:
        raise TaskRefusal(422, "handoff_agent_required")
    namespace = str(from_agent.get("owner_user_id")) if chains else owner_id
    agent = agents_repo().get_runnable_by_slug(namespace, value)
    if agent is None:
        wanted = _fold(value)
        pool = _pool(owner_id, from_agent, chains=chains)
        others = [a for a in pool if str(a["id"]) != str(from_agent["id"])]
        matches = [a for a in others if wanted in (_fold(a.get("name") or ""), _fold(a.get("slug") or ""))]
        if not matches:
            matches = [a for a in others if wanted and wanted in _fold(a.get("name") or "")]
        if len(matches) != 1:
            raise HandoffAgentNotFound(
                [{"slug": a.get("slug"), "name": a.get("name")} for a in (matches or others)][:20]
            )
        agent = matches[0]
    if agent.get("deleted_at") is not None or not (
        may_open(owner_id, agent) and _reaches(owner_id, from_agent, agent)
        if chains
        else str(agent.get("owner_user_id")) == str(owner_id)
    ):
        raise TaskRefusal(403, "handoff_agent_not_yours")
    if str(agent["id"]) == str(from_agent["id"]):
        raise TaskRefusal(422, "handoff_to_self")
    from app.auth.run_identity import agent_run_block

    owner = _user(owner_id) or {}
    if agent_run_block(agent, owner_id) or owner.get("active") is False:
        raise TaskRefusal(409, "handoff_agent_unavailable")
    return agent


def _person_id(session: Any, from_agent: dict[str, Any], caller_user_id: str, *, chains: bool) -> str:
    if _caller_is_owner(from_agent, caller_user_id):
        return str(caller_user_id)
    caller = _user(caller_user_id) or {}
    own_session = (
        chains
        and not getattr(session, "channel_thread_id", None)
        and str(getattr(session, "user_email", "") or "").lower() == str(caller.get("email") or "").lower() != ""
        and may_open(str(caller_user_id), from_agent)
    )
    if not own_session:
        raise TaskRefusal(403, "handoff_owner_only")
    return str(caller_user_id)


def _parent_handoff(session_id: str, held: dict[str, Any] | None) -> dict[str, Any] | None:
    handoff_id = settings.handoff_id_of((held or {}).get("subject_id")) or _repo().handoff_id_for_session(session_id)
    return _repo().get(handoff_id) if handoff_id else None


def _chain_of(parent: dict[str, Any] | None, from_agent: dict[str, Any], target: dict[str, Any]) -> list[str]:
    if parent is None:
        chain = [str(from_agent["id"])]
    else:
        chain = [str(a) for a in parent.get("chain_agent_ids") or [parent["from_agent_id"], parent["to_agent_id"]]]
    if str(target["id"]) in chain:
        raise TaskRefusal(409, "handoff_loop")
    if len(chain) + 1 > settings.max_chain():
        raise TaskRefusal(409, "handoff_chain_too_long")
    return chain + [str(target["id"])]


def _budget_exhausted(agent: dict[str, Any]) -> bool:
    try:
        from app.api.broker_agent_policy import check_budget
        from src.repositories import llm_usage_repo

        month = _now().strftime("%Y-%m")
        total = llm_usage_repo().usage_breakdown_for_month(agent["id"], month)["total_tokens"]
        return check_budget(agent, total) == "budget_exhausted"
    except Exception:
        logger.warning("agent handoff: budget of agent %s unreadable", agent.get("id"), exc_info=True)
        return False


def _origin(session: Any, run: dict[str, Any] | None) -> str:
    if getattr(session, "channel_thread_id", None):
        return "channel"
    if run is not None and str(run.get("trigger_kind") or "") not in INTERACTIVE_TRIGGERS:
        return "unattended"
    return "chat"


def _parent_session(conn: Any, *, owner: dict[str, Any], agent_id: str, session_id: str | None) -> str:
    from app.chat.agent_conversations import new_thread_session_id
    from src.agent_tasks.commands import _conversations
    from src.repositories.agent_exchanges_pg import AgentExchangesPgRepository

    target = (
        AgentExchangesPgRepository.open_agent_thread_on(
            conn, session_id, user_email=str(owner["email"]), agent_id=agent_id
        )
        if session_id
        else None
    )
    if target is None:
        target = (
            _conversations()
            .ensure_main_on(conn, session_id=new_thread_session_id(), user_email=str(owner["email"]), agent_id=agent_id)
            .id
        )
    return str(target)


def _hold_unattended(opened: dict[str, Any], caller_user_id: str, handoff_id: str, label: str) -> dict[str, Any] | None:
    from src.agent_tasks.commands import continue_task

    link = opened.get("link")
    task = opened.get("task")
    if link is not None and link.get("yielded_at") is None and task is not None:
        return task
    if link is not None:
        return None
    view = continue_task(
        run_id=str(opened["run"]["id"]),
        caller_user_id=caller_user_id,
        subject_id=f"{settings.WAIT_SUBJECT_PREFIX}{handoff_id}",
        label=label,
    )
    if not view.get("bound"):
        return None
    return _held_task(str(opened["run"]["id"]))


def _release_hold(run_id: str, task: dict[str, Any]) -> None:
    from src.agent_tasks.commands import _conversations
    from src.repositories import agent_tasks_pg as store
    from src.repositories.agent_pauses_pg import lock_agent_shared_on

    with _engine().begin() as conn:
        lock_agent_shared_on(conn, str(task["agent_id"]))
        store.lock_agent_tasks_on(conn, str(task["agent_id"]))
        if not store.unbind_run_on(conn, run_id=run_id, task_id=str(task["id"])):
            return
        store.finish_on(conn, str(task["id"]), state="cancelled", end_code="handoff_failed", now=_now())
    try:
        _conversations().close_topic(str(task["topic_session_id"]), turn_in_flight=lambda: False)
    except Exception:
        logger.warning("agent handoff: closing the waiting topic of task %s failed", task["id"], exc_info=True)


def _held_task(run_id: str) -> dict[str, Any] | None:
    from src.repositories import agent_tasks_pg as store

    with _engine().connect() as conn:
        link = store.task_run_on(conn, run_id)
        return store.get_on(conn, link["task_id"]) if link is not None else None


def hand_off(*, session_id: str, caller_user_id: str, agent_ref: str, goal: str, context: str = "") -> dict[str, Any]:
    require_enabled()
    chains = settings.chains_enabled()
    session, from_agent = _session_agent(session_id)
    opened = _open_run(session_id)
    run = (opened or {}).get("run")
    owner_id = _person_id(session, from_agent, caller_user_id, chains=chains)
    held = (opened or {}).get("task")
    handed_here = (held and settings.is_handoff_subject(held.get("subject_id"))) or _repo().is_handoff_session(
        str(session_id)
    )
    if getattr(session, "delegated_from", None) or (handed_here and not chains):
        raise TaskRefusal(409, "handoff_depth_exceeded")
    from src.agent_exchanges.settings import is_exchange_subject

    if held and is_exchange_subject(held.get("subject_id")):
        raise TaskRefusal(409, "handoff_from_answer_run")
    goal_text = _clean(goal, GOAL_MAX_CHARS, missing="goal_required", too_long="goal_too_long")
    context_text = _clean(context, CONTEXT_MAX_CHARS, missing=None, too_long="context_too_long")
    owner = _user(owner_id)
    if owner is None or owner.get("active") is False or not owner.get("email"):
        raise TaskRefusal(403, "agent_owner_deactivated")
    target = _resolve_target(owner_id, agent_ref, from_agent, chains=chains)
    parent_handoff = _parent_handoff(str(session_id), held) if chains and handed_here else None
    if parent_handoff is not None and str(parent_handoff["owner_user_id"]) != owner_id:
        raise TaskRefusal(403, "handoff_owner_only")
    chain = _chain_of(parent_handoff, from_agent, target) if chains else None
    pending_since = _now() - timedelta(hours=settings.wait_hours())
    if _repo().count_open_from(str(from_agent["id"]), pending_since=pending_since) >= settings.max_open():
        raise TaskRefusal(429, "handoff_limit_open")
    if _repo().count_since_from(str(from_agent["id"]), _now() - timedelta(days=1)) >= settings.max_per_day():
        raise TaskRefusal(429, "handoff_daily_limit")
    if _budget_exhausted(target) or _budget_exhausted(from_agent):
        raise TaskRefusal(429, "handoff_budget_exhausted")
    origin = _origin(session, run)
    handoff_id = f"ho_{uuid.uuid4().hex[:16]}"
    to_name = agent_label(target)
    label = _short(f"{to_name}: {goal_text}", LABEL_MAX_CHARS)
    asks = chains or origin == "unattended"
    needs_permission = asks and not _repo().permitted(owner_id, str(from_agent["id"]), str(target["id"]))
    waiting_task = None
    if origin == "unattended" and opened is not None:
        waiting_task = _hold_unattended(opened, caller_user_id, handoff_id, f"Waiting for {label}")
    bound_here = waiting_task is not None and opened is not None and opened.get("link") is None
    parent_hint: str | None = session_id if origin == "chat" else None
    if waiting_task:
        parent_hint = str(waiting_task["topic_session_id"])
    chain_id = (parent_handoff or {}).get("chain_id") or (parent_handoff or {}).get("id") or handoff_id
    try:
        with _engine().begin() as conn:
            _lock_sender_under_limit_on(conn, str(from_agent["id"]), pending_since)
            if asks and not needs_permission and not _permitted_on(conn, owner_id, from_agent, target):
                raise TaskRefusal(409, "handoff_permission_changed")
            if parent_handoff is not None:
                _lock_live_parent_on(conn, parent_handoff)
            if not needs_permission:
                _lock_target_on(conn, target)
            if parent_handoff is not None and parent_handoff.get("parent_session_id"):
                parent = str(parent_handoff["parent_session_id"])
            else:
                parent = _parent_session(conn, owner=owner, agent_id=str(from_agent["id"]), session_id=parent_hint)
            row = _insert_on(
                conn,
                handoff_id=handoff_id,
                owner=owner,
                from_agent=from_agent,
                target=target,
                origin=origin,
                goal=goal_text,
                context=context_text,
                parent=parent,
                run=run,
                waiting_task=waiting_task,
                chain_id=chain_id if chains else None,
                chain=chain,
                awaiting=needs_permission,
            )
            if needs_permission:
                _post_permission_on(conn, row, from_agent, target, person_id=owner_id)
            else:
                row = _start_on(conn, row, from_agent, target)
    except Exception:
        if bound_here and waiting_task is not None and run is not None:
            _release_hold(str(run["id"]), waiting_task)
        raise
    if not needs_permission:
        from src.agent_tasks.commands import kick_sweep

        kick_sweep()
    _audit(
        str(caller_user_id),
        "agent.handoff.start",
        f"agent:{from_agent['id']}",
        {
            "handoff_id": handoff_id,
            "to_agent_id": target["id"],
            "to_task_id": row.get("to_task_id"),
            "origin": origin,
            "waiting_task_id": waiting_task["id"] if waiting_task else None,
            "chain_id": row.get("chain_id"),
            "needs_permission": needs_permission,
        },
    )
    result: dict[str, Any] = {
        "status": "needs_permission" if needs_permission else "handed_off",
        "handoff_id": row["id"],
        "agent": to_name,
        "session_id": row["parent_session_id"],
    }
    if waiting_task is not None and run is not None:
        from src.agent_tasks.commands import wait_task

        wait_task(
            run_id=str(run["id"]),
            caller_user_id=caller_user_id,
            until=f"{settings.wait_hours()}h",
            note=f"Waiting for {to_name}, which I handed this to: {goal_text}",
        )
        result["waiting"] = True
        result["message"] = (
            (
                f"Your owner is asked once to allow you to message {to_name}; the handoff starts when they allow it. "
                if needs_permission
                else f"Handed to {to_name}. "
            )
            + "Your task now waits for its result; stop now and take no further action in this run. A new run "
            "continues with the result."
        )
        if needs_permission and origin == "unattended":
            raise HandoffNeedsPermission(result)
        return result
    result["waiting"] = False
    if needs_permission and origin == "unattended":
        result["message"] = (
            f"Nothing was handed to {to_name} yet: your owner has not allowed you to hand work to {to_name}, and "
            "they are asked to allow it. Do not try again in this run; carry on without it."
        )
        raise HandoffNeedsPermission(result)
    elsewhere = origin == "chat" and str(row["parent_session_id"]) != str(session_id)
    there = (
        f"your owner's conversation with {agent_label(from_agent)}, not this chat: "
        f"{_conversation_url(str(row['parent_session_id']))}"
    )
    if needs_permission and elsewhere:
        result["message"] = (
            f"This is the first time you hand work to {to_name}, so your owner is asked once to allow it in a card in "
            f"{there}. The handoff starts as soon as they allow it, and its result is posted there. Tell your owner "
            "in one line where to allow it, with that link, then stop."
        )
        return result
    if needs_permission:
        result["message"] = (
            f"This is the first time you hand work to {to_name}, so your owner is asked once to allow it in a card in "
            "this conversation. The handoff starts as soon as they allow it, and its result is posted here. Tell your "
            "owner in one line that they can allow it in the card, then stop."
        )
        return result
    where = (
        there
        if elsewhere
        else "this conversation"
        if origin == "chat"
        else "your owner's private conversation with you, not where this run started"
    )
    result["message"] = (
        f"Handed to {to_name}; it works on it in the background as your owner. When it lands, its result is posted "
        f"into {where}. Tell your owner in one line, with the link when there is one, and carry on; do not offer to "
        "check back."
    )
    return result


def _lock_sender_under_limit_on(conn: Any, from_agent_id: str, pending_since: datetime | None) -> None:
    from src.repositories.agent_handoffs_pg import AgentHandoffsPgRepository

    AgentHandoffsPgRepository.lock_sender_on(conn, from_agent_id)
    if AgentHandoffsPgRepository.count_open_on(conn, from_agent_id, pending_since=pending_since) >= settings.max_open():
        raise TaskRefusal(429, "handoff_limit_open")


def _permitted_on(conn: Any, person_id: str, from_agent: dict[str, Any], target: dict[str, Any]) -> bool:
    from src.repositories.agent_handoffs_pg import AgentHandoffsPgRepository

    return AgentHandoffsPgRepository.permitted_on(conn, person_id, str(from_agent["id"]), str(target["id"]))


def _lock_live_parent_on(conn: Any, parent: dict[str, Any]) -> None:
    from src.repositories.agent_handoffs_pg import OPEN_STATE, AgentHandoffsPgRepository

    root = AgentHandoffsPgRepository.get_on(conn, str(parent.get("chain_id") or parent["id"]), lock=True)
    current = AgentHandoffsPgRepository.get_on(conn, str(parent["id"]), lock=True)
    if root is None or current is None or current["state"] != OPEN_STATE:
        raise TaskRefusal(409, "handoff_chain_stopped")
    if not current.get("chain_id"):
        AgentHandoffsPgRepository.adopt_as_chain_root_on(conn, str(current["id"]))


def _lock_target_on(conn: Any, target: dict[str, Any]) -> None:
    from src.repositories import agent_tasks_pg as store
    from src.repositories.agent_pauses_pg import lock_agent_shared_on

    lock_agent_shared_on(conn, str(target["id"]))
    store.lock_agent_tasks_on(conn, str(target["id"]))


def _insert_on(
    conn: Any,
    *,
    handoff_id: str,
    owner: dict[str, Any],
    from_agent: dict[str, Any],
    target: dict[str, Any],
    origin: str,
    goal: str,
    context: str,
    parent: str,
    run: dict[str, Any] | None,
    waiting_task: dict[str, Any] | None,
    chain_id: str | None,
    chain: list[str] | None,
    awaiting: bool,
) -> dict[str, Any]:
    from src.agent_tasks.commands import _conversations
    from src.repositories.agent_handoffs_pg import AWAITING_STATE, OPEN_STATE, AgentHandoffsPgRepository

    _conversations().lock_thread_on(conn, parent)
    return AgentHandoffsPgRepository.insert_on(
        conn,
        id=handoff_id,
        owner_user_id=str(owner["id"]),
        from_agent_id=str(from_agent["id"]),
        to_agent_id=str(target["id"]),
        origin=origin,
        goal=goal,
        context=context,
        parent_session_id=parent,
        from_run_id=str(run["id"]) if run else None,
        from_task_id=str(waiting_task["id"]) if waiting_task else None,
        to_task_id=None,
        topic_session_id=parent,
        state=AWAITING_STATE if awaiting else OPEN_STATE,
        chain_id=chain_id,
        chain_agent_ids=chain,
    )


def other_owner_name(target: dict[str, Any] | None, person_id: str) -> str | None:
    owner_id = str((target or {}).get("owner_user_id") or "")
    if not owner_id or owner_id == str(person_id):
        return None
    owner = _user(owner_id) or {}
    return str(owner.get("name") or owner.get("email") or "Its owner")


def _post_permission_on(
    conn: Any, row: dict[str, Any], from_agent: dict[str, Any], target: dict[str, Any], *, person_id: str
) -> None:
    from src.agent_tasks.commands import _conversations
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX
    from src.repositories.agent_handoffs_pg import AgentHandoffsPgRepository

    language = person_language(str(row["owner_user_id"]))
    content = texts.t(
        language,
        "handoff_permission",
        from_agent=agent_label(from_agent),
        agent=agent_label(target),
        goal=_short(row["goal"], 300),
    )
    reader = other_owner_name(target, person_id)
    if reader:
        content += " " + texts.t(language, "handoff_other_owner_reads", owner=reader)
    post = _conversations().append_agent_post(
        conn,
        session_id=row["parent_session_id"],
        content=content,
        client_msg_id=f"{AGENT_POST_KEY_PREFIX}{PERMISSION_KEY}:{row['id']}",
    )
    AgentHandoffsPgRepository.update_on(conn, row["id"], permission_message_id=post.message.id)


def _start_on(conn: Any, row: dict[str, Any], from_agent: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    from src.agent_tasks.commands import _conversations
    from src.repositories import agent_tasks_pg as store
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX
    from src.repositories.agent_handoffs_pg import OPEN_STATE, AgentHandoffsPgRepository
    from src.repositories.agent_pauses_pg import lock_agent_shared_on

    owner_id = str(row["owner_user_id"])
    to_name = agent_label(target)
    from_name = agent_label(from_agent)
    chain = [str(a) for a in row.get("chain_agent_ids") or []]
    onward = (
        prompts.CHAIN_ONWARD.format(chain=" → ".join(agent_label(_agent(a)) for a in chain))
        if chain and settings.chains_enabled()
        else prompts.NO_ONWARD
    )
    lock_agent_shared_on(conn, str(target["id"]))
    store.lock_agent_tasks_on(conn, str(target["id"]))
    _conversations().lock_thread_on(conn, row["parent_session_id"])
    task = store.create_on(
        conn,
        task_id=f"task_{uuid.uuid4().hex[:16]}",
        agent_id=str(target["id"]),
        owner_user_id=owner_id,
        subject_id=f"{settings.SUBJECT_PREFIX}{row['id']}",
        subject_label=_short(f"{to_name}: {row['goal']}", LABEL_MAX_CHARS),
        topic_session_id=row["parent_session_id"],
        origin_prompt=prompts.HANDOFF_ORIGIN.format(
            from_agent=prompts.quoted(from_name),
            goal=prompts.quoted(row["goal"]),
            context=prompts.quoted(row.get("context") or "(none)"),
            onward=onward,
        ),
        state="queued",
        now=_now(),
    )
    _conversations().append_agent_post(
        conn,
        session_id=row["parent_session_id"],
        content=texts.t(person_language(owner_id), "handoff_start", agent=to_name, goal=row["goal"]),
        client_msg_id=f"{AGENT_POST_KEY_PREFIX}handoff_start:{row['id']}",
    )
    AgentHandoffsPgRepository.update_on(conn, row["id"], state=OPEN_STATE, to_task_id=str(task["id"]))
    return {**row, "state": OPEN_STATE, "to_task_id": str(task["id"])}


def _own_handoff(handoff_id: str, user_id: str) -> dict[str, Any]:
    require_enabled()
    row = _repo().get(str(handoff_id))
    if row is None or str(row["owner_user_id"]) != str(user_id):
        raise TaskRefusal(404, "handoff_not_found")
    return row


def decide_permission(handoff_id: str, user_id: str, *, allow: bool) -> dict[str, Any]:
    from src.agent_tasks.commands import _conversations, kick_sweep
    from src.repositories import agent_tasks_pg as store
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX
    from src.repositories.agent_handoffs_pg import AWAITING_STATE, AgentHandoffsPgRepository

    probe = _own_handoff(handoff_id, user_id)
    from_agent = _agent(probe["from_agent_id"])
    target = _agent(probe["to_agent_id"])
    if allow and (
        target is None
        or from_agent is None
        or not may_open(str(user_id), target)
        or not _pairable(str(user_id), from_agent, target)
    ):
        raise TaskRefusal(409, "handoff_agent_unavailable")
    resumed = False
    with _engine().begin() as conn:
        if allow:
            AgentHandoffsPgRepository.lock_sender_on(conn, str(probe["from_agent_id"]))
        row = AgentHandoffsPgRepository.get_on(conn, str(handoff_id), lock=True)
        if row is None or row["state"] != AWAITING_STATE:
            return {"handoff_id": handoff_id, "state": (row or probe)["state"], "changed": False}
        if allow:
            if AgentHandoffsPgRepository.count_open_on(conn, str(row["from_agent_id"])) >= settings.max_open():
                raise TaskRefusal(429, "handoff_limit_open")
            AgentHandoffsPgRepository.permit_on(conn, str(user_id), row["from_agent_id"], row["to_agent_id"])
            row = _start_on(conn, row, from_agent or {}, target or {})
        else:
            _conversations().lock_thread_on(conn, row["parent_session_id"])
            AgentHandoffsPgRepository.update_on(conn, row["id"], state="denied", finished_at=_now())
            _conversations().append_agent_post(
                conn,
                session_id=row["parent_session_id"],
                content=texts.t(
                    person_language(str(user_id)),
                    "handoff_denied",
                    from_agent=agent_label(from_agent),
                    agent=agent_label(target),
                ),
                client_msg_id=f"{AGENT_POST_KEY_PREFIX}handoff_denied:{row['id']}",
            )
            if row.get("from_task_id"):
                note = prompts.DENIED_NOTE.format(to_agent=agent_label(target), goal=prompts.quoted(row["goal"]))
                resumed = store.append_note_and_resume_on(conn, str(row["from_task_id"]), note, now=_now()) == "queued"
            row = {**row, "state": "denied"}
    if allow or resumed:
        kick_sweep()
    _audit(
        str(user_id),
        "agent.handoff.allow" if allow else "agent.handoff.deny",
        f"agent:{probe['from_agent_id']}",
        {"handoff_id": handoff_id, "to_agent_id": probe["to_agent_id"], "chain_id": probe.get("chain_id")},
    )
    return {"handoff_id": handoff_id, "state": row["state"], "changed": True}


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _openable_agent(person_id: str, ref: str) -> dict[str, Any]:
    from src.repositories import agents_repo

    value = str(ref or "").strip()
    agent = _agent(value) or (agents_repo().get_runnable_by_slug(person_id, value) if value else None)
    if agent is None or agent.get("deleted_at") is not None or not may_open(person_id, agent):
        raise TaskRefusal(404, "handoff_agent_not_found")
    return dict(agent)


def _pair_view(from_agent: dict[str, Any], target: dict[str, Any], person_id: str) -> dict[str, Any]:
    return {
        "from_agent_id": str(from_agent["id"]),
        "from_agent": agent_label(from_agent),
        "to_agent_id": str(target["id"]),
        "to_agent": agent_label(target),
        "to_agent_owner": other_owner_name(target, person_id),
    }


def _waiting_view(row: dict[str, Any], person_id: str) -> dict[str, Any] | None:
    from_agent, target = _agent(row["from_agent_id"]), _agent(row["to_agent_id"])
    if from_agent is None or target is None:
        return None
    return {
        "handoff_id": str(row["id"]),
        **_pair_view(from_agent, target, person_id),
        "goal": row["goal"],
        "origin": row["origin"],
        "created_at": _iso(row.get("created_at")),
    }


def permissions_for(person_id: str, *, agent_ref: str | None = None) -> dict[str, Any]:
    require_enabled()
    person = str(person_id)
    from_agent = _openable_agent(person, agent_ref) if agent_ref else None
    from_id = str(from_agent["id"]) if from_agent else None
    pairs = []
    for row in _repo().permissions_for(person, from_agent_id=from_id):
        source, target = _agent(row["from_agent_id"]), _agent(row["to_agent_id"])
        if source is not None and target is not None:
            pairs.append({**_pair_view(source, target, person), "allowed_at": _iso(row.get("allowed_at"))})
    waiting = [
        v
        for v in (_waiting_view(r, person) for r in _repo().awaiting_for(person, from_agent_id=from_id))
        if v is not None
    ]
    out: dict[str, Any] = {"data": pairs, "waiting": waiting, "candidates": []}
    if from_agent is not None and _may_hand_off_from(person, from_agent):
        held = {p["to_agent_id"] for p in pairs}
        out["candidates"] = [
            {"id": str(a["id"]), "name": agent_label(a), "owner": other_owner_name(a, person)}
            for a in _pool(person, from_agent, chains=settings.chains_enabled())
            if str(a["id"]) != from_id and str(a["id"]) not in held and (a.get("status") or "") != "scratch"
        ]
    return out


def _pair_target(person_id: str, from_agent: dict[str, Any], ref: str) -> dict[str, Any]:
    try:
        return _openable_agent(str(from_agent.get("owner_user_id")), ref)
    except TaskRefusal:
        if not settings.chains_enabled():
            raise
    wanted = _fold(ref)
    matches = [
        a
        for a in _pool(person_id, from_agent, chains=True)
        if wanted and wanted in (_fold(a.get("slug") or ""), _fold(a.get("name") or ""))
    ]
    if len(matches) != 1:
        raise TaskRefusal(404, "handoff_agent_not_found")
    return dict(matches[0])


def _may_hand_off_from(person_id: str, from_agent: dict[str, Any]) -> bool:
    return settings.chains_enabled() or _caller_is_owner(from_agent, person_id)


def allow_pair(person_id: str, from_ref: str, to_ref: str) -> dict[str, Any]:
    from src.repositories.agent_handoffs_pg import AgentHandoffsPgRepository

    require_enabled()
    person = str(person_id)
    from_agent = _openable_agent(person, from_ref)
    if not _may_hand_off_from(person, from_agent):
        raise TaskRefusal(403, "handoff_owner_only")
    target = _pair_target(person, from_agent, to_ref)
    if not may_open(person, target):
        raise TaskRefusal(404, "handoff_agent_not_found")
    if not _pairable(person, from_agent, target):
        raise TaskRefusal(403, "handoff_agent_not_yours")
    if str(target["id"]) == str(from_agent["id"]):
        raise TaskRefusal(422, "handoff_to_self")
    with _engine().begin() as conn:
        AgentHandoffsPgRepository.permit_on(conn, person, str(from_agent["id"]), str(target["id"]))
    _audit(
        person,
        "agent.handoff.permission.allow",
        f"agent:{from_agent['id']}",
        {"to_agent_id": str(target["id"])},
    )
    started = []
    for row in _repo().awaiting_for(
        person, from_agent_id=str(from_agent["id"]), to_agent_id=str(target["id"]), limit=None
    ):
        try:
            if decide_permission(str(row["id"]), person, allow=True)["changed"]:
                started.append(str(row["id"]))
        except TaskRefusal:
            logger.info("agent handoff: waiting handoff %s not started on pre-allow", row["id"])
    allowed: dict[str, Any] = next(
        (
            r
            for r in _repo().permissions_for(person, from_agent_id=str(from_agent["id"]))
            if str(r["to_agent_id"]) == str(target["id"])
        ),
        {},
    )
    return {**_pair_view(from_agent, target, person), "allowed_at": _iso(allowed.get("allowed_at")), "started": started}


def revoke_pair(person_id: str, from_agent_id: str, to_agent_id: str) -> None:
    require_enabled()
    person = str(person_id)
    from src.repositories.agent_handoffs_pg import AgentHandoffsPgRepository

    with _engine().begin() as conn:
        AgentHandoffsPgRepository.lock_sender_on(conn, str(from_agent_id))
        if not AgentHandoffsPgRepository.revoke_on(conn, person, str(from_agent_id), str(to_agent_id)):
            raise TaskRefusal(404, "handoff_permission_not_found")
    _audit(person, "agent.handoff.permission.revoke", f"agent:{from_agent_id}", {"to_agent_id": str(to_agent_id)})


def _chain_agents(rows: list[dict[str, Any]], person_id: str) -> list[dict[str, Any]]:
    ordered: list[str] = []
    for row in rows:
        for agent_id in (str(row["from_agent_id"]), str(row["to_agent_id"])):
            if agent_id not in ordered:
                ordered.append(agent_id)
    out = []
    for agent_id in ordered:
        agent = _agent(agent_id)
        out.append(
            {
                "id": agent_id,
                "name": agent_label(agent),
                "openable": may_open(person_id, agent),
            }
        )
    return out


def _chain_status(rows: list[dict[str, Any]]) -> str:
    states = {_step_status(r) for r in rows}
    if "stopped" in states:
        return "stopped"
    if "waiting_for_permission" in states:
        return "waiting_for_permission"
    if states & {"working", "queued", "retrying", "waiting"}:
        return "working"
    for status in ("failed", "denied"):
        if status in states:
            return status
    return "done"


def _step_status(row: dict[str, Any]) -> str:
    if row["state"] == "awaiting_permission":
        return "waiting_for_permission"
    if row["state"] == "denied":
        return "denied"
    if row["state"] == "cancelled" and (row.get("task_end_code") == STOPPED_CODE or not row.get("to_task_id")):
        return "stopped"
    due = row.get("task_next_attempt_at")
    if row["state"] == "working" and row.get("task_state") == "queued" and due is not None and due > _now():
        return "waiting"
    return _status(row)[0] if row["state"] != "cancelled" else "failed"


def chain_view(chain_id: str, person_id: str) -> dict[str, Any]:
    require_chains()
    rows = _repo().chain(str(chain_id))
    if not rows or str(rows[0]["owner_user_id"]) != str(person_id):
        raise TaskRefusal(404, "handoff_chain_not_found")
    status = _chain_status(rows)
    return {
        "chain_id": str(chain_id),
        "agents": _chain_agents(rows, str(person_id)),
        "status": status,
        "stoppable": status in ("working", "waiting_for_permission"),
        "session_id": rows[0].get("parent_session_id"),
        "steps": [
            {
                "handoff_id": r["id"],
                "from_agent": agent_label(_agent(r["from_agent_id"])),
                "to_agent": agent_label(_agent(r["to_agent_id"])),
                "to_agent_id": str(r["to_agent_id"]),
                "goal": r["goal"],
                "status": _step_status(r),
                "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
                "finished_at": r["finished_at"].isoformat() if r.get("finished_at") else None,
            }
            for r in rows
        ],
    }


def chains_for(
    person_id: str, *, session_id: str | None = None, agent_id: str | None = None, limit: int = 20
) -> list[dict[str, Any]]:
    require_chains()
    ids = _repo().chain_ids_for(str(person_id), session_id=session_id, agent_id=agent_id, limit=limit)
    return [chain_view(c, person_id) for c in ids]


def stop_chain(chain_id: str, person_id: str) -> dict[str, Any]:
    from src.agent_tasks.commands import _conversations, _signal_runs
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX, TopicClosed
    from src.repositories.agent_handoffs_pg import AgentHandoffsPgRepository

    view = chain_view(chain_id, person_id)
    flagged: list[dict[str, Any]] = []
    stopped = 0
    with _engine().begin() as conn:
        AgentHandoffsPgRepository.get_on(conn, str(chain_id), lock=True)
        rows = AgentHandoffsPgRepository.chain_on(conn, str(chain_id))
        if rows and rows[0].get("parent_session_id"):
            _conversations().lock_thread_on(conn, rows[0]["parent_session_id"])
        now = _now()
        for row in rows:
            if row["state"] not in ("working", "awaiting_permission"):
                continue
            if row.get("to_task_id") and not _cancel_task_on(conn, str(row["to_task_id"]), person_id, now, flagged):
                continue
            AgentHandoffsPgRepository.update_on(conn, row["id"], state="cancelled", finished_at=now)
            stopped += 1
        if stopped and rows and rows[0].get("from_task_id") and str(rows[0]["state"]) != "done":
            _cancel_task_on(conn, str(rows[0]["from_task_id"]), person_id, now, flagged)
        if stopped and rows and rows[0].get("parent_session_id"):
            try:
                with conn.begin_nested():
                    _conversations().append_agent_post(
                        conn,
                        session_id=rows[0]["parent_session_id"],
                        content=texts.t(
                            person_language(str(person_id)),
                            "handoff_stopped",
                            chain=" → ".join(a["name"] for a in view["agents"]),
                        ),
                        client_msg_id=f"{AGENT_POST_KEY_PREFIX}handoff_stopped:{chain_id}",
                    )
            except TopicClosed:
                logger.info("agent handoff: topic of chain %s is closed, stop not posted", chain_id)
    _signal_runs(flagged)
    _audit(
        str(person_id), "agent.handoff.stop", f"handoff_chain:{chain_id}", {"chain_id": chain_id, "stopped": stopped}
    )
    return chain_view(chain_id, person_id)


def _permission_state(row: dict[str, Any]) -> str:
    if row["state"] in ("awaiting_permission", "denied"):
        return str(row["state"])
    return "allowed" if row.get("to_task_id") else "cancelled"


def _cancel_task_on(conn: Any, task_id: str, person_id: str, now: datetime, flagged: list[dict[str, Any]]) -> bool:
    from src.repositories import agent_tasks_pg as store

    task = store.get_on(conn, task_id, lock=True)
    if task is None or task["state"] in store.TERMINAL_STATES:
        return False
    current = store.current_run_on(conn, task) if task["state"] == "running" else None
    store.finish_on(conn, task_id, state="cancelled", end_code=STOPPED_CODE, now=now)
    if (
        current is not None
        and current["yielded_at"] is None
        and store.flag_run_on(conn, current["run_id"], by=str(person_id), now=now)
    ):
        run = store.run_row_on(conn, current["run_id"])
        if run is not None:
            flagged.append(run)
    return True


def message_cards(message_keys: dict[str, str], person_id: str) -> dict[str, dict[str, Any]]:
    from src.request_memo import active, request_memo

    if not settings.enabled():
        return {}
    if active():
        return _message_cards(message_keys, person_id)
    with request_memo():
        return _message_cards(message_keys, person_id)


def _message_cards(message_keys: dict[str, str], person_id: str) -> dict[str, dict[str, Any]]:
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX

    wanted: dict[str, tuple[str, str]] = {}
    for message_id, key in message_keys.items():
        for kind in (PERMISSION_KEY, "handoff_start"):
            prefix = f"{AGENT_POST_KEY_PREFIX}{kind}:"
            if key.startswith(prefix):
                wanted[message_id] = (kind, key[len(prefix) :])
    rows = _repo().get_many(sorted({h for _k, h in wanted.values()}), str(person_id))
    chains: dict[str, dict[str, Any]] = {}
    out: dict[str, dict[str, Any]] = {}
    chains_on = settings.chains_enabled()
    for message_id, (kind, handoff_id) in wanted.items():
        row = rows.get(handoff_id)
        if row is None:
            continue
        card: dict[str, Any] = {"handoff_id": handoff_id, "permission": None, "chain": None}
        if kind == PERMISSION_KEY:
            target = _agent(row["to_agent_id"])
            card["permission"] = {
                "state": _permission_state(row),
                "from_agent": agent_label(_agent(row["from_agent_id"])),
                "to_agent": agent_label(target),
                "other_owner": other_owner_name(target, str(person_id)),
                "from_agent_owner": other_owner_name(_agent(row["from_agent_id"]), str(person_id)),
                "from_agent_id": str(row["from_agent_id"]),
                "to_agent_id": str(row["to_agent_id"]),
                "goal": row.get("goal"),
            }
        elif chains_on and row.get("chain_id") and str(row["chain_id"]) == handoff_id:
            if handoff_id not in chains:
                chains[handoff_id] = chain_view(handoff_id, str(person_id))
            card["chain"] = chains[handoff_id]
        else:
            continue
        out[message_id] = card
    return out


def result_post_text(task: dict[str, Any], content: str) -> str:
    if not settings.is_handoff_subject(task.get("subject_id")):
        return content
    return texts.t(
        person_language(str(task.get("owner_user_id") or "")),
        "handoff_result",
        agent=agent_label(_agent(task.get("agent_id"))),
        content=content,
    )


def deliver_finished(now: datetime | None = None) -> int:
    if not settings.enabled():
        return 0
    from src.agent_tasks.commands import _conversations, kick_sweep
    from src.repositories import agent_tasks_pg as store
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX, TopicClosed
    from src.repositories.agent_handoffs_pg import AgentHandoffsPgRepository

    when = now or _now()
    delivered: list[dict[str, Any]] = []
    kick = False
    with _engine().begin() as conn:
        for row in AgentHandoffsPgRepository.finished_on(conn, limit=DELIVERY_BATCH):
            try:
                with conn.begin_nested():
                    to_name = agent_label(_agent(row["to_agent_id"]))
                    goal = _short(row["goal"], 200)
                    state = "done" if row["task_state"] == "done" else row["task_state"]
                    reason = str(row.get("task_end_code") or state)
                    if state == "done":
                        note = prompts.RESULT_NOTE.format(
                            to_agent=to_name,
                            goal=prompts.quoted(goal),
                            result=prompts.quoted(str(row.get("result_text") or "")[:RESULT_NOTE_CHARS]),
                        )
                    else:
                        note = prompts.FAILED_NOTE.format(to_agent=to_name, goal=prompts.quoted(goal), reason=reason)
                    if state != "done" and row.get("parent_session_id"):
                        try:
                            with conn.begin_nested():
                                _conversations().lock_thread_on(conn, row["parent_session_id"])
                                _conversations().append_agent_post(
                                    conn,
                                    session_id=row["parent_session_id"],
                                    content=texts.t(
                                        person_language(str(row["owner_user_id"])),
                                        "handoff_failed",
                                        agent=to_name,
                                        goal=goal,
                                        reason=reason,
                                    ),
                                    client_msg_id=f"{AGENT_POST_KEY_PREFIX}handoff_failed:{row['id']}",
                                )
                        except TopicClosed:
                            logger.info("agent handoff: topic of %s is closed, failure not posted", row["id"])
                    if row.get("from_task_id"):
                        resumed = store.append_note_and_resume_on(conn, str(row["from_task_id"]), note, now=when)
                        kick = kick or resumed == "queued"
                    AgentHandoffsPgRepository.update_on(
                        conn,
                        row["id"],
                        state=state,
                        finished_at=when,
                        result_message_id=row.get("task_result_message_id"),
                    )
                    delivered.append({**row, "state": state})
            except Exception:
                logger.warning("agent handoff: delivering %s failed", row["id"], exc_info=True)
    for row in delivered:
        _audit(
            str(row["owner_user_id"]),
            "agent.handoff.deliver",
            f"agent:{row['from_agent_id']}",
            {"handoff_id": row["id"], "state": row["state"], "resumed_task_id": row.get("from_task_id")},
        )
    if kick:
        kick_sweep()
    return len(delivered)


def _status(row: dict[str, Any]) -> tuple[str, str]:
    to_name = agent_label(_agent(row["to_agent_id"]))
    if row["state"] == "awaiting_permission":
        return "waiting_for_permission", f"Waiting for your owner to allow handing this to {to_name}."
    if row["state"] == "denied":
        return "denied", f"Your owner did not allow handing this to {to_name}."
    if row["state"] == "done" or row.get("task_state") == "done":
        return "done", f"{to_name} finished."
    if row["state"] in ("failed", "cancelled") or row.get("task_state") in ("failed", "cancelled"):
        return "failed", f"{to_name} could not finish."
    if row.get("task_state") == "queued" and int(row.get("task_failures") or 0):
        return "retrying", f"{to_name} could not start yet and tries again."
    if row.get("task_state") in ("running", "waiting_for_answer"):
        return "working", f"{to_name} is working on it."
    return "queued", f"{to_name} has not started yet."


def _view(row: dict[str, Any]) -> dict[str, Any]:
    status, text = _status(row)
    return {
        "id": row["id"],
        "from_agent": agent_label(_agent(row["from_agent_id"])),
        "to_agent": agent_label(_agent(row["to_agent_id"])),
        "origin": row["origin"],
        "goal": row["goal"],
        "status": status,
        "status_text": text,
        "result": row.get("result_text") if status == "done" else None,
        "session_id": row.get("parent_session_id"),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "finished_at": row["finished_at"].isoformat() if row.get("finished_at") else None,
    }


def list_for_session(session_id: str, caller_user_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
    require_enabled()
    session, agent = _session_agent(session_id)
    person_id = _person_id(session, agent, caller_user_id, chains=settings.chains_enabled())
    rows = _repo().list_for(owner_user_id=person_id, agent_id=str(agent["id"]), limit=limit)
    return [_view(r) for r in rows]


def list_for_user(user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    require_enabled()
    return [_view(r) for r in _repo().list_for(owner_user_id=str(user_id), agent_id=None, limit=limit)]


def _audit(user_id: str, action: str, resource: str, params: dict[str, Any]) -> None:
    try:
        from src.audit_helpers import log_safe

        log_safe(user_id=user_id, action=action, resource=resource, params=params, client_kind="agent")
    except Exception:
        logger.warning("agent handoff: audit %s failed", action, exc_info=True)
