from __future__ import annotations

from pydantic import BaseModel


class TablePackageRef(BaseModel):
    id: str
    name: str


class TableDelivery(BaseModel):
    packages: list[TablePackageRef]
    people: int
    last_sync: int | None = None


class AdminTablesOverview(BaseModel):
    data_source_type: str
    access_policies_enabled: bool
    studio_enabled: bool
    delivery: dict[str, TableDelivery]
    source_connections: dict[str, str]
    connected_sources: list[str]
    connected_source_types: list[str]
    semantic_draft_pending_count: int
    semantic_draft_pending_overflow: bool
    sync_cycle_minutes: int
    table_retirement_enabled: bool = False


def build_admin_tables_overview() -> AdminTablesOverview:
    from app.instance_config import feature_enabled, get_data_source_type, get_studio_enabled
    from app.web.router import (
        _connected_source_types,
        _connected_sources,
        _pending_semantic_draft_count,
        _source_connection_names,
        _sync_cycle_minutes_for_display,
        _table_delivery,
    )
    from src.table_retirement import retirement_available

    draft_count, draft_overflow = _pending_semantic_draft_count()
    return AdminTablesOverview(
        data_source_type=get_data_source_type() or "keboola",
        access_policies_enabled=feature_enabled(
            "access_policies", "enabled", env_var="AGNES_ACCESS_POLICIES_ENABLED", default=False
        ),
        studio_enabled=get_studio_enabled(),
        delivery={table_id: TableDelivery.model_validate(entry) for table_id, entry in _table_delivery().items()},
        source_connections=_source_connection_names(),
        connected_sources=_connected_sources(),
        connected_source_types=_connected_source_types(),
        semantic_draft_pending_count=draft_count,
        semantic_draft_pending_overflow=draft_overflow,
        sync_cycle_minutes=_sync_cycle_minutes_for_display(),
        table_retirement_enabled=retirement_available(),
    )
