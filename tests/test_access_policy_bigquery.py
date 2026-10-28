"""Task 10 -- the BigQuery arm of table access policies (design doc §7):
transpile, named parameters, ordering, fail-closed.

Three things, each a class below:

(a) ``policied_relation(dialect="bigquery")`` transpiles the policy body to
    BigQuery Standard SQL (§7.2) -- direct-repository level, mirroring
    ``tests/test_access_policy_resolver.py``.
(b) ``run_bq_query_to_arrow`` threads ``query_parameters`` into the BQ job
    config (§7.1), and ``bq_query_parameters_from_policy_params`` builds the
    right parameter shape from a resolver's ``.params`` dict -- mocking the
    BQ client the same way ``tests/test_remote_select_bq_labels.py`` does.
(c) Fail-closed end to end: when the BQ execution for a policied
    ``query_mode='remote'`` table raises, ``/api/query`` must NOT fall back
    to an unfiltered execution (§7.4/§17) -- the response is an error, not
    200-with-rows, and the DuckDB-side analytics connection is never
    touched at all for that request.
"""

from __future__ import annotations

import pytest
from tests.helpers.analytics_catalog import GateCatalog

POLICY_SQL = (
    "SELECT * EXCLUDE (national_id), md5(email) AS email FROM invoices WHERE list_contains($user_groups, cost_center)"
)

REMOTE_POLICY_SQL = "SELECT * FROM invoices WHERE list_contains($user_groups, unit)"


# ---------------------------------------------------------------------------
# (a) Transpile arm
# ---------------------------------------------------------------------------


@pytest.fixture
def transpile_env(e2e_env):
    """A solo, non-admin user with a policied table, seeded directly
    through the repositories -- no HTTP client needed for this arm."""
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository
    from src.db import get_system_db

    conn = get_system_db()
    users = UserRepository(conn)
    users.create(id="u_solo", email="solo@example.com", name="Solo")

    groups = UserGroupsRepository(conn)
    finance_gid = groups.create(name="Finance")["id"]
    members = UserGroupMembersRepository(conn)
    members.add_member("u_solo", finance_gid, source="admin")

    registry = TableRegistryRepository(conn)
    registry.register(
        id="tbl_invoices",
        name="invoices",
        source_type="keboola",
        query_mode="local",
        server_only=True,
    )
    registry.set_access_policy("tbl_invoices", sql=POLICY_SQL, note="cost-centre filter", updated_by="admin")
    conn.close()

    return {"id": "u_solo", "email": "solo@example.com"}


