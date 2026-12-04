from __future__ import annotations

import contextlib
from types import SimpleNamespace

import duckdb
import pyarrow as pa
import pytest

from src.db import snapshot_local_views
from src.source_access.bq_references import (
    UNREPORTED_HINT,
    UNVERIFIED_HINT,
    DryRun,
    RegistryTargets,
    UnparseableStatement,
    classify_statement,
    named_references,
)
from src.source_access.refusals import SourceAccessRefusal
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.helpers.bq_references import fake_service_dry_run
from tests.source_access.passthrough_fixture import DEFAULT_CAP, _auth, allow_service_jobs, passthrough  # noqa: F401

PROJECT = "test-data-prj"
SVC_REF = (PROJECT, "ops", "svc_src")
UE_REF = (PROJECT, "fin", "ue_src")
UE_VIEW_REF = (PROJECT, "fin", "ue_view")


class _Resolver:
    def __init__(self, passthrough_ids):
        self.passthrough_ids = set(passthrough_ids)

    def is_passthrough(self, row):
        return row.get("id") in self.passthrough_ids

    is_protected = is_passthrough


def _row(table_id, name, bucket, source_table, **extra):
    return {
        "id": table_id,
        "name": name,
        "source_type": "bigquery",
        "bucket": bucket,
        "source_table": source_table,
        "query_mode": "remote",
        **extra,
    }


UE = _row("bq.fin.ue", "ue", "fin", "ue_src")
UE_VIEW = _row("bq.fin.ue_view", "ue_view", "fin", "ue_view")
SVC = _row("bq.ops.svc", "svc", "ops", "svc_src")
ROWS = [UE, UE_VIEW, SVC]
RESOLVER = _Resolver({"bq.fin.ue", "bq.fin.ue_view"})


def _targets(rows=ROWS, resolver=RESOLVER, default_project=PROJECT):
    return RegistryTargets.from_rows(rows, resolver=resolver, default_project=default_project)


def _types(views=(UE_VIEW_REF,)):
    view_keys = {tuple(x.lower() for x in v) for v in views}
    return lambda ref: "VIEW" if tuple(x.lower() for x in ref) in view_keys else "TABLE"


def _named(sql):
    return _targets().classify_named(named_references(sql, job_project=PROJECT))


def _referenced(refs, *, statement_type="SELECT", targets=None, object_type=None):
    return (targets or _targets()).classify_referenced(
        DryRun(bytes=0, referenced=refs, statement_type=statement_type), object_type=object_type or _types()
    )


def _reports_itself(ref, loose=False):
    return DryRun(bytes=0, referenced=(ref,), statement_type="SELECT")


def _statement(sql, refs, *, statement_type="SELECT", object_type=None, probe=_reports_itself, user=None):
    return classify_statement(
        sql,
        lambda: DryRun(bytes=0, referenced=refs, statement_type=statement_type),
        user=user,
        job_project=PROJECT,
        targets=_targets(),
        object_type=object_type or _types(),
        probe=probe,
    )


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM `test-data-prj.fin.ue_view`",
        "SELECT * FROM `test-data-prj`.`fin`.`ue_view`",
        "SELECT * FROM `test-data-prj`.fin.ue_view",
        "SELECT * FROM fin.ue_view",
        "SELECT * FROM `fin.ue_view`",
        "SELECT * FROM fin/**/.ue_view",
        "SELECT * FROM fin -- x\n.ue_view",
        "SELECT * FROM FIN.UE_VIEW",
        "SELECT * FROM `TEST-DATA-PRJ.Fin.Ue_View`",
        "SELECT * FROM ops.x WHERE id IN (SELECT id FROM fin.ue_view)",
        "WITH a AS (SELECT * FROM fin.ue_view) SELECT * FROM a",
        "SELECT (SELECT AS STRUCT * FROM fin.ue_view LIMIT 1)",
        "SELECT * FROM `fin.ue_*`",
        "SELECT * FROM fin.ue_view FOR SYSTEM_TIME AS OF CURRENT_TIMESTAMP()",
        "SELECT * FROM ops.x UNION ALL SELECT * FROM fin.ue_view",
    ],
)
def test_layer_one_finds_a_named_passthrough_object_under_any_spelling(sql):
    assert "ue_view" in _named(sql).passthrough


def test_layer_one_ignores_cte_names_and_resolves_two_part_names_against_the_job_project():
    refs = named_references("WITH ue_view AS (SELECT * FROM ops.svc_src) SELECT * FROM ue_view", job_project="bill")
    assert refs == (("bill", "ops", "svc_src"),)


def test_layer_one_names_the_service_rows_case_sensitively():
    assert _named("SELECT * FROM ops.svc_src").service == ("svc",)
    verdict = _named("SELECT * FROM ops.SVC_SRC")
    assert verdict.service == ()
    assert verdict.unregistered == (f"{PROJECT}.ops.SVC_SRC",)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM (",
        "SELECT 1; SELECT * FROM fin.ue_view",
        "INSERT INTO ops.x SELECT 1",
        "#legacySQL\nSELECT * FROM [test-data-prj:fin.ue_view]",
        "SELECT * FROM `fin`.`ue\\x5fview`",
        "SELECT * FROM APPENDS(TABLE fin.ue_src, NULL, NULL)",
    ],
    ids=["truncated", "two-statements", "dml", "legacy-sql", "escaped-identifier", "unsupported-syntax"],
)
def test_layer_one_refuses_what_it_cannot_read(sql):
    with pytest.raises(UnparseableStatement):
        named_references(sql, job_project=PROJECT)
    with pytest.raises(SourceAccessRefusal) as exc:
        _statement(sql, (SVC_REF,))
    assert exc.value.reason == "passthrough_path_unsupported"


def test_a_passthrough_view_named_next_to_a_service_table_is_refused_although_bigquery_reports_only_bases():
    with pytest.raises(SourceAccessRefusal) as exc:
        _statement("SELECT * FROM ops.svc_src JOIN fin.ue_view USING (id)", (SVC_REF, (PROJECT, "raw", "base")))
    assert exc.value.reason == "mixed_enforcement_unsupported"
    assert exc.value.extra == {"passthrough_tables": ["ue_view"], "service_tables": ["svc"]}


def test_a_service_view_over_unregistered_bases_is_allowed_while_a_table_reads_as_passthrough():
    verdict = _statement("SELECT * FROM ops.svc_src", ((PROJECT, "raw", "base_a"), (PROJECT, "raw", "base_b")))
    assert verdict.passthrough == ()
    assert verdict.unregistered == (f"{PROJECT}.raw.base_a", f"{PROJECT}.raw.base_b")


def test_a_service_view_sharing_a_base_table_with_a_passthrough_view_is_allowed():
    shared_base = (PROJECT, "raw", "employees")
    assert _statement("SELECT * FROM ops.svc_src", (shared_base,)).passthrough == ()


def test_layer_two_refuses_a_passthrough_base_table_the_statement_does_not_name():
    with pytest.raises(SourceAccessRefusal) as exc:
        _statement("SELECT * FROM ops.svc_src CROSS JOIN `ops.tvf`(1)", (SVC_REF, UE_REF))
    assert exc.value.reason == "mixed_enforcement_unsupported"
    assert exc.value.extra["passthrough_tables"] == ["ue"]


def test_layer_two_refuses_a_wildcard_bigquery_expands_or_reports_over_a_passthrough_table():
    assert _referenced(((PROJECT, "fin", "ue_src"),)).passthrough == ("ue",)
    assert _referenced(((PROJECT, "fin", "ue_*"),)).passthrough == ("ue",)
    assert _referenced((("TEST-DATA-PRJ", "FIN", "UE_SRC"),)).passthrough == ("ue",)


def test_layer_two_matches_only_passthrough_rows_that_are_not_views():
    assert _referenced((UE_VIEW_REF,)).passthrough == ()
    assert _referenced((UE_VIEW_REF,), object_type=lambda ref: None).passthrough == ("ue_view",)
    assert _referenced((UE_VIEW_REF,), object_type=lambda ref: "MATERIALIZED_VIEW").passthrough == ("ue_view",)


def test_bq_fqn_project_override_is_the_physical_target():
    ue = {**UE, "bq_fqn": "other-prj.fin_raw.ue_src"}
    targets = _targets(rows=[ue, SVC])
    assert _referenced((("other-prj", "fin_raw", "ue_src"),), targets=targets).passthrough == ("ue",)
    assert _referenced(((PROJECT, "fin_raw", "ue_src"),), targets=targets).passthrough == ()


def test_an_unknown_data_project_matches_passthrough_targets_in_any_project():
    targets = _targets(default_project=None)
    assert _referenced((("any-prj", "fin", "ue_src"),), targets=targets).passthrough == ("ue",)
    assert targets.classify_named((("any-prj", "fin", "ue_view"),)).passthrough == ("ue_view",)


@pytest.mark.parametrize(
    "refs, statement_type, hint",
    [
        (None, "SELECT", UNVERIFIED_HINT),
        ((), "SELECT", UNREPORTED_HINT),
        ((SVC_REF,), "SCRIPT", UNVERIFIED_HINT),
        ((SVC_REF,), None, UNVERIFIED_HINT),
        ((), None, UNVERIFIED_HINT),
        (tuple((PROJECT, "ops", f"t{i}") for i in range(50)), "SELECT", UNVERIFIED_HINT),
    ],
    ids=["unknown", "empty", "script", "no-statement-type", "empty-no-statement-type", "incomplete-list"],
)
def test_an_unverifiable_dry_run_fails_closed(refs, statement_type, hint):
    assert _referenced(refs, statement_type=statement_type).unverified
    with pytest.raises(SourceAccessRefusal) as exc:
        _statement("SELECT * FROM ops.svc_src", refs, statement_type=statement_type)
    assert exc.value.reason == "passthrough_path_unsupported"
    assert exc.value.hint == hint


