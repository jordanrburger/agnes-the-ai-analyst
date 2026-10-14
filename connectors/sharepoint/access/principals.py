from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from src.models.sharepoint_access import ExclusionReason, PrincipalKind
from src.sharepoint_access.store_types import Exclusion, Principal

GRANTING_ROLES = frozenset({"read", "write", "owner"})
EVERYONE_CLAIM = "c:0(.s|true"
_ALL_USERS_CLAIM = re.compile(r"^c:0-\.f\|rolemanager\|spo-grid-all-users/(?P<tid>.+)$", re.IGNORECASE)
_TENANT_GROUP_CLAIM = re.compile(r"^c:0t\.c\|tenant\|(?P<gid>.+)$", re.IGNORECASE)
_M365_CLAIM = re.compile(r"^c:0o\.c\|federateddirectoryclaimprovider\|(?P<gid>.+?)(?P<owners>_o)?$", re.IGNORECASE)
_LOGIN_CLAIM = re.compile(r"^i:0#\.f\|membership\|", re.IGNORECASE)


@dataclass(frozen=True)
class MappedAcl:
    principals: frozenset[Principal]
    exclusions: tuple[Exclusion, ...]
    has_direct_entry: bool


def _claim_principal(login: str, tenant_id: str) -> Principal | None:
    if login == EVERYONE_CLAIM:
        return Principal(PrincipalKind.TENANT_ALL.value, tenant_id.lower())
    all_users = _ALL_USERS_CLAIM.match(login)
    if all_users:
        return Principal(PrincipalKind.TENANT_MEMBERS.value, all_users.group("tid").lower())
    m365 = _M365_CLAIM.match(login)
    if m365 and m365.group("owners"):
        return Principal(PrincipalKind.M365_GROUP_OWNERS.value, m365.group("gid").lower())
    return None


def _unmapped_site_user_kind(login: str) -> str:
    m365 = _M365_CLAIM.match(login)
    if m365 and not m365.group("owners"):
        return "siteUser:m365_members_claim"
    if _LOGIN_CLAIM.match(login):
        return "siteUser:login"
    return "siteUser:other"


def _user_id(identity: Any) -> str | None:
    user = identity.get("user") if isinstance(identity, dict) else None
    uid = user.get("id") if isinstance(user, dict) else None
    return str(uid).lower() if uid else None


def _exclusion(entry_id: str, kind: str, reason: ExclusionReason, principal: str | None = None) -> Exclusion:
    return Exclusion(permission_id=entry_id, entry_kind=kind, principal=principal, reason=reason.value)


def _link_scope(link: dict[str, Any]) -> str:
    return str(link.get("scope") or "unknown").lower()


