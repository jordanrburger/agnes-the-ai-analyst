"""Tests for connectors/bigquery/access.py — the BqAccess facade."""

import threading

import pytest


class TestTranslateBqError:
    def setup_method(self):
        from connectors.bigquery.access import BqProjects

        self.projects = BqProjects(billing="bill", data="data")

    def test_passes_through_BqAccessError(self):
        """CRITICAL: bq.client() / bq.duckdb_session() raise BqAccessError directly
        for bq_lib_missing / auth_failed. translate_bq_error must pass them through,
        not reclassify as 'unknown' and re-raise."""
        from connectors.bigquery.access import BqAccessError, translate_bq_error

        original = BqAccessError("bq_lib_missing", "no google lib")
        result = translate_bq_error(original, self.projects, bad_request_status="client_error")
        assert result is original

    def test_forbidden_serviceusage_to_cross_project(self):
        from google.api_core.exceptions import Forbidden

        from connectors.bigquery.access import translate_bq_error

        e = Forbidden("Permission denied: serviceusage.services.use on project foo")
        result = translate_bq_error(e, self.projects, bad_request_status="client_error")
        assert result.kind == "cross_project_forbidden"
        assert "billing_project" in result.details
        assert "hint" in result.details

    def test_forbidden_diff_projects_no_serviceusage_still_bq_forbidden(self):
        """billing != data is the NORMAL cross-project setup, not a signal of failure.
        Heuristic must rely on 'serviceusage' substring only."""
        from google.api_core.exceptions import Forbidden

        from connectors.bigquery.access import BqProjects, translate_bq_error

        e = Forbidden("Permission denied on table-level ACL")
        result = translate_bq_error(e, BqProjects(billing="b", data="d"), bad_request_status="client_error")
        assert result.kind == "bq_forbidden"  # NOT cross_project_forbidden

    def test_bad_request_client_error_to_bq_bad_request_400(self):
        from google.api_core.exceptions import BadRequest

        from connectors.bigquery.access import BqAccessError, translate_bq_error

        e = BadRequest("Syntax error at line 1")
        result = translate_bq_error(e, self.projects, bad_request_status="client_error")
        assert result.kind == "bq_bad_request"
        assert BqAccessError.HTTP_STATUS[result.kind] == 400

    def test_bad_request_upstream_error_to_bq_upstream_error_502(self):
        from google.api_core.exceptions import BadRequest

        from connectors.bigquery.access import BqAccessError, translate_bq_error

        e = BadRequest("malformed identifier")
        result = translate_bq_error(e, self.projects, bad_request_status="upstream_error")
        assert result.kind == "bq_upstream_error"
        assert BqAccessError.HTTP_STATUS[result.kind] == 502

    def test_other_google_api_error_to_bq_upstream_error(self):
        from google.api_core.exceptions import InternalServerError

        from connectors.bigquery.access import translate_bq_error

        e = InternalServerError("BQ borked")
        result = translate_bq_error(e, self.projects, bad_request_status="client_error")
        assert result.kind == "bq_upstream_error"

    def test_unknown_exception_reraises(self):
        from connectors.bigquery.access import translate_bq_error

        with pytest.raises(RuntimeError, match="oops"):
            translate_bq_error(RuntimeError("oops"), self.projects, bad_request_status="client_error")

    def test_duckdb_native_forbidden_classified_via_string_match(self):
        """The DuckDB bigquery extension is a C++ plugin making its own HTTP
        calls; BQ 403 arrives as duckdb.IOException with 'Forbidden' / '403'
        in the message, NOT as gax.Forbidden. Last-resort heuristic must
        classify these so /scan, /sample, /schema don't fall back to bare 500
        in production. Devin ANALYSIS on PR #138 review."""
        from connectors.bigquery.access import translate_bq_error

        # Simulate what duckdb.IOException looks like — a plain Exception with
        # the BQ error text embedded by the C++ extension's HTTP layer.
        e = Exception("HTTP 403 Forbidden: serviceusage.services.use denied on project x")
        result = translate_bq_error(e, self.projects, bad_request_status="upstream_error")
        assert result.kind == "cross_project_forbidden"
        assert "billing_project" in result.details

    def test_duckdb_native_bad_request_classified_via_string_match(self):
        from connectors.bigquery.access import translate_bq_error

        e = Exception("400 Bad Request: Syntax error at line 1")
        result = translate_bq_error(e, self.projects, bad_request_status="client_error")
        assert result.kind == "bq_bad_request"

    def test_response_too_large_via_gax_bad_request(self):
        """BQ ``responseTooLarge`` arrives as ``gax.BadRequest`` (HTTP 400
        with a specific `reason` field). Pre-fix this fell through to the
        generic ``bq_bad_request`` mapping — surfacing as a 400 with the
        raw upstream message and no actionable hint. Now it routes to a
        dedicated ``bq_response_too_large`` kind whose message tells the
        user exactly what to do (narrow WHERE / aggregate / use materialized).
        """
        from google.api_core.exceptions import BadRequest

        from connectors.bigquery.access import translate_bq_error

        e = BadRequest("Response too large to return. Consider setting allowLargeResults to true ...")
        result = translate_bq_error(
            e,
            self.projects,
            bad_request_status="client_error",
        )
        assert result.kind == "bq_response_too_large", (
            f"got {result.kind!r}; expected dedicated mapping for "
            "'Response too large' to avoid the generic bq_bad_request 400 "
            "with no actionable hint"
        )
        # User-facing message must point at the actionable remediations,
        # not just echo the raw BQ string.
        assert "exceeded" in result.message.lower() or "too large" in result.message.lower()
        assert (
            "where" in result.message.lower()
            or "aggregate" in result.message.lower()
            or "materialized" in result.message.lower()
        )
        # Original upstream text preserved in details for operator debugging.
        assert "original" in result.details
        assert "Response too large" in result.details["original"]

    def test_response_too_large_via_duckdb_native_string(self):
        """DuckDB-native exceptions (the BQ extension's C++ HTTP path)
        carry the same 'Response too large' marker in plain ``Exception``
        messages — must classify the same way as the gax.BadRequest case."""
        from connectors.bigquery.access import translate_bq_error

        e = Exception("HTTP 400: Response too large to return.")
        result = translate_bq_error(
            e,
            self.projects,
            bad_request_status="upstream_error",
        )
        assert result.kind == "bq_response_too_large"

    @pytest.mark.parametrize(
        "msg",
        [
            pytest.param("Not Found: Dataset myproject:foo", id="docs-sample"),
            pytest.param(
                "Binder Error: Query execution failed: Not found: Dataset my-proj:my_dataset was not found in location US",
                id="FAI-22-dataset-with-location",
            ),
            pytest.param(
                "404 Not found: Table my-proj:my_dataset.my_table was not found in location us-east1",
                id="table-with-location",
            ),
            pytest.param("BigQuery error: dataset missing [notFound]", id="bare-notFound-reason"),
        ],
    )
    def test_duckdb_native_not_found_classified_via_string_match(self, msg):
        """BQ 'dataset/table/job not found' (reason=notFound, HTTP 404) arrives
        as a DuckDB-native BinderException (the BQ extension's C++ HTTP layer)
        with no 403/400/'bad request' marker — pre-fix it fell through to the
        bare re-raise and surfaced as HTTP 500 on /api/v2/sample. Must classify
        as bq_upstream_error (502). Covers the documented variants: 'Not found:
        Dataset/Table', the 'was not found in location' suffix, and the bare
        [notFound] reason token."""
        from connectors.bigquery.access import translate_bq_error

        e = Exception(msg)
        result = translate_bq_error(e, self.projects, bad_request_status="upstream_error")
        assert result.kind == "bq_upstream_error"

    def test_duckdb_catalog_does_not_exist_still_reraises(self):
        """'does not exist' is DuckDB-native catalog wording (e.g. a local view
        typo), NOT a BQ notFound reason — must re-raise as a genuine bug, not
        masquerade as bq_upstream_error. Guards against over-broad matching."""
        from connectors.bigquery.access import translate_bq_error

        e = RuntimeError("Catalog Error: Table with name foo does not exist")
        with pytest.raises(RuntimeError, match="does not exist"):
            translate_bq_error(e, self.projects, bad_request_status="upstream_error")


