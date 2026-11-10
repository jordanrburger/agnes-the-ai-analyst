"""Per-app *data identity* — whose grants a hosted app reads Agnes data with.

``owner`` (the default, and the only behaviour before this module existed):
the container's ``AGNES_TOKEN`` is the app owner's service PAT, so every
viewer sees whatever the owner may see — "sharing an app is an act of
publication" (``docs/superpowers/specs/2026-07-21-data-apps-design.md`` §8).

``viewer``: the ingress proxy additionally hands the container a short-lived,
server-signed viewer token on every request (``X-Agnes-Viewer-Token``); data
read with it is authorized as ``owner ∩ viewer`` and row-level access
policies bind to the viewer — see ``app/auth/data_app_viewer.py``.

The value lives in the Postgres-only ``data_apps.data_identity`` column (A3
PG-first ratchet: Alembic revision ``0113_data_apps_data_identity``, no
``src/db.py`` step). A DuckDB-backed row simply lacks the key, and
:func:`data_identity_of` reads that as ``owner`` — the ONE place that default
is spelled out, shared by the API serializer, the container-spec builder and
the proxy so they can never disagree about what an absent column means.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

DATA_IDENTITY_OWNER = "owner"
DATA_IDENTITY_VIEWER = "viewer"
DATA_IDENTITY_SERVICE_ACCOUNT = "service_account"
SERVICE_ACCOUNT_PREFIX = f"{DATA_IDENTITY_SERVICE_ACCOUNT}:"
SERVICE_IDENTITY_SWITCH = "data_app_service_identity"

#: Every value ``data_apps.data_identity`` may hold.
DATA_IDENTITIES: frozenset[str] = frozenset({DATA_IDENTITY_OWNER, DATA_IDENTITY_VIEWER})

_ACCOUNT_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def service_account_identity(account_id: str) -> str:
    return f"{SERVICE_ACCOUNT_PREFIX}{account_id}"


def service_account_id_of(value: object) -> str | None:
    if not isinstance(value, str) or not value.startswith(SERVICE_ACCOUNT_PREFIX):
        return None
    ref = value[len(SERVICE_ACCOUNT_PREFIX) :]
    return ref if _ACCOUNT_REF.fullmatch(ref) else None


def is_data_identity(value: object) -> bool:
    return isinstance(value, str) and (value in DATA_IDENTITIES or service_account_id_of(value) is not None)


def data_identity_value(row: Mapping[str, Any] | None) -> str:
    """The stored identity: ``'owner'``, ``'viewer'`` or ``'service_account:<id>'``.

    Fail-closed to the status quo: an absent key (DuckDB backend, or a row
    dict built before the column existed), ``None``, or any other value reads
    as ``'owner'``.
    """
    value = row.get("data_identity") if row else None
    if value == DATA_IDENTITY_VIEWER or service_account_id_of(value) is not None:
        return str(value)
    return DATA_IDENTITY_OWNER


def service_account_of(row: Mapping[str, Any] | None) -> str | None:
    return service_account_id_of(data_identity_value(row))


def data_identity_of(row: Mapping[str, Any] | None) -> str:
    if service_account_of(row) is not None:
        return DATA_IDENTITY_SERVICE_ACCOUNT
    return data_identity_value(row)


def runtime_principal_id(row: Mapping[str, Any]) -> str:
    return service_account_of(row) or str(row["owner_user_id"])


def draft_identity_for(identity: str) -> str:
    return DATA_IDENTITY_OWNER if service_account_id_of(identity) is not None else identity


def viewer_mode(row: Mapping[str, Any] | None) -> bool:
    """Whether this app reads Agnes data as its viewer (``data_identity='viewer'``)."""
    return data_identity_of(row) == DATA_IDENTITY_VIEWER


def service_identity_enabled() -> bool:
    from app import switches

    return bool(switches.switch_value(SERVICE_IDENTITY_SWITCH))