SALARIES_REF = (PROJECT, "hr", "salaries")
RAW_BASE_REF = (PROJECT, "raw", "base")


def _probe(unreported=(), reports=None):
    probed: list = []

    def _run(ref, loose=False):
        probed.append(ref)
        if ref in unreported:
            return DryRun(bytes=0, referenced=(), statement_type="SELECT")
        return DryRun(bytes=0, referenced=reports if reports is not None else (RAW_BASE_REF,), statement_type="SELECT")

    _run.probed = probed
    return _run


@pytest.mark.parametrize(
    "sql, refs, unreported, tables",
    [
        ("SELECT * FROM ops.svc_src CROSS JOIN hr.salaries", (SALARIES_REF,), (SVC_REF,), ["svc"]),
        (
            "WITH a AS (SELECT * FROM ops.svc_src) SELECT * FROM a CROSS JOIN hr.salaries",
            (SALARIES_REF,),
            (SVC_REF,),
            ["svc"],
        ),
        ("SELECT * FROM ops.svc_src CROSS JOIN `ops.tvf`(1)", (SALARIES_REF,), (SVC_REF,), ["svc"]),
        ("SELECT * FROM raw.v CROSS JOIN hr.salaries", (SALARIES_REF,), ((PROJECT, "raw", "v"),), None),
    ],
    ids=["registered-view-joined", "inside-a-cte", "next-to-a-table-function", "unregistered-view-joined"],
)
def test_a_view_bigquery_reports_no_tables_for_is_refused_when_the_statement_reads_more(sql, refs, unreported, tables):
    probe = _probe(unreported)

    with pytest.raises(SourceAccessRefusal) as exc:
        _statement(sql, refs, probe=probe)

    assert exc.value.reason == "passthrough_path_unsupported"
    assert exc.value.hint == UNREPORTED_HINT
    assert exc.value.extra.get("tables") == tables
    assert ("a" not in {ref[2] for ref in probe.probed}) and SALARIES_REF not in probe.probed


def test_an_unreported_view_is_named_only_to_a_caller_who_can_see_it(monkeypatch):
    monkeypatch.setattr("src.source_access.refusals.tables_visible_to", lambda user, names: False)

    with pytest.raises(SourceAccessRefusal) as exc:
        _statement("SELECT * FROM ops.svc_src CROSS JOIN hr.salaries", (SALARIES_REF,), probe=_probe((SVC_REF,)))

    assert exc.value.hint == UNREPORTED_HINT
    assert "tables" not in exc.value.extra


@pytest.mark.parametrize(
    "sql, refs, probed",
    [
        ("SELECT * FROM ops.svc_src CROSS JOIN hr.salaries", (SVC_REF, SALARIES_REF), []),
        ("SELECT * FROM `raw.events_*` CROSS JOIN hr.salaries", ((PROJECT, "raw", "events_2024"), SALARIES_REF), []),
        ("SELECT * FROM ops.svc_src CROSS JOIN hr.salaries", (RAW_BASE_REF, SALARIES_REF), [SVC_REF]),
        ("WITH a AS (SELECT 1) SELECT * FROM a CROSS JOIN hr.salaries", (SALARIES_REF,), []),
    ],
    ids=["plain-tables", "wildcard", "view-with-reported-bases", "cte"],
)
def test_a_statement_whose_every_named_object_reports_its_tables_runs(sql, refs, probed):
    probe = _probe()

    assert _statement(sql, refs, probe=probe).passthrough == ()
    assert probe.probed == probed


def test_a_view_whose_own_table_list_is_incomplete_fails_closed():
    def _incomplete(ref, loose=False):
        return DryRun(bytes=0, referenced=None, statement_type="SELECT")

    with pytest.raises(SourceAccessRefusal) as exc:
        _statement("SELECT * FROM ops.svc_src CROSS JOIN hr.salaries", (SALARIES_REF,), probe=_incomplete)

    assert exc.value.hint == UNVERIFIED_HINT
    assert exc.value.extra == {"tables": ["svc"], "variant": "unverified_tables"}


def test_a_passthrough_table_only_a_views_own_dry_run_reports_is_refused():
    with pytest.raises(SourceAccessRefusal) as exc:
        _statement("SELECT * FROM ops.svc_src CROSS JOIN hr.salaries", (SALARIES_REF,), probe=_probe(reports=(UE_REF,)))

    assert exc.value.reason == "mixed_enforcement_unsupported"
    assert exc.value.extra["passthrough_tables"] == ["ue"]


def test_an_incomplete_statement_list_is_refused_before_any_view_is_checked():
    def _no_probe(ref, loose=False):
        raise AssertionError("a view was checked after the statement was already refused")

    refs = tuple((PROJECT, "ops", f"t{i}") for i in range(50))
    with pytest.raises(SourceAccessRefusal) as exc:
        _statement("SELECT * FROM ops.svc_src CROSS JOIN hr.salaries", refs, probe=_no_probe)

    assert exc.value.hint == UNVERIFIED_HINT


def test_layer_one_refuses_before_the_dry_run():
    def _no_dry_run():
        raise AssertionError("dry run ran for a statement layer one refuses")

    with pytest.raises(SourceAccessRefusal):
        classify_statement(
            "SELECT * FROM fin.ue_src",
            _no_dry_run,
            user={"id": "u1"},
            job_project=PROJECT,
            targets=_targets(),
            object_type=_types(),
            probe=_reports_itself,
        )


def test_object_types_are_cached_per_registry_version(monkeypatch):
    from src.source_access import bq_references

    calls: list[tuple] = []

    def _lookup(bq, project, dataset, table):
        calls.append((project, dataset, table))
        return "TABLE"

    monkeypatch.setattr("connectors.bigquery.access.bq_object_type", _lookup)
    first = bq_references.object_type_lookup(object(), "cache-test-v1")
    assert first(UE_REF) == "TABLE"
    assert first(UE_REF) == "TABLE"
    assert len(calls) == 1
    bq_references.object_type_lookup(object(), "cache-test-v2")(UE_REF)
    assert len(calls) == 2


def _register(table_id, *, name, bucket, source_table, connection_id=None, query_mode="remote", **extra):
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id=table_id,
            name=name,
            source_type="bigquery",
            bucket=bucket,
            source_table=source_table,
            query_mode=query_mode,
            connection_id=connection_id,
            **extra,
        )
    finally:
        conn.close()


class _ServiceJob:
    job_id = "job_service_1"

    def __init__(self, *, bytes_processed=4096, failure=None):
        self.total_bytes_processed = bytes_processed
        self.total_bytes_billed = 10_485_760
        self._failure = failure

    def result(self, timeout=None):
        if self._failure is not None:
            raise self._failure
        return self

    def to_arrow(self, create_bqstorage_client=True):
        if self._failure is not None:
            raise self._failure
        return pa.table({"c0": ["service-row"]})


class _RecordingServiceClient:
    def __init__(self, *, bytes_processed=4096, failure=None):
        self.calls: list[dict] = []
        self._bytes_processed = bytes_processed
        self._failure = failure

    def query(self, sql, job_config=None, **kwargs):
        self.calls.append({"sql": sql, "job_config": job_config, **kwargs})
        return _ServiceJob(bytes_processed=self._bytes_processed, failure=self._failure)


class _NoClient:
    def query(self, *a, **k):
        raise AssertionError("the service BigQuery client executed a statement")


def _service_bq(*, execute=True, bytes_processed=4096, failure=None):
    from connectors.bigquery.access import BqAccess, BqProjects

    client = _RecordingServiceClient(bytes_processed=bytes_processed, failure=failure) if execute else _NoClient()
    return BqAccess(BqProjects(billing=PROJECT, data=PROJECT), client_factory=lambda p: client)


def _snapshotted_connection():
    conn = duckdb.connect()
    snapshot_local_views(conn)
    return conn


@pytest.fixture
def mixed(passthrough, monkeypatch):  # noqa: F811
    set_bigquery_connection_mode("service", connection_id="bq-service", default=False)
    _register("bq.fin.ue", name="ue", bucket="fin", source_table="ue_src")
    _register("bq.ops.svc", name="svc", bucket="ops", source_table="svc_src", connection_id="bq-service")
    service = _service_bq()
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)
    allow_service_jobs(monkeypatch)
    passthrough.service = service
    return passthrough


def _no_service_bigquery(pt):
    assert not any("bigquery_query(" in s for s in pt.analytics.fetched), pt.analytics.fetched
    assert pt.service.client().calls == []
    assert pt.runner.calls == []


@pytest.mark.parametrize(
    "sql, referenced",
    [
        ("SELECT * FROM svc JOIN fin.ue_src USING (id)", [SVC_REF, UE_REF]),
        ("SELECT * FROM svc CROSS JOIN `fin.ue_*`", [SVC_REF, UE_REF]),
        ("SELECT * FROM svc CROSS JOIN `fin.ue_*`", [SVC_REF, (PROJECT, "fin", "ue_*")]),
        ("SELECT * FROM svc CROSS JOIN fin/**/.ue_src", [SVC_REF, UE_REF]),
    ],
    ids=["bare-dataset-table", "wildcard-expanded", "wildcard-reported", "comment-between-parts"],
)
def test_query_service_path_refuses_a_passthrough_table_bigquery_reports(mixed, monkeypatch, sql, referenced):
    fake_service_dry_run(monkeypatch, referenced=referenced)

    r = mixed.client.post("/api/query", json={"sql": sql}, headers=_auth(mixed.token))

    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"
    assert r.json()["detail"]["passthrough_tables"] == ["ue"]
    _no_service_bigquery(mixed)


