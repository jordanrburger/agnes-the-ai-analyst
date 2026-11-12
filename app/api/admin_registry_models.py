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
    display_name: str | None = None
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
    access_policy_required_identity: str | None = None
    policy_mapping: bool | None = None
    enforcement_mode: Literal["service", "passthrough"] | None = None
    inherited_enforcement_mode: Literal["service", "passthrough"] | None = None
    effective_enforcement_mode: Literal["service", "passthrough"] | None = None
    enforcement_error: str | None = None
    enforcement_shared_with: list[str] | None = None
    retired_at: RegistryStamp | None = None
    replaced_by: str | None = None
    retired_note: str | None = None

    last_sync_status: str
    last_sync_error: str | None = None
    last_sync_wait_until: str | None = None
    precision_notice: list[str] | None = None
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
