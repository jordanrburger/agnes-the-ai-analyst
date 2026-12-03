from __future__ import annotations

import logging
from typing import Any, Literal, NoReturn

import duckdb
from fastapi import Depends, HTTPException, Request, status

from app.auth.access import has_explicit_grant, is_user_admin, require_admin
from app.auth.admin_gate import is_admin_capped_subject
from app.auth.dependencies import _get_db, get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES
from app.resource_types import ResourceType
from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_ADMIN_GROUP_DESCRIPTION, SYSTEM_SUPER_ADMIN_GROUP
from src.repositories import use_pg

logger = logging.getLogger(__name__)

SuperAdminStatus = Literal["off", "on", "misconfigured", "unsupported_backend"]

SUPER_ADMIN_REQUIRED = "super_admin_required"
TRANSCRIPT_ACCESS_REQUIRED = "transcript_access_required"
AUDIT_LOG_ACCESS_REQUIRED = "audit_log_access_required"
FULL_DATA_ACCESS_REQUIRED = "full_data_access_required"

INTERNAL_DATA_RIGHTS: tuple[ResourceType, ...] = (
    ResourceType.TRANSCRIPT_ACCESS,
    ResourceType.AUDIT_LOG_ACCESS,
    ResourceType.FULL_DATA_ACCESS,
)
EVIDENCE_RIGHTS: tuple[ResourceType, ...] = (ResourceType.MEMORY_DOMAIN_CURATION,)

_PROTECTED_GROUP_NAMES = frozenset(name.casefold() for name in (SYSTEM_ADMIN_GROUP, SYSTEM_SUPER_ADMIN_GROUP))
_MODE_ON_GROUP_LABELS = {SYSTEM_ADMIN_GROUP: "Content admin", SYSTEM_SUPER_ADMIN_GROUP: "Super admin"}
SUPER_ADMIN_MEMBERSHIP_SOURCE = "super_admin"
SUPER_ADMIN_GROUP_DESCRIPTION = "System: super admins"
LISTED_MEMBERSHIP_SOURCE = "instance_yaml"
CONTENT_ADMIN_GROUP_DESCRIPTION = (
    "System: admin actions and all data; transcripts and the audit log need a right from a super admin, "
    "and server configuration is read-only"
)
_SUPER_ADMIN_MEMBERSHIP_SOURCES = frozenset({SUPER_ADMIN_MEMBERSHIP_SOURCE, "system_seed", "cli_break_glass"})
_CHOSEN_MEMBERSHIP_SOURCES = frozenset({"admin", SUPER_ADMIN_MEMBERSHIP_SOURCE, "cli_break_glass"})
_refusals_logged: set[str] = set()


def access_settings() -> dict:
    from app.instance_config import get_value

    settings = get_value("access", default={}) or {}
    return settings if isinstance(settings, dict) else {}


def listed_super_admin_emails() -> frozenset[str]:
    raw = access_settings().get("super_admins")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return frozenset()
    return frozenset(email.strip().lower() for email in raw if isinstance(email, str) and email.strip())


def _switch_on() -> bool:
    from app.instance_config import coerce_flag_value

    return coerce_flag_value(access_settings().get("super_admin_enabled"), False)


def _not_applied(reason: SuperAdminStatus) -> SuperAdminStatus:
    if reason not in _refusals_logged:
        _refusals_logged.add(reason)
        logger.error("super admin mode is switched on but not applied (%s); every check behaves as off", reason)
    return reason


def super_admin_status() -> SuperAdminStatus:
    if not _switch_on():
        return "off"
    if not use_pg():
        return _not_applied("unsupported_backend")
    if not listed_super_admin_emails():
        return _not_applied("misconfigured")
    return "on"


def super_admin_mode() -> bool:
    return super_admin_status() == "on"


def _is_narrowed(user_id: str) -> bool:
    from app.auth.admin_gate import is_admin_closed_subject
    from app.auth.view_as import is_narrowed_subject

    return is_narrowed_subject(user_id) or is_admin_closed_subject(user_id)


def _user_row(user_id: str) -> dict | None:
    from src import refresh_auth_cache
    from src.repositories import users_repo
    from src.request_memo import memoized

    repo = users_repo()
    return memoized(
        ("user_row", user_id), lambda: refresh_auth_cache.user_row(repo, user_id), tables=("users",), on=repo
    )