class TestDefaultClientFactory:
    @pytest.fixture
    def fake_client(self, monkeypatch):
        import google.api_core.client_options as co_mod
        import google.cloud.bigquery as bq_mod

        captured = {}

        class FakeClientOptions:
            def __init__(self, **kwargs):
                captured["client_options_kwargs"] = kwargs

        class FakeClient:
            def __init__(self, project, credentials, client_options):
                captured["project"] = project
                captured["credentials"] = credentials

        monkeypatch.setattr(bq_mod, "Client", FakeClient)
        monkeypatch.setattr(co_mod, "ClientOptions", FakeClientOptions)
        monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
        return captured

    def test_constructs_client_with_billing_project_as_quota(self, monkeypatch, fake_client):
        """quota_project_id must be projects.billing, NOT projects.data."""
        import connectors.bigquery.auth as auth_mod
        from connectors.bigquery.access import BqProjects, _default_client_factory

        monkeypatch.setattr(auth_mod, "resolve_credentials", lambda: "creds")

        _default_client_factory(BqProjects(billing="bill", data="data"))

        assert fake_client["project"] == "bill"
        assert fake_client["client_options_kwargs"]["quota_project_id"] == "bill"

    def test_vault_key_wins_over_ambient_adc(self, monkeypatch, fake_client):
        """TEAG-1936: on a GCE VM ADC always resolves to the VM's identity, so
        the vault key must be tried before it, as the DuckDB token path does."""
        import connectors.bigquery.auth as auth_mod
        from connectors.bigquery.access import BqProjects, _default_client_factory

        monkeypatch.setattr(auth_mod, "_vault_sa_credentials", lambda: "vault-creds")
        monkeypatch.setattr(auth_mod, "_adc_credentials", lambda: "vm-creds")

        _default_client_factory(BqProjects(billing="bill", data="data"))

        assert fake_client["credentials"] == "vault-creds"

    def test_raises_auth_failed_when_no_credentials(self, monkeypatch, fake_client):
        """No vault key and no ADC must translate to BqAccessError(auth_failed)
        with a hint, not a raw google-auth exception."""
        import connectors.bigquery.auth as auth_mod
        from connectors.bigquery.access import BqAccessError, BqProjects, _default_client_factory

        def _no_vault():
            raise auth_mod.BQMetadataAuthError("BIGQUERY_SERVICE_ACCOUNT_JSON not in vault")

        def _no_adc():
            raise auth_mod.BQMetadataAuthError("no ADC")

        monkeypatch.setattr(auth_mod, "_vault_sa_credentials", _no_vault)
        monkeypatch.setattr(auth_mod, "_adc_credentials", _no_adc)

        with pytest.raises(BqAccessError) as exc_info:
            _default_client_factory(BqProjects(billing="b", data="d"))
        assert exc_info.value.kind == "auth_failed"
        assert "no ADC" in exc_info.value.message
        assert "hint" in exc_info.value.details