@pytest.fixture
def with_passthrough_view(mixed, monkeypatch):
    _register("bq.fin.ue_view", name="ue_view", bucket="fin", source_table="ue_view")
    _register("bq.ops.svc_view", name="svc_view", bucket="ops", source_table="svc_view", connection_id="bq-service")
    views = {(PROJECT, "fin", "ue_view"), (PROJECT, "ops", "svc_view")}
    monkeypatch.setattr(
        "connectors.bigquery.access.bq_object_type",
        lambda bq, p, d, t: "VIEW" if (p, d, t) in views else "TABLE",
    )
    return mixed


@pytest.mark.parametrize(
    "spelling",
    [
        "fin.ue_view",
        "`fin`.`ue_view`",
        "`test-data-prj`.fin.ue_view",
        "fin/**/.ue_view",
        "fin -- note\n.ue_view",
        "FIN.UE_VIEW",
        "`fin.UE_view`",
    ],
)
def test_query_service_path_refuses_a_passthrough_view_named_next_to_a_service_table(
    with_passthrough_view, monkeypatch, spelling
):
    fake_service_dry_run(monkeypatch, referenced=[SVC_REF, (PROJECT, "raw", "employees")])

    r = with_passthrough_view.client.post(
        "/api/query",
        json={"sql": f"SELECT * FROM svc CROSS JOIN {spelling}"},
        headers=_auth(with_passthrough_view.token),
    )

    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"
    assert r.json()["detail"]["passthrough_tables"] == ["ue_view"]
    _no_service_bigquery(with_passthrough_view)


def test_query_service_path_runs_a_service_view_over_unregistered_bases(with_passthrough_view, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "raw", "base_a"), (PROJECT, "raw", "base_b")])

    r = with_passthrough_view.client.post(
        "/api/query", json={"sql": "SELECT * FROM svc_view"}, headers=_auth(with_passthrough_view.token)
    )

    assert r.status_code == 200, r.text
    calls = with_passthrough_view.service.client().calls
    assert len(calls) == 1 and "LIMIT" in calls[0]["sql"]
    assert calls[0]["job_config"].maximum_bytes_billed == DEFAULT_CAP
    assert calls[0]["job_config"].labels
    assert not any("bigquery_query(" in s for s in with_passthrough_view.analytics.fetched)
    body = r.json()
    assert body["bytes_scanned"] == 4096 and body["bytes_scanned_basis"] == "job"


def test_query_service_path_maps_bigquerys_bytes_billed_refusal_to_the_scan_cap(with_passthrough_view, monkeypatch):
    from google.api_core import exceptions as gexc

    fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "raw", "base_a")])
    failure = gexc.BadRequest(
        "Query exceeded limit for bytes billed", errors=[{"reason": "bytesBilledLimitExceeded", "message": "x"}]
    )
    service = _service_bq(failure=failure)
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)

    r = with_passthrough_view.client.post(
        "/api/query", json={"sql": "SELECT * FROM svc_view"}, headers=_auth(with_passthrough_view.token)
    )

    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "remote_scan_too_large" and detail["limit_bytes"] == DEFAULT_CAP
    assert not with_passthrough_view.analytics.fetched


def test_query_service_path_does_not_charge_a_job_without_byte_statistics(with_passthrough_view, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "raw", "base_a")])
    service = _service_bq(bytes_processed=None)
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    charged: list[int] = []

    class _Quota:
        def check_daily_budget(self, user_id):
            return None

        def acquire(self, user_id):
            import contextlib

            return contextlib.nullcontext()

        def record_bytes(self, user_id, n):
            charged.append(n)

    monkeypatch.setattr("app.api.query._build_quota_tracker", lambda: _Quota(), raising=False)

    r = with_passthrough_view.client.post(
        "/api/query", json={"sql": "SELECT * FROM svc_view"}, headers=_auth(with_passthrough_view.token)
    )

    assert r.status_code == 200, r.text
    assert r.json()["bytes_scanned"] is None and r.json()["bytes_scanned_basis"] == "job"
    assert charged == []


def test_query_service_path_runs_a_service_view_sharing_a_base_with_a_passthrough_view(
    with_passthrough_view, monkeypatch
):
    fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "raw", "employees")])

    r = with_passthrough_view.client.post(
        "/api/query", json={"sql": "SELECT * FROM svc_view"}, headers=_auth(with_passthrough_view.token)
    )

    assert r.status_code == 200, r.text


def test_query_service_path_refuses_a_service_view_over_a_passthrough_base_table(with_passthrough_view, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[UE_REF])

    r = with_passthrough_view.client.post(
        "/api/query", json={"sql": "SELECT * FROM svc_view"}, headers=_auth(with_passthrough_view.token)
    )

    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"
    assert r.json()["detail"]["passthrough_tables"] == ["ue"]
    _no_service_bigquery(with_passthrough_view)


def test_query_service_path_runs_a_statement_over_an_unregistered_table(mixed, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[SVC_REF, (PROJECT, "hr", "salaries")])

    r = mixed.client.post(
        "/api/query", json={"sql": "SELECT * FROM svc JOIN hr.salaries USING (id)"}, headers=_auth(mixed.token)
    )

    assert r.status_code == 200, r.text


def test_query_service_path_runs_a_statement_bigquery_confirms(mixed, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[SVC_REF])

    r = mixed.client.post("/api/query", json={"sql": "SELECT * FROM svc"}, headers=_auth(mixed.token))

    assert r.status_code == 200, r.text
    assert len(mixed.service.client().calls) == 1
    assert not any("bigquery_query(" in s for s in mixed.analytics.fetched)


def test_query_service_path_reuses_the_cost_guard_dry_run(mixed, monkeypatch):
    seen = fake_service_dry_run(monkeypatch, referenced=[SVC_REF])
    import app.api.v2_scan as v2

    monkeypatch.setattr(
        "app.api.query._bq_dry_run_bytes", lambda bq, sql, **k: v2._bq_dry_run_bytes(bq, sql, **k), raising=False
    )

    r = mixed.client.post("/api/query", json={"sql": "SELECT * FROM svc"}, headers=_auth(mixed.token))

    assert r.status_code == 200, r.text
    assert len(seen) == 1


def test_query_service_path_fails_closed_when_bigquery_reports_no_tables(mixed, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[], statement_type="SCRIPT")

    r = mixed.client.post("/api/query", json={"sql": "SELECT * FROM svc"}, headers=_auth(mixed.token))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    _no_service_bigquery(mixed)


SVC_VIEW_PROBE = "SELECT 1 FROM `test-data-prj.ops.svc_src`"


def _unreported_svc(sql):
    return [] if sql == SVC_VIEW_PROBE else [(PROJECT, "hr", "salaries")]


def _via_query(mixed, sql, **extra):
    r = mixed.client.post("/api/query", json={"sql": sql, **extra}, headers=_auth(mixed.token))
    assert r.status_code == 403, r.text
    return r.json()["detail"]


def _via_registration(mixed, sql):
    from src.remote_query import RemoteQueryEngine

    with pytest.raises(SourceAccessRefusal) as exc:
        RemoteQueryEngine(mixed.analytics, bq_access=mixed.service).register_bq("o", sql)
    return exc.value.to_detail()


def _via_materialize(mixed, sql, tmp_path):
    from connectors.bigquery.extractor import materialize_query

    with pytest.raises(SourceAccessRefusal) as exc:
        materialize_query(table_id="mat_t", sql=sql, bq=mixed.service, output_dir=str(tmp_path))
    return exc.value.to_detail()


@pytest.mark.parametrize("path", ["query", "estimate", "registration", "materialize"])
def test_every_service_path_refuses_an_unreported_view_joined_to_a_reported_table(mixed, monkeypatch, tmp_path, path):
    seen = fake_service_dry_run(monkeypatch, referenced=_unreported_svc)
    run = {
        "query": lambda: _via_query(mixed, "SELECT * FROM svc CROSS JOIN hr.salaries"),
        "estimate": lambda: _via_query(mixed, "SELECT * FROM svc CROSS JOIN hr.salaries", dry_run=True),
        "registration": lambda: _via_registration(mixed, "SELECT * FROM ops.svc_src CROSS JOIN hr.salaries"),
        "materialize": lambda: _via_materialize(mixed, "SELECT * FROM ops.svc_src CROSS JOIN hr.salaries", tmp_path),
    }[path]

    detail = run()

    assert detail["reason"] == "passthrough_path_unsupported"
    assert detail["hint"] == UNREPORTED_HINT
    assert SVC_VIEW_PROBE in seen
    _no_service_bigquery(mixed)


def _bigquery_rejects(sql):
    from google.api_core import exceptions as gax

    from connectors.bigquery.access import BqProjects, translate_bq_error

    error = gax.NotFound(f"Not found: {sql}") if "`test-data-prj.t." in sql else gax.BadRequest(f"not a table: {sql}")
    try:
        raise error
    except gax.GoogleAPICallError as exc:
        raise translate_bq_error(exc, BqProjects(billing=PROJECT, data=PROJECT), bad_request_status="client_error")  # noqa: B904


def _dry_run_rejecting(monkeypatch, rejected, *, unreported=()):
    def _referenced(sql):
        if sql in rejected:
            _bigquery_rejects(sql)
        return () if sql in unreported else (RAW_BASE_REF,)

    fake_service_dry_run(monkeypatch, referenced=_referenced)