class TestBigQueryTranspile:
    """(a) `policied_relation(dialect="bigquery")` transpiles the policy
    body -- verified against the SAME transformations the design doc's
    §7.2 worked example claims, on this repo's pinned sqlglot version."""

    def test_exclude_becomes_except(self, transpile_env):
        from src.access_policy import policied_relation

        result = policied_relation("tbl_invoices", transpile_env, dialect="bigquery")
        assert "EXCLUDE" not in result.relation_sql
        assert "EXCEPT" in result.relation_sql

    def test_md5_becomes_to_hex_md5(self, transpile_env):
        from src.access_policy import policied_relation

        result = policied_relation("tbl_invoices", transpile_env, dialect="bigquery")
        assert "TO_HEX(MD5(" in result.relation_sql

    def test_dollar_user_groups_becomes_at_user_groups(self, transpile_env):
        from src.access_policy import policied_relation

        result = policied_relation("tbl_invoices", transpile_env, dialect="bigquery")
        assert "$user_groups" not in result.relation_sql
        assert "@user_groups" in result.relation_sql

    def test_policied_true_and_params_are_the_same_identity_values_as_duckdb_arm(self, transpile_env):
        """§7.2: one authored policy, same bind VALUES on both dialects --
        only the SQL text differs, never the Python params dict shape."""
        from src.access_policy import policied_relation

        duckdb_result = policied_relation("tbl_invoices", transpile_env, dialect="duckdb")
        bq_result = policied_relation("tbl_invoices", transpile_env, dialect="bigquery")

        assert bq_result.policied is True
        assert bq_result.table_id == "tbl_invoices"
        assert bq_result.params == duckdb_result.params
        assert bq_result.relation_sql != duckdb_result.relation_sql

    def test_admin_bypass_holds_on_the_bigquery_dialect_too(self, seeded_app, transpile_env):
        """§12's admin bypass is identity resolution, not dialect-specific
        -- an admin gets the SAME unfiltered passthrough on either arm."""
        from src.access_policy import policied_relation
        from src.db import get_system_db
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.db import SYSTEM_ADMIN_GROUP

        conn = get_system_db()
        try:
            admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
            UserGroupMembersRepository(conn).add_member("u_admin_bq", admin_gid, source="system_seed")
            from src.repositories.users import UserRepository

            UserRepository(conn).create(id="u_admin_bq", email="admin-bq@example.com", name="Admin BQ")
        finally:
            conn.close()

        result = policied_relation(
            "tbl_invoices", {"id": "u_admin_bq", "email": "admin-bq@example.com"}, dialect="bigquery"
        )
        assert result.policied is False
        assert result.params == {}

    def test_a_transpile_failure_is_a_policy_error_not_a_raw_sqlglot_exception(self, e2e_env):
        """§16: an unrecoverable resolution failure is always the SAME
        table-scoped reason code, never an engine-internal exception type
        leaking past the resolver."""
        from src.access_policy import PolicyError, policied_relation
        from src.db import get_system_db
        from src.repositories.table_registry import TableRegistryRepository
        from src.repositories.users import UserRepository

        conn = get_system_db()
        UserRepository(conn).create(id="u_x", email="x@example.com", name="X")
        registry = TableRegistryRepository(conn)
        registry.register(id="tbl_bad", name="bad_policy_tbl", source_type="keboola", query_mode="local")
        # Deliberately unparseable-as-SQL text -- save-time validation (Task
        # 3) would reject this at write time; a direct repo write (as this
        # test does, matching every other fixture in this file) bypasses
        # that gate, which is exactly why the resolver -- not only the
        # validator -- must fail closed on a bad body.
        registry.set_access_policy("tbl_bad", sql="NOT VALID SQL (((", note="broken", updated_by="admin")
        conn.close()

        with pytest.raises(PolicyError) as exc_info:
            policied_relation("tbl_bad", {"id": "u_x", "email": "x@example.com"}, dialect="bigquery")
        assert exc_info.value.table_id == "tbl_bad"


# ---------------------------------------------------------------------------
# (b) Named parameters reach the BQ job config
# ---------------------------------------------------------------------------


class TestBqQueryParametersFromPolicyParams:
    """`bq_query_parameters_from_policy_params` builds the BigQuery
    parameter shapes `list_contains($user_groups, ...)`'s transpiled form
    (`EXISTS(SELECT 1 FROM UNNEST(@user_groups) ...)`) expects."""

    def test_scalar_values_become_scalar_query_parameters(self):
        from google.cloud import bigquery

        from connectors.bigquery.access import bq_query_parameters_from_policy_params

        params = bq_query_parameters_from_policy_params({"user_email": "a@example.com", "user_id": "u1"})
        by_name = {p.name: p for p in params}
        assert isinstance(by_name["user_email"], bigquery.ScalarQueryParameter)
        assert by_name["user_email"].value == "a@example.com"
        assert isinstance(by_name["user_id"], bigquery.ScalarQueryParameter)
        assert by_name["user_id"].value == "u1"

    def test_list_values_become_array_query_parameters(self):
        from google.cloud import bigquery

        from connectors.bigquery.access import bq_query_parameters_from_policy_params

        params = bq_query_parameters_from_policy_params({"user_groups": ["Finance", "Marketing"]})
        (p,) = params
        assert isinstance(p, bigquery.ArrayQueryParameter)
        assert p.name == "user_groups"
        assert p.values == ["Finance", "Marketing"]

    def test_empty_params_builds_an_empty_list(self):
        from connectors.bigquery.access import bq_query_parameters_from_policy_params

        assert bq_query_parameters_from_policy_params({}) == []