def _is_scheduler(row: dict) -> bool:
    from app.auth.scheduler_token import SCHEDULER_USER_EMAIL
    from src.service_accounts import SYSTEM_IDENTITY_KIND

    if (row.get("email") or "").strip().lower() != SCHEDULER_USER_EMAIL:
        return False
    return row.get("kind", SYSTEM_IDENTITY_KIND) == SYSTEM_IDENTITY_KIND


def _super_admin_group_id() -> str | None:
    from src import refresh_auth_cache
    from src.repositories import user_groups_repo
    from src.request_memo import memoized

    repo = user_groups_repo()
    row = memoized(
        ("group_by_name", SYSTEM_SUPER_ADMIN_GROUP),
        lambda: refresh_auth_cache.group_by_name(repo, SYSTEM_SUPER_ADMIN_GROUP),
        tables=("user_group",),
        on=repo,
    )
    return row["id"] if row and row.get("is_system") else None


def _is_super_admin_member(user_id: str) -> bool:
    group_id = _super_admin_group_id()
    if group_id is None:
        return False
    from src import refresh_auth_cache
    from src.repositories import user_group_members_repo
    from src.request_memo import memoized

    members = user_group_members_repo()
    memberships = memoized(
        ("group_meta", user_id),
        lambda: refresh_auth_cache.group_meta(members, user_id),
        tables=("user_group",),
        on=members,
    )
    return any(row["id"] == group_id and row.get("source") in _SUPER_ADMIN_MEMBERSHIP_SOURCES for row in memberships)


def _holds_super_admin(user_id: str) -> bool:
    if is_admin_capped_subject(user_id):
        return False
    row = _user_row(user_id)
    if not row:
        return False
    if (row.get("email") or "").strip().lower() in listed_super_admin_emails():
        return True
    return _is_scheduler(row) or _is_super_admin_member(user_id)


def is_super_admin_in_mode(user_id: str) -> bool:
    return super_admin_mode() and _holds_super_admin(user_id)


def _holds_right_by_grant(user_id: str, right: ResourceType, conn: Any) -> bool:
    return has_explicit_grant(user_id, right.value, right.value, conn=conn)


def is_super_admin(user_id: str, conn: Any = None) -> bool:
    if not super_admin_mode():
        return is_user_admin(user_id, conn)
    if _is_narrowed(user_id):
        return False
    return _holds_super_admin(user_id)


def holds_right(user_id: str, right: ResourceType, conn: Any = None) -> bool:
    if not super_admin_mode():
        return is_user_admin(user_id, conn)
    if _is_narrowed(user_id):
        return False
    return _holds_super_admin(user_id) or _holds_right_by_grant(user_id, right, conn)


def can_read_transcripts(user_id: str, conn: Any = None) -> bool:
    return holds_right(user_id, ResourceType.TRANSCRIPT_ACCESS, conn)


def can_read_audit_log(user_id: str, conn: Any = None) -> bool:
    return holds_right(user_id, ResourceType.AUDIT_LOG_ACCESS, conn)


def holds_full_data_access(user_id: str, conn: Any = None) -> bool:
    if not super_admin_mode():
        return True
    if _is_narrowed(user_id):
        return False
    return _holds_full_data_grant(user_id)


def _holds_full_data_grant(user_id: str) -> bool:
    from src.repositories import resource_grants_repo, user_group_members_repo
    from src.request_memo import memoized

    members = user_group_members_repo()
    memberships = memoized(
        ("group_meta", user_id),
        lambda: members.list_groups_with_meta_for_user(user_id),
        tables=("user_group",),
        on=members,
    )
    group_ids = [row["id"] for row in memberships if row.get("source") in _CHOSEN_MEMBERSHIP_SOURCES]
    if not group_ids:
        return False
    right = ResourceType.FULL_DATA_ACCESS.value
    return resource_grants_repo().has_grant(group_ids, right, right, include_everyone=False)


def is_protected_account(user_id: str, conn: Any = None) -> bool:
    if not super_admin_mode():
        return False
    if _holds_super_admin(user_id):
        return True
    return any(_holds_right_by_grant(user_id, right, conn) for right in INTERNAL_DATA_RIGHTS)


