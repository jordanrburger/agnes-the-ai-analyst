from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.corporate_memory.delivery import AUDIENCE_ALL, GROUP_PREFIX
from src.grant_scopes import EVERYONE

SHARED_WITH_EVERYONE = "everyone"
SHARED_WITH_GROUPS = "groups"
SHARED_WITH_ADMINS_ONLY = "admins_only"
MEMORY_DOMAIN_RESOURCE_TYPE = "memory_domain"


@dataclass(frozen=True)
class SharedWith:
    kind: str
    groups: tuple[str, ...] = ()
    unshared_domains: tuple[str, ...] = ()
    narrowed_by: tuple[str, ...] = ()
    group_ids: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "groups": list(self.groups),
            "unshared_domains": list(self.unshared_domains),
            "narrowed_by": list(self.narrowed_by),
        }


def _audience_group(audience: str) -> str | None:
    if audience == AUDIENCE_ALL:
        return None
    if audience.startswith(GROUP_PREFIX) and audience[len(GROUP_PREFIX) :]:
        return audience[len(GROUP_PREFIX) :]
    return ""


def _label(group: Mapping[str, Any] | str) -> str:
    from app.auth.group_sources import group_labels

    return group_labels.group_label(group)


class DomainSharing:
    def __init__(self, grants: Iterable[Mapping[str, Any]], group_names: Mapping[str, str] | None = None) -> None:
        self._groups: dict[str, set[str]] = {}
        self._everyone: set[str] = set()
        self._names: dict[str, str] = dict(group_names or {})
        for grant in grants:
            if grant.get("resource_type") != MEMORY_DOMAIN_RESOURCE_TYPE:
                continue
            domain_id = str(grant.get("resource_id") or "")
            if grant.get("scope") == EVERYONE:
                self._everyone.add(domain_id)
            else:
                group = str(grant.get("group_id") or "")
                if group:
                    self._groups.setdefault(domain_id, set()).add(group)
                    if grant.get("group_name") and group not in self._names:
                        self._names[group] = _label(grant["group_name"])

    @classmethod
    def load(cls) -> DomainSharing:
        from src.repositories import resource_grants_repo, user_groups_repo

        return cls(
            resource_grants_repo().list_all(resource_type=MEMORY_DOMAIN_RESOURCE_TYPE),
            {g["id"]: _label(g) for g in user_groups_repo().list_all()},
        )

    def shared_with_everyone(self, domain_id: str) -> bool:
        return domain_id in self._everyone

    def domain_groups(self, domain_id: str) -> tuple[str, ...]:
        return tuple(sorted(self._groups.get(domain_id, set())))

    def domain_group_names(self, domain_id: str) -> tuple[str, ...]:
        return self._named(self.domain_groups(domain_id))

    def _named(self, group_ids: Iterable[str]) -> tuple[str, ...]:
        return tuple(sorted(self._names.get(g, g) for g in group_ids))

    def describe(self, audience: str, domain_ids: Sequence[str] | None) -> SharedWith:
        group = _audience_group(str(audience or AUDIENCE_ALL))
        if group == "":
            return SharedWith(SHARED_WITH_ADMINS_ONLY)
        domains = [str(d) for d in domain_ids or []]
        if not domains:
            return (
                SharedWith(SHARED_WITH_GROUPS, self._named([group]), group_ids=(group,))
                if group
                else SharedWith(SHARED_WITH_EVERYONE)
            )
        everyone = any(d in self._everyone for d in domains)
        granted: set[str] = set()
        for d in domains:
            granted |= self._groups.get(d, set())
        unshared = tuple(d for d in domains if d not in self._everyone and not self._groups.get(d))
        if group is None:
            if everyone:
                return SharedWith(SHARED_WITH_EVERYONE, unshared_domains=unshared)
            if not granted:
                return SharedWith(SHARED_WITH_ADMINS_ONLY, unshared_domains=unshared)
            return SharedWith(SHARED_WITH_GROUPS, self._named(granted), unshared, group_ids=tuple(sorted(granted)))
        if everyone or group in granted:
            return SharedWith(SHARED_WITH_GROUPS, self._named([group]), unshared, group_ids=(group,))
        if not granted:
            return SharedWith(SHARED_WITH_ADMINS_ONLY, unshared_domains=unshared)
        return SharedWith(SHARED_WITH_GROUPS, self._named([group]), unshared, tuple(domains), (group,))
