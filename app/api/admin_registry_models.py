"""Response models for ``GET /api/admin/registry``.

Project: Agnes — self-hosted AI harness.
Module: app/api/admin_registry_models.py
Tested: tests/test_admin_registry_response_model.py (representative rows
        validated through these models, dumped and diffed against the
        untyped dict `app.api.admin._read_registry` produced before typing).

Key responsibilities:
- Type the ``table_registry`` row exactly as ``app.api.admin._read_registry``
  enriches and returns it today: every ``table_registry`` column (it reads
  the whole row, ``SELECT *``) plus the sync_state / freshness / packaging /
  access-policy fields the route stitches on.

Design constraints:
- No field here is dropped and no field is renamed — this route is consumed
  by ``agnes admin list-tables`` and the admin dashboard poll, both outside
  this change's scope, so the wire shape is pinned, not curated.
- ``policy_mapping_status`` is present in the source dict ONLY for a row that
  carries ``access_policy_sql`` (see ``_read_registry``'s docstring); the
  route declares ``response_model_exclude_unset=True`` for exactly this
  field, so its absence on an unpolicied row is preserved rather than turned
  into an explicit ``null``.
- The repeating list-of-string docs columns (``sample_questions`` /
  ``pairs_well_with`` / ``platforms``) and ``gotchas`` are already normalized
  to ``[]`` by both repository backends' ``_decode_row`` — never ``None`` —
  so they are typed as plain (non-Optional) lists here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, PlainSerializer, WithJsonSchema

from app.serialization import _encode_dt

RegistryStamp = (
    Annotated[
        datetime,
        PlainSerializer(_encode_dt, return_type=str, when_used="json"),
        WithJsonSchema({"type": "string", "format": "date-time"}),
    ]
    | str
)


class RegistryGotcha(BaseModel):
    """One entry of a table's ``gotchas`` docs column (v56)."""

    key: bool = False
    body: str


class RegistryPolicyMappingStatus(BaseModel):
    """One ``policy_mapping`` dependency of a policied row's SQL body
    (``src.access_policy.policy_mapping_statuses``)."""

    mapping_table: str
    state: Literal["ok", "empty", "never_synced", "remote_unknown"]
    last_sync: str | None = None


class TableRegistryRow(BaseModel):
    """One ``table_registry`` row as ``GET /api/admin/registry`` emits it —
    every stored column plus the per-request enrichment."""

    id: str
    name: str
    source_type: str | None = None
    bucket: str | None = None
    source_table: str | None = None
    source_query: str | None = None
    sync_strategy: str | None = None
    query_mode: str | None = None
    sync_schedule: str | None = None
    profile_after_sync: bool | None = None
    primary_key: list[str] | None = None
    folder: str | None = None
    description: str | None = None
    registered_by: str | None = None
    registered_at: RegistryStamp | None = None
    incremental_window_days: int | None = None
    max_history_days: int | None = None
    incremental_column: str | None = None
    where_filters: list[dict[str, Any]] | None = None
    partition_by: str | None = None
    partition_granularity: str | None = None
    initial_load_chunk_days: int | None = None
    bq_fqn: str | None = None
    sample_questions: list[str] = []
    things_to_know: str | None = None
    pairs_well_with: list[str] = []
    grain: str | None = None
    platforms: list[str] = []
    partition_col: str | None = None
    history: str | None = None
    gotchas: list[RegistryGotcha] = []
    server_only: bool | None = None
    connection_id: str | None = None
    access_policy_sql: str | None = None
    access_policy_note: str | None = None
    access_policy_updated_at: RegistryStamp | None = None
    access_policy_updated_by: str | None = None
    policy_mapping: bool | None = None

    last_sync_status: str
    last_sync_error: str | None = None
    last_sync: str | None = None
    last_sync_display: str | None = None
    rows: int | None = None
    file_size_bytes: int | None = None

    refresh_mode: str
    effective_sync_schedule: str | None = None
    upstream_changed_at: str | None = None
    last_checked_at: str | None = None
    last_check_outcome: str | None = None
    downloaded_at: str | None = None

    packaged: bool

    policy_mapping_status: list[RegistryPolicyMappingStatus] | None = None


class RegistryListResponse(BaseModel):
    """``GET /api/admin/registry``'s full-registry shape."""

    tables: list[TableRegistryRow]
    count: int
    packaged_read_ok: bool
