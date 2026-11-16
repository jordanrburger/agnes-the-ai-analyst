from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.issue_triage import (
    Responder,
    Rubric,
    _admin_group_id,
    default_responder,
    load_rubric,
    resolve_responder,
    triage_on,
    withdraw_on,
)
from src.models.issue_triage import DEFAULT_RESPONDER_ID

SWITCH = "issue_responders"
REPLY_ITEMS_SWITCH = "issue_responder_reply_items"
MAX_REASSIGN_REASON_CHARS = 2000


@dataclass(frozen=True)
class ResponderScope:
    responder_ids: frozenset[str]
    takes_unknown: bool
    rubric_ids: frozenset[str]
    takes_tracker: bool

    def covers(self, responder_id: str | None) -> bool:
        if responder_id is None:
            return False
        if responder_id in self.responder_ids:
            return True
        return self.takes_unknown and responder_id not in self.rubric_ids


def responders_switch_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def reply_items_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(REPLY_ITEMS_SWITCH))


def active_rubric() -> Rubric | None:
    if not (responders_switch_on() and triage_on()):
        return None
    rubric = load_rubric()
    return rubric if rubric.enabled else None


def _group_ids(user: Any) -> frozenset[str]:
    from src.service_accounts import is_person

    if not isinstance(user, dict) or not user.get("id") or not is_person(user):
        return frozenset()
    from app.auth.admin_gate import is_admin_capped_subject
    from src.repositories import user_group_members_repo

    groups = frozenset(str(g) for g in user_group_members_repo().list_groups_for_user(str(user["id"])))
    return groups - {_admin_group_id()} if is_admin_capped_subject(user["id"]) else groups


def scope_for(user: Any, rubric: Rubric) -> ResponderScope | None:
    groups = _group_ids(user)
    if not groups:
        return None
    default = default_responder(rubric)
    takes_unknown = default.group_id in groups
    ids = {DEFAULT_RESPONDER_ID} if takes_unknown else set()
    for responder in rubric.responders:
        if responder.kind != "group":
            continue
        if responder.group_id in groups or (takes_unknown and not is_live(rubric, responder)):
            ids.add(responder.id)
    if not ids:
        return None
    return ResponderScope(
        responder_ids=frozenset(ids),
        takes_unknown=takes_unknown,
        rubric_ids=frozenset(r.id for r in rubric.responders) | {DEFAULT_RESPONDER_ID},
        takes_tracker=takes_unknown and withdraw_on(),
    )


def responds_to(user: Any, triage: Mapping[str, Any] | None, rubric: Rubric) -> bool:
    if triage is None or triage.get("responder_kind") not in ("group", "support_tracker"):
        return False
    scope = scope_for(user, rubric)
    if scope is None:
        return False
    if triage.get("responder_kind") == "support_tracker":
        return scope.takes_tracker
    return scope.covers(triage.get("responder_id"))


def is_live(rubric: Rubric, responder: Responder) -> bool:
    return resolve_responder(rubric, responder.id).id == responder.id


def live_targets(rubric: Rubric) -> list[Responder]:
    return [r for r in (default_responder(rubric), *rubric.responders) if is_live(rubric, r)]
