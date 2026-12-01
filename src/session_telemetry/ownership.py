from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from src.repositories.client_sessions_pg import IdentityHint, Owner
from src.service_accounts import HUMAN_KIND, is_service_account
from src.session_telemetry import claude_code, codex, cowork
from src.session_telemetry.account import NO_ORGANIZATION, merge_organization_id
from src.session_telemetry.claude_code import is_claude_code
from src.session_telemetry.codex import is_codex
from src.session_telemetry.cowork import is_cowork
from src.session_telemetry.events import as_id
from src.session_telemetry.otlp import LogRecord, Span, UndecodableBatch, decode_logs, decode_traces


@dataclass(frozen=True)
class ClientIdentity:
    kind: str
    value: str


@dataclass(frozen=True)
class SessionClaims:
    client: str
    client_session_id: str
    identity: ClientIdentity | None
    management_email: str | None
    client_email: str | None
    os_type: str | None = None
    organization_id: str | None = None


def _email(value: Any) -> str | None:
    text = as_id(value)
    return text.strip().lower() if text and "@" in text else None


def _identity(attrs: dict[str, Any]) -> ClientIdentity | None:
    for kind, keys in (
        ("account", ("user.account_uuid", "user.account_id")),
        ("email", ("user.email",)),
        ("install", ("user.id",)),
    ):
        for key in keys:
            value = as_id(attrs.get(key))
            if value:
                return ClientIdentity(kind, value.strip().lower() if kind == "email" else value)
    return None


def _os_type(resource: dict[str, Any]) -> str | None:
    text = as_id(resource.get("os.type"))
    return (text.strip().lower()[:32] or None) if text else None


def _organization_id(client: str, attrs: dict[str, Any]) -> str | None:
    if client != claude_code.CLIENT:
        return None
    text = as_id(attrs.get("organization.id"))
    found = (text.strip()[:64] or None) if text else None
    if found is not None:
        return found
    signed_in = _email(attrs.get("user.email")) is not None or any(
        as_id(attrs.get(key)) for key in ("user.account_uuid", "user.account_id")
    )
    return None if signed_in else NO_ORGANIZATION


def _claim(client: str, sid: str, attrs: dict[str, Any], resource: dict[str, Any]) -> SessionClaims:
    return SessionClaims(
        client,
        sid,
        _identity(attrs),
        _email(resource.get("agnes.user")),
        _email(attrs.get("user.email")),
        _os_type(resource),
        _organization_id(client, attrs),
    )


def _merge(found: dict[tuple[str, str], SessionClaims], claim: SessionClaims) -> None:
    key = (claim.client, claim.client_session_id)
    current = found.get(key)
    if current is None:
        found[key] = claim
        return
    found[key] = SessionClaims(
        claim.client,
        claim.client_session_id,
        current.identity or claim.identity,
        current.management_email or claim.management_email,
        current.client_email or claim.client_email,
        current.os_type or claim.os_type,
        merge_organization_id(current.organization_id, claim.organization_id),
    )


def claims_from_logs(records: Iterable[LogRecord]) -> dict[tuple[str, str], SessionClaims]:
    found: dict[tuple[str, str], SessionClaims] = {}
    for record in records:
        if is_claude_code(record.service):
            sid, client = as_id(record.attrs.get("session.id")), claude_code.CLIENT
        elif is_codex(record.service):
            sid, client = as_id(record.attrs.get("conversation.id")), codex.CLIENT
        elif is_cowork(record.service):
            sid, client = as_id(record.attrs.get("session.id")), cowork.CLIENT
        else:
            continue
        if sid:
            _merge(found, _claim(client, sid, record.attrs, record.resource))
    return found


def claims_from_spans(spans: Iterable[Span]) -> dict[tuple[str, str], SessionClaims]:
    found: dict[tuple[str, str], SessionClaims] = {}
    for span in spans:
        sid = as_id(span.attrs.get("session.id"))
        if is_claude_code(span.service) and sid:
            _merge(found, _claim(claude_code.CLIENT, sid, span.attrs, span.resource))
    return found


def _active_human(user: dict | None) -> bool:
    return bool(user and user.get("active") and (user.get("kind") or HUMAN_KIND) == HUMAN_KIND)


def hints_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("telemetry_identity_hints"))


def _unmatched_emails(
    claims: SessionClaims, user_by_email: Callable[[str], dict | None]
) -> tuple[str | None, str | None] | None:
    emails = (claims.client_email, claims.management_email)
    if not any(emails):
        return None
    if any(_active_human(user_by_email(email)) for email in (claims.management_email, claims.client_email) if email):
        return (None, None)
    return emails


def identity_hints(
    claims: Mapping[tuple[str, str], SessionClaims],
    keys: Iterable[tuple[str, str]],
    user_by_email: Callable[[str], dict | None],
    hinting: bool,
    seen_at: datetime,
) -> dict[ClientIdentity, IdentityHint | None]:
    found: dict[ClientIdentity, tuple[str | None, str | None] | None] = {}
    for key in keys:
        claim = claims.get(key)
        if claim and claim.identity:
            emails = _unmatched_emails(claim, user_by_email) if hinting else None
            current = found.get(claim.identity)
            found[claim.identity] = emails if emails is not None and (current is None or any(emails)) else current
    return {identity: None if emails is None else IdentityHint(*emails, seen_at) for identity, emails in found.items()}


def mask_hints(rows: list[dict]) -> None:
    enabled = hints_enabled()
    for row in rows:
        if not enabled:
            row.update(dict.fromkeys(("hint_user_email", "hint_agnes_user", "hint_seen_at")))
        elif "hint_seen_at" in row and not (row.get("hint_user_email") or row.get("hint_agnes_user")):
            row["hint_seen_at"] = None


def resolve_owner(
    token_user: dict,
    claims: SessionClaims,
    *,
    user_by_email: Callable[[str], dict | None],
    user_by_id: Callable[[str], dict | None],
    assigned_user_id: str | None,
) -> Owner:
    if not is_service_account(token_user):
        return Owner(token_user["id"], "token", None)
    for source, email in (("management", claims.management_email), ("client", claims.client_email)):
        user = user_by_email(email) if email else None
        if _active_human(user):
            return Owner(user["id"], source, None)
    if assigned_user_id and _active_human(user_by_id(assigned_user_id)):
        return Owner(assigned_user_id, "admin", None)
    return Owner(None, None, None)


def _sent(value: Any) -> str | None:
    return (as_id(value) or "").strip()[:256] or None


def _session_of(record: LogRecord | Span) -> str | None:
    if isinstance(record, LogRecord) and is_codex(record.service):
        return as_id(record.attrs.get("conversation.id"))
    return as_id(record.attrs.get("session.id"))


def identity_claims(signal: str, body: bytes, session_ids: set[str]) -> dict[str, Any]:
    try:
        records: list[LogRecord] | list[Span] = decode_logs(body) if signal == "logs" else decode_traces(body)
    except UndecodableBatch:
        records = []
    found: dict[str, set[str]] = {"agnes_users": set(), "user_emails": set(), "service_names": set(), "os_types": set()}
    count = 0
    for record in records:
        if _session_of(record) not in session_ids:
            continue
        count += 1
        for field, value in (
            ("agnes_users", record.resource.get("agnes.user")),
            ("user_emails", record.attrs.get("user.email")),
            ("service_names", record.service),
            ("os_types", record.resource.get("os.type")),
        ):
            text = _sent(value)
            if text:
                found[field].add(text)
    return {
        "records": count,
        **{field: sorted(values) for field, values in found.items()},
        "no_email": not (found["agnes_users"] or found["user_emails"]),
    }
