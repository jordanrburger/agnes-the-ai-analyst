"""Service-account identity — shared constants, helper and typed errors
(issue #1534).

A service account is a ``users`` row flagged ``kind='service'`` (PG-only —
see ``migrations/versions/0096_users_kind.py``) rather than a bespoke table:
it exists purely to hold its own group grants and mint its own independently
revocable PATs, never to sign in interactively. This module is the ONE place
that constant and the "is this row a service account" question live, so the
guards scattered across ``app/auth/jwt.py`` (no interactive session),
``src/repositories/user_group_members(_pg).py`` (no Admin-group membership)
and ``src/repositories/users(_pg).py`` all agree on the same definition by
construction. Note that ``search_recent`` deliberately does NOT exclude a
service account: adding one to a group through the people picker is the only
way it acquires any authority at all.

Kept free of any DB/FastAPI import so every one of those modules — including
the low-level, framework-agnostic ``app/auth/jwt.py`` — can import it without
pulling in a heavier dependency chain.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# The two values the PG-only `users.kind` column may hold. 'human' is the
# column's own server default — every pre-existing row, and every row created
# through any door OTHER than `create_service_account`, is 'human'.
HUMAN_KIND = "human"
SERVICE_ACCOUNT_KIND = "service"

# A third kind, for the identities Agnes seeds for ITSELF (issue #2256).
# Distinct from 'service': a service account is admin-provisioned and
# user-visible, while these are plumbing nobody creates, manages or sees.
# They are NOT flagged 'service' because that kind carries two behaviours
# they cannot survive — `semantic-drafter` mints an interactive token through
# the broker, and `scheduler` is a member of the Admin group.
SYSTEM_IDENTITY_KIND = "system"

#: The seeded identities that carry :data:`SYSTEM_IDENTITY_KIND`. Canonical
#: here rather than in the two `app.auth` modules that create them, because
#: the repositories and migration 0098 need the list without importing app
#: code. `tests/test_service_accounts.py` asserts the two sides agree.
SYSTEM_IDENTITY_EMAILS = (
    "scheduler@system.local",
    "semantic-drafter@system.local",
    "memory-curator@system.local",
    "memory-check-runner@system.local",
    "agnes@system.local",
    "brain@system.local",
    "brain-score-runner@system.local",
)


def is_service_account(user: Mapping[str, Any] | None) -> bool:
    """Whether *user* (a ``users`` row dict, or ``None``) is a service account.

    Safe to call with a DuckDB-backed row too: that backend has no ``kind``
    column at all (frozen post-A3 schema), so the key is simply absent and
    this returns ``False`` — a service account cannot exist there in the
    first place (``create_service_account`` is PG-only), so "no such row can
    ever be flagged" and "this predicate is always false" agree by
    construction, not by a defensive special case.
    """
    if not user:
        return False
    return user.get("kind") == SERVICE_ACCOUNT_KIND


def is_system_identity(user: Mapping[str, Any] | None) -> bool:
    """Whether *user* is an identity Agnes seeded for itself.

    Reads the ``kind`` column first and falls back to the email, so the
    answer is right on a DuckDB-backed row (no ``kind`` column at all, the
    frozen post-A3 schema) and on a Postgres row that predates the 0098
    backfill.
    """
    if not user:
        return False
    if user.get("kind") == SYSTEM_IDENTITY_KIND:
        return True
    return (user.get("email") or "").strip().lower() in SYSTEM_IDENTITY_EMAILS


def is_person(user: Mapping[str, Any] | None) -> bool:
    """Whether *user* is an account a person signs in as — the population
    ``scope='everyone'`` reaches, and the one "every account" counts.

    A service account is out because its authority is exactly the groups an
    admin put it in (issue #1534); an everyone-scoped grant would widen a
    long-lived PAT every time somebody shared something company-wide. A
    seeded system identity is out because nobody is behind it. Everything
    else is in, including an account in no group at all — which is the case
    the old Everyone-group model could not express.
    """
    if not user:
        return False
    return not is_service_account(user) and not is_system_identity(user)


class ServiceAccountInteractiveLoginError(RuntimeError):
    """Raised by ``app.auth.jwt.create_access_token`` when asked to mint an
    interactive (``typ="session"``) token for a ``kind='service'`` user.

    This is the SINGLE choke point every login provider (Google, Microsoft,
    password, email magic-link, Keboola, SSO, the legacy ``/auth/token``
    endpoint, MCP-OAuth's authorization-code exchange and refresh) goes
    through to mint the credential a completed login hands back — none of
    them share any other common helper — so guarding here once covers all of
    them with no provider-by-provider patch. Minting a PAT *for* the service
    account (``typ="pat"``, via
    ``POST /api/admin/service-accounts/{id}/tokens``) is unaffected: that
    call always passes an explicit non-``"session"`` ``typ``.
    """

    def __init__(self, user_id: str):
        self.user_id = user_id
        super().__init__(f"user {user_id!r} is a service account and cannot hold an interactive session")


class ServiceAccountAdminGroupForbidden(Exception):
    """Raised by ``add_member`` when asked to add a ``kind='service'`` user
    to the system Admin group.

    A service account's authority is exactly its own group grants — handing
    it Admin's god-mode short-circuit (``app/auth/access.py``) would make
    every scope/grant check on every OTHER surface moot for it. Translated to
    a ``409 service_account_admin_forbidden`` by the app-wide handler in
    ``app/main.py``, the same pattern as ``RequiresPostgresBackend`` -> 501.
    """

    def __init__(self, user_id: str):
        self.user_id = user_id
        super().__init__(f"user {user_id!r} is a service account and cannot join the Admin group")


class ServiceAccountEveryoneGroupForbidden(Exception):
    def __init__(self, user_id: str):
        self.user_id = user_id
        super().__init__(
            f"user {user_id!r} is a service account and cannot join the Everyone group: a grant to everyone "
            "never reaches a service account, so grant what it needs to its own group"
        )


SERVICE_ACCOUNT_EMAIL_DOMAIN = "service.local"
SERVICE_ACCOUNTS_V2_SWITCH = "service_accounts_v2"
OWN_GROUP_PREFIX = "svc:"


def own_group_name(slug: str) -> str:
    return f"{OWN_GROUP_PREFIX}{slug}"


def service_accounts_v2_enabled() -> bool:
    from app import switches

    return bool(switches.switch_value(SERVICE_ACCOUNTS_V2_SWITCH))


SETTINGS_SECTION = "service_accounts"
TOKEN_SETTING_BOUNDS: dict[str, tuple[int, int, int]] = {
    "default_token_ttl_days": (90, 1, 365),
    "expiry_warning_days": (14, 1, 90),
}


def _token_setting(key: str) -> int:
    from app.instance_config import clamped_int, get_value

    default, lo, hi = TOKEN_SETTING_BOUNDS[key]
    return clamped_int(get_value(SETTINGS_SECTION, key, default=default), default=default, lo=lo, hi=hi)


def default_token_ttl_days() -> int:
    return _token_setting("default_token_ttl_days")


def expiry_warning_days() -> int:
    return _token_setting("expiry_warning_days")


def service_account_may_hold(resource_type: str) -> bool:
    from app.resource_types import RESOURCE_TYPES, ResourceType

    try:
        spec = RESOURCE_TYPES.get(ResourceType(resource_type))
    except ValueError:
        return False
    return bool(spec and spec.service_account_allowed)


def right_display_name(resource_type: str) -> str:
    from app.resource_types import RESOURCE_TYPES, ResourceType

    try:
        spec = RESOURCE_TYPES.get(ResourceType(resource_type))
    except ValueError:
        return resource_type
    return spec.display_name if spec else resource_type


class ServiceAccountRightForbidden(Exception):
    def __init__(self, user_id: str, resource_type: str, group_id: str):
        self.user_id = user_id
        self.resource_type = resource_type
        self.group_id = group_id
        super().__init__(
            f"group {group_id!r} would give service account {user_id!r} the {resource_type!r} right, "
            "which a service account may not hold"
        )


def describe_right_refusal(refusal: ServiceAccountRightForbidden) -> dict[str, str]:
    from app.auth.group_sources import group_labels
    from src.repositories import user_groups_repo, users_repo

    account = users_repo().get_by_id(refusal.user_id) or {}
    group = user_groups_repo().get(refusal.group_id) or {}
    account_name = str(account.get("name") or account.get("email") or refusal.user_id)
    group_name = group_labels.group_label(group) or refusal.group_id
    right = right_display_name(refusal.resource_type)
    return {
        "detail": (
            f"{account_name} is a service account, and a service account may hold only data-sharing grants, so it cannot get {right} through {group_name}."
        ),
        "account_name": account_name,
        "group_name": group_name,
        "resource_type_display": right,
    }


def refuse_service_account_right(
    group_id: str,
    *,
    user_id: str | None = None,
    resource_type: str | None = None,
    scope: str | None = None,
    conn: Any = None,
) -> None:
    if scope is not None or (resource_type is not None and service_account_may_hold(resource_type)):
        return
    if not service_accounts_v2_enabled():
        return
    from src.repositories import user_group_members_repo, users_repo

    if user_id is not None:
        account_ids = [user_id] if is_service_account(users_repo().get_by_id(user_id)) else []
    else:
        account_ids = user_group_members_repo().list_service_account_member_ids(group_id, conn=conn)
    if not account_ids:
        return
    forbidden = resource_type or _first_right_a_service_account_may_not_hold(group_id)
    if forbidden is not None:
        raise ServiceAccountRightForbidden(account_ids[0], forbidden, group_id)


def _first_right_a_service_account_may_not_hold(group_id: str) -> str | None:
    from src.repositories import resource_grants_repo

    for grant in resource_grants_repo().list_for_groups([group_id], include_everyone=False):
        if grant.get("scope") is None and not service_account_may_hold(grant["resource_type"]):
            return str(grant["resource_type"])
    return None


def active_service_account(ref: str) -> dict | None:
    from src.repositories import users_repo

    users = users_repo()
    account = users.get_by_id(ref) or users.get_by_email(f"{ref.lower()}@{SERVICE_ACCOUNT_EMAIL_DOMAIN}")
    if account is None or not is_service_account(account) or not bool(account.get("active", True)):
        return None
    return account
