from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from src.models.issue_triage import DEFAULT_RESPONDER_ID, RESPONDER_KINDS

SWITCH = "issue_triage"
RESPONDER_ID_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,63}\Z")
MAX_RESPONDERS = 50
MAX_NAME_CHARS = 120
MAX_DESCRIPTION_CHARS = 2000
DEFAULT_RESPONDER_NAME = "Coordinators"

REASON_WITHHELD = "withheld from outside services"
REASON_NO_CLASSIFIER = "no classifier: the default responder"
REASON_CLASSIFIER_FAILED = "triage failed"
REASON_RESPONDER_GONE = "the chosen responder is gone"

NOT_HELD_FROM_TRACKER_SQL = (
    "NOT EXISTS (SELECT 1 FROM issue_triage t WHERE t.issue_id = r.id "
    "AND t.responder_kind IS DISTINCT FROM 'support_tracker')"
)


@dataclass(frozen=True)
class Responder:
    id: str
    name: str
    description: str
    kind: str
    group_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Rubric:
    responders: tuple[Responder, ...] = ()
    coordinators_group_id: str | None = None
    enabled: bool = False
    enabled_at: datetime | None = None

    def responder(self, responder_id: str) -> Responder | None:
        return next((r for r in self.responders if r.id == responder_id), None)


@dataclass(frozen=True)
class Decision:
    responder_id: str
    confidence: float | None
    reason: str


@dataclass(frozen=True)
class InitialTriage:
    state: str
    responder: Responder | None = None
    reason: str | None = None


