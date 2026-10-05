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
