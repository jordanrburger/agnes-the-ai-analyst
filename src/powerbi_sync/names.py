from __future__ import annotations

import re
from dataclasses import dataclass

SYNC_CREATOR = "system:powerbi-sync"
PREFIX = "pbi:"
ALL_ROWS_SUFFIX = ":all"
MAX_ROLE_LENGTH = 200

_GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class ReservedGroupName(Exception):
    def __init__(self, name: str):
        self.name = name
        super().__init__(f"the group name {name!r} is reserved for groups the Power BI sync manages")


class InvalidSyncGroupName(ValueError):
    def __init__(self, name: str):
        self.name = name
        super().__init__(
            f"{name!r} is not a Power BI sync group name: use pbi:<model GUID>, "
            "pbi:<model GUID>::all or pbi:<model GUID>:<role>"
        )


@dataclass(frozen=True)
class SyncGroupName:
    name: str
    model_id: str
    kind: str
    role: str | None


def is_reserved(name: str | None) -> bool:
    return str(name or "").lower().startswith(PREFIX)


def refuse_reserved(name: str | None, created_by: str | None) -> None:
    if is_reserved(name) and created_by != SYNC_CREATOR:
        raise ReservedGroupName(str(name))


def parse_sync_group_name(name: str) -> SyncGroupName:
    if not name.startswith(PREFIX):
        raise InvalidSyncGroupName(name)
    model_id, sep, rest = name[len(PREFIX) :].partition(":")
    if not _GUID_RE.match(model_id):
        raise InvalidSyncGroupName(name)
    if not sep:
        return SyncGroupName(name, model_id, "model", None)
    if rest == ALL_ROWS_SUFFIX:
        return SyncGroupName(name, model_id, "all_rows", None)
    if not rest or rest.startswith(":") or len(rest) > MAX_ROLE_LENGTH or _CONTROL_RE.search(rest):
        raise InvalidSyncGroupName(name)
    return SyncGroupName(name, model_id, "role", rest)
