from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from src.product_events import client_names
from src.product_events.schema import (
    CLIENT_KINDS,
    EVENTS,
    MAX_ATTR_CHARS,
    SCHEMA_VERSION,
    clean_attrs,
    normalise_client,
)
from src.service_accounts import HUMAN_KIND

logger = logging.getLogger(__name__)

STUB_ID_PREFIX = "imported-"

_ACTOR_KINDS_WITHOUT_ACTOR = ("schedule", "agent", "system", "anonymous", "guest")

_AGENT_TOKEN_TYPE = "agent_pat"


@dataclass(frozen=True)
class ResolvedActor:
    actor_kind: str
    person_id: str | None
    email_domain: str | None
    agent_slug: str | None


def enabled() -> bool:
    try:
        from app.switches import switch_value
        from src.repositories import use_pg

        return bool(use_pg() and switch_value("product_events"))
    except Exception:
        logger.debug("product events: could not resolve the switch", exc_info=True)
        return False


def _repo() -> Any:
    from src.repositories import product_events_repo

    return product_events_repo()


def person_id_for(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()[:16]


def email_domain_for(email: str) -> str | None:
    if "@" not in email:
        return None
    return email.strip().lower().rpartition("@")[2] or None


def event_id_for(instance: str, source_ref: tuple[str, str], event: str) -> str:
    material = "\x1f".join((instance, source_ref[0], str(source_ref[1]), event))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def _is_stub(user: Mapping[str, Any]) -> bool:
    return str(user.get("id") or "").startswith(STUB_ID_PREFIX) and user.get("active") is False


def is_person(user: Mapping[str, Any]) -> bool:
    if (user.get("kind") or HUMAN_KIND) != HUMAN_KIND:
        return False
    return not _is_stub(user)


def instance_slug() -> str:
    from app.instance_config import get_value

    configured = str(get_value("product_events", "instance_slug", default="") or "").strip().lower()
    if configured:
        return configured
    from app.auth.public_url import public_base_url

    return urlparse(public_base_url()).hostname or "localhost"


def crm_account_for(email_domain: str | None) -> str | None:
    from app.instance_config import get_value

    by_domain = get_value("product_events", "domain_accounts", default={}) or {}
    if email_domain and isinstance(by_domain, Mapping):
        mapped = str(by_domain.get(email_domain) or "").strip()
        if mapped:
            return mapped
    fixed = str(get_value("product_events", "crm_account_id", default="") or "").strip()
    return fixed or None


def current_client_name() -> str | None:
    key = client_names.current_credential_key()
    if not key:
        return None
    return (client_names.lookup(key) or {}).get("client_name") or None


def _user_by_email(email: str) -> dict[str, Any] | None:
    from src.repositories import users_repo

    return users_repo().get_by_email_ci(email.strip().lower())


def _user_by_id(user_id: str) -> dict[str, Any] | None:
    from src.repositories import users_repo

    return users_repo().get_by_id(user_id)


def _agent_slug(agent_id: str | None) -> str | None:
    if not agent_id:
        return None
    from src.repositories import agents_repo

    row = agents_repo().get_by_id(str(agent_id))
    return str((row or {}).get("slug") or agent_id)


def _scheduler_email() -> str:
    from app.auth.scheduler_token import SCHEDULER_USER_EMAIL

    return SCHEDULER_USER_EMAIL.lower()


def _email_of_user(user_id: str | None) -> str | None:
    if not user_id:
        return None
    return (_user_by_id(str(user_id)) or {}).get("email")


def _bare(actor_kind: str) -> ResolvedActor:
    return ResolvedActor(actor_kind, None, None, None)


def _person_ref(email: str | None) -> tuple[str | None, str | None]:
    if not isinstance(email, str) or "@" not in email:
        return None, None
    row = _user_by_email(email)
    if row is not None and not is_person(row):
        return None, None
    return person_id_for(email), email_domain_for(email)


def _resolve_email(email: str, fallback: str) -> ResolvedActor:
    if "@" not in email:
        return _bare(fallback)
    if email.strip().lower() == _scheduler_email():
        return _bare("schedule")
    person_id, domain = _person_ref(email)
    if person_id is None:
        return _bare("system")
    return ResolvedActor("person", person_id, domain, None)


def _resolve_principal(principal: Any) -> ResolvedActor:
    from app.auth.session_principal import (
        AgentPrincipal,
        ChannelPrincipal,
        DataAppViewerPrincipal,
        MonitoringPrincipal,
        SessionPrincipal,
    )

    email: str | None = None
    agent_slug: str | None = None
    if isinstance(principal, AgentPrincipal):
        agent_slug = _agent_slug(principal.agent_id)
        if principal.caller_user_id:
            email = principal.caller_email or _email_of_user(principal.caller_user_id)
        else:
            email = principal.owner_email
    elif isinstance(principal, DataAppViewerPrincipal):
        email = principal.viewer_email or _email_of_user(principal.viewer_user_id)
    elif isinstance(principal, SessionPrincipal):
        if principal.participant_emails:
            email = principal.participant_emails[0]
        elif principal.participant_user_ids:
            email = _email_of_user(principal.participant_user_ids[0])
    elif isinstance(principal, ChannelPrincipal):
        agent_slug = _agent_slug(principal.agent_id)
        email = _email_of_user(principal.actor_user_id)
    elif isinstance(principal, MonitoringPrincipal):
        agent_slug = _agent_slug(principal.agent_id)
        email = principal.personal_email
        if not email and principal.personal_user_id:
            email = _email_of_user(principal.personal_user_id)
    person_id, domain = _person_ref(email)
    return ResolvedActor("agent", person_id, domain, agent_slug)


def _resolve_mapping(actor: Mapping[str, Any], fallback: str) -> ResolvedActor:
    principal = actor.get("principal")
    if principal is not None:
        return resolve_actor(principal)
    row: Mapping[str, Any] = actor
    email = actor.get("email")
    user_id = actor.get("id") or actor.get("user_id")
    if not email and user_id:
        row = _user_by_id(str(user_id)) or {}
        email = row.get("email")
    if not isinstance(email, str) or "@" not in email:
        return _bare(fallback)
    if email.strip().lower() == _scheduler_email():
        return _bare("schedule")
    if not is_person(row):
        return _bare("system")
    by_agent_token = _AGENT_TOKEN_TYPE in (actor.get("pat_kind"), actor.get("token_type"))
    return ResolvedActor("agent" if by_agent_token else "person", person_id_for(email), email_domain_for(email), None)


def resolve_actor(actor: Any, *, actor_kind: str | None = None) -> ResolvedActor:
    from app.auth.session_principal import PRINCIPAL_TYPES

    fallback = actor_kind if actor_kind in _ACTOR_KINDS_WITHOUT_ACTOR else "system"
    if actor is None:
        return _bare(fallback)
    if isinstance(actor, PRINCIPAL_TYPES):
        return _resolve_principal(actor)
    if isinstance(actor, Mapping):
        return _resolve_mapping(actor, fallback)
    if isinstance(actor, str):
        return _resolve_email(actor, fallback)
    return _bare("system")


def _utc(moment: datetime | None) -> datetime:
    if moment is None:
        return datetime.now(UTC)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _client_kind(explicit: str | None, actor: Any) -> str:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.audit_context import auto_client_kind
    from src.audit_helpers import client_kind_from_user

    candidate = (
        explicit
        or auto_client_kind()
        or (client_kind_from_user(actor) if isinstance(actor, Mapping) else None)
        or ("agent" if isinstance(actor, PRINCIPAL_TYPES) else None)
        or "system"
    )
    return candidate if candidate in CLIENT_KINDS else "system"


def _short(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)[:MAX_ATTR_CHARS]
    return text or None


def _identifier(value: Any) -> str | None:
    text = _short(value)
    return None if text is None or "@" in text else text


def _error_label(value: Any) -> str | None:
    text = _short(value)
    return None if text is None or "@" in text else text


def record(
    event: str,
    *,
    actor: Any = None,
    actor_kind: str | None = None,
    occurred_at: datetime | None = None,
    object_id: str | None = None,
    ok: bool | None = True,
    error_type: str | None = None,
    duration_ms: int | None = None,
    agent_slug: str | None = None,
    tool_name: str | None = None,
    trigger: str | None = None,
    client_kind: str | None = None,
    client_name: str | None = None,
    attrs: Mapping[str, Any] | None = None,
    source_ref: tuple[str, str] | None = None,
    conn: Any = None,
    upsert: bool = False,
) -> str | None:
    try:
        if not enabled():
            return None
        spec = EVENTS.get(event)
        if spec is None:
            logger.warning("product events: %s is not a known event", event)
            return None
        if source_ref is None:
            logger.warning("product events: %s has no source_ref", event)
            return None
        resolved = resolve_actor(actor, actor_kind=actor_kind)
        instance = instance_slug()
        subject = resolved.person_id if spec.section == "users" else object_id
        row = {
            "event_id": event_id_for(instance, source_ref, event),
            "occurred_at": _utc(occurred_at),
            "instance": instance,
            "crm_account_id": crm_account_for(resolved.email_domain),
            "person_id": resolved.person_id,
            "email_domain": resolved.email_domain,
            "actor_kind": resolved.actor_kind,
            "section": spec.section,
            "event": event,
            "client_kind": _client_kind(client_kind, actor),
            "client_name": normalise_client(client_name) if client_name else current_client_name(),
            "object_id": _identifier(subject),
            "agent_slug": _identifier(agent_slug or resolved.agent_slug),
            "tool_name": _identifier(tool_name),
            "duration_ms": None if duration_ms is None else max(0, int(duration_ms)),
            "ok": None if ok is None else bool(ok),
            "error_type": _error_label(error_type),
            "trigger": _identifier(trigger),
            "attrs": clean_attrs(event, attrs),
            "schema_version": SCHEMA_VERSION,
        }
        if conn is not None:
            with conn.begin_nested():
                return _repo().append(row, conn=conn, upsert=upsert)
        return _repo().append(row, upsert=upsert)
    except Exception:
        logger.warning("product events: could not record %s", event, exc_info=True)
        return None


_AGENT_RUN_ACTOR_KINDS = {"schedule": "schedule", "delegation": "agent"}

_AGENT_RUN_CLIENT_KINDS = {
    "api": "api",
    "schedule": "scheduler",
    "webhook": "webhook",
    "delegation": "agent",
}


def _chat_surface_client_kind(session_id: str | None) -> str:
    from src.product_events.schema import client_kind_for_surface

    if not session_id:
        return "web"
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(str(session_id))
    if session is None:
        return "web"
    return client_kind_for_surface(str(getattr(session.surface, "value", session.surface)))


def record_agent_run(row: Mapping[str, Any], *, conn: Any) -> str | None:
    try:
        if not enabled():
            return None
        trigger_kind = row.get("trigger_kind")
        client_kind: str | None
        if trigger_kind == "chat":
            client_kind = _chat_surface_client_kind(row.get("session_id"))
        else:
            client_kind = _AGENT_RUN_CLIENT_KINDS.get(str(trigger_kind))
        triggered_by = row.get("triggered_by_user_id")
        ok = row.get("status") == "succeeded"
        return record(
            "agent.run_ended",
            actor={"id": str(triggered_by)} if triggered_by else None,
            actor_kind=_AGENT_RUN_ACTOR_KINDS.get(str(trigger_kind), "system"),
            occurred_at=row.get("finished_at"),
            object_id=row.get("id"),
            ok=ok,
            error_type=row.get("error_code") or (None if ok else row.get("status")),
            duration_ms=row.get("duration_ms"),
            agent_slug=_agent_slug(row.get("agent_id")),
            trigger=trigger_kind,
            client_kind=client_kind,
            attrs={
                "agent_id": row.get("agent_id"),
                "status": row.get("status"),
                "tokens_in": row.get("tokens_input"),
                "tokens_out": row.get("tokens_output"),
                "cost_usd": row.get("cost_usd"),
            },
            source_ref=("agent_run", str(row.get("id"))),
            conn=conn,
        )
    except Exception:
        logger.warning("product events: could not record the end of agent run %s", row.get("id"), exc_info=True)
        return None
