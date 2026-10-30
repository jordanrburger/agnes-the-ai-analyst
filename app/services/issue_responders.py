from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from src.issue_responders import active_rubric, live_targets, responds_to
from src.issue_triage import (
    REFUSED_DECLINED,
    REFUSED_RESTRICTED,
    REFUSED_TRACKER_UNAVAILABLE,
    Responder,
    Rubric,
    default_responder,
    resolve_responder,
)
from src.models.issue_triage import DEFAULT_RESPONDER_ID

logger = logging.getLogger(__name__)

KIND = "issue_responder"
TARGET_TYPE = "issue_report"
RESOLVED = "Resolved"
MOVED_ON = "Assigned to another responder"
SWITCHED_OFF = "Responder queues are off"


def event_key(issue_id: str, version: int) -> str:
    return f"{KIND}:{issue_id}:{version}"


def responder_ref(responder: Responder) -> dict[str, str]:
    return {"id": responder.id, "name": responder.name, "kind": responder.kind}


def tracker_refusal(row: Mapping[str, Any]) -> str | None:
    from app import support_config
    from src.issue_privacy import withheld_from_sinks

    if withheld_from_sinks(row):
        return REFUSED_RESTRICTED
    from src.repositories import issue_triage_repo

    if issue_triage_repo().has_released(str(row["id"])):
        return REFUSED_DECLINED
    cutover = support_config.cutover_at()
    if not support_config.outbound_can_reach_tracker() or cutover is None or row["created_at"] < cutover:
        return REFUSED_TRACKER_UNAVAILABLE
    return None


def reassign_choices(rubric: Rubric, row: Mapping[str, Any], current_id: str | None) -> list[Responder]:
    tracker_ok = tracker_refusal(row) is None
    return [r for r in live_targets(rubric) if r.id != current_id and (r.kind != "support_tracker" or tracker_ok)]


def _name_of(rubric: Rubric, responder_id: str | None) -> str | None:
    if responder_id is None:
        return None
    if responder_id == DEFAULT_RESPONDER_ID:
        return default_responder(rubric).name
    named = rubric.responder(responder_id)
    return named.name if named else responder_id


def _emails(user_ids: set[str]) -> dict[str, str]:
    if not user_ids:
        return {}
    from src.repositories import users_repo

    return {uid: email for uid, email in users_repo().get_by_ids(sorted(user_ids)).items() if email}


def staff_view(row: Mapping[str, Any], user: Any, *, is_admin: bool) -> dict[str, Any] | None:
    rubric = active_rubric()
    if rubric is None:
        return None
    from src.repositories import issue_triage_repo

    repo = issue_triage_repo()
    triage = repo.get(str(row["id"]))
    if triage is None or not (is_admin or responds_to(user, triage, rubric)):
        return None
    moves = repo.list_moves(str(row["id"]))
    actors = _emails({str(m["actor_id"]) for m in moves if m.get("actor_id")})
    responder = resolve_responder(rubric, triage["responder_id"]) if triage.get("responder_id") else None
    return {
        "state": triage["state"],
        "version": int(triage["version"]),
        "responder": responder_ref(responder) if responder else None,
        "moves": [
            {
                "move": m["move"],
                "from_name": _name_of(rubric, m.get("from_responder_id")),
                "to_name": _name_of(rubric, m["to_responder_id"]),
                "to_kind": m["to_responder_kind"],
                "confidence": m.get("confidence"),
                "reason": m.get("reason"),
                "actor": actors.get(str(m.get("actor_id"))),
                "created_at": m["created_at"],
            }
            for m in moves
        ],
        "reassign_to": [responder_ref(r) for r in reassign_choices(rubric, row, triage.get("responder_id"))],
    }


def _admin_ids() -> set[str]:
    from app.auth.access import _get_group_id_by_name
    from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_SUPER_ADMIN_GROUP
    from src.repositories import user_group_members_repo

    members = user_group_members_repo()
    ids: set[str] = set()
    for name in (SYSTEM_ADMIN_GROUP, SYSTEM_SUPER_ADMIN_GROUP):
        group_id = _get_group_id_by_name(name)
        if group_id:
            ids.update(str(m["id"]) for m in members.list_members_for_group(str(group_id)))
    return ids


def _members_who_see(group_id: str | None, row: Mapping[str, Any]) -> list[str]:
    if not group_id:
        return []
    from app.auth.super_admin import holds_right
    from app.resource_types import ResourceType
    from src.issue_privacy import issue_right
    from src.repositories import user_group_members_repo
    from src.service_accounts import is_person

    right = issue_right(row)
    admins = _admin_ids()
    out: list[str] = []
    for member in user_group_members_repo().list_members_for_group(group_id):
        member_id = str(member["id"])
        if member.get("active") is False or not is_person(member) or member_id in admins:
            continue
        if right is not None and not holds_right(member_id, ResourceType(right)):
            continue
        out.append(member_id)
    return out


def _payload(row: Mapping[str, Any], responder: Responder, version: int) -> dict[str, Any]:
    return {
        "kind": KIND,
        "event_key": event_key(str(row["id"]), version),
        "title": f"Report #{row['number']} is assigned to {responder.name}"[:200],
        "body": "Reply to it, resolve it, or reassign it.",
        "url": f"/me/issues?scope=assigned&report={row['id']}",
        "target_type": TARGET_TYPE,
        "target_id": str(row["id"]),
    }


def close_items(issue_id: str, resolution: str) -> None:
    from app.notifications import resolve_target_notifications

    resolve_target_notifications(KIND, TARGET_TYPE, issue_id, resolution)


def reconcile_items() -> None:
    from app.notifications import resolve_target_notifications

    if active_rubric() is None:
        resolve_target_notifications(KIND, TARGET_TYPE, None, SWITCHED_OFF)
        return
    from src.repositories import issue_triage_repo

    issue_triage_repo().reopen_items_closed_while_off(kind=KIND, resolution=SWITCHED_OFF)


def announce_assignment(row: Mapping[str, Any], responder: Responder, version: int) -> None:
    try:
        close_items(str(row["id"]), MOVED_ON)
        if responder.kind != "group" or active_rubric() is None:
            return
        from app.notifications import publish_notification

        payload = _payload(row, responder, version)
        for member_id in _members_who_see(responder.group_id, row):
            publish_notification(member_id, payload)
    except Exception:
        logger.warning("issue %s: could not tell its responder group it was assigned", row.get("id"), exc_info=True)
