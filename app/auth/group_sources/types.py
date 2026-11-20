from __future__ import annotations

from dataclasses import dataclass

from src.directory.sync import ListedUser, ListingError


@dataclass(frozen=True)
class ExternalGroup:
    key: str
    label: str


@dataclass(frozen=True)
class Groups:
    groups: tuple[ExternalGroup, ...]
    person: ListedUser | None = None
    person_error: ListingError | None = None
    person_age: float = 0.0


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