def map_permissions(entries: list[dict[str, Any]], *, tenant_id: str, site_id: str) -> MappedAcl:
    principals: set[Principal] = set()
    exclusions: list[Exclusion] = []
    for entry in entries:
        entry_id = str(entry.get("id") or "")
        roles = {str(r).lower() for r in entry.get("roles") or []}
        grants = bool(roles & GRANTING_ROLES)
        link = entry.get("link")
        granted = entry.get("grantedToV2")

        if isinstance(link, dict):
            scope = _link_scope(link)
            identities = entry.get("grantedToIdentitiesV2") or []
            if scope in ("organization", "anonymous"):
                redeemers = sorted({uid for uid in map(_user_id, identities) if uid})
                if redeemers:
                    exclusions.append(
                        Exclusion(
                            permission_id=entry_id,
                            entry_kind=f"link:{scope}",
                            principal=None,
                            reason=ExclusionReason.REDEEMED_LINK.value,
                            link_scope=scope,
                            redeemer_ids=tuple(redeemers),
                        )
                    )
            elif scope == "users":
                if not grants:
                    exclusions.append(_exclusion(entry_id, "link:users", ExclusionReason.UNKNOWN_ROLE))
                for uid in map(_user_id, identities):
                    if uid and grants:
                        principals.add(Principal(PrincipalKind.ENTRA_USER.value, uid))
            else:
                exclusions.append(_exclusion(entry_id, f"link:{scope}", ExclusionReason.UNMAPPED_SHAPE))
            continue

        if not isinstance(granted, dict):
            exclusions.append(_exclusion(entry_id, "unknown", ExclusionReason.UNMAPPED_SHAPE))
            continue

        principal: Principal | None = None
        kind: str
        unmapped_principal: str | None = None
        user = granted.get("user")
        group = granted.get("group")
        site_group = granted.get("siteGroup")
        site_user = granted.get("siteUser")
        if isinstance(user, dict) and user.get("id"):
            kind = "user"
            principal = Principal(PrincipalKind.ENTRA_USER.value, str(user["id"]).lower())
        elif isinstance(group, dict) and group.get("id"):
            kind = "group"
            principal = Principal(PrincipalKind.ENTRA_GROUP.value, str(group["id"]).lower())
        elif isinstance(site_group, dict) and site_group.get("id") is not None:
            kind = "siteGroup"
            principal = Principal(PrincipalKind.SP_SITE_GROUP.value, f"{site_id}|{site_group['id']}")
        elif isinstance(site_user, dict):
            login = str(site_user.get("loginName") or "")
            principal = _claim_principal(login, tenant_id)
            if principal is None:
                kind = _unmapped_site_user_kind(login)
                unmapped_principal = login or None
            else:
                kind = "siteUser"
        elif set(granted) == {"application"}:
            continue
        else:
            kind = f"grantedToV2:{','.join(sorted(granted))}" if granted else "unknown"

        if principal is None:
            exclusions.append(_exclusion(entry_id, kind, ExclusionReason.UNMAPPED_SHAPE, unmapped_principal))
        elif not grants:
            exclusions.append(_exclusion(entry_id, kind, ExclusionReason.UNKNOWN_ROLE, principal.ref))
        else:
            principals.add(principal)

    return MappedAcl(
        principals=frozenset(principals),
        exclusions=tuple(exclusions),
        has_direct_entry=any("inheritedFrom" not in entry for entry in entries),
    )


def _member_principal(user: dict[str, Any], tenant_id: str) -> Principal | None:
    principal_type = user.get("PrincipalType")
    login = str(user.get("LoginName") or "")
    if principal_type == 1:
        aad = user.get("AadObjectId")
        name_id = aad.get("NameId") if isinstance(aad, dict) else None
        if name_id:
            return Principal(PrincipalKind.ENTRA_USER.value, str(name_id).lower())
        return None
    if principal_type == 4:
        tenant_group = _TENANT_GROUP_CLAIM.match(login)
        if tenant_group:
            return Principal(PrincipalKind.ENTRA_GROUP.value, tenant_group.group("gid").lower())
        m365 = _M365_CLAIM.match(login)
        if m365:
            kind = PrincipalKind.M365_GROUP_OWNERS if m365.group("owners") else PrincipalKind.ENTRA_GROUP
            return Principal(kind.value, m365.group("gid").lower())
    return _claim_principal(login, tenant_id)


def mask_login(value: str | None) -> str | None:
    if not value or "@" not in value:
        return value
    prefix, _, address = value.rpartition("|")
    local, _, domain = address.rpartition("@")
    masked = f"{local[:1]}***@{domain}" if local else address
    return f"{prefix}|{masked}" if prefix else masked


def map_site_group_members(users: list[dict[str, Any]], tenant_id: str) -> tuple[frozenset[Principal], tuple[str, ...]]:
    principals: set[Principal] = set()
    skipped: list[str] = []
    for user in users:
        principal = _member_principal(user, tenant_id)
        if principal is None:
            skipped.append(str(user.get("LoginName") or ""))
        else:
            principals.add(principal)
    return frozenset(principals), tuple(skipped)
