"""TEAG-45 Part 1c — per-table Keboola refresh mode, admin-visible.

A Keboola `local` table's refresh behaviour (`on_change` / `manual` / a
schedule expression) is chosen PER TABLE, in the table's own `sync_schedule`
string (no schema change) — see `src.scheduler.classify_schedule`. This file
covers the admin-facing surface built on top of it:

  - `GET /api/admin/registry` / `GET /api/catalog/tables` / `GET
    /api/v2/catalog` carry `refresh_mode` (+ Keboola-only freshness stamps)
    — tolerant of a missing, v1, or v2 change-detection sidecar.
  - `PUT /api/admin/registry/{id}` accepts the two new `sync_schedule`
    values.
  - The refresh-mode selector + freshness columns + bulk nudge exist in the
    templates (`admin_tables.html`, `admin_sync.html`,
    `_register_table_form.html`).

Scheduler-token classification, the actual change-detection sidecar shape,
and `app/api/sync.py`/scheduler runtime behaviour are covered elsewhere
(core TEAG-45 work) — this file only exercises the surfaces the admin
dashboard, catalog, and CLI add on top.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.duckdb_conn import _open_duckdb
from src.scheduler import classify_schedule, is_valid_schedule


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _kb_local_payload(name: str = "kbc_orders") -> dict:
    return {
        "name": name,
        "source_type": "keboola",
        "bucket": "in.c-main",
        "source_table": "orders",
        "query_mode": "local",
    }


# ── classify_schedule / is_valid_schedule ────────────────────────────────


class TestClassifySchedule:
    @pytest.mark.parametrize(
        "schedule,expected",
        [
            (None, "always"),
            ("", "always"),
            ("   ", "always"),
            ("on_change", "on_change"),
            ("ON_CHANGE", "on_change"),
            ("manual", "manual"),
            ("MANUAL", "manual"),
            ("every 6h", "scheduled"),
            ("daily 03:00", "scheduled"),
            ("cron 0 */4 * * *", "scheduled"),
        ],
    )
    def test_classify(self, schedule, expected):
        assert classify_schedule(schedule) == expected

    def test_on_change_and_manual_are_valid_schedules(self):
        assert is_valid_schedule("on_change") is True
        assert is_valid_schedule("manual") is True
        assert is_valid_schedule("ON_CHANGE") is True

    def test_still_rejects_garbage(self):
        assert is_valid_schedule("whenever") is False
        assert is_valid_schedule("") is False
        assert is_valid_schedule(None) is False


# ── GET /api/admin/registry ───────────────────────────────────────────────


class TestListRegistryRefreshFields:
    def test_no_extract_no_sidecar_defaults_to_nulls(self, seeded_app):
        c = seeded_app["client"]
        r = c.post("/api/admin/register-table", json=_kb_local_payload(), headers=_auth(seeded_app["admin_token"]))
        assert r.status_code in (200, 201), r.text

        r = c.get("/api/admin/registry", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        rows = {t["name"]: t for t in r.json()["tables"]}
        row = rows["kbc_orders"]
        assert row["refresh_mode"] == "always"
        assert row["downloaded_at"] is None
        assert row["upstream_changed_at"] is None
        assert row["last_checked_at"] is None
        assert row["last_check_outcome"] is None

    def test_v2_sidecar_and_extract_meta_populate_stamps(self, seeded_app):
        c = seeded_app["client"]
        payload = _kb_local_payload("kbc_v2")
        payload["sync_schedule"] = "on_change"
        r = c.post("/api/admin/register-table", json=payload, headers=_auth(seeded_app["admin_token"]))
        assert r.status_code in (200, 201), r.text

        data_dir = Path(seeded_app["env"]["data_dir"])
        kb_dir = data_dir / "extracts" / "keboola"
        kb_dir.mkdir(parents=True, exist_ok=True)
        (kb_dir / "change_detection.json").write_text(
            json.dumps(
                {
                    "version": 2,
                    "tables": {
                        "kbc_v2": {
                            "fp": "abc123",
                            "checked_at": "2026-09-23T09:00:00+00:00",
                            "upstream_changed_at": "2026-09-23T08:30:00+00:00",
                            "last_outcome": "skipped",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        conn = _open_duckdb(str(kb_dir / "extract.duckdb"))
        try:
            conn.execute(
                "CREATE TABLE _meta (table_name VARCHAR, description VARCHAR, rows BIGINT, "
                "size_bytes BIGINT, extracted_at TIMESTAMP, query_mode VARCHAR)"
            )
            conn.execute("INSERT INTO _meta VALUES ('kbc_v2', '', 1, 1, TIMESTAMP '2026-09-23 09:00:00', 'local')")
        finally:
            conn.close()

        r = c.get("/api/admin/registry", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        rows = {t["name"]: t for t in r.json()["tables"]}
        row = rows["kbc_v2"]
        assert row["refresh_mode"] == "on_change"
        assert row["downloaded_at"] is not None
        assert row["upstream_changed_at"] == "2026-09-23T08:30:00+00:00"
        assert row["last_checked_at"] == "2026-09-23T09:00:00+00:00"
        assert row["last_check_outcome"] == "skipped"

    def test_v1_sidecar_does_not_crash_and_yields_nulls(self, seeded_app):
        c = seeded_app["client"]
        r = c.post(
            "/api/admin/register-table", json=_kb_local_payload("kbc_v1"), headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code in (200, 201), r.text

        data_dir = Path(seeded_app["env"]["data_dir"])
        kb_dir = data_dir / "extracts" / "keboola"
        kb_dir.mkdir(parents=True, exist_ok=True)
        (kb_dir / "change_detection.json").write_text(
            json.dumps({"version": 1, "tables": {"kbc_v1": "deadbeef"}}),
            encoding="utf-8",
        )

        r = c.get("/api/admin/registry", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        rows = {t["name"]: t for t in r.json()["tables"]}
        row = rows["kbc_v1"]
        assert row["refresh_mode"] == "always"
        assert row["upstream_changed_at"] is None
        assert row["last_checked_at"] is None
        assert row["last_check_outcome"] is None

    def test_malformed_sidecar_fails_soft(self, seeded_app):
        c = seeded_app["client"]
        r = c.post(
            "/api/admin/register-table", json=_kb_local_payload("kbc_broken"), headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code in (200, 201), r.text

        data_dir = Path(seeded_app["env"]["data_dir"])
        kb_dir = data_dir / "extracts" / "keboola"
        kb_dir.mkdir(parents=True, exist_ok=True)
        (kb_dir / "change_detection.json").write_text("{not json", encoding="utf-8")

        r = c.get("/api/admin/registry", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        rows = {t["name"]: t for t in r.json()["tables"]}
        assert rows["kbc_broken"]["upstream_changed_at"] is None


# ── PUT /api/admin/registry/{id} ──────────────────────────────────────────


class TestPutAcceptsRefreshModeTokens:
    @pytest.mark.parametrize("value", ["on_change", "manual"])
    def test_put_accepts_new_sync_schedule_tokens(self, seeded_app, value):
        c = seeded_app["client"]
        r = c.post(
            "/api/admin/register-table", json=_kb_local_payload("kbc_put"), headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code in (200, 201), r.text
        table_id = r.json().get("id") or r.json().get("table_id") or "kbc_put"

        r = c.put(
            f"/api/admin/registry/{table_id}",
            json={"sync_schedule": value},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200, r.text

        r = c.get("/api/admin/registry", headers=_auth(seeded_app["admin_token"]))
        rows = {t["name"]: t for t in r.json()["tables"]}
        assert rows["kbc_put"]["sync_schedule"] == value
        assert rows["kbc_put"]["refresh_mode"] == value


# ── Catalog parity ─────────────────────────────────────────────────────────


class TestCatalogParity:
    def test_catalog_tables_carries_refresh_mode(self, seeded_app):
        c = seeded_app["client"]
        r = c.post(
            "/api/admin/register-table", json=_kb_local_payload("kbc_cat"), headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code in (200, 201), r.text

        r = c.get("/api/catalog/tables", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        rows = {t["name"]: t for t in r.json()["tables"]}
        assert "refresh_mode" in rows["kbc_cat"]
        assert rows["kbc_cat"]["refresh_mode"] == "always"

    def test_v2_catalog_carries_refresh_mode(self, seeded_app):
        c = seeded_app["client"]
        payload = _kb_local_payload("kbc_v2cat")
        payload["sync_schedule"] = "manual"
        r = c.post("/api/admin/register-table", json=payload, headers=_auth(seeded_app["admin_token"]))
        assert r.status_code in (200, 201), r.text

        r = c.get("/api/v2/catalog", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        rows = {t["name"]: t for t in r.json()["tables"]}
        assert rows["kbc_v2cat"]["refresh_mode"] == "manual"


# ── Template contracts ─────────────────────────────────────────────────────


class TestAdminSyncTemplateContract:
    def test_new_columns_and_download_now_control_exist(self):
        html = Path("app/web/templates/admin_sync.html").read_text(encoding="utf-8")
        for header in ("Refresh", "Upstream changed", "Downloaded", "Last checked", "Views rebuilt"):
            assert f"<th>{header}</th>" in html
        assert "sync-download-now" in html
        assert "/api/sync/trigger" in html


class TestAdminTablesTemplateContract:
    def test_refresh_mode_selector_exists_with_three_options(self):
        html = Path("app/web/templates/admin_tables.html").read_text(encoding="utf-8")
        assert 'id="editKbRefreshMode"' in html
        for value in ("on_change", "scheduled", "manual"):
            assert f'value="{value}"' in html

    def test_bulk_nudge_strip_exists(self):
        html = Path("app/web/templates/admin_tables.html").read_text(encoding="utf-8")
        assert 'id="adminTablesRefreshModeNudge"' in html
        assert 'id="adminTablesRefreshModeNudgeApply"' in html
        assert "_renderRefreshModeNudge" in html


class TestRegisterFormTemplateContract:
    def test_wizard_offers_refresh_mode_field(self):
        html = Path("app/web/templates/_register_table_form.html").read_text(encoding="utf-8")
        assert 'id="rtfRefreshMode"' in html
        for value in ("on_change", "scheduled", "manual"):
            assert f'value="{value}"' in html

    def test_wizard_defaults_keboola_local_to_on_change(self):
        js = Path("app/web/static/js/register_table_form.js").read_text(encoding="utf-8")
        assert "refreshMode.value = 'on_change'" in js