@pytest.mark.parametrize(
    "sql, rejected",
    [
        ("SELECT * FROM ops.svc_src AS t, t.arr", "SELECT 1 FROM `test-data-prj.t.arr`"),
        ("SELECT * FROM ops.svc_src t JOIN t.items AS i ON TRUE", "SELECT 1 FROM `test-data-prj.t.items`"),
        ("SELECT * FROM ML.PREDICT(MODEL fin.m, (SELECT * FROM ops.svc_src))", "SELECT 1 FROM `test-data-prj.fin.m`"),
    ],
    ids=["implicit-unnest", "implicit-unnest-join", "model-argument"],
)
def test_a_name_that_is_no_table_still_runs_when_bigquery_rejects_reading_it_alone(mixed, monkeypatch, sql, rejected):
    from src.source_access import bq_references

    _dry_run_rejecting(monkeypatch, {rejected})

    assert bq_references.assert_service_statement(None, mixed.service, sql).passthrough == ()


def test_a_name_in_a_from_clause_is_refused_when_bigquery_rejects_reading_it_alone(mixed, monkeypatch):
    from src.source_access import bq_references

    _dry_run_rejecting(monkeypatch, {SVC_VIEW_PROBE})

    with pytest.raises(SourceAccessRefusal) as exc:
        bq_references.assert_service_statement(None, mixed.service, "SELECT * FROM ops.svc_src CROSS JOIN hr.salaries")
    assert exc.value.reason == "passthrough_path_unsupported"


def test_an_alias_rooted_name_that_is_a_view_reporting_no_tables_is_refused(mixed, monkeypatch):
    from src.source_access import bq_references

    _dry_run_rejecting(monkeypatch, set(), unreported={"SELECT 1 FROM `test-data-prj.t.arr`"})

    with pytest.raises(SourceAccessRefusal) as exc:
        bq_references.assert_service_statement(None, mixed.service, "SELECT * FROM ops.svc_src AS t, t.arr")
    assert exc.value.hint == UNREPORTED_HINT


def test_a_view_over_a_table_that_requires_a_partition_filter_is_probed_with_that_filter(mixed, monkeypatch):
    from google.api_core import exceptions as gax

    from connectors.bigquery.access import BqProjects, translate_bq_error
    from src.source_access import bq_references

    def _referenced(sql):
        if sql == SVC_VIEW_PROBE:
            try:
                raise gax.BadRequest(
                    "Cannot query over table 'test-data-prj.raw.events' without a filter over column(s) "
                    "'booked_on' that can be used for partition elimination"
                )
            except gax.BadRequest as exc:
                raise translate_bq_error(  # noqa: B904
                    exc, BqProjects(billing=PROJECT, data=PROJECT), bad_request_status="client_error"
                )
        return [] if sql == f"{SVC_VIEW_PROBE} WHERE `booked_on` IS NOT NULL" and unreported else [RAW_BASE_REF]

    seen = fake_service_dry_run(monkeypatch, referenced=_referenced)
    statement = "SELECT * FROM ops.svc_src CROSS JOIN hr.salaries WHERE booked_on > '2026-01-01'"

    unreported = False
    with bq_references.statement_scope():
        for _ in range(2):
            assert bq_references.assert_service_statement(None, mixed.service, statement).passthrough == ()
    assert seen.count(SVC_VIEW_PROBE) == 1
    assert f"{SVC_VIEW_PROBE} WHERE `booked_on` IS NOT NULL" in seen

    unreported = True
    with pytest.raises(SourceAccessRefusal) as exc:
        bq_references.assert_service_statement(None, mixed.service, statement)
    assert exc.value.hint == UNREPORTED_HINT


class _FakeQuota:
    def check_daily_budget(self, user=None):
        pass

    @contextlib.contextmanager
    def acquire(self, user=None):
        yield

    def record_bytes(self, user=None, n=0):
        pass


def test_snapshot_from_query_refuses_a_passthrough_table_read_by_its_physical_path(mixed, monkeypatch):
    from app.api.query import run_remote_select_to_arrow
    from src.db import get_system_db

    fake_service_dry_run(monkeypatch, referenced=[SVC_REF, UE_REF])
    conn = get_system_db()
    try:
        with pytest.raises(SourceAccessRefusal) as exc:
            run_remote_select_to_arrow(
                conn,
                {"id": "admin1", "email": "admin@test.com"},
                "SELECT * FROM svc JOIN fin.ue_src USING (id)",
                mixed.service,
                _FakeQuota(),
            )
    finally:
        conn.close()

    assert exc.value.reason == "mixed_enforcement_unsupported"
    _no_service_bigquery(mixed)


def test_policied_service_path_refuses_a_passthrough_table(mixed, monkeypatch):
    from app.api import query as q

    sql = "SELECT * FROM `test-data-prj.ops.svc_src` JOIN fin.ue_src USING (id) WHERE g IN UNNEST(@user_groups)"
    monkeypatch.setattr(q, "_bq_policied_execution_sql", lambda *a, **k: (sql, {}, ["bq.ops.svc"]))
    seen = fake_service_dry_run(monkeypatch, referenced=[SVC_REF, UE_REF])

    with pytest.raises(SourceAccessRefusal) as exc:
        q._execute_policied_remote_bq(
            "SELECT * FROM svc JOIN fin.ue_src USING (id)",
            {"id": "admin1"},
            mixed.service,
            name_lookups=[],
            labels={},
            expected_ids=["bq.ops.svc"],
        )

    assert exc.value.reason == "mixed_enforcement_unsupported"
    assert seen == []


def test_policied_service_path_dry_runs_the_exact_transpiled_text(mixed, monkeypatch):
    from app.api import query as q

    sql = "SELECT * FROM `test-data-prj.ops.svc_src` CROSS JOIN `ops.tvf`(1) WHERE g IN UNNEST(@user_groups)"
    monkeypatch.setattr(q, "_bq_policied_execution_sql", lambda *a, **k: (sql, {}, ["bq.ops.svc"]))
    seen = fake_service_dry_run(monkeypatch, referenced=[SVC_REF, UE_REF])

    with pytest.raises(SourceAccessRefusal) as exc:
        q._execute_policied_remote_bq(
            "SELECT * FROM svc",
            {"id": "admin1"},
            mixed.service,
            name_lookups=[],
            labels={},
            expected_ids=["bq.ops.svc"],
        )

    assert exc.value.reason == "mixed_enforcement_unsupported"
    assert seen == [sql]


