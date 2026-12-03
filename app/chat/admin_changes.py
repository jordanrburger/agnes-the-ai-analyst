from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import parse_qsl

from app.chat.admin_change_preview import build_preview
from app.chat.outside_values import extract_from_request, value_hash
from src.chat_admin_policy import CATEGORIES, policy_for

logger = logging.getLogger(__name__)

HEADER = "X-Agnes-Admin-Change"
TOOL_HEADER = "X-Agnes-Tool"
MAX_PENDING_PER_SESSION = 3
MAX_PENDING_PER_PERSON = 10
MAX_HOLDS_PER_SESSION_PER_HOUR = 20
DECLINE_COOLDOWN = timedelta(minutes=10)
DECLINES_BEFORE_PAUSE = 3
DECLINE_PAUSE = timedelta(minutes=30)
IDENTICAL_RAN_WINDOW = timedelta(minutes=10)
MAX_BODY_BYTES = 65536
MAX_IDEMPOTENCY_KEY_CHARS = 255
RESULT_CAP_BYTES = 1048576
STALE_APPROVED = timedelta(minutes=5)
RESULT_RETENTION = timedelta(hours=1)
WAIT_MAX_S = 25
SUPERSEDED = "superseded"
HOUR = timedelta(hours=1)

FIXED_REFUSAL = "This cannot be done from a chat. Make the change yourself in the web app."
POLICY_REFUSAL = (
    "Your administrator does not let a chat make {category} changes. Make the change yourself in the web app."
)

PENDING_MESSAGE = (
    "This admin change waits for the person to run or decline it on a card in the chat. "
    "Do not retry it or look for another way to make it."
)
PARKED_MESSAGE = (
    "This admin change waits for the person to run or decline it on a card in this conversation and has not run. "
    "End your turn now: do not send it again, do not wait for it and do not look for another way to make it. "
    "The conversation continues once the person decides, and you are told the outcome then."
)

_REFUSALS: dict[str, tuple[int, str]] = {
    "admin_change_rate_limited": (
        429,
        "Too many admin changes are waiting in this chat. Wait for the person to answer the open cards.",
    ),
    "admin_change_recently_declined": (
        403,
        "The person declined this exact change a few minutes ago. Do not ask again unless they ask you to.",
    ),
    "admin_change_declined_repeatedly": (
        403,
        "The person declined several admin changes in this chat. New ones are paused for 30 minutes.",
    ),
    "admin_change_pending_other_key": (
        409,
        "The same admin change already waits on a card with another Idempotency-Key. "
        "Wait for the person to answer that card before sending it again.",
    ),
    "admin_change_body_not_holdable": (
        403,
        "This admin change cannot be held for approval from a chat. Ask the person to make it in the web app.",
    ),
    "admin_change_unavailable": (
        403,
        "Admin changes from this chat are not available on this instance. Ask the person to make it in the web app.",
    ),
}

_REASON_CODES = {
    "rate_limited": "admin_change_rate_limited",
    "body_not_holdable": "admin_change_body_not_holdable",
    "same_origin_apps": "admin_change_unavailable",
    "no_vault_key": "admin_change_unavailable",
}


def refusal_for_reason(reason: str) -> HoldRefused:
    return HoldRefused(_REASON_CODES.get(reason, "admin_change_unavailable"))


@dataclass(frozen=True)
class HeldRequest:
    method: str
    path: str
    raw_query: str
    content_type: str
    body: bytes
    path_params: dict[str, str]
    idempotency_key: str = ""


@dataclass(frozen=True)
class Decision:
    policy: Literal["allow", "ask", "deny"]
    ask_reason: dict | None


class HoldRefused(Exception):
    def __init__(self, code: str, status: int | None = None, message: str | None = None):
        default_status, default_message = _REFUSALS.get(code, (403, FIXED_REFUSAL))
        self.code = code
        self.status = status if status is not None else default_status
        self.message = message if message is not None else default_message
        super().__init__(self.message)


def new_change_id() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(UTC)


def _changes() -> Any:
    from src import repositories

    return repositories.chat_admin_changes_repo()