class TestDefaultDuckdbSessionFactory:
    def test_closes_on_exception_inside_with_block(self, monkeypatch):
        """Exceptions inside the with-block leave the underlying conn in
        an unknown state (half-completed query, dirty session); the pool
        treats it as broken and closes it rather than returning to pool.
        """
        from connectors.bigquery.access import (
            BqProjects,
            _default_duckdb_session_factory,
            _reset_session_pool_for_tests,
        )

        _reset_session_pool_for_tests()

        class FakeConn:
            closed = False

            def execute(self, *a, **kw):
                class _Result:
                    def fetchone(self_inner):
                        return (1,)

                return _Result()

            def close(self):
                self.closed = True

        fake_conn = FakeConn()
        monkeypatch.setattr("duckdb.connect", lambda _: fake_conn)
        monkeypatch.setattr("connectors.bigquery.auth.get_metadata_token", lambda: "t")

        with pytest.raises(RuntimeError, match="boom"):
            with _default_duckdb_session_factory(BqProjects(billing="b", data="d")):
                raise RuntimeError("boom")
        assert fake_conn.closed is True


class TestGetBqAccess:
    def setup_method(self):
        # Clear the cache between tests
        from connectors.bigquery.access import get_bq_access

        get_bq_access.cache_clear()

    def test_billing_project_from_yaml_when_no_env(self, monkeypatch):
        from connectors.bigquery.access import get_bq_access

        monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)

        def fake_get_value(*keys, default=""):
            return {
                ("data_source", "bigquery", "billing_project"): "yaml-bill",
                ("data_source", "bigquery", "project"): "yaml-data",
            }.get(keys, default)

        monkeypatch.setattr("app.instance_config.get_value", fake_get_value)
        bq = get_bq_access()
        assert bq.projects.billing == "yaml-bill"
        assert bq.projects.data == "yaml-data"

    def test_returns_sentinel_when_neither_set(self, monkeypatch):
        """get_bq_access() MUST NOT raise during dep-injection on non-BQ instances —
        that would 500 every v2 endpoint request even for local-source tables.
        Returns a sentinel BqAccess whose client() / duckdb_session() raise
        BqAccessError(not_configured) only when actually called. The endpoint's
        try/except BqAccessError catches that path normally. Devin BUG_0001 on
        PR #138 review."""
        from connectors.bigquery.access import BqAccess, BqAccessError, get_bq_access

        monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
        monkeypatch.setattr("app.instance_config.get_value", lambda *k, default="": default)

        bq = get_bq_access()
        assert isinstance(bq, BqAccess)

        with pytest.raises(BqAccessError) as exc_info:
            bq.client()
        assert exc_info.value.kind == "not_configured"
        assert (
            "billing_project" in exc_info.value.details["hint"].lower()
            or "project" in exc_info.value.details["hint"].lower()
        )

        # duckdb_session() is a context manager; the BqAccessError must surface on __enter__
        with pytest.raises(BqAccessError) as exc_info, bq.duckdb_session():
            pass
        assert exc_info.value.kind == "not_configured"

    def test_fetch_helpers_raise_not_configured_on_sentinel_before_identifier_validation(self, monkeypatch):
        """Sentinel BqAccess has BqProjects(data=""). v2 fetch helpers must trigger
        bq.client() (which raises BqAccessError(not_configured)) BEFORE calling
        validate_quoted_identifier on the empty string. Otherwise the operator
        sees a confusing HTTP 400 'unsafe_identifier' instead of the intended
        HTTP 500 'not_configured' with hint. Devin BUG_0002 on PR #138 review."""
        from app.api.v2_sample import _fetch_bq_sample
        from app.api.v2_schema import _fetch_bq_schema, _fetch_bq_table_options
        from connectors.bigquery.access import BqAccessError, get_bq_access

        monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
        monkeypatch.setattr("app.instance_config.get_value", lambda *k, default="": default)
        bq = get_bq_access()
        assert bq.projects.data == "", "must be the sentinel"

        # Strict paths surface BqAccessError(not_configured), NOT ValueError(unsafe).
        with pytest.raises(BqAccessError) as exc_info:
            _fetch_bq_sample(bq, "ds", "tbl", 5)
        assert exc_info.value.kind == "not_configured"

        with pytest.raises(BqAccessError) as exc_info:
            _fetch_bq_schema(bq, "ds", "tbl")
        assert exc_info.value.kind == "not_configured"

        # Best-effort path returns {} silently.
        assert _fetch_bq_table_options(bq, "ds", "tbl") == {}

    def test_instance_config_reset_cache_invalidates_get_bq_access(self, monkeypatch):
        """admin /api/admin/server-config save → instance_config.reset_cache() →
        must also clear get_bq_access cache so v2 endpoints pick up new
        BigQuery project IDs without container restart. Devin ANALYSIS_0004
        on PR #138 review: pre-Phase-2 each request re-read get_value(), so
        admin hot-reload worked. functools.cache on get_bq_access would have
        broken that contract — this test guards against regressing it."""
        from app.instance_config import reset_cache
        from connectors.bigquery.access import get_bq_access

        monkeypatch.setenv("BIGQUERY_PROJECT", "first")
        bq1 = get_bq_access()
        assert bq1.projects.billing == "first"

        # Operator updates config and triggers reset_cache via admin API
        monkeypatch.setenv("BIGQUERY_PROJECT", "second")
        reset_cache()

        bq2 = get_bq_access()
        assert bq2.projects.billing == "second", "get_bq_access must re-resolve after instance_config.reset_cache()"
        assert bq2 is not bq1