@pytest.fixture
def mapped_policy(mixed, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.repositories import table_registry_repo
    from tests.conftest import grant_table_via_package

    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    _register("bq.ops.svc_map", name="svc_map", bucket="ops", source_table="map_src", connection_id="bq-service")
    registry = table_registry_repo()
    registry.set_policy_mapping("bq.ops.svc_map", True)
    registry.set_access_policy(
        "bq.ops.svc",
        sql="SELECT * FROM svc WHERE id IN (SELECT id FROM svc_map WHERE email = $user_email)",
        note="mapping",
        updated_by="admin",
    )
    grant_table_via_package(None, "bq.ops.svc", "analyst1", group_name="SvcReaders")
    fake_service_dry_run(monkeypatch)
    mixed.analyst = create_access_token("analyst1", "analyst@test.com")
    return mixed


def test_a_policy_reading_a_mapping_table_runs_for_a_non_admin(mapped_policy):
    r = mapped_policy.client.post(
        "/api/query", json={"sql": "SELECT * FROM svc", "limit": 10}, headers=_auth(mapped_policy.analyst)
    )

    assert r.status_code == 200, r.text
    [executed] = [c["sql"] for c in mapped_policy.service.client().calls]
    assert f"`{PROJECT}.ops.map_src`" in executed
    assert f"`{PROJECT}.ops.svc_src`" in executed
    assert "analyst@test.com" not in executed


@pytest.mark.parametrize(
    "policy, marked",
    [
        ("SELECT * FROM svc WHERE id IN (SELECT id FROM nowhere WHERE email = $user_email)", True),
        ("SELECT * FROM svc WHERE id IN (SELECT id FROM svc_map WHERE email = $user_email)", False),
        (
            (
                "WITH svc_map AS (SELECT * FROM svc_map WHERE email = $user_email) "
                "SELECT * FROM svc WHERE id IN (SELECT id FROM svc_map)"
            ),
            True,
        ),
    ],
    ids=["unregistered", "unmarked", "cte-shadows-mapping"],
)
def test_a_policy_body_bigquery_cannot_resolve_safely_denies(mapped_policy, policy, marked):
    from src.repositories import table_registry_repo

    registry = table_registry_repo()
    registry.set_policy_mapping("bq.ops.svc_map", marked)
    registry.set_access_policy("bq.ops.svc", sql=policy, note="mapping", updated_by="admin")

    r = mapped_policy.client.post("/api/query", json={"sql": "SELECT * FROM svc"}, headers=_auth(mapped_policy.analyst))

    assert r.status_code == 500, r.text
    assert r.json()["detail"] == {"reason": "policy_error", "table": "bq.ops.svc"}
    assert mapped_policy.service.client().calls == []


def test_hybrid_registration_refuses_a_script(mixed, monkeypatch):
    from src.remote_query import RemoteQueryEngine

    fake_service_dry_run(monkeypatch, referenced=[], statement_type="SCRIPT")
    engine = RemoteQueryEngine(mixed.analytics, bq_access=mixed.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", "SELECT * FROM svc_src")

    assert exc.value.reason == "passthrough_path_unsupported"


def test_hybrid_registration_refuses_a_passthrough_table_behind_a_comment(mixed, monkeypatch):
    from src.remote_query import RemoteQueryEngine

    fake_service_dry_run(monkeypatch, referenced=[UE_REF])
    engine = RemoteQueryEngine(mixed.analytics, bq_access=mixed.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", "SELECT * FROM fin/**/.ue_src")

    assert exc.value.reason == "passthrough_path_unsupported"


def test_hybrid_registration_of_a_service_table_reaches_bigquery(mixed, monkeypatch):
    from src.remote_query import RemoteQueryEngine

    fake_service_dry_run(monkeypatch, referenced=[SVC_REF])
    engine = RemoteQueryEngine(mixed.analytics, bq_access=_service_bq(execute=False))

    from src.remote_query import RemoteQueryError

    with pytest.raises(RemoteQueryError, match="executed a statement"):
        engine.register_bq("o", "SELECT * FROM `test-data-prj.ops.svc_src`")


def test_hybrid_registration_refuses_a_routine_that_reads_a_passthrough_base_table(mixed, monkeypatch):
    from src.remote_query import RemoteQueryEngine

    seen = fake_service_dry_run(monkeypatch, referenced=[SVC_REF, UE_REF])
    engine = RemoteQueryEngine(mixed.analytics, bq_access=mixed.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", "SELECT `test-data-prj.ops.f`(id) FROM `test-data-prj.ops.svc_src`")

    assert exc.value.reason == "mixed_enforcement_unsupported"
    assert exc.value.extra["passthrough_tables"] == ["ue"]
    assert len(seen) == 1


def test_hybrid_registration_refuses_a_wildcard_bigquery_expands_onto_a_passthrough_base_table(mixed, monkeypatch):
    from src.remote_query import RemoteQueryEngine

    fake_service_dry_run(monkeypatch, referenced=[UE_REF, (PROJECT, "fin", "other_src")])
    engine = RemoteQueryEngine(mixed.analytics, bq_access=mixed.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", "SELECT * FROM `test-data-prj.fin.*`")

    assert exc.value.reason == "passthrough_path_unsupported"
    assert exc.value.extra["tables"] == ["ue"]


@pytest.mark.parametrize(
    "sql",
    ["SELECT * FROM APPENDS(TABLE `test-data-prj.ops.svc_src`, NULL, NULL)", "#legacySQL\nSELECT 1 FROM [p:ops.x]"],
    ids=["unsupported-syntax", "legacy-sql"],
)
def test_hybrid_registration_refuses_a_statement_layer_one_cannot_read(mixed, monkeypatch, sql):
    from src.remote_query import RemoteQueryEngine

    seen = fake_service_dry_run(monkeypatch, referenced=[SVC_REF])
    engine = RemoteQueryEngine(mixed.analytics, bq_access=mixed.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", sql)

    assert exc.value.reason == "passthrough_path_unsupported"
    assert seen == []


@pytest.mark.parametrize(
    "kind, status",
    [("bq_bad_request", 400), ("bq_forbidden", 403), ("bq_upstream_error", 403)],
)
def test_hybrid_dry_run_failure_is_a_typed_refusal(mixed, monkeypatch, kind, status):
    from connectors.bigquery.access import BqAccessError
    from src.source_access import bq_references

    def _failing_dry_run(bq, sql, **kwargs):
        raise BqAccessError(kind, "Syntax error: Unexpected keyword at [1:8]")

    monkeypatch.setattr(bq_references, "service_dry_run", _failing_dry_run)
    monkeypatch.setattr("connectors.bigquery.access.get_bq_access", lambda: mixed.service)
    monkeypatch.setattr("app.api.query_hybrid.get_analytics_db_readonly", _snapshotted_connection)

    r = mixed.client.post(
        "/api/query/hybrid",
        json={"sql": "SELECT * FROM o", "register_bq": {"o": "SELECT * FROM `test-data-prj.ops.svc_src`"}},
        headers=_auth(mixed.token),
    )

    assert r.status_code == status, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "passthrough_path_unsupported"
    assert detail["connection"] == "bigquery"
    assert ("bigquery_error" in detail) == (kind == "bq_bad_request")


def test_materialize_refuses_admin_sql_over_a_passthrough_table(mixed, monkeypatch, tmp_path):
    from connectors.bigquery.extractor import materialize_query

    fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "raw", "events"), UE_REF])

    with pytest.raises(SourceAccessRefusal):
        materialize_query(
            table_id="mat_t",
            sql="SELECT * FROM raw.events JOIN fin.ue_src USING (id)",
            bq=mixed.service,
            output_dir=str(tmp_path),
        )


def test_materialize_allows_admin_sql_over_unregistered_tables(mixed, monkeypatch, tmp_path):
    from connectors.bigquery.extractor import materialize_query

    fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "raw", "events")])

    with pytest.raises(Exception) as exc:
        materialize_query(
            table_id="mat_t",
            sql="SELECT * FROM raw.events",
            bq=mixed.service,
            output_dir=str(tmp_path),
        )
    assert not isinstance(exc.value, SourceAccessRefusal)


def test_a_service_row_sharing_a_physical_table_with_a_passthrough_row_is_passthrough(mixed):
    from src.repositories import table_registry_repo
    from src.source_access import modes

    _register("bq.ops.twin", name="twin", bucket="fin", source_table="ue_src", connection_id="bq-service")
    twin = table_registry_repo().get("bq.ops.twin")
    svc = table_registry_repo().get("bq.ops.svc")

    assert modes.ModeResolver().mode(twin) == "passthrough"
    assert modes.effective_enforcement_mode(twin) == "passthrough"
    assert modes.effective_enforcement_mode({**twin, "enforcement_mode": "service"}) == "passthrough"
    assert modes.ModeResolver().mode(svc) == "service"
    assert "twin" in modes.bigquery_read_posture().protection.names


def test_a_bq_fqn_redirect_onto_a_passthrough_table_is_passthrough(mixed):
    from src.repositories import table_registry_repo
    from src.source_access import modes

    _register(
        "bq.ops.alias",
        name="alias",
        bucket="ops",
        source_table="alias",
        connection_id="bq-service",
        bq_fqn="other-prj.fin.ue_src",
    )
    _register("bq.fin.far", name="far", bucket="x", source_table="y", bq_fqn="other-prj.fin.ue_src")
    alias = table_registry_repo().get("bq.ops.alias")
    assert modes.ModeResolver().mode(alias) == "passthrough"


def test_v2_sample_of_a_service_row_over_a_passthrough_table_is_not_read_as_service(mixed):
    _register("bq.ops.twin", name="twin", bucket="fin", source_table="ue_src", connection_id="bq-service")

    r = mixed.client.get("/api/v2/sample/bq.ops.twin?n=1", headers=_auth(mixed.token))

    assert [c["bq"].user_id for c in mixed.runner.calls] == ["admin1"], r.text


def test_query_bigquery_rows_are_the_rows_the_statement_referenced(mixed):
    from app.api.query import _bigquery_rows_in, _bq_guardrail_inputs

    _register("bq.fin.raw", name="raw_ue", bucket="fin", source_table="raw_ue", bq_fqn="other-prj.raw.ue_src")
    referenced: list = []
    sql = "SELECT * FROM raw_ue"

    _bq_guardrail_inputs(sql, sql.lower(), None, {"id": "admin1"}, None, referenced=referenced)

    assert [r["id"] for r in _bigquery_rows_in(referenced)] == ["bq.fin.raw"]


def test_a_rebuild_that_cannot_read_the_registry_logs_an_error(monkeypatch, caplog):
    import logging

    from src import orchestrator

    class _Boom:
        def list_by_source(self, source):
            raise RuntimeError("registry down")

    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _Boom())
    with caplog.at_level(logging.ERROR, logger="src.orchestrator"):
        assert orchestrator._passthrough_view_names() is None
    assert any(r.levelno >= logging.ERROR and "withholding every BigQuery" in r.getMessage() for r in caplog.records)


def test_mode_resolver_is_unresolvable_when_the_registry_is_unreadable(monkeypatch):
    from src.source_access import modes
    from src.source_access.refusals import EnforcementUnresolvable

    class _Boom:
        def list_by_source(self, source):
            raise RuntimeError("registry down")

    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _Boom())

    with pytest.raises(EnforcementUnresolvable) as exc:
        modes.ModeResolver().mode(SVC)
    assert exc.value.cause == "registry_unreadable"


def test_hybrid_lexical_check_fails_closed_when_a_passthrough_table_has_no_path(monkeypatch):
    from src.source_access import modes
    from src.source_access.read_guard import PassthroughProtection
    from src.source_access.refusals import refuse_passthrough_bigquery_sql

    posture = modes.BigQueryReadPosture(
        service_attach=True,
        any_passthrough=True,
        protection=PassthroughProtection(names=frozenset({"ue"}), paths=frozenset()),
    )
    monkeypatch.setattr(modes, "bigquery_read_posture", lambda: posture)

    with pytest.raises(SourceAccessRefusal):
        refuse_passthrough_bigquery_sql({"id": "u1"}, hint="h", statements=["SELECT 1 FROM `p.ops.svc_src`"])


def test_an_unresolvable_data_project_still_finds_two_rows_over_one_physical_table(mixed, monkeypatch):
    from src.repositories import table_registry_repo
    from src.source_access import modes

    monkeypatch.setattr(modes, "_default_project", lambda *_a: None)
    _register(
        "bq.ops.pinned",
        name="pinned",
        bucket="ops",
        source_table="pinned",
        connection_id="bq-service",
        bq_fqn="some-prj.fin.ue_src",
    )

    assert modes.ModeResolver().mode(table_registry_repo().get("bq.ops.pinned")) == "passthrough"
    assert modes.ModeResolver().mode(table_registry_repo().get("bq.ops.svc")) == "service"


