"""The linked identity a table rule may require of every non-admin caller.

Stored on the registry row as ``entra_oidc:<tenant GUID>`` in
``access_policy_required_identity``. A caller satisfies it when their Agnes
user's linked identity (``user_external_identities``) has that provider type
and tenant. Postgres-only, like linked identities themselves.
"""

from __future__ import annotations

import re

_PROVIDER_TYPE = "entra_oidc"
_TENANT_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class InvalidRequiredIdentity(ValueError):
    pass


def normalize_required_identity(value: str) -> str:
    provider_type, sep, tenant_id = str(value or "").strip().partition(":")
    tenant_id = tenant_id.strip().lower()
    if not sep or provider_type != _PROVIDER_TYPE or not _TENANT_RE.match(tenant_id):
        raise InvalidRequiredIdentity(
            f"required identity must be '{_PROVIDER_TYPE}:<Entra tenant GUID>', "
            f"e.g. '{_PROVIDER_TYPE}:00000000-0000-0000-0000-000000000000'"
        )
    return f"{provider_type}:{tenant_id}"


def user_has_required_identity(user_id: str | None, required: str) -> bool:
    from src.repositories import RequiresPostgresBackend, user_external_identities_repo

    if not user_id:
        return False
    provider_type, _, tenant_id = required.partition(":")
    try:
        identity = user_external_identities_repo().get_by_user_id(user_id)
    except RequiresPostgresBackend:
        return False
    if not identity or not identity.get("subject"):
        return False
    return (
        identity.get("provider_type") == provider_type
        and str(identity.get("tenant_id") or "").lower() == tenant_id.lower()
    )
