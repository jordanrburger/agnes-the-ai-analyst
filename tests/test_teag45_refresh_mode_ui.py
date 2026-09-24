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


class TestDevinRoundOne:
    """Regressions from the first review round on #2773."""

    def test_wizard_whole_table_payload_carries_the_refresh_choice(self):
        """Whole table (the default Keboola mode) registers `materialized`; its
        payload must carry `sync_schedule` like the other two branches, or the
        chosen `manual`/`on_change` silently became the hourly fallback."""
        js = Path("app/web/static/js/register_table_form.js").read_text(encoding="utf-8")
        whole = js.index(
            "query_mode: 'materialized', bucket: row.bucket, source_table: row.sourceTable,\n          server_only: s.serverOnly,\n        });"
        )
        assert "base.sync_schedule = s.syncSchedule;" in js[:whole], (
            "set on `base` before the Whole table branch returns it"
        )

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("", 15), ("900", 15), ("60", 1), ("15m", 15), ("0", 15), ("-5", 15), ("30", 1), ("7200", 120)],
    )
    def test_sync_cycle_hint_never_raises_on_a_bad_interval(self, monkeypatch, raw, expected):
        from app.web.router import _sync_cycle_minutes_for_display

        monkeypatch.setenv("SCHEDULER_DATA_REFRESH_INTERVAL", raw)
        assert _sync_cycle_minutes_for_display() == expected

    def test_nudge_survives_a_partial_bulk_failure(self):
        html = Path("app/web/templates/admin_tables.html").read_text(encoding="utf-8")
        apply_block = html[html.index("applyBtn.onclick = async function()") :]
        apply_block = apply_block[: apply_block.index("var dismissBtn")]
        # The dismiss marker is written only after the `failed` early return.
        assert apply_block.index("applyBtn.disabled = false;") < apply_block.index(
            "sessionStorage.setItem(REFRESH_MODE_NUDGE_DISMISS_KEY"
        )
        assert "return;" in apply_block[: apply_block.index("sessionStorage.setItem(REFRESH_MODE_NUDGE_DISMISS_KEY")]


class TestDevinRoundTwo:
    """Regressions from the second review round on #2773."""

    def test_freshness_fields_are_gated_on_keboola_ownership(self):
        """The sidecar / `_meta` maps are keyed by NAME; a BigQuery row that
        shares a Keboola table's name must not inherit its stamps."""
        from app.api.admin import keboola_freshness_fields

        sidecar = {"orders": {"upstream_changed_at": "U", "last_checked_at": "C", "last_check_outcome": "skipped"}}
        downloaded = {"orders": "D"}
        kb_local = keboola_freshness_fields(
            {"name": "orders", "source_type": "keboola", "query_mode": "local"}, {"last_sync": "S"}, sidecar, downloaded
        )
        assert kb_local == {
            "upstream_changed_at": "U",
            "last_checked_at": "C",
            "last_check_outcome": "skipped",
            "downloaded_at": "D",
        }
        kb_mat = keboola_freshness_fields(
            {"name": "orders", "source_type": "keboola", "query_mode": "materialized"},
            {"last_sync": "S"},
            sidecar,
            downloaded,
        )
        assert kb_mat["downloaded_at"] == "S", "a materialized row's export time is its own sync_state.last_sync"
        assert kb_mat["upstream_changed_at"] == "U"
        bq = keboola_freshness_fields(
            {"name": "orders", "source_type": "bigquery", "query_mode": "materialized"},
            {"last_sync": "S"},
            sidecar,
            downloaded,
        )
        assert bq == {
            "upstream_changed_at": None,
            "last_checked_at": None,
            "last_check_outcome": None,
            "downloaded_at": None,
        }
        remote = keboola_freshness_fields(
            {"name": "orders", "source_type": "keboola", "query_mode": "remote"},
            {"last_sync": "S"},
            sidecar,
            downloaded,
        )
        assert remote["downloaded_at"] is None

    def test_all_three_listing_surfaces_use_the_shared_helper(self):
        for path in ("app/api/admin.py", "app/api/catalog.py", "app/api/v2_catalog.py"):
            src = Path(path).read_text(encoding="utf-8")
            assert "keboola_freshness_fields(" in src, path

    def test_sync_page_escapes_a_non_date_freshness_value(self):
        html = Path("app/web/templates/admin_sync.html").read_text(encoding="utf-8")
        fmt = html[html.index("function fmtDate(s)") :]
        fmt = fmt[: fmt.index("}\n\n")]
        assert "return esc(s);" in fmt
        assert "return s;" not in fmt