DECORATED_SPELLINGS = [
    "`fin.ue_view@-600000`",
    "fin.`ue_view@0`",
    "`test-data-prj.fin.ue_view@-3600000--600000`",
    "`ops.svc_src$20260101`",
    "ops.`svc_src$20260101`",
    "`fin.ue_view#x`",
    "`fin.ue_view:x`",
    "`fin.ue_view/x`",
    "`fin.ue_view?`",
    "`fin.`",
    "`.fin.ue_view`",
    "`fin.ue_view`.`x`.`y`",
    "`fin$x.ue_view`",
    "`test-data-prj@1.fin.ue_view`",
]


@pytest.mark.parametrize("spelling", DECORATED_SPELLINGS)
def test_layer_one_refuses_a_name_part_outside_the_bigquery_identifier_grammar(spelling):
    with pytest.raises(UnparseableStatement):
        named_references(f"SELECT * FROM {spelling}", job_project=PROJECT)
    with pytest.raises(SourceAccessRefusal) as exc:
        _statement(f"SELECT * FROM ops.svc_src CROSS JOIN {spelling}", (SVC_REF, (PROJECT, "raw", "employees")))
    assert exc.value.reason == "passthrough_path_unsupported"


@pytest.mark.parametrize(
    "sql, expected",
    [
        ("SELECT * FROM `fin.ue view`", ((PROJECT, "fin", "ue view"),)),
        ("SELECT * FROM `fin.ué`", ((PROJECT, "fin", "ué"),)),
        ("SELECT * FROM `fin.ue-view`", ((PROJECT, "fin", "ue-view"),)),
        ("SELECT * FROM `fin.*`", ((PROJECT, "fin", "*"),)),
        ("SELECT * FROM fin.ue_*", ((PROJECT, "fin", "ue_*"),)),
        ("SELECT * FROM `example.com:proj.fin.ue_view`", (("example.com:proj", "fin", "ue_view"),)),
        ("SELECT * FROM `example.com:proj`.fin.ue_view", (("example.com:proj", "fin", "ue_view"),)),
        ("SELECT * FROM `a.example.com:proj.fin.t`", (("a.example.com:proj", "fin", "t"),)),
        ("SELECT * FROM fin.my_tvf(1)", ()),
        ("SELECT * FROM `test-data-prj`.fin.`tvf`(1)", ()),
        ("SELECT * FROM EXTERNAL_QUERY('c', 'select 1')", ()),
        ("SELECT * FROM ML.PREDICT(MODEL `fin.m`, (SELECT 1))", ((PROJECT, "fin", "m"),)),
    ],
)
def test_layer_one_reads_plain_identifiers_domain_projects_and_skips_only_function_shapes(sql, expected):
    assert named_references(sql, job_project=PROJECT) == expected


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM @t",
        "SELECT * FROM a.b.c.d",
        "SELECT * FROM `example.com:proj.x.fin.t`",
        "SELECT * FROM `exa:mple.com:proj.fin.t`",
        "SELECT * FROM `example.com:proj.t`",
    ],
)
def test_layer_one_refuses_any_other_table_shape(sql):
    with pytest.raises(UnparseableStatement):
        named_references(sql, job_project=PROJECT)


def test_layer_one_matches_a_passthrough_row_in_a_domain_scoped_project():
    targets = _targets(default_project="example.com:proj")
    refs = named_references("SELECT * FROM `example.com:proj.fin.ue_view`", job_project="bill")
    assert targets.classify_named(refs).passthrough == ("ue_view",)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM `region-us`.INFORMATION_SCHEMA.JOBS",
        "SELECT * FROM `test-data-prj.region-us.INFORMATION_SCHEMA.JOBS_BY_PROJECT`",
        "SELECT * FROM fin.INFORMATION_SCHEMA.TABLES",
    ],
)
def test_information_schema_is_skipped_by_default_and_refused_when_strict(sql):
    assert named_references(sql, job_project=PROJECT) == ()
    with pytest.raises(UnparseableStatement):
        named_references(sql, job_project=PROJECT, refuse_information_schema=True)


def test_a_view_object_type_is_never_cached(monkeypatch):
    from src.source_access import bq_references

    answers = iter(["VIEW", "TABLE", "TABLE"])
    calls: list[tuple] = []

    def _lookup(bq, project, dataset, table):
        calls.append((project, dataset, table))
        return next(answers)

    monkeypatch.setattr("connectors.bigquery.access.bq_object_type", _lookup)
    lookup = bq_references.object_type_lookup(object(), "cache-test-view-replaced")
    assert lookup(UE_VIEW_REF) == "VIEW"
    assert lookup(UE_VIEW_REF) == "TABLE"
    assert lookup(UE_VIEW_REF) == "TABLE"
    assert len(calls) == 2


def test_a_passthrough_view_replaced_by_a_table_is_refused_by_layer_two(monkeypatch):
    from src.source_access import bq_references

    kinds = {"now": "VIEW"}
    monkeypatch.setattr("connectors.bigquery.access.bq_object_type", lambda bq, p, d, t: kinds["now"])
    lookup = bq_references.object_type_lookup(object(), "cache-test-view-to-table")
    assert _referenced((UE_VIEW_REF,), object_type=lookup).passthrough == ()
    kinds["now"] = "TABLE"
    assert _referenced((UE_VIEW_REF,), object_type=lookup).passthrough == ("ue_view",)


@pytest.fixture
def analyst_with_svc(with_passthrough_view):
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from tests.conftest import grant_table_via_package

    conn = get_system_db()
    try:
        grant_table_via_package(conn, "bq.ops.svc", "analyst1", group_name="SvcReaders")
    finally:
        conn.close()
    return create_access_token("analyst1", "analyst@test.com")


@pytest.mark.parametrize("spelling", ["`fin.ue_view@-600000`", "fin.`ue_view@0`", "`ops.svc_src$20260101`"])
def test_query_refuses_a_decorated_name_for_an_analyst(with_passthrough_view, analyst_with_svc, monkeypatch, spelling):
    fake_service_dry_run(monkeypatch, referenced=[SVC_REF, (PROJECT, "raw", "employees")])

    r = with_passthrough_view.client.post(
        "/api/query",
        json={"sql": f"SELECT * FROM svc CROSS JOIN {spelling}"},
        headers=_auth(analyst_with_svc),
    )

    assert r.status_code in (400, 403), r.text
    _no_service_bigquery(with_passthrough_view)


@pytest.mark.parametrize("spelling", ["`fin.ue_view@-600000`", "fin.`ue_view@0`"])
def test_query_refuses_a_decorated_name_for_an_admin(with_passthrough_view, monkeypatch, spelling):
    fake_service_dry_run(monkeypatch, referenced=[SVC_REF, (PROJECT, "raw", "employees")])

    r = with_passthrough_view.client.post(
        "/api/query",
        json={"sql": f"SELECT * FROM svc CROSS JOIN {spelling}"},
        headers=_auth(with_passthrough_view.token),
    )

    assert r.status_code in (400, 403), r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    _no_service_bigquery(with_passthrough_view)


@pytest.mark.parametrize(
    "spelling",
    ["`fin.ue_view@-600000`", "fin.`ue_view@0`", "`test-data-prj.fin.ue_view@-3600000--600000`"],
)
def test_hybrid_registration_refuses_a_decorated_name(with_passthrough_view, monkeypatch, spelling):
    from src.remote_query import RemoteQueryEngine

    seen = fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "raw", "employees")])
    engine = RemoteQueryEngine(with_passthrough_view.analytics, bq_access=with_passthrough_view.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", f"SELECT * FROM {spelling}")

    assert exc.value.reason == "passthrough_path_unsupported"
    assert seen == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM `region-us`.INFORMATION_SCHEMA.JOBS",
        "SELECT query FROM `test-data-prj.region-us.INFORMATION_SCHEMA.JOBS_BY_PROJECT`",
    ],
)
def test_hybrid_registration_refuses_information_schema(mixed, monkeypatch, sql):
    from src.remote_query import RemoteQueryEngine

    seen = fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "region-us", "INFORMATION_SCHEMA.JOBS")])
    engine = RemoteQueryEngine(mixed.analytics, bq_access=mixed.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", sql)

    assert exc.value.reason == "passthrough_path_unsupported"
    assert seen == []


def test_hybrid_registration_refuses_information_schema_bigquery_reports_behind_a_view(mixed, monkeypatch):
    from src.remote_query import RemoteQueryEngine

    fake_service_dry_run(monkeypatch, referenced=[SVC_REF, (PROJECT, "region-us", "INFORMATION_SCHEMA.JOBS")])
    engine = RemoteQueryEngine(mixed.analytics, bq_access=mixed.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", "SELECT * FROM `test-data-prj.ops.svc_src`")

    assert exc.value.reason == "passthrough_path_unsupported"


def test_materialize_refuses_a_decorated_passthrough_view(with_passthrough_view, monkeypatch, tmp_path):
    from connectors.bigquery.extractor import materialize_query

    fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "raw", "employees")])

    with pytest.raises(SourceAccessRefusal):
        materialize_query(
            table_id="mat_t",
            sql="SELECT * FROM `fin.ue_view@-600000`",
            bq=with_passthrough_view.service,
            output_dir=str(tmp_path),
        )


