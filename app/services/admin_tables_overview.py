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
    table_connection_edit_enabled: bool = False


def build_admin_tables_overview() -> AdminTablesOverview:
    from app.instance_config import feature_enabled, get_data_source_type, get_studio_enabled
    from app.web.source_state import (
        connected_source_types,
        connected_sources,
        pending_semantic_draft_count,
        source_connection_names,
        sync_cycle_minutes_for_display,
        table_delivery,
    )
    from app.switches import switch_value
    from src.table_retirement import retirement_available

    draft_count, draft_overflow = pending_semantic_draft_count()
    return AdminTablesOverview(
        data_source_type=get_data_source_type() or "keboola",
        access_policies_enabled=feature_enabled(
            "access_policies", "enabled", env_var="AGNES_ACCESS_POLICIES_ENABLED", default=False
        ),
        studio_enabled=get_studio_enabled(),
        delivery={table_id: TableDelivery.model_validate(entry) for table_id, entry in table_delivery().items()},
        source_connections=source_connection_names(),
        connected_sources=connected_sources(),
        connected_source_types=connected_source_types(),
        semantic_draft_pending_count=draft_count,
        semantic_draft_pending_overflow=draft_overflow,
        sync_cycle_minutes=sync_cycle_minutes_for_display(),
        table_retirement_enabled=retirement_available(),
        table_connection_edit_enabled=bool(switch_value("table_connection_edit")),
    )