# ---------------------------------------------------------------------------
# DuckDB BQ-extension session pool — amortizes the ~0.5 s INSTALL/LOAD/ATTACH
# cost across requests by keeping pre-warmed DuckDB connections in a
# bounded pool. Each acquire reuses an existing connection (refreshing the
# auth SECRET so token rotation doesn't break long-lived entries) instead
# of spinning up a fresh DuckDB+extension load every time.
# ---------------------------------------------------------------------------


class _PoolFakeConn:
    """Fake DuckDB connection that records executed SQL and supports
    ``close()``. Used across pool tests so we can pin behavior without
    booting the real BigQuery extension."""

    _serial = 0

    def __init__(self):
        type(self)._serial += 1
        self.id = type(self)._serial
        self.closed = False
        self.executed: list[str] = []

    def execute(self, sql, params=None):
        self.executed.append(sql)

        # Liveness probe: SELECT 1 returns something fetchable.
        class _Result:
            def fetchone(self_inner):
                return (1,)

            def fetchall(self_inner):
                return [(1,)]

        return _Result()

    def close(self):
        self.closed = True


@pytest.fixture
def reset_pool(monkeypatch):
    """Reset the BQ session pool singleton between tests so leak-detection
    assertions don't carry state."""
    from connectors.bigquery import access as bq_access_mod

    if hasattr(bq_access_mod, "_reset_session_pool_for_tests"):
        bq_access_mod._reset_session_pool_for_tests()
    monkeypatch.setattr(
        "connectors.bigquery.auth.get_metadata_token",
        lambda: "tok-pool",
    )
    yield
    if hasattr(bq_access_mod, "_reset_session_pool_for_tests"):
        bq_access_mod._reset_session_pool_for_tests()