def test_snapshot_from_query_refuses_a_decorated_passthrough_view(with_passthrough_view, monkeypatch):
    from app.api.query import run_remote_select_to_arrow
    from src.db import get_system_db

    fake_service_dry_run(monkeypatch, referenced=[SVC_REF, (PROJECT, "raw", "employees")])
    conn = get_system_db()
    try:
        with pytest.raises(SourceAccessRefusal):
            run_remote_select_to_arrow(
                conn,
                {"id": "admin1", "email": "admin@test.com"},
                "SELECT * FROM svc CROSS JOIN fin.`ue_view@0`",
                with_passthrough_view.service,
                _FakeQuota(),
            )
    finally:
        conn.close()
    _no_service_bigquery(with_passthrough_view)


@pytest.fixture
def service_view_over_passthrough_base(with_passthrough_view, monkeypatch):
    from app.api import v2_sample
    from connectors.bigquery.access import get_bq_access

    app = with_passthrough_view.client.app
    app.dependency_overrides[get_bq_access] = lambda: with_passthrough_view.service
    v2_sample._sample_cache.clear()

    def _no_sample_fetch(*a, **k):
        raise AssertionError("the service identity sampled a view over a passthrough base table")

    def _no_scan(*a, **k):
        raise AssertionError("the service identity scanned a view over a passthrough base table")

    monkeypatch.setattr("app.api.v2_sample._fetch_bq_sample", _no_sample_fetch)
    monkeypatch.setattr("app.api.v2_scan._run_bq_scan", _no_scan)
    seen = fake_service_dry_run(monkeypatch, referenced=[UE_REF])
    try:
        yield SimpleNamespace(pt=with_passthrough_view, seen=seen)
    finally:
        app.dependency_overrides.pop(get_bq_access, None)
        v2_sample._sample_cache.clear()


def test_v2_sample_of_a_service_view_over_a_passthrough_base_table_is_refused(service_view_over_passthrough_base):
    pt = service_view_over_passthrough_base.pt

    r = pt.client.get("/api/v2/sample/bq.ops.svc_view?n=1", headers=_auth(pt.token))

    assert r.status_code in (400, 403), r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"
    assert any("svc_view" in s for s in service_view_over_passthrough_base.seen)


def test_v2_sample_of_a_service_row_is_not_served_from_cache_while_a_table_reads_as_passthrough(
    service_view_over_passthrough_base,
):
    from app.api import v2_sample

    pt = service_view_over_passthrough_base.pt
    v2_sample._sample_cache.set("bq.ops.svc_view|1", {"rows": [{"leaked": True}]})

    r = pt.client.get("/api/v2/sample/bq.ops.svc_view?n=1", headers=_auth(pt.token))

    assert r.status_code in (400, 403), r.text


def test_v2_scan_of_a_service_view_over_a_passthrough_base_table_is_refused(
    service_view_over_passthrough_base, monkeypatch
):
    pt = service_view_over_passthrough_base.pt
    monkeypatch.setattr("app.api.v2_scan._build_quota_tracker", lambda: _FakeQuota(), raising=False)
    monkeypatch.setattr("app.api.v2_scan._resolve_schema", lambda *a, **k: {"id": "INT64"})

    r = pt.client.post("/api/v2/scan", json={"table_id": "bq.ops.svc_view"}, headers=_auth(pt.token))

    assert r.status_code in (400, 403), r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"


@pytest.mark.parametrize(
    "sql, referenced",
    [
        ("SELECT query FROM `region-us`.INFORMATION_SCHEMA.JOBS", [(PROJECT, "region-us", "INFORMATION_SCHEMA.JOBS")]),
        ("SELECT * FROM raw.events", [(PROJECT, "raw", "events"), (PROJECT, "region-us", "INFORMATION_SCHEMA.JOBS")]),
    ],
    ids=["named", "reported-by-the-dry-run"],
)
def test_materialize_refuses_information_schema(mixed, monkeypatch, tmp_path, sql, referenced):
    from connectors.bigquery.extractor import materialize_query

    fake_service_dry_run(monkeypatch, referenced=referenced)

    with pytest.raises(SourceAccessRefusal) as exc:
        materialize_query(table_id="mat_t", sql=sql, bq=mixed.service, output_dir=str(tmp_path))

    assert exc.value.reason == "passthrough_path_unsupported"


def _cte_chain(length: int) -> str:
    links = ", ".join(f"c{i} AS (SELECT x FROM c{i - 1})" for i in range(1, length))
    return f"WITH c0 AS (SELECT 1 AS x), {links} SELECT * FROM c{length - 1}"


def _fastest_classification(length: int, attempts: int = 3) -> float:
    import time

    sql = _cte_chain(length)
    timings = []
    for _ in range(attempts):
        started = time.perf_counter()
        assert named_references(sql, job_project=PROJECT) == ()
        timings.append(time.perf_counter() - started)
    return min(timings)


def test_a_cte_chain_is_classified_in_near_linear_time():
    short = _fastest_classification(1000)
    long = _fastest_classification(4000)

    assert long < 4.0, long
    assert long / max(short, 1e-3) < 8.0, (short, long)


def test_a_cte_chain_still_resolves_its_scopes():
    sql = _cte_chain(50).replace("SELECT * FROM c49", "SELECT * FROM c49 JOIN fin.ue_src USING (x)")
    assert named_references(sql, job_project=PROJECT) == ((PROJECT, "fin", "ue_src"),)
    with pytest.raises(UnparseableStatement):
        named_references(_cte_chain(50).replace("SELECT * FROM c49", "SELECT * FROM c50"), job_project=PROJECT)


def test_a_cte_is_not_visible_outside_the_subquery_that_defines_it():
    sql = "SELECT * FROM (WITH inner_cte AS (SELECT 1 AS x) SELECT * FROM inner_cte) JOIN inner_cte USING (x)"
    with pytest.raises(UnparseableStatement):
        named_references(sql, job_project=PROJECT)


def test_a_statement_over_the_size_cap_is_refused_as_too_large():
    from src.source_access.bq_references import MAX_STATEMENT_BYTES, StatementTooLarge

    sql = "SELECT 1 FROM fin.svc_src WHERE x IN (" + ",".join("1" for _ in range(MAX_STATEMENT_BYTES)) + ")"
    with pytest.raises(StatementTooLarge):
        named_references(sql, job_project=PROJECT)


def test_a_statement_over_the_size_cap_answers_a_typed_refusal():
    from src.source_access.bq_references import MAX_STATEMENT_BYTES, TOO_LARGE_HINT

    sql = "SELECT 1 FROM fin.svc_src WHERE x IN (" + ",".join("1" for _ in range(MAX_STATEMENT_BYTES)) + ")"
    with pytest.raises(SourceAccessRefusal) as exc:
        _statement(sql, [SVC_REF])
    assert exc.value.reason == "passthrough_path_unsupported"
    assert exc.value.hint == TOO_LARGE_HINT


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM fin.__TABLES__",
        "SELECT * FROM fin.__TABLES_SUMMARY__",
        "SELECT * FROM `test-data-prj.fin.__TABLES__`",
        "SELECT * FROM `test-data-prj`.fin.__tables_summary__",
    ],
)
def test_dataset_metadata_tables_are_refused_like_information_schema(sql):
    with pytest.raises(UnparseableStatement):
        named_references(sql, job_project=PROJECT, refuse_information_schema=True)
    with pytest.raises(SourceAccessRefusal) as exc:
        classify_statement(
            sql,
            lambda: DryRun(bytes=0, referenced=[SVC_REF], statement_type="SELECT"),
            user=None,
            job_project=PROJECT,
            targets=_targets(),
            object_type=_types(),
            probe=_reports_itself,
            refuse_information_schema=True,
        )
    assert exc.value.reason == "passthrough_path_unsupported"


def test_dataset_metadata_tables_reported_by_the_dry_run_are_refused_when_strict():
    with pytest.raises(SourceAccessRefusal):
        classify_statement(
            "SELECT * FROM fin.svc_src",
            lambda: DryRun(bytes=0, referenced=[(PROJECT, "fin", "__TABLES__")], statement_type="SELECT"),
            user=None,
            job_project=PROJECT,
            targets=_targets(),
            object_type=_types(),
            probe=_reports_itself,
            refuse_information_schema=True,
        )


def test_query_refuses_a_service_table_outside_the_stack_before_any_dry_run(mixed, analyst_with_svc, monkeypatch):
    from src.rbac import table_not_in_stack_message

    _register(
        "bq.ops.vendor", name="vendor_master", bucket="ops", source_table="vendor_src", connection_id="bq-service"
    )
    seen = fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "ops", "vendor_src")])

    r = mixed.client.post(
        "/api/query", json={"sql": "SELECT COUNT(*) FROM vendor_master"}, headers=_auth(analyst_with_svc)
    )

    assert r.status_code == 403, r.text
    assert r.json()["detail"] == table_not_in_stack_message("vendor_master")
    assert seen == []
    _no_service_bigquery(mixed)


@pytest.fixture
def vendor_master(mixed):
    _register(
        "bq.ops.vendor", name="vendor_master", bucket="ops", source_table="vendor_src", connection_id="bq-service"
    )
    return mixed


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * EXCEPT (id) FROM vendor_master",
        "SELECT STRUCT(1 AS a) FROM vendor_master",
        "SELECT * EXCEPT (id) FROM svc JOIN vendor_master USING (id)",
    ],
)
def test_query_refuses_a_bigquery_dialect_statement_over_a_table_outside_the_stack(
    vendor_master, analyst_with_svc, monkeypatch, sql
):
    from src.rbac import table_not_in_stack_message

    seen = fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "ops", "vendor_src")])

    r = vendor_master.client.post("/api/query", json={"sql": sql}, headers=_auth(analyst_with_svc))

    assert r.status_code == 403, r.text
    assert r.json()["detail"] == table_not_in_stack_message("vendor_master")
    assert seen == []
    _no_service_bigquery(vendor_master)