def is_protected_group(group: dict, conn: Any = None) -> bool:
    if not super_admin_mode():
        return False
    if str(group.get("name") or "").casefold() in _PROTECTED_GROUP_NAMES:
        return True
    group_id = group.get("id")
    if not group_id:
        return False
    from src.repositories import resource_grants_repo

    grants = resource_grants_repo()
    if any(
        grants.has_grant([group_id], right.value, right.value, include_everyone=False) for right in INTERNAL_DATA_RIGHTS
    ):
        return True
    return any(grants.list_all(resource_type=right.value, group_id=group_id) for right in EVIDENCE_RIGHTS)


def group_display_name(group: dict) -> str:
    name = str(group.get("name") or "")
    if group.get("is_system") and super_admin_mode():
        return _MODE_ON_GROUP_LABELS.get(name, name)
    return name


def group_display_description(group: dict) -> str | None:
    description = group.get("description")
    if (
        group.get("is_system")
        and group.get("name") == SYSTEM_ADMIN_GROUP
        and description == SYSTEM_ADMIN_GROUP_DESCRIPTION
        and super_admin_mode()
    ):
        return CONTENT_ADMIN_GROUP_DESCRIPTION
    return description


def _is_restricted(user: Any) -> bool:
    return isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or bool(user.get("admin_gate_closed"))


def _refuse(detail: str) -> NoReturn:
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


SUPER_ADMINS_HINT = "Run `agnes super-admins`, or GET /api/me/super-admins, to see who the super admins are."


def super_admin_refusal(message: str, **extra: Any) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"error": SUPER_ADMIN_REQUIRED, **extra, "message": message, "hint": SUPER_ADMINS_HINT},
    )


def _require_right(user: Any, conn: Any, right: ResourceType, detail: str) -> Any:
    if not super_admin_mode():
        return require_admin(user, conn)
    if _is_restricted(user) or not holds_right(user["id"], right, conn):
        _refuse(detail)
    return user