class TestBqSessionPool:
    def test_pool_replaces_broken_connection(self, monkeypatch, reset_pool):
        """If a pooled entry's liveness check fails on acquire (the
        underlying DuckDB conn was closed externally, BQ extension state
        corrupted, etc.), the pool must drop it and build a fresh entry —
        not hand the broken one to the caller."""
        from connectors.bigquery.access import BqProjects, _default_duckdb_session_factory

        # First acquire creates entry #1; we'll then mark it broken.
        all_conns: list[_PoolFakeConn] = []

        def fake_connect(_path):
            c = _PoolFakeConn()
            all_conns.append(c)
            return c

        monkeypatch.setattr("duckdb.connect", fake_connect)

        with _default_duckdb_session_factory(BqProjects(billing="b", data="d")) as conn1:
            id1 = conn1.id

            # Simulate corruption: make execute() raise on next call.
            def broken_execute(*a, **kw):
                raise RuntimeError("connection broken")

            conn1.execute = broken_execute  # type: ignore[assignment]

        # Second acquire must skip the broken entry and build a fresh one.
        with _default_duckdb_session_factory(BqProjects(billing="b", data="d")) as conn2:
            id2 = conn2.id

        assert id1 != id2, f"expected a fresh conn after broken-pool reaper; both acquires returned id={id1}"
        assert len(all_conns) >= 2

    def test_pool_handles_reentrant_acquires_thread_safe(self, monkeypatch, reset_pool):
        """Concurrent acquires from multiple threads must never hand the
        same underlying DuckDB conn to two threads at once. The pool's
        lock acquires/releases are the load-bearing invariant here.
        """
        from connectors.bigquery.access import BqProjects, _default_duckdb_session_factory

        monkeypatch.setattr("duckdb.connect", lambda _: _PoolFakeConn())

        active_ids: set = set()
        active_lock = threading.Lock()
        violations: list = []
        all_holding = threading.Barrier(4, timeout=5)

        def worker():
            for _ in range(5):
                with _default_duckdb_session_factory(
                    BqProjects(billing="b", data="d"),
                ) as conn:
                    with active_lock:
                        if conn.id in active_ids:
                            violations.append(conn.id)
                        active_ids.add(conn.id)
                    all_holding.wait()
                    with active_lock:
                        active_ids.discard(conn.id)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not all_holding.broken
        assert not violations, f"pool handed the same conn to multiple threads concurrently: {violations}"


# ---- apply_bq_session_settings resource caps (#431 follow-up / #432) -------


class TestApplyBqSessionSettings:
    def test_apply_bq_session_settings_applies_resource_caps(self):
        """``apply_bq_session_settings`` must apply the three core DuckDB
        resource caps UNCONDITIONALLY — before the BQ-extension-setting
        early-exit and on every pool acquire. The caps are core DuckDB, so
        this works hermetically on a plain in-memory conn with no BQ
        extension loaded (the BQ-only ``bq_query_timeout_ms`` SET logs and
        does not raise, which this test tolerates).
        """
        import duckdb

        from connectors.bigquery.access import apply_bq_session_settings

        conn = duckdb.connect(":memory:")
        try:
            # Capture the default memory_limit BEFORE applying the caps — the
            # DuckDB default is 80% of host RAM, meaningfully larger than the
            # 2 GiB cap. Proving BEFORE != AFTER is the regression guard for
            # the "caps run before the extension early-exit" lift.
            before = conn.execute("SELECT current_setting('memory_limit')").fetchone()[0]

            apply_bq_session_settings(conn)

            threads = conn.execute("SELECT current_setting('threads')").fetchone()[0]
            assert int(threads) == 2

            preserve = conn.execute("SELECT current_setting('preserve_insertion_order')").fetchone()[0]
            assert preserve in (False, "false")

            after = conn.execute("SELECT current_setting('memory_limit')").fetchone()[0]
            # Normalized/banded assertion: '2GB' -> '1.8 GiB'. An exact
            # string compare would false-fail. The band check (≤ 2 GiB) is
            # what pins correctness — we deliberately don't assert
            # `before != after` because on a host with ~2.5 GB RAM, DuckDB's
            # 80%-of-RAM default rounds to the same 2 GB cap as the explicit
            # SET, making the two values identical even though the SET ran
            # (Devin Review on #591). `before` is captured purely for the
            # diagnostic on the band assertion's failure message, not for
            # change detection.
            assert "GiB" in after, (before, after)
            assert float(after.split()[0]) <= 2.0, (before, after)
        finally:
            conn.close()
