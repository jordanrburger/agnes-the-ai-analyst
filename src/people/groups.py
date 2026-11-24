from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from src.people.text import fold, matches_all, terms
from src.repositories import directory_repo, user_group_members_repo, user_groups_repo, users_repo
from src.user_identity import normalize_email

MEMBERS_PAGE = 100
MEMBERS_MAX = 2000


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


def group_origin(group: Mapping[str, Any], units: Mapping[str, Any] | None = None) -> str:
    from app.api.access import _derive_origin
    from app.auth.group_sources.group_labels import ENTRA_ADDED_BY, OKTA_ADDED_BY
    from app.auth.keboola_provisioning import MEMBERSHIP_ADDED_BY

    if units is not None and str(group.get("id")) in units:
        return "directory"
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
    units: Mapping[str, Any] = field(default_factory=dict)

    def unit_fields(self, group_id: str) -> dict[str, Any]:
        unit = self.units.get(group_id)
        return {
            "unit_path": list(unit["unit_path"]) if unit else None,
            "include_below": bool(unit["include_below"]) if unit else None,
        }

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
    from src.directory.unit_groups import definitions

    return GroupRules(
        groups=groups, excluded=frozenset(excluded), unlisted=unlisted, viewer=viewer, units=definitions()
    )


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
                "origin": group_origin(group, rules.units),
                "unlisted": gid in rules.unlisted,
                **rules.unit_fields(gid),
            }
        )
    return sorted(out, key=lambda g: (fold(g["label"]), g["id"]))


def _row(group: Mapping[str, Any], rules: GroupRules, member_count: int) -> dict[str, Any]:
    gid = str(group["id"])
    return {
        "id": gid,
        "name": str(group.get("name") or ""),
        "label": group_label(group),
        "origin": group_origin(group, rules.units),
        "description": group_description(group),
        "member_count": member_count,
        "unlisted": gid in rules.unlisted and rules.viewer.admin,
        **rules.unit_fields(gid),
    }


def _eligible_members(group_ids: list[str], rules: GroupRules) -> dict[str, list[dict[str, Any]]]:
    from app.auth.super_admin import list_super_admin_members, listed_super_admin_accounts
    from src.db import SYSTEM_SUPER_ADMIN_GROUP
    from src.people.hidden import hidden_people, is_hidden
    from src.people.search import active_people

    raw = {g: set(ids) for g, ids in user_group_members_repo().list_active_member_ids_by_group(group_ids).items()}
    for gid in group_ids:
        group = rules.groups[gid]
        if group.get("is_system") and group.get("name") == SYSTEM_SUPER_ADMIN_GROUP:
            raw[gid] = {str(m["id"]) for m in list_super_admin_members()} | {
                str(a["id"]) for a in listed_super_admin_accounts()
            }
    hidden = hidden_people()
    accounts = {
        str(u["id"]): u for u in active_people() if not is_hidden({"email": u.get("email"), "user_id": u["id"]}, hidden)
    }
    return {gid: [accounts[uid] for uid in sorted(raw.get(gid, ())) if uid in accounts] for gid in group_ids}


def list_groups(viewer: GroupViewer, *, q: str, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
    rules = group_rules(viewer)
    wanted = terms(q)
    matched = []
    for gid, group in rules.groups.items():
        if not rules.shown(gid):
            continue
        label = group_label(group)
        description = group_description(group)
        if matches_all(f"{label} {group.get('name') or ''} {description or ''}", wanted):
            matched.append((fold(label), gid))
    matched.sort()
    page = [gid for _, gid in matched[offset : offset + limit]]
    members = _eligible_members(page, rules)
    return [_row(rules.groups[gid], rules, len(members[gid])) for gid in page], len(matched)


def _member_rows(accounts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from src.directory.names import display_name

    emails = sorted({e for e in (normalize_email(a.get("email")) for a in accounts) if e})
    attributes = directory_repo().attributes_by_email(emails)
    rows = []
    for account in accounts:
        email = normalize_email(account.get("email"))
        if not email:
            continue
        attrs = attributes.get(email)
        rows.append(
            {
                "email": email,
                "user_id": account["id"],
                "name": display_name(account.get("name"), (attrs or {}).get("name")),
                "in_directory": attrs is not None,
                "title": (attrs or {}).get("title"),
                "unit": (attrs or {}).get("unit"),
                "unit_path": (attrs or {}).get("unit_path"),
                "_account": account,
            }
        )
    return sorted(rows, key=lambda r: (fold(r["name"] or r["email"]), r["email"]))


def group_page(
    group_id: str, viewer: GroupViewer, *, q: str, limit: int, offset: int
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    from src.people.status import not_reported_by_email, status_fields
    from src.people.tree import photo_possible

    rules = group_rules(viewer)
    if not rules.shown(group_id):
        raise PeopleGroupNotFound(group_id)
    accounts = _eligible_members([group_id], rules)[group_id]
    row = _row(rules.groups[group_id], rules, len(accounts))
    wanted = terms(q)
    members = [
        m
        for m in _member_rows(accounts)
        if matches_all(
            " ".join(
                [m["name"] or "", m["email"], m["title"] or "", " / ".join(m["unit_path"] or []) or m["unit"] or ""]
            ),
            wanted,
        )
    ]
    page = members[offset : offset + limit]
    emails = [m["email"] for m in page]
    stale = not_reported_by_email(emails)
    photos = photo_possible(emails)
    out = []
    for m in page:
        account = m.pop("_account")
        out.append({**m, **status_fields(account, stale.get(m["email"])), "has_photo": m["email"] in photos})
    return row, out, len(members)


def group_member_emails(group_id: str, viewer: GroupViewer) -> frozenset[str]:
    rules = group_rules(viewer)
    if not rules.shown(group_id):
        raise PeopleGroupNotFound(group_id)
    accounts = _eligible_members([group_id], rules)[group_id]
    return frozenset(e for e in (normalize_email(a.get("email")) for a in accounts) if e)
