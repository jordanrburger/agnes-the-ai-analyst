# tests/test_v2_scan_estimate.py
from unittest.mock import MagicMock
import pytest
from fastapi import HTTPException


@pytest.fixture
def db_at_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db as db_module
    yield db_module


def _seed(conn):
    _ensure_admin1(conn)
    from src.repositories.table_registry import TableRegistryRepository
    TableRegistryRepository(conn).register(
        id="bq_view", name="bq_view", source_type="bigquery",
        bucket="ds", source_table="bq_view", query_mode="remote",
    )


def _ensure_admin1(conn):
    """Seed an admin user with id='admin1' + Admin group membership so
    {"id": "admin1", ...} dicts pass the can_access admin shortcut."""
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories.users import UserRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    if UserRepository(conn).get_by_id('admin1') is None:
        UserRepository(conn).create(id='admin1', email='admin1@test.com', name='Admin')
    admin_gid = conn.execute(
        'SELECT id FROM user_groups WHERE name = ?', [SYSTEM_ADMIN_GROUP]
    ).fetchone()
    if admin_gid:
        UserGroupMembersRepository(conn).add_member(
            'admin1', admin_gid[0], source='system_seed',
        )


def _bq(billing="billing-proj", data="data-proj"):
    """Build a BqAccess wired to default factories. For tests that monkeypatch
    `_bq_dry_run_bytes` whole, the inner factories are never called."""
    from connectors.bigquery.access import BqAccess, BqProjects
    return BqAccess(BqProjects(billing=billing, data=data))


class TestFromQueryEstimate:
    @staticmethod
    def _switch_on(monkeypatch):
        from app import switches

        real = switches.switch_value
        monkeypatch.setattr(
            switches, "switch_value", lambda name: True if name == "access_policy_remote_surfaces" else real(name)
        )

    def test_switch_on_prices_the_from_query_statement_not_the_whole_table(self, db_at_tmp, monkeypatch):
        from app.api import v2_scan
        from app.api.query import RemoteSelectEstimate

        self._switch_on(monkeypatch)
        monkeypatch.setattr(v2_scan, "_bq_dry_run_bytes", lambda *a, **kw: pytest.fail("whole-table dry run ran"))
        captured = {}

        def _remote_select(conn, user, sql, *, bq, quota, policy_info=None, estimate_only=False, consume=None):
            captured["sql"] = sql
            captured["estimate_only"] = estimate_only
            return RemoteSelectEstimate(engine="bigquery", scan_bytes=2048)

        monkeypatch.setattr("app.api.query.run_remote_select_to_arrow", _remote_select)

        conn = db_at_tmp.get_system_db()
        try:
            _seed(conn)
            user = {"id": "admin1", "email": "a@x.com"}
            req = {"table_id": "snap_x", "as": "snap_x", "from_query": "SELECT * FROM bq_view LIMIT 20"}
            res = v2_scan.estimate(conn, user, req, bq=_bq())
        finally:
            conn.close()
        assert captured == {"sql": "SELECT * FROM bq_view LIMIT 20", "estimate_only": True}
        assert res["engine"] == "bigquery"
        assert res["estimated_scan_bytes"] == 2048
        assert res["bq_cost_estimate_usd"] == round(2048 / 1_099_511_627_776 * 5.0, 4)
        assert res["table_id"] == "snap_x"

    def test_attach_backed_remote_source_reports_unknown_bytes_not_zero(self, db_at_tmp, monkeypatch):
        from app.api import v2_scan
        from app.api.query import _attach_backed_engine, _bigquery_name_reading, _estimate_remote_select
        from src.repositories.table_registry import TableRegistryRepository

        conn = db_at_tmp.get_system_db()
        try:
            _seed(conn)
            TableRegistryRepository(conn).register(
                id="sf_orders", name="sf_orders", source_type="snowflake", bucket="s", source_table="o", query_mode="remote"
            )
            monkeypatch.setattr("src.repositories.table_registry_repo", lambda: TableRegistryRepository(conn))

            def engine_of(sql):
                return _attach_backed_engine(sql, _bigquery_name_reading(sql.lower()))

            assert engine_of("SELECT * FROM sf_orders") == "snowflake"
            assert engine_of('SELECT 1 FROM kbc."in.c-x"."t"') == "keboola"
            assert engine_of("SELECT * FROM bq_view") is None
            assert engine_of("SELECT 'sf_orders' AS label") is None
        finally:
            conn.close()
        est = _estimate_remote_select(
            "SELECT * FROM sf_orders",
            {"id": "admin1"},
            None,
            None,
            None,
            engine=None,
            dry_run_set=[],
            name_lookups=[],
            policied_table_ids=[],
            bq_routing=None,
            attach_engine="snowflake",
        )
        assert (est.engine, est.scan_bytes) == ("snowflake", None)
        payload = v2_scan._estimate_payload("snap", est, result_rows=None, avg_row_bytes=None)
        assert payload["estimated_scan_bytes"] is None
        assert payload["bq_cost_estimate_usd"] is None

    def test_switch_off_still_prices_the_whole_table(self, db_at_tmp, monkeypatch):
        from app.api import v2_scan

        captured = {}

        def _dry_run(bq, sql, **kw):
            captured["sql"] = sql
            return 4_400_000_000

        monkeypatch.setattr(v2_scan, "_bq_dry_run_bytes", _dry_run)
        monkeypatch.setattr(v2_scan, "_resolve_schema", lambda *a, **kw: {"event_date": "DATE"})

        conn = db_at_tmp.get_system_db()
        try:
            _seed(conn)
            user = {"id": "admin1", "email": "a@x.com"}
            req = {"table_id": "bq_view", "from_query": "SELECT * FROM bq_view LIMIT 20"}
            res = v2_scan.estimate(conn, user, req, bq=_bq())
        finally:
            conn.close()
        assert "LIMIT 20" not in captured["sql"]
        assert res["estimated_scan_bytes"] == 4_400_000_000