class TestRunBqQueryToArrowPassesQueryParameters:
    """`run_bq_query_to_arrow` threads `query_parameters` all the way into
    `QueryJobConfig` -- never string-interpolated into the SQL text."""

    def test_query_parameters_reach_the_job_config(self):
        import pyarrow as pa
        from google.cloud import bigquery

        from connectors.bigquery.access import BqAccess, BqProjects, run_bq_query_to_arrow

        captured = {}

        class _FakeJob:
            job_id = "j-1"
            total_bytes_processed = 10
            total_bytes_billed = 12

            def to_arrow(self, create_bqstorage_client=True):
                return pa.table({"c": [1]})

        class _FakeClient:
            def query(self, sql, job_config=None):
                captured["sql"] = sql
                captured["job_config"] = job_config
                return _FakeJob()

        bq = BqAccess(BqProjects(billing="bp", data="dp"), client_factory=lambda projects: _FakeClient())
        query_parameters = [
            bigquery.ScalarQueryParameter("user_email", "STRING", "a@example.com"),
            bigquery.ArrayQueryParameter("user_groups", "STRING", ["Finance"]),
        ]

        table, job_info = run_bq_query_to_arrow(
            bq,
            "SELECT 1 WHERE list_contains(@user_groups, unit)",
            query_parameters=query_parameters,
            labels={"agent_name": "query"},
        )

        assert table.num_rows == 1
        job_config = captured["job_config"]
        assert job_config.query_parameters == query_parameters
        assert job_config.labels == {"agent_name": "query"}
        # Values never got string-interpolated into the SQL text itself.
        assert "Finance" not in captured["sql"]
        assert job_info["bq_job_id"] == "j-1"

    def test_no_query_parameters_defaults_to_an_empty_list_not_none(self):
        """`QueryJobConfig(query_parameters=None)` is a different (invalid)
        shape than `query_parameters=[]` for some client versions -- the
        default must be the empty list, matching every OTHER (non-policied)
        `run_bq_query_to_arrow` caller that never passes this kwarg."""
        import pyarrow as pa

        from connectors.bigquery.access import BqAccess, BqProjects, run_bq_query_to_arrow

        captured = {}

        class _FakeJob:
            job_id = None
            total_bytes_processed = None
            total_bytes_billed = None

            def to_arrow(self, create_bqstorage_client=True):
                return pa.table({"c": [1]})

        class _FakeClient:
            def query(self, sql, job_config=None):
                captured["job_config"] = job_config
                return _FakeJob()

        bq = BqAccess(BqProjects(billing="bp", data="dp"), client_factory=lambda projects: _FakeClient())
        run_bq_query_to_arrow(bq, "SELECT 1", labels={})
        assert captured["job_config"].query_parameters == []


# ---------------------------------------------------------------------------
# (c) Fail-closed end to end via /api/query
# ---------------------------------------------------------------------------


@pytest.fixture
def policied_bq_invoices(seeded_app, monkeypatch):
    """One `query_mode='remote'` BigQuery table carrying `REMOTE_POLICY_SQL`,
    granted to a single non-admin user whose group is also the policy's
    filter value -- mirrors `test_access_policy_query_endpoint.py`'s
    `policied_orders` fixture, but for the remote/BQ arm."""
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.users import UserRepository
    from tests.conftest import grant_table_via_package

    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")

    conn = get_system_db()
    try:
        registry = TableRegistryRepository(conn)
        registry.register(
            id="bq.fin.invoices",
            name="invoices",
            source_type="bigquery",
            bucket="fin",
            source_table="invoices",
            query_mode="remote",
        )
        registry.set_access_policy("bq.fin.invoices", sql=REMOTE_POLICY_SQL, note="unit filter", updated_by="admin")

        users = UserRepository(conn)
        users.create(id="u_team_a", email="team-a@example.com", name="Team A")
        grant_table_via_package(conn, "bq.fin.invoices", "u_team_a", group_name="TeamA")
    finally:
        conn.close()

    return {
        **seeded_app,
        "team_a_token": create_access_token("u_team_a", "team-a@example.com"),
    }


@pytest.fixture
def stub_bq_for_endpoint(monkeypatch):
    """Mirrors `tests/test_query_remote_rewrite.py`'s fixture of the same
    name -- stubs the dry-run estimate + BQ project resolution so the
    request reaches the push-down-eligibility decision (`did_rewrite`)
    without issuing real RPCs."""
    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)

    class _FakeProjects:
        data = "test-data-prj"
        billing = "test-billing-prj"

    class _FakeBqAccess:
        projects = _FakeProjects()

    monkeypatch.setattr("app.api.query.get_bq_access", lambda: _FakeBqAccess(), raising=False)