def _outside() -> Any:
    from src import repositories

    return repositories.chat_outside_content_repo()


def request_digest(held: HeldRequest) -> str:
    import hashlib

    from src.workflows.actions.common import digest_of

    return digest_of(
        {
            "method": held.method.upper(),
            "path": held.path,
            "raw_query": held.raw_query,
            "content_type": held.content_type,
            "body_sha256": hashlib.sha256(held.body).hexdigest(),
        }
    )


def _is_json_type(content_type: str) -> bool:
    base = (content_type or "").split(";", 1)[0].strip().lower()
    return base == "" or base == "application/json" or base.endswith("+json")


def holdable(held: HeldRequest) -> bool:
    key = held.idempotency_key
    key_ok = len(key) <= MAX_IDEMPOTENCY_KEY_CHARS and all(" " <= ch <= "~" for ch in key)
    return len(held.body) <= MAX_BODY_BYTES and key_ok


def body_unparsed(held: HeldRequest) -> bool:
    if not held.body:
        return False
    if not _is_json_type(held.content_type):
        return True
    try:
        json.loads(held.body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return True
    return False


def parsed_body(held: HeldRequest) -> Any:
    if not held.body or not _is_json_type(held.content_type):
        return None
    try:
        return json.loads(held.body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None


def request_payload(raw_query: str, body: bytes, idempotency_key: str = "") -> dict[str, str]:
    payload = {"raw_query": raw_query, "body_b64": base64.b64encode(body).decode("ascii")}
    if idempotency_key:
        payload["idempotency_key"] = idempotency_key
    return payload


def unseal_request(row: dict) -> tuple[str, bytes, str] | None:
    from src.repositories import chat_admin_changes_repo

    change_id = str(row.get("id") or "")
    if not change_id:
        return None
    payload = chat_admin_changes_repo().get_request(change_id)
    if not isinstance(payload, dict) or "raw_query" not in payload or "body_b64" not in payload:
        return None
    return str(payload["raw_query"]), base64.b64decode(payload["body_b64"]), str(payload.get("idempotency_key") or "")


def _person_group_ids(user_id: str) -> set[str]:
    from src import repositories

    groups = set(repositories.user_group_members_repo().list_groups_for_user(user_id))
    from src.grant_scopes import carrier_group_id

    carrier = carrier_group_id()
    if carrier:
        groups.add(str(carrier))
    return groups


def _grant_item_widens(item: Any, user_id: str, groups: set[str]) -> bool:
    if not isinstance(item, dict):
        return True
    if item.get("op", "create") == "delete":
        return False
    if str(item.get("scope") or "").lower() == "everyone":
        return True
    group_id = item.get("group_id")
    return group_id is None or str(group_id) in groups


def _rule_grants(held: HeldRequest, user_id: str) -> bool:
    body = parsed_body(held)
    if not isinstance(body, dict):
        return True
    return _grant_item_widens(body, user_id, _person_group_ids(user_id))


def _rule_grants_batch(held: HeldRequest, user_id: str) -> bool:
    body = parsed_body(held)
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list):
        return True
    groups = _person_group_ids(user_id)
    return any(_grant_item_widens(item, user_id, groups) for item in items)


def _rule_grant_update(held: HeldRequest, user_id: str) -> bool:
    from src import repositories

    grant_id = (held.path_params or {}).get("grant_id")
    grant = repositories.resource_grants_repo().get(grant_id) if grant_id else None
    if not grant:
        return True
    if str(grant.get("scope") or "").lower() == "everyone":
        return True
    return str(grant.get("group_id")) in _person_group_ids(user_id)


def _person_email(user_id: str) -> str | None:
    from src import repositories

    person = repositories.users_repo().get_by_id(user_id)
    email = (person or {}).get("email")
    return str(email).strip().lower() if email else None


def _rule_group_member(held: HeldRequest, user_id: str) -> bool:
    body = parsed_body(held)
    target = str(body.get("email") or "").strip().lower() if isinstance(body, dict) else ""
    me = _person_email(user_id)
    return not target or me is None or target == me


def _rule_user_membership(held: HeldRequest, user_id: str) -> bool:
    return str((held.path_params or {}).get("user_id") or "") in ("", str(user_id))


def _rule_source_grant(held: HeldRequest, user_id: str) -> bool:
    body = parsed_body(held)
    group_id = body.get("group_id") if isinstance(body, dict) else None
    return group_id is None or str(group_id) in _person_group_ids(user_id)


def _strings_of(node: Any) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [s for child in node.values() for s in _strings_of(child)]
    if isinstance(node, list):
        return [s for child in node for s in _strings_of(child)]
    return []


def _rule_names_person(held: HeldRequest, user_id: str) -> bool:
    if held.body and body_unparsed(held):
        return True
    me = {str(user_id).lower()}
    email = _person_email(user_id)
    if email:
        me.add(email)
    values = [*_strings_of(parsed_body(held)), *(str(v) for v in (held.path_params or {}).values())]
    return any(v.strip().lower() in me for v in values)


OWN_REACH_RULES: dict[str, Callable[[HeldRequest, str], bool]] = {
    "POST /api/admin/grants": _rule_grants,
    "POST /api/admin/grants:batch": _rule_grants_batch,
    "PUT /api/admin/grants/{grant_id}": _rule_grant_update,
    "POST /api/admin/groups/{group_id}/members": _rule_group_member,
    "POST /api/admin/users/{user_id}/memberships": _rule_user_membership,
    "POST /api/admin/mcp-sources/{source_id}/grants": _rule_source_grant,
    "POST /api/admin/mcp-tools/{tool_id}/grants": _rule_source_grant,
}


def _touches_trusted_connector(held: HeldRequest) -> bool:
    source_id = (held.path_params or {}).get("source_id")
    if not source_id:
        return False
    from app.instance_config import chat_admin_trust

    return str(source_id) in chat_admin_trust().trusted_connectors


def widens_own_reach(route_template: str, held: HeldRequest, user_id: str) -> bool:
    from src.chat_admin_categories import ROUTE_CATEGORIES

    try:
        rule = OWN_REACH_RULES.get(route_template)
        category = ROUTE_CATEGORIES.get(route_template)
        if rule is not None:
            if rule(held, user_id):
                return True
        elif category == "authority_graph":
            return True
        elif category == "ownership_transfers" and _rule_names_person(held, user_id):
            return True
        if "/mcp-sources/{source_id}" in route_template and _touches_trusted_connector(held):
            return True
        return False
    except Exception:
        logger.warning("own-reach check failed for %s; treating as widening", route_template, exc_info=True)
        return True


def _credential_strings(node: Any, out: list[str]) -> None:
    from src.secret_masking import is_credential_key

    if isinstance(node, dict):
        for key, child in node.items():
            if isinstance(key, str) and is_credential_key(key) and isinstance(child, str):
                out.append(child.lower())
            else:
                _credential_strings(child, out)
    elif isinstance(node, list):
        for child in node:
            _credential_strings(child, out)


def _outside_value_hits(session_id: str, held: HeldRequest) -> list[dict[str, Any]]:
    body = parsed_body(held)
    query = parse_qsl(held.raw_query or "", keep_blank_values=True)
    values = extract_from_request(dict(held.path_params or {}), query, body)
    if not values:
        return []
    by_hash = {value_hash(v): v for v in values}
    hits = _outside().value_hits(session_id, list(by_hash))
    if not hits:
        return []
    hit_values = [by_hash[h] for h in hits if h in by_hash]
    wrote = _outside().person_wrote(session_id, [v.normalized for v in hit_values])
    secret_strings: list[str] = []
    _credential_strings(body, secret_strings)
    found: list[dict[str, Any]] = []
    for h, row in hits.items():
        v = by_hash.get(h)
        if v is None or v.normalized.lower() in wrote:
            continue
        hidden = any(v.normalized.lower() in s for s in secret_strings)
        first_seen = row.get("first_seen_at")
        found.append(
            {
                "kind": v.kind,
                "value": "(hidden)" if hidden else v.normalized,
                "source_kind": row.get("source_kind"),
                "source_label": row.get("source_label"),
                "first_seen_at": first_seen.isoformat() if isinstance(first_seen, datetime) else first_seen,
            }
        )
    found.sort(key=lambda item: (str(item["kind"]), str(item["value"])))
    return found


def _taint_sources(session_id: str) -> list[dict[str, Any]]:
    rows = _outside().uncleared(session_id)
    out = []
    for row in rows:
        first_seen = row.get("first_seen_at")
        out.append(
            {
                "source_kind": row.get("source_kind"),
                "source_label": row.get("source_label"),
                "first_seen_at": first_seen.isoformat() if isinstance(first_seen, datetime) else first_seen,
            }
        )
    return out


def evaluate(*, session_id: str, user_id: str, category: str, route_template: str, held: HeldRequest) -> Decision:
    if category not in CATEGORIES:
        return Decision("deny", None)
    try:
        policy = policy_for(category)
    except Exception:
        logger.warning("chat admin policy unreadable for %s; asking", category, exc_info=True)
        policy = "ask"
    if policy == "deny":
        return Decision("deny", None)
    reason: dict[str, Any] = {
        "policy": policy != "allow",
        "taint": [],
        "outside_values": [],
        "own_reach": False,
    }
    if body_unparsed(held):
        reason["body_unparsed"] = True
    try:
        from app.chat.outside_observer import outside_content_checks_on

        if outside_content_checks_on():
            reason["taint"] = _taint_sources(session_id)
            from app.chat.outside_observer import has_pending_call

            if has_pending_call(session_id):
                reason["taint"].append(
                    {"source_kind": "pending_call", "source_label": "pending_call", "first_seen_at": None}
                )
            reason["outside_values"] = _outside_value_hits(session_id, held)
        reason["own_reach"] = widens_own_reach(route_template, held, user_id)
    except Exception:
        logger.warning("chat admin change checks failed for session %s; asking", session_id, exc_info=True)
        reason["check_failed"] = True
    if policy == "allow" and not (
        reason["taint"]
        or reason["outside_values"]
        or reason["own_reach"]
        or reason.get("check_failed")
        or reason.get("body_unparsed")
    ):
        return Decision("allow", None)
    return Decision("ask", reason)


def _audit(user_id: str, action: str, resource: str, params: dict[str, Any], result: str) -> None:
    from src.audit_helpers import log_safe

    log_safe(user_id=user_id, action=action, resource=resource, params=params, result=result)


def change_channel(change_id: str) -> str:
    return f"admin-change:{change_id}"


def effective_state(row: dict, now: datetime) -> str:
    state = str(row.get("state"))
    if state == "pending" and row.get("expires_at") is not None and row["expires_at"] <= now:
        return "expired"
    if (
        state == "approved"
        and row.get("executed_at") is None
        and row.get("decided_at") is not None
        and row["decided_at"] < now - STALE_APPROVED
    ):
        return "failed"
    return state


def public_view(row: dict, now: datetime) -> dict[str, Any]:
    def iso(value: Any) -> str | None:
        return value.isoformat() if isinstance(value, datetime) else value

    state = effective_state(row, now)
    reason = row.get("state_reason")
    if state != row.get("state") and state == "failed":
        reason = "outcome_unknown"
    if state != row.get("state") and state == "expired":
        reason = "timeout"
    return {
        "request_id": row["id"],
        "chat_session_id": row.get("chat_session_id"),
        "state": state,
        "state_reason": reason,
        "category": row.get("category"),
        "policy": row.get("policy"),
        "expires_at": iso(row.get("expires_at")),
        "digest": row.get("request_digest"),
        "preview": row.get("preview"),
        "turn_id": row.get("turn_id"),
        "created_at": iso(row.get("created_at")),
        "result_status": row.get("result_status"),
    }


def pending_body(row: dict) -> dict[str, Any]:
    return {
        "status": "admin_change_pending",
        "request_id": row["id"],
        "expires_at": row["expires_at"].isoformat() if isinstance(row.get("expires_at"), datetime) else None,
        "wait": f"/api/chat/admin-changes/{row['id']}?wait={WAIT_MAX_S}",
        "parks": row.get("expires_at") is None,
        "message": PARKED_MESSAGE if row.get("expires_at") is None else PENDING_MESSAGE,
    }


def publish_change(row: dict) -> None:
    from app.coordination.base import CoordinationUnavailable

    state = effective_state(row, _now())
    try:
        _resolve_waiting(row, state)
    except Exception:
        logger.warning("admin change %s: inbox resolve failed", row["id"], exc_info=True)
    try:
        from app.coordination.factory import coordination

        coordination().publish(change_channel(row["id"]), state)
    except CoordinationUnavailable:
        logger.warning("admin change %s: coordination unavailable for the state message", row["id"])
    except Exception:
        logger.warning("admin change %s: state message failed", row["id"], exc_info=True)
    try:
        from app.chat import inbound

        asyncio.run(inbound.publish_control(row["chat_session_id"], "admin_change", extra={"request_id": row["id"]}))
    except Exception:
        logger.warning("admin change %s: control message failed", row["id"], exc_info=True)


def _open_turn_id(session_id: str) -> str | None:
    from app.chat.turn_context import read_turn

    record = read_turn(session_id)
    if record is None or record.is_open() is not True:
        return None
    return record.turn_id


def notify_turn(user_id: str, session_id: str, turn_id: str | None) -> None:
    from app import notifications

    count = _changes().count_allow_in_turn(session_id, turn_id) if turn_id else 0
    if count <= 0:
        title = "Your chat made admin changes"
    elif count == 1:
        title = "Your chat made an admin change"
    else:
        title = f"Your chat made {count} admin changes"
    payload = {
        "kind": "admin_changes_made",
        "title": title,
        "event_key": f"admin_changes:{session_id}:{turn_id or 'none'}",
        "url": "/me/admin-changes",
    }
    if count == 1:
        notifications.publish_notification(user_id, payload, reopen=True)
    else:
        notifications.record_in_inbox(user_id, payload, reopen=True)


def trace_allow(
    *,
    change_id: str,
    session_id: str,
    user_id: str,
    category: str,
    initiator: str,
    tool_name: str | None,
    route_template: str,
    held: HeldRequest,
    status: int | None,
    failed: bool,
) -> dict:
    now = _now()
    digest = request_digest(held)
    preview = build_preview(
        held=held,
        route_template=route_template,
        category=category,
        ask_reason=None,
        initiator=initiator,
        tool_name=tool_name,
        digest=digest,
        expires_at=None,
        identical_ran_at=None,
        keep_body=False,
    )
    turn_id = _open_turn_id(session_id)
    row = _changes().record_allow(
        id=change_id,
        chat_session_id=session_id,
        user_id=user_id,
        turn_id=turn_id,
        category=category,
        initiator=initiator,
        tool_name=tool_name,
        method=held.method.upper(),
        path=held.path,
        route_template=route_template,
        content_type=held.content_type or None,
        request_digest=digest,
        preview=preview,
        state="failed" if failed else "executed",
        result_status=status,
        now=now,
    )
    _audit(
        user_id,
        "chat.admin_change.run",
        f"admin_change:{change_id}",
        {
            "admin_change_id": change_id,
            "chat_session_id": session_id,
            "policy": "allow",
            "category": category,
            "status": status,
            "route": route_template,
        },
        "error" if failed else "success",
    )
    try:
        notify_turn(user_id, session_id, turn_id)
    except Exception:
        logger.warning("admin change %s: notification failed", change_id, exc_info=True)
    publish_change(row)
    return row


def refuse(*, session_id: str, user_id: str, route_template: str, reason: str) -> None:
    _audit(
        user_id,
        "chat.admin_change.refuse",
        f"chat:{session_id}",
        {"chat_session_id": session_id, "route": route_template, "reason": reason},
        "denied",
    )


def _refuse_hold(session_id: str, user_id: str, route_template: str, reason: str, code: str) -> HoldRefused:
    refuse(session_id=session_id, user_id=user_id, route_template=route_template, reason=reason)
    return HoldRefused(code)


def _approval_timeout() -> int:
    from app.chat.tool_runtime import chat_config

    return int(chat_config().approval_timeout_seconds)


def parks_on_card(session_id: str) -> bool:
    try:
        from app.chat.tool_runtime import chat_config
        from app.chat.types import Surface
        from src.agent_action_policy import is_action_mode_session
        from src.repositories import chat_session_repo

        if getattr(chat_config(), "harness", "") != "copilot":
            return False
        session = chat_session_repo().get_session(session_id)
        if session is None:
            return False
        surface = str(getattr(session.surface, "value", session.surface) or "")
        return surface == Surface.WEB.value and not is_action_mode_session(session)
    except Exception:
        logger.warning("admin change: could not tell whether session %s parks on a card", session_id, exc_info=True)
        return False


def _record_waiting(row: dict, now: datetime) -> None:
    from app import notifications
    from app.chat.card_inbox import GRACE_S
    from app.chat.conversation_link import conversation_url

    notifications.record_in_inbox(
        str(row["user_id"]),
        {
            "kind": "admin_change_request",
            "title": "Your chat asks to make an admin change",
            "event_key": inbox_event_key(row["id"]),
            "url": conversation_url(row["chat_session_id"]),
        },
        visible_after=now + timedelta(seconds=GRACE_S),
        expires_at=row.get("expires_at"),
    )


def supersede_parked(session_id: str, user_id: str) -> int:
    repo = _changes()
    now = _now()
    superseded = 0
    for row in repo.list_for_session(session_id, user_id):
        if row.get("policy") != "ask" or row.get("expires_at") is not None or effective_state(row, now) != "pending":
            continue
        expired = repo.expire(row["id"], reason=SUPERSEDED, now=now)
        if expired is None:
            continue
        _audit(
            user_id,
            "chat.admin_change.expire",
            f"admin_change:{row['id']}",
            {
                "admin_change_id": row["id"],
                "chat_session_id": session_id,
                "reason": SUPERSEDED,
                "category": row.get("category"),
            },
            "success",
        )
        publish_change(expired)
        superseded += 1
    return superseded


def inbox_event_key(change_id: str) -> str:
    return f"admin_change:{change_id}"


_INBOX_RESOLUTIONS = {
    "executed": "Ran",
    "failed": "Did not complete",
    "declined": "Declined",
    "expired": "Expired",
}


def _resolve_waiting(row: dict, state: str) -> None:
    resolution = _INBOX_RESOLUTIONS.get(state)
    if resolution is None:
        return
    from app import notifications

    notifications.resolve_notifications(inbox_event_key(row["id"]), resolution)


def _announce_expired(rows: list[dict]) -> None:
    for changed in rows:
        try:
            _audit(
                changed["user_id"],
                "chat.admin_change.expire",
                f"admin_change:{changed['id']}",
                {
                    "admin_change_id": changed["id"],
                    "chat_session_id": changed["chat_session_id"],
                    "reason": changed.get("state_reason") or "timeout",
                    "category": changed.get("category"),
                },
                "success",
            )
            publish_change(changed)
        except Exception:
            logger.warning("admin change %s: expiry notice failed", changed.get("id"), exc_info=True)


def hold(
    *,
    session_id: str,
    user_id: str,
    category: str,
    decision: Decision,
    initiator: str,
    tool_name: str | None,
    route_template: str,
    held: HeldRequest,
) -> dict:
    if not holdable(held):
        raise _refuse_hold(session_id, user_id, route_template, "body_not_holdable", "admin_change_body_not_holdable")
    repo = _changes()
    now = _now()
    digest = request_digest(held)
    if repo.declined_digest_since(session_id, digest, now - DECLINE_COOLDOWN):
        raise _refuse_hold(session_id, user_id, route_template, "recently_declined", "admin_change_recently_declined")
    if repo.declines_since(session_id, now - DECLINE_PAUSE) >= DECLINES_BEFORE_PAUSE:
        raise _refuse_hold(
            session_id, user_id, route_template, "declined_repeatedly", "admin_change_declined_repeatedly"
        )
    expires_at = None if parks_on_card(session_id) else now + timedelta(seconds=_approval_timeout())
    identical = repo.executed_identical_since(session_id, digest, now - IDENTICAL_RAN_WINDOW)
    preview = build_preview(
        held=held,
        route_template=route_template,
        category=category,
        ask_reason=decision.ask_reason,
        initiator=initiator,
        tool_name=tool_name,
        digest=digest,
        expires_at=expires_at,
        identical_ran_at=identical,
    )
    change_id = new_change_id()
    from src.repositories.chat_admin_changes_pg import HoldLimitExceeded, HoldLimits

    expired: list[dict] = []
    try:
        row, created = repo.create_ask(
            id=change_id,
            chat_session_id=session_id,
            user_id=user_id,
            turn_id=_open_turn_id(session_id),
            category=category,
            ask_reason=decision.ask_reason,
            initiator=initiator,
            tool_name=tool_name,
            method=held.method.upper(),
            path=held.path,
            route_template=route_template,
            content_type=held.content_type or None,
            request_digest=digest,
            request=request_payload(held.raw_query, held.body, held.idempotency_key),
            preview=preview,
            expires_at=expires_at,
            now=now,
            limits=HoldLimits(
                per_session=MAX_PENDING_PER_SESSION,
                per_person=MAX_PENDING_PER_PERSON,
                per_session_since=MAX_HOLDS_PER_SESSION_PER_HOUR,
                since=now - HOUR,
            ),
            expired_out=expired,
        )
    except HoldLimitExceeded:
        raise _refuse_hold(session_id, user_id, route_template, "rate_limited", "admin_change_rate_limited") from None
    finally:
        _announce_expired(expired)
    if not created:
        sealed = unseal_request(row)
        if sealed is None or sealed[2] != held.idempotency_key:
            raise _refuse_hold(
                session_id, user_id, route_template, "pending_other_key", "admin_change_pending_other_key"
            )
        return row
    _audit(
        user_id,
        "chat.admin_change.request",
        f"admin_change:{row['id']}",
        {
            "admin_change_id": row["id"],
            "chat_session_id": session_id,
            "category": category,
            "route": route_template,
            "digest": digest,
            "initiator": initiator,
            "tool_name": tool_name,
        },
        "success",
    )
    publish_change(row)
    try:
        _record_waiting(row, now)
    except Exception:
        logger.warning("admin change %s: notification failed", row["id"], exc_info=True)
    return row


def verify_replay(
    *, change_id: str, jti: str, held: HeldRequest, now: datetime, user_id: str, session_id: str
) -> dict | None:
    try:
        repo = _changes()
        row = repo.get(change_id)
        if row is None or row.get("state") != "approved":
            return None
        if not row.get("execution_jti") or row["execution_jti"] != jti:
            return None
        if row.get("method") != held.method.upper() or row.get("path") != held.path:
            return None
        if row.get("request_digest") != request_digest(held):
            return None
        sealed = unseal_request(row)
        if sealed is None or sealed[2] != held.idempotency_key:
            return None
        if not user_id or not session_id:
            return None
        if str(row.get("user_id")) != user_id or str(row.get("chat_session_id")) != session_id:
            return None
        return repo.claim_execution(change_id, execution_jti=jti, now=now)
    except Exception:
        logger.warning("admin change %s: replay verification failed", change_id, exc_info=True)
        return None


async def wait_for_change(change_id: str, deadline: float) -> None:
    loop = asyncio.get_running_loop()
    wake = asyncio.Event()

    def _on_message(_message: str) -> None:
        loop.call_soon_threadsafe(wake.set)

    unsubscribe = None
    try:
        from app.coordination.factory import coordination

        unsubscribe = coordination().subscribe(change_channel(change_id), _on_message)
    except Exception:
        logger.warning("admin change %s: could not subscribe; polling only", change_id, exc_info=True)
    try:
        while True:
            wake.clear()
            row = await asyncio.to_thread(_changes().get, change_id)
            if row is None or effective_state(row, _now()) not in ("pending", "approved"):
                return
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            try:
                await asyncio.wait_for(wake.wait(), timeout=min(1.0, remaining))
            except TimeoutError:
                pass
    finally:
        if unsubscribe is not None:
            unsubscribe()
