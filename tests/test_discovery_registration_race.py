from __future__ import annotations

import sys
import types

import pytest


@pytest.fixture
def keboola_discovery(seeded_app, monkeypatch):
    from app.api import admin

    monkeypatch.setattr("app.instance_config.get_data_source_type", lambda: "keboola")
    monkeypatch.setattr("app.datasource_secrets.keboola_instance_token", lambda _env: ("tok", "env"))

    class _Client:
        def __init__(self, **_kwargs):
            pass

        def discover_all_tables(self):
            return []

    monkeypatch.setitem(sys.modules, "connectors.keboola.client", types.SimpleNamespace(KeboolaClient=_Client))
    return admin


def _entry(table_id: str) -> dict:
    return {
        "table_id": table_id,
        "name": table_id,
        "bucket": "in.c-fin",
        "source_table": "shared",
        "full_id": f"in.c-fin.{table_id}",
    }


def _plan(new: list[dict]) -> dict:
    return {"new": new, "existing_match": [], "existing_drift": [], "invalid": []}


def test_discovery_does_not_overwrite_a_row_registered_after_its_plan(keboola_discovery, monkeypatch):
    from src.repositories import table_registry_repo

    def plan_then_race(_conn, _discovered):
        table_registry_repo().register(
            id="raced",
            name="raced",
            source_type="bigquery",
            bucket="fin",
            source_table="shared",
            query_mode="remote",
        )
        return _plan([_entry("raced"), _entry("fresh")])

    monkeypatch.setattr(keboola_discovery, "_build_keboola_discovery_plan", plan_then_race)

    result = keboola_discovery._discover_and_register_tables(None, "admin@example.com")

    assert table_registry_repo().get("raced")["source_type"] == "bigquery"
    assert table_registry_repo().get("fresh")["source_type"] == "keboola"
    assert result["tables"] == ["fresh"]
    assert result["registered"] == 1
    assert result["skipped"] == 1


def test_discovery_runs_off_the_event_loop(keboola_discovery, monkeypatch, seeded_app):
    import asyncio

    seen: list[bool] = []

    def recording(_conn, _email, dry_run=False):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            seen.append(False)
        else:
            seen.append(True)
        return {"registered": 0}

    monkeypatch.setattr(keboola_discovery, "_discover_and_register_tables", recording)

    r = seeded_app["client"].post(
        "/api/admin/discover-and-register",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )

    assert r.status_code == 200, r.text
    assert seen == [False]