class TestScanEstimate:
    def test_returns_scan_bytes_for_bq(self, db_at_tmp, monkeypatch):
        from app.api import v2_scan
        monkeypatch.setattr(
            v2_scan, "_bq_dry_run_bytes",
            lambda bq, sql, **kw: 4_400_000_000,
        )
        # Stub the schema fetch the validator uses
        monkeypatch.setattr(
            v2_scan, "_resolve_schema",
            lambda *a, **kw: {"event_date": "DATE", "country_code": "STRING"},
        )

        conn = db_at_tmp.get_system_db()
        try:
            _seed(conn)
            user = {"id": "admin1", "email": "a@x.com"}
            req = {
                "table_id": "bq_view",
                "select": ["event_date", "country_code"],
                "where": "event_date > DATE '2026-01-01'",
                "limit": 1000000,
            }
            data = v2_scan.estimate(conn, user, req, bq=_bq(data="proj"))
        finally:
            conn.close()
        assert data["estimated_scan_bytes"] == 4_400_000_000
        assert "estimated_result_rows" in data
        assert "bq_cost_estimate_usd" in data


class TestBqAccessErrors:
    """Issue #134: structured 502/400 translation on BQ errors in dry-run path.

    These tests exercise the REAL translation path through `BqAccess` +
    `translate_bq_error` by injecting a MagicMock BQ client via the
    `bq_access` fixture. That's the production path — Phase 1 monkeypatches
    of `_bq_dry_run_bytes` whole would skip the translation logic and only
    test the outer wrap (which has been removed in Phase 2)."""

    def test_scan_estimate_returns_502_on_bq_forbidden_serviceusage(self, db_at_tmp, bq_access):
        """When the BQ client raises Forbidden mentioning serviceusage, the
        endpoint must translate to HTTP 502 with `cross_project_forbidden`
        and a hint that mentions billing_project."""
        from app.api import v2_scan
        from google.api_core.exceptions import Forbidden

        mock_client = MagicMock()
        mock_client.query.side_effect = Forbidden(
            "Permission denied: serviceusage.services.use on project foo"
        )
        bq = bq_access(client=mock_client, billing="billing-proj", data="data-proj")

        conn = db_at_tmp.get_system_db()
        try:
            _seed(conn)
            user = {"id": "admin1", "email": "a@x.com"}
            req = {
                "table_id": "bq_view",
                "select": ["event_date", "country_code"],
                "where": "event_date > DATE '2026-01-01'",
                "limit": 1000,
            }
            # Stub schema since build_schema queries BQ INFORMATION_SCHEMA
            from unittest.mock import patch
            with patch.object(
                v2_scan, "_resolve_schema",
                lambda *a, **kw: {"event_date": "DATE", "country_code": "STRING"},
            ):
                with pytest.raises(HTTPException) as exc_info:
                    (
                        v2_scan.scan_estimate_endpoint(raw=req, user=user, conn=conn, bq=bq)
                    )
        finally:
            conn.close()

        assert exc_info.value.status_code == 502
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        assert detail["error"] == "cross_project_forbidden"
        assert "hint" in detail["details"]
        assert "billing_project" in detail["details"]["hint"].lower()

    def test_scan_estimate_returns_502_on_bq_forbidden_non_serviceusage(self, db_at_tmp, bq_access):
        """A Forbidden that is NOT about serviceusage (e.g. dataset-level ACL)
        still becomes a 502, but with `bq_forbidden`."""
        from app.api import v2_scan
        from google.api_core.exceptions import Forbidden

        mock_client = MagicMock()
        mock_client.query.side_effect = Forbidden(
            "Access Denied: Table foo.bar.baz: User does not have permission"
        )
        bq = bq_access(client=mock_client, billing="billing-proj", data="data-proj")

        conn = db_at_tmp.get_system_db()
        try:
            _seed(conn)
            user = {"id": "admin1", "email": "a@x.com"}
            req = {
                "table_id": "bq_view",
                "select": ["event_date"],
            }
            from unittest.mock import patch
            with patch.object(
                v2_scan, "_resolve_schema",
                lambda *a, **kw: {"event_date": "DATE", "country_code": "STRING"},
            ):
                with pytest.raises(HTTPException) as exc_info:
                    (
                        v2_scan.scan_estimate_endpoint(raw=req, user=user, conn=conn, bq=bq)
                    )
        finally:
            conn.close()

        assert exc_info.value.status_code == 502
        assert exc_info.value.detail["error"] == "bq_forbidden"

    def test_scan_estimate_returns_400_on_bq_bad_request(self, db_at_tmp, bq_access):
        """`/scan/estimate` SQL is user-derived (built from req.select/where/order_by),
        so a BQ BadRequest must surface as HTTP 400 with `bq_bad_request`."""
        from app.api import v2_scan
        from google.api_core.exceptions import BadRequest

        mock_client = MagicMock()
        mock_client.query.side_effect = BadRequest(
            "Syntax error: unexpected token at line 1, column 5"
        )
        bq = bq_access(client=mock_client, billing="billing-proj", data="data-proj")

        conn = db_at_tmp.get_system_db()
        try:
            _seed(conn)
            user = {"id": "admin1", "email": "a@x.com"}
            req = {
                "table_id": "bq_view",
                "select": ["event_date"],
            }
            from unittest.mock import patch
            with patch.object(
                v2_scan, "_resolve_schema",
                lambda *a, **kw: {"event_date": "DATE", "country_code": "STRING"},
            ):
                with pytest.raises(HTTPException) as exc_info:
                    (
                        v2_scan.scan_estimate_endpoint(raw=req, user=user, conn=conn, bq=bq)
                    )
        finally:
            conn.close()

        assert exc_info.value.status_code == 400
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        assert detail["error"] == "bq_bad_request"
        assert "Syntax error" in detail["message"]


