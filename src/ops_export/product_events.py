from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from src.ops_export import rows, settings
from src.ops_export.client import StorageClient, TableDescription

TABLE = "agnes_event"
BATCH_ROWS = 2000
MAX_BATCHES = 100


def carries_events() -> bool:
    from src.product_events import sink

    cfg = sink.settings()
    return bool(cfg["enabled"]) and not cfg["endpoint"]


def provisioned() -> bool:
    from src.repositories import ops_export_repo

    return settings.enabled() and ops_export_repo().is_provisioned()


def _flat(wire: dict[str, Any]) -> dict[str, Any]:
    return {**wire, "attrs": json.dumps(wire["attrs"], sort_keys=True, separators=(",", ":"))}


def export(
    *,
    client: StorageClient,
    table_id: str,
    description: TableDescription,
    cfg: dict[str, Any],
    now: datetime,
    totals: Any,
    checkpoint: Callable[[bool], None],
) -> dict[str, Any]:
    from src.product_events import sink
    from src.repositories import product_events_repo

    repo = product_events_repo()
    view_columns = [{"name": name, "type": "text"} for name in sink.WIRE_COLUMNS]
    imported = 0
    for _ in range(MAX_BATCHES):
        checkpoint(True)
        events_cfg = sink.settings()
        if not events_cfg["enabled"] or events_cfg["endpoint"]:
            break
        claimed_at = datetime.now(UTC)
        claimed = repo.claim(limit=BATCH_ROWS, now=claimed_at, lease_s=settings.RUN_LEASE_S)
        if not claimed:
            break
        payload, count = rows.build_csv(
            description.columns,
            description.primary_key,
            view_columns,
            [_flat(sink.wire_row(row, include_person=events_cfg["include_person"])) for row in claimed],
            instance=cfg["instance_slug"],
            captured_at=now,
            as_of=now.date(),
        )
        client.import_csv(table_id, payload)
        repo.mark_sent(
            [row["event_id"] for row in claimed],
            lease=claimed_at + timedelta(seconds=settings.RUN_LEASE_S),
        )
        totals.bytes += len(payload)
        totals.rows += count
        imported += count
    return {"status": "ok", "rows": imported}
