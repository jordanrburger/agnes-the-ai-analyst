from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.people.text import fold
from src.repositories import user_group_members_repo, user_groups_repo, users_repo

MEMBERS_PAGE = 100


class PeopleGroupNotFound(LookupError):
    pass


@dataclass(frozen=True)
class GroupViewer:
    admin: bool
    super_admin: bool


def viewer_of(user: Any) -> GroupViewer:
    from app.auth.access import is_admin_session
    from app.auth.super_admin import is_super_admin_session

    return GroupViewer(admin=is_admin_session(user), super_admin=is_super_admin_session(user))


def unlisted_group_keys() -> list[str]:
    from app.instance_config import get_value

    raw = get_value("people", "unlisted_groups", default=[]) or []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [str(k).strip() for k in raw if str(k).strip()]


def group_origin(group: Mapping[str, Any]) -> str:
    from app.api.access import _derive_origin
    from app.auth.group_sources.group_labels import ENTRA_ADDED_BY, OKTA_ADDED_BY
    from app.auth.keboola_provisioning import MEMBERSHIP_ADDED_BY

    name = str(group.get("name") or "")
    created_by = group.get("created_by")
    if created_by == OKTA_ADDED_BY or name.startswith("okta:"):
        return "okta"
    if created_by in {ENTRA_ADDED_BY, "system:sharepoint-acl-sync"} or name.startswith("entra:"):
        return "microsoft"
    if _derive_origin(dict(group)) == "google_sync":
        return "google"
    if created_by == MEMBERSHIP_ADDED_BY:
        return "keboola"
    return "agnes"


def group_label(group: Mapping[str, Any]) -> str:
    from app.api.access import _display_name

    return _display_name(dict(group))


def group_description(group: Mapping[str, Any]) -> str | None:
    from app.auth.group_sources import group_labels
    from app.auth.super_admin import group_display_description

    if group_origin(group) in {"okta", "microsoft"} and group_labels.directory_name(group):
        return None
    return group_display_description(dict(group))


@dataclass(frozen=True)
class GroupRules:
    groups: dict[str, dict[str, Any]]
    excluded: frozenset[str]
    unlisted: frozenset[str]
    viewer: GroupViewer

    def shown(self, group_id: str) -> bool:
        return (
            group_id in self.groups
            and group_id not in self.excluded
            and (group_id not in self.unlisted or self.viewer.admin)
        )


def group_rules(viewer: GroupViewer) -> GroupRules:
    from app.api.access import _hidden_from_viewer
    from app.auth.super_admin import protected_group_ids
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.service_accounts import OWN_GROUP_PREFIX

    rows = user_groups_repo().list_all()
    groups = {str(g["id"]): g for g in rows}
    service_ids: frozenset[str] = frozenset()
    if any(g.get("owner_id") for g in rows):
        service_ids = frozenset(str(a["id"]) for a in users_repo().list_service_accounts())
    excluded = {
        gid
        for gid, g in groups.items()
        if g.get("name") == SYSTEM_EVERYONE_GROUP
        or str(g.get("name") or "").startswith(OWN_GROUP_PREFIX)
        or str(g.get("owner_id") or "") in service_ids
        or _hidden_from_viewer(g, viewer.super_admin)
    }
    if not viewer.super_admin:
        excluded |= protected_group_ids(rows)
    keys = unlisted_group_keys()
    unlisted = frozenset(gid for gid, g in groups.items() if gid in keys or g.get("name") in keys)
    return GroupRules(groups=groups, excluded=frozenset(excluded), unlisted=unlisted, viewer=viewer)


def person_groups(card: Mapping[str, Any], viewer: GroupViewer) -> list[dict[str, Any]]:
    from app.auth.super_admin import with_listed_super_admin_membership

    user_id = card.get("user_id")
    if not user_id:
        return []
    rows = user_group_members_repo().list_groups_with_meta_for_user(user_id)
    rows = with_listed_super_admin_membership({"id": user_id, "email": card.get("email")}, rows)
    rules = group_rules(viewer)
    out: list[dict[str, Any]] = []
    for row in rows:
        gid = str(row.get("id") or row.get("group_id"))
        if not rules.shown(gid):
            continue
        group = rules.groups[gid]
        out.append(
            {
                "id": gid,
                "label": group_label(group),
                "origin": group_origin(group),
                "unlisted": gid in rules.unlisted,
            }
        )
    return sorted(out, key=lambda g: (fold(g["label"]), g["id"]))