class TestDevinRoundThree:
    """Regressions from the third review round on #2773."""

    @pytest.mark.parametrize(
        ("row", "expected_schedule", "expected_mode"),
        [
            ({"query_mode": "local", "sync_schedule": None}, None, "always"),
            ({"query_mode": "local", "sync_schedule": "on_change"}, "on_change", "on_change"),
            ({"query_mode": "materialized", "sync_schedule": None}, "every 1h", "scheduled"),
            ({"query_mode": "materialized", "sync_schedule": ""}, "every 1h", "scheduled"),
            ({"query_mode": "materialized", "sync_schedule": "manual"}, "manual", "manual"),
            ({"query_mode": "remote", "sync_schedule": None}, None, "remote"),
            ({"query_mode": "remote", "sync_schedule": "every 5m"}, "every 5m", "remote"),
        ],
    )
    def test_effective_schedule_and_refresh_mode_follow_query_mode(
        self, monkeypatch, row, expected_schedule, expected_mode
    ):
        """A materialized row with no stored schedule runs on the hourly
        fallback, so that — not "every sweep" — is what every surface says."""
        from src.scheduler import effective_sync_schedule, refresh_mode_for_row

        monkeypatch.delenv("AGNES_DEFAULT_SYNC_SCHEDULE", raising=False)
        assert effective_sync_schedule(row) == expected_schedule
        assert refresh_mode_for_row(row) == expected_mode

    def test_operator_default_schedule_is_the_materialized_fallback(self, monkeypatch):
        from src.scheduler import effective_sync_schedule

        monkeypatch.setenv("AGNES_DEFAULT_SYNC_SCHEDULE", "daily 03:00")
        assert effective_sync_schedule({"query_mode": "materialized", "sync_schedule": None}) == "daily 03:00"

    def test_registry_labels_a_materialized_row_by_its_effective_cadence(self, seeded_app):
        c = seeded_app["client"]
        payload = _kb_local_payload("kbc_whole")
        payload["query_mode"] = "materialized"
        r = c.post("/api/admin/register-table", json=payload, headers=_auth(seeded_app["admin_token"]))
        assert r.status_code in (200, 201), r.text
        rows = {
            t["name"]: t
            for t in c.get("/api/admin/registry", headers=_auth(seeded_app["admin_token"])).json()["tables"]
        }
        assert rows["kbc_whole"]["refresh_mode"] == "scheduled"
        assert rows["kbc_whole"]["effective_sync_schedule"] == "every 1h"
        assert rows["kbc_whole"]["sync_schedule"] in (None, "")
        cat = {
            t["name"]: t
            for t in c.get("/api/catalog/tables", headers=_auth(seeded_app["admin_token"])).json()["tables"]
        }
        assert cat["kbc_whole"]["refresh_mode"] == "scheduled"

    def test_nudge_is_keyed_on_the_stored_schedule_and_covers_materialized_rows(self):
        html = Path("app/web/templates/admin_tables.html").read_text(encoding="utf-8")
        block = html[html.index("function _renderRefreshModeNudge") :]
        block = block[: block.index("if (!stale.length)")]
        assert "t.query_mode === 'materialized'" in block
        assert "!((t.sync_schedule || '').trim())" in block
        assert "refresh_mode" not in block.split("var stale")[1], "eligibility must not use the display classification"

    def test_scheduled_without_an_expression_is_refused_in_both_save_paths(self):
        html = Path("app/web/templates/admin_tables.html").read_text(encoding="utf-8")
        fn = html[html.index("function _getEditKbSyncScheduleValue()") :]
        fn = fn[: fn.index("function _getEditKbStrategy")]
        assert "mode === 'scheduled' && !expr" in fn and "throw new Error(" in fn
        js = Path("app/web/static/js/register_table_form.js").read_text(encoding="utf-8")
        submit = js[js.index("async function submit()") :]
        assert "refreshMode === 'scheduled' && !settings.syncSchedule" in submit
        assert submit.index("refreshMode === 'scheduled'") < submit.index("buildPayload(row, state.mode, settings)")

    def test_sync_page_labels_remote_rows_and_uses_the_effective_schedule(self):
        html = Path("app/web/templates/admin_sync.html").read_text(encoding="utf-8")
        assert 'remote: "live (remote)"' in html
        assert "r.effective_sync_schedule || r.sync_schedule" in html


class TestDevinRoundFour:
    def test_legacy_keboola_row_with_empty_source_type_keeps_its_freshness(self):
        """`_is_keboola_row` reads an empty `source_type` as Keboola (the column
        post-dates the connector) and the sweep stamps such a row; the listing
        helper must attach those stamps too, while still refusing an
        explicitly foreign source."""
        from app.api.admin import keboola_freshness_fields

        sidecar = {"orders": {"upstream_changed_at": "U", "last_checked_at": "C", "last_check_outcome": "skipped"}}
        for legacy in (
            {"name": "orders", "query_mode": "local"},
            {"name": "orders", "source_type": None, "query_mode": "local"},
            {"name": "orders", "source_type": "", "query_mode": "local"},
        ):
            out = keboola_freshness_fields(legacy, None, sidecar, {"orders": "D"})
            assert out["downloaded_at"] == "D" and out["last_checked_at"] == "C", legacy
        foreign = keboola_freshness_fields(
            {"name": "orders", "source_type": "snowflake", "query_mode": "local"}, None, sidecar, {"orders": "D"}
        )
        assert foreign["downloaded_at"] is None and foreign["last_checked_at"] is None
        # A MATERIALIZED row with no source_type is dispatched to BigQuery by
        # `_run_materialized_pass` (`row.get("source_type") or "bigquery"`),
        # so its sync_state.last_sync is a BigQuery materialization, not a
        # Keboola download.
        bq_legacy = keboola_freshness_fields(
            {"name": "orders", "query_mode": "materialized"}, {"last_sync": "S"}, sidecar, {"orders": "D"}
        )
        assert bq_legacy == {
            "upstream_changed_at": None,
            "last_checked_at": None,
            "last_check_outcome": None,
            "downloaded_at": None,
        }

    def test_one_changelog_fragment_for_the_feature(self):
        frags = sorted(p.name for p in Path("changelog.d").glob("teag-45-refresh-mode*.md"))
        assert frags == ["teag-45-refresh-mode.md"]