class TestMalformedRequest:
    def test_estimate_without_table_id_names_the_field_not_pydantic(self, db_at_tmp, bq_access):
        from app.api import v2_scan

        conn = db_at_tmp.get_system_db()
        try:
            with pytest.raises(HTTPException) as exc_info:
                v2_scan.scan_estimate_endpoint(
                    raw={"select": ["x"]}, user={"id": "admin1", "email": "a@x.com"}, conn=conn, bq=bq_access(client=MagicMock())
                )
        finally:
            conn.close()

        assert exc_info.value.status_code == 400
        detail = str(exc_info.value.detail)
        assert "table_id" in detail
        assert "pydantic" not in detail


class TestMaterializedEstimate:
    def test_materialized_estimate_zero_cost_without_bq_dry_run(self, db_at_tmp, monkeypatch):
        """A `query_mode='materialized'` BQ row is served from the server-side
        parquet, so /scan/estimate must report zero scan cost and never run a
        BQ dry-run (the raising patch proves it). Mirrors the run_scan routing."""
        from app.api import v2_scan

        def _boom(*a, **kw):
            raise AssertionError("BQ dry-run must not run for a materialized row")

        monkeypatch.setattr(v2_scan, "_bq_dry_run_bytes", _boom)
        monkeypatch.setattr(
            v2_scan,
            "_resolve_schema",
            lambda *a, **kw: {"v": "INT64", "d": "DATE"},
        )
        conn = db_at_tmp.get_system_db()
        try:
            _ensure_admin1(conn)
            from src.repositories.table_registry import TableRegistryRepository

            TableRegistryRepository(conn).register(
                id="mat_t", name="mat_t", source_type="bigquery",
                bucket="ds", source_table="raw_events", query_mode="materialized",
            )
            user = {"id": "admin1", "email": "a@x.com"}
            req = {
                "table_id": "mat_t",
                "select": ["v"],
                # BQ-flavor predicate must still validate on the estimate path
                "where": "d >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)",
            }
            data = v2_scan.estimate(conn, user, req, bq=_bq(data="proj"))
        finally:
            conn.close()
        assert data["estimated_scan_bytes"] == 0
        assert data["bq_cost_estimate_usd"] == 0.0