class _RecordingStubAnalytics:
    """Stands in for `get_analytics_db_readonly()`.

    A non-admin caller's request legitimately makes a FEW analytics calls
    that have nothing to do with policy enforcement -- `_enforce_non_admin_sql_rbac`
    enumerates catalog views (`.fetchall()`) and attached catalogs
    (`.fetchone()`/`.fetchall()`) before this module ever reaches the
    policy branch. Those get an empty, harmless answer so that PRE-EXISTING
    RBAC bookkeeping doesn't itself crash the request with an unrelated
    error that would mask this test's actual signal.

    `fetchmany_calls` is the narrow, precise thing this test suite cares
    about: the SQL text of every call whose result was actually FETCHED
    via `.fetchmany()` -- the one method both the ATTACH-catalog execution
    path and the (removed, for policied queries) push-down retry use to
    hand back analyst-visible rows. If that list is empty, no execution
    path handed back rows for this request at all; if it is NOT empty
    despite a `run_bq_query_to_arrow` failure, the fallback fired and
    would have leaked whatever canned rows are returned below.
    """

    description = [("id",)]

    def __init__(self):
        self.fetchmany_calls: list[str] = []

    def execute(self, sql, *args, **kwargs):
        outer = self

        class _Result:
            def fetchall(self):
                return []

            def fetchone(self):
                return ("memory",) if "current_database()" in sql.lower() else None

            def fetchmany(self, _n):
                outer.fetchmany_calls.append(sql)
                return [("unfiltered-row-1",), ("unfiltered-row-2",), ("unfiltered-row-3",)]

        return _Result()

    def close(self):
        pass


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestFailClosedOnBigQueryExecutionFailure:
    """(c) A policied query_mode='remote' table whose BQ execution raises
    must deny, never degrade to the unfiltered original (§7.4, §17)."""

    def test_bq_failure_returns_an_error_with_no_rows_and_never_touches_analytics(
        self, policied_bq_invoices, stub_bq_for_endpoint, monkeypatch
    ):
        stub_analytics = _RecordingStubAnalytics()
        monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(stub_analytics), raising=False)

        def _raise(*a, **k):
            raise RuntimeError("BigQuery: access denied for policy-substituted query")

        monkeypatch.setattr("app.api.query.run_bq_query_to_arrow", _raise, raising=False)

        c = policied_bq_invoices["client"]
        r = c.post(
            "/api/query",
            json={"sql": "SELECT * FROM invoices"},
            headers=_auth(policied_bq_invoices["team_a_token"]),
        )

        assert r.status_code != 200, r.text
        assert r.status_code == 500, r.text
        body = r.json()
        assert body["detail"]["reason"] == "policy_error"
        assert body["detail"]["table"] == "bq.fin.invoices"
        assert "rows" not in body, "an error response must never carry a rows key"
        # The property this whole task exists to guarantee: the removed
        # fallback never fires. Not with request.sql, not with any
        # rewritten form of it -- no execution path handed rows back for
        # this request at all.
        assert stub_analytics.fetchmany_calls == [], (
            f"a row-returning execute() fired with {stub_analytics.fetchmany_calls!r} -- "
            "a policied remote-table query must never fall back to a "
            "DuckDB-side execution when its BigQuery job fails"
        )

    def test_original_unfiltered_sql_never_reaches_a_successful_execution(
        self, policied_bq_invoices, stub_bq_for_endpoint, monkeypatch
    ):
        """Same scenario, phrased as the task's own fail-closed check:
        `execute(request.sql)` -- or anything else -- is never called for
        the policied case, so it can never SUCCEED and leak rows either."""
        stub_analytics = _RecordingStubAnalytics()
        monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(stub_analytics), raising=False)
        monkeypatch.setattr(
            "app.api.query.run_bq_query_to_arrow",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bq down")),
            raising=False,
        )

        c = policied_bq_invoices["client"]
        original_sql = "SELECT * FROM invoices"
        r = c.post("/api/query", json={"sql": original_sql}, headers=_auth(policied_bq_invoices["team_a_token"]))

        assert r.status_code == 500, r.text
        assert original_sql not in stub_analytics.fetchmany_calls
        assert stub_analytics.fetchmany_calls == []