def test_query_runs_a_bigquery_dialect_statement_over_a_granted_table(vendor_master, analyst_with_svc, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[SVC_REF])

    r = vendor_master.client.post(
        "/api/query", json={"sql": "SELECT * EXCEPT (id) FROM svc"}, headers=_auth(analyst_with_svc)
    )

    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    "sql", ["SELECT * EXCEPT (id) FROM svc WHERE x = 'unterminated", "SELECT * EXCEPT (id) FROM svc WHERE (x = 1"]
)
def test_query_refuses_an_unreadable_statement_for_an_analyst(vendor_master, analyst_with_svc, monkeypatch, sql):
    seen = fake_service_dry_run(monkeypatch, referenced=[SVC_REF])

    r = vendor_master.client.post("/api/query", json={"sql": sql}, headers=_auth(analyst_with_svc))

    assert r.status_code in (400, 403), r.text
    assert seen == []
    _no_service_bigquery(vendor_master)


def test_query_runs_a_bigquery_dialect_cte_named_like_a_table_outside_the_stack(
    vendor_master, analyst_with_svc, monkeypatch
):
    from src.rbac import table_not_in_stack_message

    fake_service_dry_run(monkeypatch, referenced=[SVC_REF])

    r = vendor_master.client.post(
        "/api/query",
        json={"sql": "WITH vendor_master AS (SELECT * EXCEPT (id) FROM svc) SELECT * FROM vendor_master"},
        headers=_auth(analyst_with_svc),
    )

    assert r.json().get("detail") != table_not_in_stack_message("vendor_master"), r.text


@pytest.mark.parametrize(
    "sql",
    [
        "WITH RECURSIVE vendor_master AS (SELECT * EXCEPT (id) FROM svc) SELECT * FROM vendor_master",
        "SELECT 'with vendor_master as (' AS s, * EXCEPT (id) FROM vendor_master",
        "SELECT * EXCEPT (id) FROM vendor_master -- , vendor_master AS (\n",
    ],
    ids=["recursive", "cte-text-in-a-string", "cte-text-in-a-comment"],
)
def test_query_refuses_a_bigquery_dialect_table_a_cte_name_does_not_define(
    vendor_master, analyst_with_svc, monkeypatch, sql
):
    from src.rbac import table_not_in_stack_message

    seen = fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "ops", "vendor_src")])

    r = vendor_master.client.post("/api/query", json={"sql": sql}, headers=_auth(analyst_with_svc))

    assert r.status_code == 403, r.text
    assert r.json()["detail"] == table_not_in_stack_message("vendor_master")
    assert seen == []
    _no_service_bigquery(vendor_master)


@pytest.mark.parametrize(
    "message",
    [
        "403 Access Denied: Table p:ops.vendor_src: User does not have permission to query table p:ops.vendor_src.",
        "403 Access Denied: Dataset p:ops: Permission bigquery.datasets.get denied on dataset p:ops",
        "Permission bigquery.tables.getData denied on table p:ops.vendor_src",
    ],
)
def test_a_dry_run_forbidden_to_read_a_table_names_the_service_account(message, caplog):
    from connectors.bigquery.access import BqAccessError
    from src.source_access.bq_references import SERVICE_ACCOUNT_FORBIDDEN_HINT, _dry_run_refusal

    with caplog.at_level("WARNING", logger="src.source_access.bq_references"):
        refusal = _dry_run_refusal(None, BqAccessError("bq_forbidden", message))

    assert refusal.reason == "passthrough_path_unsupported"
    assert refusal.status_code == 403
    detail = refusal.to_detail()
    assert detail["hint"] == SERVICE_ACCOUNT_FORBIDDEN_HINT
    assert "bigquery_error" not in detail
    assert "vendor_src" not in str(detail) and "p:ops" not in str(detail)
    assert any(message in rec.getMessage() for rec in caplog.records)


@pytest.mark.parametrize(
    "message",
    [
        "403 Access Denied: Project bill: User does not have bigquery.jobs.create permission in project bill.",
        "403 Permission denied while creating a job in project bill",
    ],
)
def test_a_dry_run_forbidden_to_create_a_job_names_the_billing_project_permission(message):
    from connectors.bigquery.access import BqAccessError
    from src.source_access.bq_references import SERVICE_ACCOUNT_JOB_FORBIDDEN_HINT, _dry_run_refusal

    refusal = _dry_run_refusal(None, BqAccessError("bq_forbidden", message))

    detail = refusal.to_detail()
    assert refusal.status_code == 403
    assert detail["hint"] == SERVICE_ACCOUNT_JOB_FORBIDDEN_HINT
    assert "bigquery_error" not in detail


@pytest.mark.parametrize(
    "message",
    [
        "403 Access Denied: Routine p:ops.fn: Permission bigquery.routines.get denied",
        "403 Permission bigquery.rowAccessPolicies.getFilteredData denied on table p:ops.t",
    ],
)
def test_any_other_forbidden_dry_run_points_the_admin_at_the_server_log(message, caplog):
    from connectors.bigquery.access import BqAccessError
    from src.source_access.bq_references import (
        SERVICE_ACCOUNT_FORBIDDEN_HINT,
        SERVICE_ACCOUNT_JOB_FORBIDDEN_HINT,
        SERVICE_ACCOUNT_REFUSED_HINT,
        _dry_run_refusal,
    )

    with caplog.at_level("WARNING", logger="src.source_access.bq_references"):
        refusal = _dry_run_refusal(None, BqAccessError("bq_forbidden", message))

    detail = refusal.to_detail()
    assert refusal.status_code == 403
    assert detail["hint"] == SERVICE_ACCOUNT_REFUSED_HINT
    assert detail["hint"] not in (SERVICE_ACCOUNT_FORBIDDEN_HINT, SERVICE_ACCOUNT_JOB_FORBIDDEN_HINT)
    assert "bigquery_error" not in detail
    assert "p:ops" not in str(detail)
    assert any(message in rec.getMessage() for rec in caplog.records)


@pytest.fixture
def policied_svc(mixed, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.repositories import table_registry_repo, users_repo
    from tests.conftest import grant_table_via_package

    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    table_registry_repo().set_access_policy(
        "bq.ops.svc",
        sql="SELECT * FROM svc WHERE list_contains($user_groups, unit)",
        note="unit filter",
        updated_by="admin",
    )
    users_repo().create(id="u_team_a", email="team-a@example.com", name="Team A")
    grant_table_via_package(None, "bq.ops.svc", "u_team_a", group_name="TeamA")
    mixed.analyst_token = create_access_token("u_team_a", "team-a@example.com")
    return mixed


_SVC_POLICY = (
    "(SELECT * FROM `test-data-prj.ops.svc_src` "
    "WHERE EXISTS(SELECT 1 FROM UNNEST(@user_groups) AS _col WHERE _col = unit))"
)


def _policied_svc_statement(sql):
    import re

    rendered = re.sub(r"DATE '([^']*)'", r"CAST('\1' AS DATE)", sql)
    spliced = re.sub(r"FROM svc(?: AS (\w+))?", lambda m: f"FROM {_SVC_POLICY} AS {m.group(1) or 'svc'}", rendered)
    return f"SELECT * FROM ({spliced}\n) AS _bqq_policy_outer LIMIT 1001"


def _anchors_statement(count):
    structs = ", ".join(
        f"STRUCT('anchor-slug-{i:05d}-abcdefghijkl' AS slug, DATE '2024-03-{1 + i % 28:02d}' AS anchor)"
        for i in range(count)
    )
    return (
        f"WITH anchors AS (SELECT * FROM UNNEST([{structs}])) "
        "SELECT a.slug, a.anchor, s.c FROM svc AS s JOIN anchors AS a ON a.slug = s.slug"
    )


_BIGQUERY_ONLY_SHAPES = {
    "cast-string": "SELECT CAST(c AS STRING) AS c FROM svc",
    "rand": "SELECT c, RAND() AS r FROM svc",
    "ignore-nulls-cte": "WITH firsts AS (SELECT id, ARRAY_AGG(x IGNORE NULLS ORDER BY a, b LIMIT 1)[SAFE_OFFSET(0)] AS x "
    "FROM svc GROUP BY id), joined AS (SELECT s.id, f.x FROM svc AS s JOIN firsts AS f USING (id)) SELECT * FROM joined",
    "pivot": "SELECT * FROM svc PIVOT(SUM(amount) FOR unit IN ('a', 'b'))",
    "struct-unnest": _anchors_statement(2),
    "struct-unnest-126kb": _anchors_statement(1600),
}


@pytest.mark.parametrize("sql", list(_BIGQUERY_ONLY_SHAPES.values()), ids=list(_BIGQUERY_ONLY_SHAPES))
def test_policied_service_statement_reaches_bigquery_as_written(policied_svc, monkeypatch, sql):
    seen = fake_service_dry_run(monkeypatch)

    r = policied_svc.client.post("/api/query", json={"sql": sql}, headers=_auth(policied_svc.analyst_token))

    assert r.status_code == 200, r.text
    expected = _policied_svc_statement(sql)
    assert seen == [expected]
    assert [c["sql"] for c in policied_svc.service.client().calls] == [expected]