def require_super_admin(
    user=Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    if not super_admin_mode():
        return require_admin(user, conn)
    if _is_restricted(user) or not is_super_admin(user["id"], conn):
        _refuse(SUPER_ADMIN_REQUIRED)
    from app.auth.elevation import elevation_paused

    if elevation_paused():
        _refuse("admin_elevation_paused")
    return user


def require_super_admin_not_agent_token(request: Request, user=Depends(require_super_admin)):
    from app.auth.dependencies import refuse_agent_surface_credential

    refuse_agent_surface_credential(request)
    return user


def require_transcript_access(
    user=Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    return _require_right(user, conn, ResourceType.TRANSCRIPT_ACCESS, TRANSCRIPT_ACCESS_REQUIRED)


def require_service_transcript_access(
    user=Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    if super_admin_mode() and (_is_restricted(user) or not holds_right(user["id"], ResourceType.TRANSCRIPT_ACCESS, conn)):
        _refuse(TRANSCRIPT_ACCESS_REQUIRED)
    return user


def require_audit_log_access(
    user=Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    return _require_right(user, conn, ResourceType.AUDIT_LOG_ACCESS, AUDIT_LOG_ACCESS_REQUIRED)


def audit_viewer_id(user: dict) -> str:
    from src.source_access.principal import is_view_as

    return "" if is_view_as(user) else str(user["id"])


SUPER_ADMIN_GATES: tuple = (require_super_admin, require_transcript_access, require_audit_log_access)


def _actor_is_super_admin(actor: Any, conn: Any) -> bool:
    return not _is_restricted(actor) and is_super_admin(actor["id"], conn)


def guard_protected_group(group: dict, actor: dict, conn: Any = None) -> None:
    if is_protected_group(group, conn) and not _actor_is_super_admin(actor, conn):
        _refuse(SUPER_ADMIN_REQUIRED)


def guard_protected_account(target_user_id: str, actor: dict, conn: Any = None) -> None:
    if is_protected_account(target_user_id, conn) and not _actor_is_super_admin(actor, conn):
        _refuse(SUPER_ADMIN_REQUIRED)


def owner_is_deactivated(user_id: str) -> bool:
    from src.repositories import users_repo

    row = users_repo().get_by_id(str(user_id)) if user_id else None
    return bool(row) and row.get("active") is False


def guard_ownership_transfer(actor: dict, locked_owner_id: str, conn: Any = None) -> None:
    guard_protected_account(locked_owner_id, actor, conn)
    if admin_reaches_private_content(actor, conn) or owner_is_deactivated(locked_owner_id):
        return
    raise super_admin_refusal(
        "With super admin mode on, only a super admin hands over an artifact of a person who is still active; "
        "a content admin hands over a deactivated person's artifacts."
    )


def guard_listed_email(email: str, actor: dict, conn: Any = None) -> None:
    listed = listed_super_admin_emails()
    if (email or "").strip().lower() not in listed:
        return
    if super_admin_mode():
        if _actor_is_super_admin(actor, conn):
            return
    elif not _is_restricted(actor) and str(actor.get("email") or "").strip().lower() in listed:
        return
    _refuse(SUPER_ADMIN_REQUIRED)


PROTECTED_RIGHTS: frozenset[str] = frozenset(right.value for right in (*INTERNAL_DATA_RIGHTS, *EVIDENCE_RIGHTS))
UNIT_GROUP_PROTECTED_RIGHT = "unit_group_protected_right"


def _right_label(resource_type: str) -> str:
    from app.resource_types import RESOURCE_TYPES

    spec = RESOURCE_TYPES.get(ResourceType(resource_type))
    return spec.display_name.lower() if spec else resource_type


def unit_group_protected_right_refusal(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"error": UNIT_GROUP_PROTECTED_RIGHT, "message": message},
    )


def refuse_protected_right_on_unit_group(group_id: str, resource_type: str) -> None:
    if resource_type not in PROTECTED_RIGHTS:
        return
    from src.directory.unit_groups import definitions

    if group_id in definitions():
        raise unit_group_protected_right_refusal(
            f"A unit group follows the directory, so it can't hold {_right_label(resource_type)}. "
            "Grant it to a group whose members you choose."
        )


def refuse_full_data_access_on_unchosen_group(group_id: str, resource_type: str) -> None:
    if resource_type != ResourceType.FULL_DATA_ACCESS.value:
        return
    from app.auth.group_write_policy import sync_managed_reason
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().get(group_id) or {}
    members = user_group_members_repo().list_members_for_group(group_id)
    if (
        group.get("owner_id")
        or sync_managed_reason(group) is not None
        or any(row.get("source") not in _CHOSEN_MEMBERSHIP_SOURCES for row in members)
    ):
        raise unit_group_protected_right_refusal(
            f"This group has members that something other than an admin adds, so it can't hold "
            f"{_right_label(resource_type)}. Grant it to a group whose members you choose."
        )


def refuse_unit_group_holding_protected_right(group_id: str) -> None:
    from src.repositories import resource_grants_repo

    held = sorted(
        {
            grant["resource_type"]
            for grant in resource_grants_repo().list_for_groups([group_id], include_everyone=False)
            if grant["resource_type"] in PROTECTED_RIGHTS
        }
    )
    if held:
        raise unit_group_protected_right_refusal(
            f"This group holds {_right_label(held[0])}, which a group that follows the directory can't hold. "
            "Revoke that grant, or grant it to a group whose members you choose."
        )


def guard_right_grant(resource_type: str, actor: dict, conn: Any = None) -> None:
    if resource_type in {right.value for right in EVIDENCE_RIGHTS}:
        if super_admin_mode() and not _actor_is_super_admin(actor, conn):
            _refuse(SUPER_ADMIN_REQUIRED)
        return
    if resource_type not in {right.value for right in INTERNAL_DATA_RIGHTS}:
        return
    guard_super_admin_change(actor, conn)


def is_super_admin_session(actor: Any, conn: Any = None) -> bool:
    return super_admin_mode() and _actor_is_super_admin(actor, conn)


def admin_reaches_private_content(actor: Any, conn: Any = None) -> bool:
    if not super_admin_mode():
        return True
    return _actor_is_super_admin(actor, conn)


def user_reaches_private_content(user_id: str, conn: Any = None) -> bool:
    if not super_admin_mode():
        return True
    return is_super_admin(user_id, conn)


def reads_transcript_derived(actor: Any, conn: Any = None) -> bool:
    if not super_admin_mode():
        return True
    return not _is_restricted(actor) and can_read_transcripts(actor["id"], conn)


def guard_private_content_reach(actor: Any, conn: Any = None) -> None:
    if not admin_reaches_private_content(actor, conn):
        _refuse(SUPER_ADMIN_REQUIRED)


def owned_by_another_person(owner_id: str | None, actor_id: str | None) -> bool:
    if not owner_id or owner_id == actor_id:
        return False
    from src.service_accounts import HUMAN_KIND

    row = _user_row(owner_id)
    return row is not None and (row.get("kind") or HUMAN_KIND) == HUMAN_KIND


def _admin_actor_id(user: Any) -> str | None:
    if super_admin_mode() or not isinstance(user, dict) or not user.get("id"):
        return None
    from app.auth.elevation import admin_reach

    return str(user["id"]) if admin_reach(user) else None


def private_collection_ids_of_others(user: Any, rows: list[dict]) -> frozenset[str]:
    actor_id = _admin_actor_id(user)
    if actor_id is None:
        return frozenset()
    from app.services.library_sharing import share_group_ids_by_resource

    shared = share_group_ids_by_resource("collection")
    return frozenset(
        row["id"] for row in rows if row["id"] not in shared and owned_by_another_person(row.get("created_by"), actor_id)
    )


def withheld_collection_ids(user: Any) -> frozenset[str]:
    actor_id = _admin_actor_id(user)
    if actor_id is None:
        return frozenset()
    from src.repositories import file_corpora_repo
    from src.request_memo import memoized

    return memoized(
        ("withheld_private_collections", actor_id),
        lambda: private_collection_ids_of_others(user, file_corpora_repo().list_all()),
    )


def admin_blocked_from_collection(user: Any, collection_id: str) -> bool:
    actor_id = _admin_actor_id(user)
    if actor_id is None:
        return False
    from src.repositories import file_corpora_repo

    row = file_corpora_repo().get(collection_id)
    if not row or not owned_by_another_person(row.get("created_by"), actor_id):
        return False
    from app.services.library_sharing import current_share_group_ids

    return not current_share_group_ids("collection", collection_id)


def admin_reaches_item(owner_id: str | None, actor_id: str, conn: Any = None) -> bool:
    return user_reaches_private_content(actor_id, conn) or not owned_by_another_person(owner_id, actor_id)


def admin_blocked_from_resource(actor: Any, resource_type: str, resource_id: str) -> bool:
    if resource_type == ResourceType.COLLECTION.value:
        return admin_blocked_from_collection(actor, resource_id)
    if resource_type == ResourceType.CORPUS_FILE.value:
        from src.repositories import corpus_files_repo

        row = corpus_files_repo().get(resource_id)
        return bool(row) and admin_blocked_from_collection(actor, row["corpus_id"])
    return False


def guard_grant_on_owned_item(resource_type: str, resource_id: str, actor: Any, conn: Any = None) -> None:
    if admin_blocked_from_resource(actor, resource_type, resource_id):
        _refuse(SUPER_ADMIN_REQUIRED)
    if admin_reaches_private_content(actor, conn):
        return
    from app.services.library_sharing import SHAREABLE_TYPES, resolve_owner

    if resource_type not in SHAREABLE_TYPES or _is_restricted(actor):
        return
    if not owned_by_another_person(resolve_owner(resource_type, resource_id), actor["id"]):
        return
    if has_explicit_grant(actor["id"], resource_type, resource_id, conn):
        return
    _refuse(SUPER_ADMIN_REQUIRED)


def guard_super_admin_change(actor: Any, conn: Any = None) -> None:
    if not is_super_admin_session(actor, conn):
        _refuse(SUPER_ADMIN_REQUIRED)


def guard_membership_change(group: dict, actor: dict, conn: Any = None) -> None:
    if is_super_admin_group(group):
        guard_super_admin_change(actor, conn)
    guard_protected_group(group, actor, conn)


def is_super_admin_group(group: dict) -> bool:
    return bool(group.get("is_system")) and group.get("name") == SYSTEM_SUPER_ADMIN_GROUP


def is_reserved_group_name(name: str) -> bool:
    return (name or "").strip().casefold() == SYSTEM_SUPER_ADMIN_GROUP.casefold()


def is_listed_account(account: dict | None) -> bool:
    return bool(account) and str(account.get("email") or "").strip().lower() in listed_super_admin_emails()


def protected_group_ids(groups: list[dict]) -> frozenset[str]:
    if not super_admin_mode():
        return frozenset()
    from src.repositories import resource_grants_repo

    grants = resource_grants_repo()
    holders = {
        row["group_id"]
        for right in INTERNAL_DATA_RIGHTS
        for row in grants.list_all(resource_type=right.value)
        if row.get("resource_id") == right.value
    } | {row["group_id"] for right in EVIDENCE_RIGHTS for row in grants.list_all(resource_type=right.value)}
    return frozenset(
        group["id"]
        for group in groups
        if str(group.get("name") or "").casefold() in _PROTECTED_GROUP_NAMES or group["id"] in holders
    )


class SuperAdminGroupUnavailable(RuntimeError):
    pass


def _seeded_super_admin_group() -> dict | None:
    from src.repositories import user_groups_repo

    row = user_groups_repo().get_by_name(SYSTEM_SUPER_ADMIN_GROUP)
    return row if row and row.get("is_system") else None


def _membership_in(user_id: str, group_id: str) -> dict | None:
    from src.repositories import user_group_members_repo

    rows = user_group_members_repo().list_groups_with_meta_for_user(user_id)
    return next((row for row in rows if row["id"] == group_id), None)


def list_super_admin_members() -> list[dict]:
    group = _seeded_super_admin_group()
    if group is None:
        return []
    from src.repositories import user_group_members_repo

    rows = user_group_members_repo().list_members_for_group(group["id"])
    return [row for row in rows if row.get("source") in _SUPER_ADMIN_MEMBERSHIP_SOURCES]


def super_admin_contacts() -> list[dict]:
    if not super_admin_mode():
        return []
    from src.repositories import users_repo

    contacts = {str(row["email"]).strip().lower(): row for row in list_super_admin_members() if row.get("active", True)}
    repo = users_repo()
    for email in listed_super_admin_emails() - contacts.keys():
        account = repo.get_by_email_ci(email)
        if account is None or account.get("active", True):
            contacts[email] = account or {"email": email}
    return [{"name": row.get("name") or None, "email": row["email"]} for _, row in sorted(contacts.items())]


def super_admin_count() -> int:
    members = {str(row["email"]).strip().lower() for row in list_super_admin_members()}
    return len(members | listed_super_admin_emails())


def listed_super_admin_accounts(exclude_ids: frozenset[str] = frozenset()) -> list[dict]:
    if not super_admin_mode():
        return []
    from src.repositories import users_repo

    repo = users_repo()
    accounts = (repo.get_by_email_ci(email) for email in sorted(listed_super_admin_emails()))
    return [account for account in accounts if account and account["id"] not in exclude_ids]


def confers_super_admin(row: dict) -> bool:
    if not (row.get("is_system") and row.get("name") == SYSTEM_SUPER_ADMIN_GROUP):
        return True
    return row.get("source") in _SUPER_ADMIN_MEMBERSHIP_SOURCES or row.get("source") == LISTED_MEMBERSHIP_SOURCE


def with_listed_super_admin_membership(account: dict | None, rows: list[dict]) -> list[dict]:
    rows = [row for row in rows if confers_super_admin(row)]
    if not super_admin_mode() or not is_listed_account(account):
        return rows
    group = _seeded_super_admin_group()
    if group is None or any(row.get("group_id", row.get("id")) == group["id"] for row in rows):
        return rows
    return [
        *rows,
        {
            "group_id": group["id"],
            "id": group["id"],
            "name": group["name"],
            "description": group.get("description"),
            "is_system": True,
            "created_by": group.get("created_by"),
            "source": LISTED_MEMBERSHIP_SOURCE,
            "added_at": None,
        },
    ]


def add_super_admin_member(user_id: str, source: str, added_by: str | None) -> bool:
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, SUPER_ADMIN_GROUP_DESCRIPTION)
    if group is None:
        raise SuperAdminGroupUnavailable(SYSTEM_SUPER_ADMIN_GROUP)
    current = _membership_in(user_id, group["id"])
    if current is not None and current.get("source") in _SUPER_ADMIN_MEMBERSHIP_SOURCES:
        return False
    user_group_members_repo().replace_member_source(user_id, group["id"], source, added_by)
    return True


def remove_super_admin_member(user_id: str) -> bool:
    group = _seeded_super_admin_group()
    if group is None:
        return False
    from src.repositories import user_group_members_repo

    return user_group_members_repo().remove_member(user_id, group["id"])