class RubricError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def triage_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _text(raw: Mapping[str, Any], key: str, limit: int, *, where: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RubricError("invalid_rubric", f"{where}: `{key}` is required")
    if len(value) > limit:
        raise RubricError("invalid_rubric", f"{where}: `{key}` is longer than {limit} characters")
    return value.strip()


def parse_responders(raw: Any) -> tuple[Responder, ...]:
    if not isinstance(raw, list):
        raise RubricError("invalid_rubric", "`responders` must be a list")
    if len(raw) > MAX_RESPONDERS:
        raise RubricError("invalid_rubric", f"a rubric holds at most {MAX_RESPONDERS} responders")
    out: list[Responder] = []
    for position, item in enumerate(raw, start=1):
        where = f"responder {position}"
        if not isinstance(item, Mapping):
            raise RubricError("invalid_rubric", f"{where} must be an object")
        responder_id = item.get("id")
        if not isinstance(responder_id, str) or not RESPONDER_ID_RE.match(responder_id):
            raise RubricError(
                "invalid_rubric", f"{where}: `id` must be lowercase letters, digits, `-` or `_`, at most 64"
            )
        if responder_id == DEFAULT_RESPONDER_ID:
            raise RubricError("invalid_rubric", f"{where}: `{DEFAULT_RESPONDER_ID}` names the default responder")
        if any(r.id == responder_id for r in out):
            raise RubricError("invalid_rubric", f"{where}: `{responder_id}` is used twice")
        kind = item.get("kind")
        if kind not in RESPONDER_KINDS:
            raise RubricError("invalid_rubric", f"{where}: `kind` must be one of {', '.join(RESPONDER_KINDS)}")
        group_id = item.get("group_id")
        if kind == "group" and (not isinstance(group_id, str) or not group_id):
            raise RubricError("invalid_rubric", f"{where}: a group responder needs `group_id`")
        if kind == "support_tracker":
            if group_id is not None:
                raise RubricError("invalid_rubric", f"{where}: the support tracker takes no `group_id`")
            if any(r.kind == "support_tracker" for r in out):
                raise RubricError("invalid_rubric", f"{where}: a rubric names the support tracker once")
        out.append(
            Responder(
                id=responder_id,
                name=_text(item, "name", MAX_NAME_CHARS, where=where),
                description=_text(item, "description", MAX_DESCRIPTION_CHARS, where=where),
                kind=kind,
                group_id=group_id if kind == "group" else None,
            )
        )
    return tuple(out)


def rubric_from_row(row: Mapping[str, Any] | None) -> Rubric:
    if row is None:
        return Rubric()
    return Rubric(
        responders=parse_responders(row.get("responders") or []),
        coordinators_group_id=row.get("coordinators_group_id"),
        enabled=bool(row.get("enabled")),
        enabled_at=row.get("enabled_at"),
    )


def load_rubric() -> Rubric:
    from src.repositories import issue_triage_repo

    return rubric_from_row(issue_triage_repo().get_rubric())


def _group(group_id: str | None) -> dict[str, Any] | None:
    if not group_id:
        return None
    from src.repositories import user_groups_repo

    return user_groups_repo().get(group_id)


def _admin_group_id() -> str | None:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_groups_repo

    admin = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    return str(admin["id"]) if admin else None


def default_group_id(rubric: Rubric) -> str | None:
    if _group(rubric.coordinators_group_id) is not None:
        return rubric.coordinators_group_id
    return _admin_group_id()


def default_responder(rubric: Rubric) -> Responder:
    return Responder(
        id=DEFAULT_RESPONDER_ID,
        name=DEFAULT_RESPONDER_NAME,
        description="Reports nobody else takes.",
        kind="group",
        group_id=default_group_id(rubric),
    )


def resolve_responder(rubric: Rubric, responder_id: str | None) -> Responder:
    responder = rubric.responder(responder_id) if responder_id else None
    if responder is None:
        return default_responder(rubric)
    if responder.kind == "group" and _group(responder.group_id) is None:
        return default_responder(rubric)
    return responder


def active_member_count(group_id: str | None) -> int:
    if not group_id:
        return 0
    from src.repositories import user_group_members_repo

    return len(user_group_members_repo().list_active_member_ids_by_group([group_id]).get(group_id, []))


def validate_rubric(raw: Mapping[str, Any]) -> tuple[tuple[Responder, ...], str | None]:
    responders = parse_responders(raw.get("responders", []))
    coordinators = raw.get("coordinators_group_id")
    if coordinators is not None and (not isinstance(coordinators, str) or not coordinators):
        raise RubricError("invalid_rubric", "`coordinators_group_id` must be a group id or null")
    for responder in responders:
        if responder.kind == "group" and _group(responder.group_id) is None:
            raise RubricError("unknown_group", f"responder `{responder.id}`: no group {responder.group_id}")
    if coordinators is not None and _group(coordinators) is None:
        raise RubricError("unknown_group", f"coordinators: no group {coordinators}")
    staffed = coordinators if coordinators is not None else _admin_group_id()
    if active_member_count(staffed) == 0:
        raise RubricError(
            "coordinators_empty",
            "the coordinators group has no active members, so reports nobody else takes would reach nobody",
        )
    return responders, coordinators


def gate_holds_unassigned(created_at: datetime, rubric: Rubric) -> bool:
    if not (rubric.enabled and rubric.enabled_at is not None and triage_on()):
        return False
    return created_at >= rubric.enabled_at


def held_from_tracker(row: Mapping[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend, issue_triage_repo

    try:
        repo = issue_triage_repo()
    except RequiresPostgresBackend:
        return False
    triage = repo.get(str(row["id"]))
    if triage is not None:
        return triage.get("responder_kind") != "support_tracker"
    if row.get("status") == "resolved" or not gate_holds_unassigned(row["created_at"], load_rubric()):
        return False
    repo.ensure_waiting(str(row["id"]))
    return True


def initial_triage(*, source_surface: str, page_url: str | None) -> InitialTriage | None:
    if not triage_on():
        return None
    rubric = load_rubric()
    if not rubric.enabled:
        return None
    from src.issue_privacy import withheld_from_sinks

    if withheld_from_sinks({"source_surface": source_surface, "page_url": page_url}):
        return InitialTriage(state="skipped", responder=default_responder(rubric), reason=REASON_WITHHELD)
    return InitialTriage(state="waiting")


def classify(report: Mapping[str, Any], rubric: Rubric) -> Decision:
    return Decision(responder_id=DEFAULT_RESPONDER_ID, confidence=None, reason=REASON_NO_CLASSIFIER)