class TestEstimateOnlyPricesThePoliciedStatement:
    def test_dry_run_receives_the_policy_rewritten_sql_with_bound_parameters(
        self, policied_bq_invoices, stub_bq_for_endpoint, monkeypatch
    ):
        from app.api.query import get_bq_access, run_remote_select_to_arrow
        from app.api.v2_quota import _build_quota_tracker
        from src.db import get_system_db

        stub_analytics = _RecordingStubAnalytics()
        monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(stub_analytics), raising=False)
        monkeypatch.setattr(
            "app.api.query.run_bq_query_to_arrow",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("an estimate must not execute the statement")),
            raising=False,
        )
        captured = {}

        class _DryRun:
            bytes = 4096

        def _service_dry_run(bq, sql, *, labels=None, query_parameters=None):
            captured["sql"] = sql
            captured["params"] = query_parameters
            captured["labels"] = labels
            return _DryRun()

        monkeypatch.setattr("app.api.query.bq_references.service_dry_run", _service_dry_run)
        asserted = {}

        def _assert_service_statement(principal, bq, sql, *, labels=None, query_parameters=None):
            asserted["sql"] = sql
            asserted["params"] = query_parameters

        monkeypatch.setattr("app.api.query.bq_references.assert_service_statement", _assert_service_statement)

        conn = get_system_db()
        try:
            est = run_remote_select_to_arrow(
                conn,
                {"id": "u_team_a", "email": "team-a@example.com"},
                "SELECT * FROM invoices LIMIT 20",
                bq=get_bq_access(),
                quota=_build_quota_tracker(),
                estimate_only=True,
            )
        finally:
            conn.close()
        assert (est.engine, est.scan_bytes, est.result_rows) == ("bigquery", 4096, None)
        assert "`test-data-prj.fin.invoices`" in captured["sql"]
        assert "@user_groups" in captured["sql"]
        assert "LIMIT 20" in captured["sql"]
        assert "TeamA" not in captured["sql"]
        assert [p.name for p in captured["params"]] == ["user_groups"]
        assert captured["labels"]
        assert asserted == {"sql": captured["sql"], "params": captured["params"]}
        assert stub_analytics.fetchmany_calls == []

    def test_a_streamed_materialize_binds_the_same_parameters_batch_by_batch(
        self, policied_bq_invoices, stub_bq_for_endpoint, monkeypatch
    ):
        from contextlib import contextmanager

        import pyarrow as pa

        from app.api.query import get_bq_access, run_remote_select_to_arrow
        from src.db import get_system_db

        order: list = []

        class _SpyQuota:
            def check_daily_budget(self, user):
                pass

            @contextmanager
            def acquire(self, user):
                order.append("acquire")
                yield
                order.append("release")

            def record_bytes(self, user, n):
                pass

        stub_analytics = _RecordingStubAnalytics()
        monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(stub_analytics), raising=False)
        monkeypatch.setattr(
            "app.api.query.run_bq_query_to_arrow",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("a streamed scan must not materialize upstream")),
            raising=False,
        )
        monkeypatch.setattr("app.api.query.bq_references.assert_service_statement", lambda *a, **k: None)
        captured = {}
        batch = pa.record_batch({"unit": ["TeamA"]})

        def _stream(bq, sql, *, labels=None, query_parameters=None):
            captured["sql"] = sql
            captured["params"] = query_parameters
            return pa.RecordBatchReader.from_batches(batch.schema, [batch]), {"bq_job_id": "job-1"}

        monkeypatch.setattr("app.api.query.run_bq_query_to_arrow_stream", _stream, raising=False)

        def _consume(reader):
            order.append("consume")
            assert isinstance(reader, pa.RecordBatchReader)
            return reader.read_all()

        conn = get_system_db()
        try:
            table = run_remote_select_to_arrow(
                conn,
                {"id": "u_team_a", "email": "team-a@example.com"},
                "SELECT * FROM invoices",
                bq=get_bq_access(),
                quota=_SpyQuota(),
                consume=_consume,
            )
        finally:
            conn.close()
        assert table.column("unit").to_pylist() == ["TeamA"]
        assert order == ["acquire", "consume", "release"]
        assert "@user_groups" in captured["sql"]
        assert "TeamA" not in captured["sql"]
        assert [p.name for p in captured["params"]] == ["user_groups"]


