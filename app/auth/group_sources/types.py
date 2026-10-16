from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExternalGroup:
    key: str
    label: str


@dataclass(frozen=True)
class Groups:
    groups: tuple[ExternalGroup, ...]


@dataclass(frozen=True)
class Unavailable:
    reason: str


@dataclass(frozen=True)
class UserGone:
    conflict: bool = False


FetchResult = Groups | Unavailable | UserGone


@dataclass(frozen=True)
class AdminGroupReport:
    id: str
    name: str
    member_count: int | None
    readable: bool | None
    login_is_member: bool
    error_code: str
