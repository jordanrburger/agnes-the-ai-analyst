from __future__ import annotations

from datetime import UTC, datetime, timedelta

WAIT_UNTIL = datetime(2026, 11, 12, 12, 0, tzinfo=UTC) + timedelta(minutes=15)


def test_registry_rows_report_when_a_waiting_table_is_retried(seeded_app_both, state_backend):
    from src.repositories import sync_state_repo, table_registry_repo

    registry = table_registry_repo()
    for table_id in ("tbl-waiting", "tbl-skipped", "tbl-ok"):
        registry.register(id=table_id, name=table_id, source_type="keboola", query_mode="local")
    state = sync_state_repo()
    state.set_skipped(
        "tbl-waiting",
        "waiting_for_disk: 1.0 GiB free, floor 10.0 GiB",
        wait_until=WAIT_UNTIL,
        wait_state={"step": 0, "since": WAIT_UNTIL.isoformat(), "kind": "transient"},
    )
    state.set_skipped("tbl-skipped", "source_filter")
    state.update_sync(table_id="tbl-ok", rows=1, file_size_bytes=1, hash="h")

    response = seeded_app_both["client"].get(
        "/api/admin/registry", headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    )
    assert response.status_code == 200, response.text
    rows = {t["id"]: t for t in response.json()["tables"]}
    assert rows["tbl-waiting"]["last_sync_wait_until"] == (WAIT_UNTIL.isoformat() if state_backend == "pg" else None)
    assert rows["tbl-skipped"]["last_sync_wait_until"] is None
    assert rows["tbl-ok"]["last_sync_wait_until"] is None
