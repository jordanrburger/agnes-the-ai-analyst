from __future__ import annotations

import logging
import re
from typing import Any

from src.agent_tasks.commands import TaskRefusal

logger = logging.getLogger(__name__)

RULES_MAX_CHARS = 4000
ACCEPT_FROM = ("everyone", "listed")
APPROVAL_MODES = ("always", "when_needed")
DEFAULT_APPROVAL = "always"
INTERACTIVE_TRIGGERS = frozenset({"chat", "manual"})

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _repo() -> Any:
    from src.repositories import sharing_rules_repo

    return sharing_rules_repo()


def _clean(value: Any, limit: int, *, missing: str | None, too_long: str) -> str:
    text = _CONTROL.sub("", str(value or "").replace("\r\n", "\n").replace("\r", "\n")).strip()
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
    if agent is None or agent.get("deleted_at") is not None:
        return None
    return dict(agent)


def person_label(user: dict[str, Any] | None) -> str:
    if not user:
        return "someone"
    return str(user.get("name") or "").strip() or str(user.get("email") or "someone")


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
    current = _repo().policy_get(owner_user_id) or {}
    if approval is not None and approval not in APPROVAL_MODES:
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
        approval=approval or (None if current else DEFAULT_APPROVAL),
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
    removed = _repo().policy_delete(owner_user_id)
    if removed:
        _audit(actor_user_id, "agent.exchange.policy_set", f"user:{owner_user_id}", {"cleared": True})
    return removed


def own_policy_session(session_id: str, caller_user_id: str, *, writing: bool) -> dict[str, Any]:
    _session, agent = _session_agent(session_id)
    _require_acts_for(agent, caller_user_id)
    if writing:
        opened = _open_run(session_id)
        trigger = str(((opened or {}).get("run") or {}).get("trigger_kind") or "chat")
        if trigger not in INTERACTIVE_TRIGGERS:
            raise TaskRefusal(403, "sharing_rules_need_owner_chat")
    return agent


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


def colleagues_view(query: str) -> list[dict[str, Any]]:
    out = []
    for user in find_colleagues(query):
        policy = effective_policy(str(user["id"]))
        out.append(
            {**_person_view(user), "can_be_asked": policy is not None and _agent(policy["agent_id"]) is not None}
        )
    return out


def _audit(user_id: str, action: str, resource: str, params: dict[str, Any]) -> None:
    try:
        from src.audit_helpers import log_safe

        log_safe(user_id=user_id, action=action, resource=resource, params=params, client_kind="agent")
    except Exception:
        logger.warning("sharing rules: audit %s failed", action, exc_info=True)