class TestDryRunNeverRevealsPolicySql:
    def test_a_policied_table_withholds_the_rewritten_sql_for_the_caller_and_for_an_admin(
        self, policied_bq_invoices, stub_bq_for_endpoint, monkeypatch
    ):
        def _executed(*_args, **_kwargs):
            raise AssertionError("a dry run must not execute the statement on BigQuery")

        monkeypatch.setattr("app.api.query.run_bq_query_to_arrow", _executed, raising=False)

        for token in (policied_bq_invoices["team_a_token"], policied_bq_invoices["admin_token"]):
            r = policied_bq_invoices["client"].post(
                "/api/query",
                json={"sql": "SELECT * FROM invoices", "dry_run": True},
                headers=_auth(token),
            )

            assert r.status_code == 200, r.text
            body = r.json()
            assert body["dry_run"] is True
            assert body["engine"] == "bigquery"
            assert body["rewritten_sql"] is None
            assert body["rewritten_sql_withheld"] == "access_policy"
            assert "list_contains" not in r.text

    def test_a_policy_body_the_service_gate_refuses_is_refused_by_the_dry_run_too(
        self, policied_bq_invoices, stub_bq_for_endpoint, monkeypatch
    ):
        from src.source_access.refusals import SourceAccessRefusal

        def _refused(*_args, **_kwargs):
            raise SourceAccessRefusal("protected_in_source")

        monkeypatch.setattr("app.api.query.bq_references.assert_service_statement", _refused)
        headers = _auth(policied_bq_invoices["team_a_token"])
        client = policied_bq_invoices["client"]

        real = client.post("/api/query", json={"sql": "SELECT * FROM invoices"}, headers=headers)
        dry = client.post("/api/query", json={"sql": "SELECT * FROM invoices", "dry_run": True}, headers=headers)

        assert real.status_code == 403, real.text
        assert dry.status_code == real.status_code
        assert dry.json() == real.json()


class TestPushedDownStatementKeepsItsBigQuerySyntax:
    @pytest.fixture
    def archive(self, policied_bq_invoices, stub_bq_for_endpoint, monkeypatch):
        import pyarrow as pa

        from src.db import get_system_db
        from src.repositories.table_registry import TableRegistryRepository
        from tests.conftest import grant_table_via_package

        conn = get_system_db()
        try:
            TableRegistryRepository(conn).register(
                id="bq.archive.invoices",
                name="old_invoices",
                source_type="bigquery",
                bucket="archive",
                source_table="invoices",
                query_mode="remote",
            )
            grant_table_via_package(conn, "bq.archive.invoices", "u_team_a", group_name="TeamA")
        finally:
            conn.close()
        executed = []

        def _run(bq, sql, **kwargs):
            executed.append(sql)
            return pa.table({"id": [1]}), {}

        monkeypatch.setattr("app.api.query.run_bq_query_to_arrow", _run, raising=False)
        monkeypatch.setattr("app.api.query.bq_references.assert_service_statement", lambda *a, **k: None)
        return executed

    @pytest.mark.parametrize(
        "old", ["`test-data-prj.archive.invoices`", 'bq."archive"."invoices"'], ids=["backtick", "bq-path"]
    )
    def test_a_path_beside_a_policied_table_runs_with_only_the_policied_name_substituted(
        self, policied_bq_invoices, archive, old
    ):
        r = policied_bq_invoices["client"].post(
            "/api/query",
            json={"sql": f"SELECT DATE_TRUNC(i.d, MONTH) AS m FROM invoices AS i JOIN {old} AS o ON o.id = i.id"},
            headers=_auth(policied_bq_invoices["team_a_token"]),
        )

        assert r.status_code == 200, r.text
        assert archive == [
            (
                "SELECT * FROM (SELECT DATE_TRUNC(i.d, MONTH) AS m FROM (SELECT * FROM `test-data-prj.fin.invoices` "
                "WHERE EXISTS(SELECT 1 FROM UNNEST(@user_groups) AS _col WHERE _col = unit)) AS i "
                "JOIN `test-data-prj.archive.invoices` AS o ON o.id = i.id\n) AS _bqq_policy_outer LIMIT 1001"
            )
        ]

    def test_a_policied_read_bigquery_would_take_for_a_comment_is_denied(self, policied_bq_invoices, archive):
        r = policied_bq_invoices["client"].post(
            "/api/query",
            json={"sql": "SELECT o.id, #1, (SELECT max(unit) FROM invoices) AS leak\nFROM old_invoices AS o"},
            headers=_auth(policied_bq_invoices["team_a_token"]),
        )

        assert r.status_code == 500, r.text
        assert r.json()["detail"] == {"reason": "policy_error", "table": "bq.fin.invoices"}
        assert archive == []

    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT id FROM `test-data-prj.fin.invoices`",
            "SELECT i.id FROM invoices AS i JOIN `test-data-prj.fin.invoices` AS p USING (id)",
        ],
        ids=["path-only", "beside-its-name"],
    )
    def test_a_backtick_path_to_the_policied_table_is_refused(self, policied_bq_invoices, archive, sql):
        r = policied_bq_invoices["client"].post(
            "/api/query", json={"sql": sql}, headers=_auth(policied_bq_invoices["team_a_token"])
        )

        assert r.status_code == 403, r.text
        assert r.json()["detail"]["reason"] == "bq_path_policied"
        assert archive == []
