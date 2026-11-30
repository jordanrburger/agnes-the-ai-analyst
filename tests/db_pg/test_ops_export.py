from __future__ import annotations

import gzip
import json
import re
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet

from app.instance_config import reset_cache
from app.secrets_vault import _reset_ephemeral_key_for_tests
from app.worker.kinds import _run_ops_export
from src.ops_export import runner

pytestmark = pytest.mark.pg_only

BOOTSTRAP = "b" * 40
STACK_HOST = "connection.stack.keboola.com"
ENDPOINT = f"https://{STACK_HOST}"
BUCKET = "in.c-ops-test"
PROVISION = "/auth/ops-export/provision"
ADMIN = "/api/admin/ops-export"

TABLES = {
    "actions_daily": {
        "columns": [
            "instance",
            "captured_at",
            "day",
            "action",
            "result",
            "client_kind",
            "mcp_target",
            "n",
            "distinct_users",
            "p95_ms",
            "note",
        ],
        "primaryKey": ["instance", "day", "action", "result", "client_kind", "mcp_target"],
    },
    "users_summary": {
        "columns": [
            "instance",
            "captured_at",
            "as_of",
            "accounts_total",
            "persons",
            "active",
            "inactive",
            "admins",
            "new_7d",
            "new_30d",
            "pulled_7d",
            "with_data_packages",
        ],
        "primaryKey": ["instance", "as_of"],
    },
    "memory_impact": {
        "columns": [
            "instance",
            "captured_at",
            "as_of",
            "window_days",
            "basis",
            "attributed_conversations",
            "attributed_succeeded",
            "unattributed_conversations",
            "unattributed_succeeded",
            "proposals_created",
            "proposals_decided",
            "proposals_applied",
            "proposals_checked",
            "proposals_verified",
            "items_delivered",
        ],
        "primaryKey": ["instance", "as_of", "window_days"],
    },
    "export_status": {
        "columns": ["instance", "captured_at", "table_name", "status", "rows", "last_success_at"],
        "primaryKey": ["instance", "table_name"],
    },
    "graph_size": {
        "columns": [
            "instance",
            "captured_at",
            "as_of",
            "nodes",
            "edges",
            "claims",
            "documents_with_claims",
            "graph_enabled",
            "ontology_models",
            "ontology_node_types",
            "ontology_edge_types",
            "ontology_fingerprint",
        ],
        "primaryKey": ["instance", "as_of"],
    },
    "graph_coverage": {
        "columns": [
            "instance",
            "captured_at",
            "as_of",
            "documents_total",
            "documents_extracted",
            "documents_with_claims",
            "units",
            "flagged_units",
            "rows",
            "rows_quoted",
            "rows_tied",
            "second_pass_documents",
        ],
        "primaryKey": ["instance", "as_of"],
    },
    "graph_onboarding": {
        "columns": [
            "instance",
            "captured_at",
            "as_of",
            "source_kind",
            "connection_created_at",
            "first_extraction_started_at",
            "first_extraction_completed_at",
            "first_node_at",
            "first_graph_read_at",
            "admin_changes_before_first_read",
        ],
        "primaryKey": ["instance", "as_of", "source_kind"],
    },
    "search_index": {
        "columns": [
            "instance",
            "captured_at",
            "as_of",
            "pgvector_installed",
            "postgres_major",
            "embedding_model",
            "embedding_dimension",
            "chunks_total_estimate",
            "chunks_embedded_estimate",
            "artifact_sections_embedded_percent",
        ],
        "primaryKey": ["instance", "as_of"],
    },
    "graph_reads_daily": {
        "columns": [
            "instance",
            "captured_at",
            "day",
            "action",
            "calls",
            "empty_calls",
            "results_p50",
            "results_p95",
            "distinct_users",
        ],
        "primaryKey": ["instance", "day", "action"],
    },
    "fast_path_daily": {
        "columns": [
            "instance",
            "captured_at",
            "day",
            "source",
            "language",
            "turns_scored",
            "turns_flagged",
            "conversations_scored",
            "conversations_flagged",
            "conversations_with_learning",
            "caught",
            "early_analyses",
            "early_analyses_with_learning",
            "cost_micro_usd",
            "median_seconds_to_analysis",
        ],
        "primaryKey": ["instance", "day", "source", "language"],
    },
    "change_events_daily": {
        "columns": ["instance", "captured_at", "day", "change_kind", "actor_class", "n", "distinct_actors"],
        "primaryKey": ["instance", "day", "change_kind", "actor_class"],
    },
    "change_events_recent": {
        "columns": [
            "instance",
            "captured_at",
            "id",
            "created_at",
            "change_kind",
            "action",
            "actor_class",
            "target_id",
        ],
        "primaryKey": ["instance", "id"],
    },
    "memory_impact_nodes": {
        "columns": [
            "instance",
            "captured_at",
            "as_of",
            "window_days",
            "node_level",
            "node_id",
            "attributed",
            "attributed_succeeded",
            "unattributed",
            "unattributed_succeeded",
        ],
        "primaryKey": ["instance", "as_of", "window_days", "node_level", "node_id"],
    },
    "agnes_event": {
        "columns": [
            "instance",
            "captured_at",
            "event_id",
            "occurred_at",
            "recorded_at",
            "crm_account_id",
            "person_id",
            "email_domain",
            "actor_kind",
            "section",
            "event",
            "client_kind",
            "client_name",
            "object_id",
            "agent_slug",
            "tool_name",
            "duration_ms",
            "ok",
            "error_type",
            "trigger",
            "attrs",
            "schema_version",
        ],
        "primaryKey": ["instance", "event_id"],
    },
}


class FakeStorage:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.import_status: dict[str, int] = {}
        self.after_import = None
        self.headers: list[httpx.Headers] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.headers.append(request.headers)
        path = request.url.path
        table = path.split("/")[4].rsplit(".", 1)[-1] if path.startswith("/v2/storage/tables/") else None
        if request.method == "GET" and table is not None and "/rows" not in path:
            self.calls.append(("describe", table, {}))
            spec = TABLES.get(table)
            return httpx.Response(200, json=spec) if spec else httpx.Response(404, json={"error": "missing"})
        if request.method == "DELETE" and table is not None:
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.calls.append(("delete", table, form))
            return httpx.Response(202, json={"id": 7})
        if request.method == "GET" and path == "/v2/storage/jobs/7":
            return httpx.Response(200, json={"status": "success"})
        if request.method == "POST" and path == "/write-table":
            raw = request.content
            table = re.search(rb'name="tableId"\r\n\r\n[^\r]*\.([a-z_]+)\r\n', raw).group(1).decode()
            self.calls.append(("import", table, {"csv": self._csv(raw), "host": request.url.host}))
            if self.after_import is not None:
                self.after_import()
            status = self.import_status.get(table, 200)
            if status != 200:
                return httpx.Response(status, json={"error": "refused"})
            return httpx.Response(200, json={"importedRowsCount": 1})
        return httpx.Response(404)

    @staticmethod
    def _csv(raw: bytes) -> list[list[str]]:
        body = raw.split(b"Content-Type: application/gzip\r\n\r\n", 1)[1].rsplit(b"\r\n--", 1)[0]
        import csv
        import io

        return list(csv.reader(io.StringIO(gzip.decompress(body).decode())))

    def of(self, kind: str, table: str) -> list[dict]:
        return [c[2] for c in self.calls if c[0] == kind and c[1] == table]

    def order(self, table: str) -> list[str]:
        return [c[0] for c in self.calls if c[1] == table]


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGNES_BOOTSTRAP_TOKEN", BOOTSTRAP)
    _reset_ephemeral_key_for_tests()
    reset_cache()
    storage = FakeStorage()
    monkeypatch.setattr(
        "src.ops_export.http._open",
        lambda url: (httpx.Client(transport=httpx.MockTransport(storage.handler)), url, {}, {}),
    )
    yield SimpleNamespace(
        c=seeded_app_both["client"],
        admin={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
        storage=storage,
    )
    reset_cache()
    _reset_ephemeral_key_for_tests()


def _body(**overrides) -> dict:
    return {
        "endpoint": ENDPOINT,
        "bucket": BUCKET,
        "instance_slug": "test-instance",
        "token": "tok-secret",
        **overrides,
    }


def _provision(env, **overrides):
    return env.c.post(PROVISION, json=_body(**overrides), headers={"X-Bootstrap-Token": BOOTSTRAP})


def test_provision_then_run_replaces_daily_window_and_upserts_snapshot(env):
    response = _provision(env)
    assert response.status_code == 200, response.text
    assert response.json()["enabled_by_provision"] is True

    today_before = datetime.now(UTC).date()
    result = _run_ops_export({"force": True, "trigger": "provision"})
    assert result["status"] == "ok"
    today_after = datetime.now(UTC).date()

    assert env.storage.order("actions_daily") == ["describe", "delete", "import"]
    delete = env.storage.of("delete", "actions_daily")[0]
    assert delete["whereFilters[0][column]"] == "instance" and delete["whereFilters[0][values][]"] == "test-instance"
    assert delete["whereFilters[1][column]"] == "day" and delete["whereFilters[1][operator]"] == "ge"
    first_days = {(day - timedelta(days=6)).isoformat() for day in (today_before, today_after)}
    assert delete["whereFilters[1][values][]"] in first_days
    header, *data = env.storage.of("import", "actions_daily")[0]["csv"]
    assert header == TABLES["actions_daily"]["columns"]
    row = dict(zip(header, data[0], strict=True))
    assert row["instance"] == "test-instance" and row["mcp_target"] == "n/a" and row["note"] == ""

    assert env.storage.order("users_summary") == ["describe", "import"]
    summary_header, summary = env.storage.of("import", "users_summary")[0]["csv"]
    assert dict(zip(summary_header, summary, strict=True))["as_of"] in {
        today_before.isoformat(),
        today_after.isoformat(),
    }
    assert env.storage.of("import", "users_summary")[0]["host"] == "import.stack.keboola.com"
    assert all(h["x-storageapi-token"] == "tok-secret" and "authorization" not in h for h in env.storage.headers)

    assert env.storage.order("memory_impact") == ["describe", "import"]
    impact_header, impact = env.storage.of("import", "memory_impact")[0]["csv"]
    impact_row = dict(zip(impact_header, impact, strict=True))
    assert impact_row["window_days"] == "30" and impact_row["basis"] == "all_conversations"
    assert impact_row["attributed_conversations"] == "0" and impact_row["items_delivered"] == "0"
    assert env.storage.order("memory_impact_nodes") == ["describe"]

    status = env.c.get(f"{ADMIN}/status", headers=env.admin).json()
    assert status["state"] == "ok" and status["tables"]["actions_daily"]["status"] == "ok"
    assert status["tables"]["llm_daily"]["status"] == "missing" and "tok-secret" not in json.dumps(status)

    assert _provision(env, bucket="in.c-ops-other").status_code == 200
    repointed = env.c.get(f"{ADMIN}/status", headers=env.admin).json()
    assert repointed["state"] == "pending" and repointed["bucket"] == "in.c-ops-other"
    assert repointed["last_success_at"] is None and repointed["last_attempt_at"] is None
    assert repointed["tables"] == {} and repointed["consecutive_failures"] == 0


RECENT_CALLS_TABLE = {
    "columns": [
        "instance",
        "captured_at",
        "id",
        "created_at",
        "workload",
        "purpose",
        "model",
        "status",
        "error_type",
        "latency_ms",
        "cost_usd",
        "input_tokens",
        "output_tokens",
        "trace_id",
        "span_id",
        "turn_id",
        "session_id",
        "job_id",
    ],
    "primaryKey": ["instance", "id"],
}


def test_recent_rows_follow_the_export_window_and_widen_with_days(env, monkeypatch):
    from src.observability.llm_context import LlmCallContext
    from src.observability.llm_record import build_record
    from src.repositories import llm_calls_repo

    def call(days_ago: int) -> dict:
        return build_record(
            kind="completion",
            context=LlmCallContext(user_id="admin1", workload="chat", purpose="chat_turn"),
            provider="anthropic",
            upstream="anthropic",
            model_requested="claude-sonnet-5",
            model_response=None,
            usage={"input_tokens": 1, "output_tokens": 1},
            latency_ms=1,
            status="ok",
            error_type=None,
            created_at=datetime.now(UTC) - timedelta(days=days_ago),
        ).to_row()

    from src.db_pg import get_engine

    monkeypatch.setitem(TABLES, "llm_calls_recent", RECENT_CALLS_TABLE)
    window_start = datetime.combine(datetime.now(UTC).date() - timedelta(days=6), time.min, tzinfo=UTC)
    edge = call(1)
    edge["created_at"] = window_start + timedelta(hours=1)
    llm_calls_repo().insert_batch([call(1), edge, call(20)])
    assert _provision(env).status_code == 200

    monkeypatch.setenv("PGTZ", "America/New_York")
    get_engine().dispose()
    try:
        assert runner.tick(force=True)["status"] == "ok"
    finally:
        monkeypatch.delenv("PGTZ")
        get_engine().dispose()
    assert len(env.storage.of("import", "llm_calls_recent")[0]["csv"]) - 1 == 2
    assert env.storage.of("delete", "llm_calls_recent") == []

    assert runner.tick(force=True, days=30)["status"] == "ok"
    assert len(env.storage.of("import", "llm_calls_recent")[1]["csv"]) - 1 == 3


@pytest.mark.parametrize(
    ("overrides", "headers", "expected"),
    [
        (
            {"endpoint": "https://connection.evilkeboola.com"},
            {"X-Bootstrap-Token": BOOTSTRAP},
            (422, "endpoint_refused"),
        ),
        ({"endpoint": f"http://{STACK_HOST}"}, {"X-Bootstrap-Token": BOOTSTRAP}, (422, "endpoint_refused")),
        ({}, {"X-Bootstrap-Token": "wrong"}, (403, "forbidden")),
        ({"project_id": "12a"}, {"X-Bootstrap-Token": BOOTSTRAP}, (422, "invalid_project_id")),
        ({"token": "kbc_pat_secret"}, {"X-Bootstrap-Token": BOOTSTRAP}, (422, "project_id_required")),
    ],
)
def test_provision_refuses_foreign_hosts_and_bad_bootstrap_tokens(env, overrides, headers, expected):
    response = env.c.post(PROVISION, json=_body(**overrides), headers=headers)
    assert (response.status_code, response.json()["detail"]["error"]) == expected
    assert env.storage.calls == []
    assert env.c.get(f"{ADMIN}/token", headers=env.admin).json() == {"has_value": False}


def test_a_personal_access_token_is_sent_as_bearer_with_the_project_id(env):
    assert _provision(env, token="kbc_pat_secret", project_id="1234").status_code == 200
    assert runner.tick(force=True)["status"] == "ok"
    assert env.storage.headers
    for headers in env.storage.headers:
        assert headers["authorization"] == "Bearer kbc_pat_secret"
        assert headers["x-kbc-projectid"] == "1234"
        assert "x-storageapi-token" not in headers


def test_clearing_the_token_is_an_opt_out_provisioning_never_overwrites(env):
    assert _provision(env).status_code == 200
    assert env.c.delete(f"{ADMIN}/token", headers=env.admin).status_code == 204

    again = _provision(env)
    assert again.status_code == 409 and again.json()["detail"]["error"] == "opted_out"
    assert runner.tick(force=True)["status"] == "disabled"
    status = env.c.get(f"{ADMIN}/status", headers=env.admin).json()
    assert status["enabled"] is False and status["token_set"] is False
    assert env.storage.calls == []


def test_a_failing_table_does_not_stop_the_others_and_keeps_its_watermark(env):
    _provision(env)
    assert runner.tick(force=True)["status"] == "ok"
    first = env.c.get(f"{ADMIN}/status", headers=env.admin).json()["tables"]["actions_daily"]["last_success_at"]

    env.storage.import_status["actions_daily"] = 400
    result = runner.tick(force=True)
    assert result["status"] == "failing" and result["tables_failed"] == 1 and result["tables_ok"] == 11

    status = env.c.get(f"{ADMIN}/status", headers=env.admin).json()
    assert status["state"] == "failing" and status["consecutive_failures"] == 1
    failed = status["tables"]["actions_daily"]
    assert (failed["status"], failed["step"], failed["http_status"]) == ("failed", "import", 400)
    assert failed["last_success_at"] == first
    assert status["tables"]["users_summary"]["status"] == "ok"
    assert status["tables"]["users_summary"]["last_success_at"] != first

    from src.ops_export.instance_tables import read_instance_table

    _, exported = read_instance_table("export_status", frozenset({"actions_daily", "users_summary", "export_status"}))
    by_table = {row["table_name"]: row for row in exported}
    assert by_table["actions_daily"]["status"] == "failed"
    assert by_table["users_summary"]["status"] == "ok" and by_table["users_summary"]["rows"] >= 0
    assert "export_status" not in by_table


def test_llm_routes_is_exported_only_with_routing_on_and_lists_tiers_and_ledger_routes(env, monkeypatch):
    from app import switches
    from src.observability.llm_context import LlmCallContext
    from src.observability.llm_record import build_record
    from src.ops_export import runner
    from src.ops_export.instance_tables import read_instance_table
    from src.repositories import llm_calls_repo

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "llm_model_routing" else real(name))
    assert "llm_routes" not in runner._tables({}, {"include_recent": True})[0]
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "llm_model_routing" else real(name))
    assert "llm_routes" in runner._tables({}, {"include_recent": True})[0]

    usage = {"input_tokens": 1000, "output_tokens": 100, "cache_read_tokens": 0, "cache_creation_tokens": 0}
    llm_calls_repo().insert_batch(
        [
            build_record(
                kind="completion",
                context=LlmCallContext(workload="session_analysis", purpose="facets"),
                provider="anthropic",
                upstream="anthropic",
                model_requested="claude-haiku-5-5",
                model_response="claude-haiku-5-5",
                usage=usage,
                latency_ms=10,
                status="ok",
                created_at=datetime.now(UTC) - timedelta(days=1),
            ).to_row()
        ]
    )
    columns, exported = read_instance_table("llm_routes")
    assert {c["name"] for c in columns} >= {"route_kind", "workload", "purpose", "model", "source", "enabled"}
    tiers = {r["workload"]: r for r in exported if r["route_kind"] == "tier"}
    assert set(tiers) == {"light", "standard", "heavy"} and all(t["model"] for t in tiers.values())
    route = next(r for r in exported if r["route_kind"] == "route" and r["workload"] == "session_analysis")
    assert route["purpose"] == "facets" and route["enabled"] is True and route["model"] and route["source"]


def test_instance_chat_is_one_snapshot_row_of_engine_and_cap_settings(env):
    from src.ops_export.instance_tables import read_instance_table

    _, exported = read_instance_table("instance_chat")

    assert len(exported) == 1
    row = exported[0]
    assert row["harness"] == "claude-code" and row["copilot_enabled"] is False
    assert isinstance(row["daily_spend_cap_usd"], float) and isinstance(row["rate_messages_per_hour"], int)


SWITCHES_TABLE = {
    "columns": ["instance", "captured_at", "as_of", "switch_name", "value", "default_value", "source"],
    "primaryKey": ["instance", "as_of", "switch_name"],
}


def test_instance_switches_uploads_one_row_per_switch_with_its_value_and_source(env, monkeypatch):
    from app.instance_config import FEATURE_FLAGS
    from app.instance_overlay import overlay_path, write_overlay_sections

    monkeypatch.setitem(TABLES, "instance_switches", SWITCHES_TABLE)
    write_overlay_sections(overlay_path(), {"features": {"google_group_source": True}})
    assert _provision(env).status_code == 200

    started = datetime.now(UTC).date()
    assert runner.tick(force=True)["status"] == "ok"
    finished = datetime.now(UTC).date()

    header, *lines = env.storage.of("import", "instance_switches")[-1]["csv"]
    assert header == SWITCHES_TABLE["columns"]
    rows = [dict(zip(header, line, strict=True)) for line in lines]
    by_name = {row["switch_name"]: row for row in rows}
    assert len(by_name) == len(rows)
    assert set(by_name) == {flag.name for flag in FEATURE_FLAGS}
    row = by_name["google_group_source"]
    assert (row["value"], row["default_value"], row["source"]) == ("true", "false", "overlay")
    assert row["instance"] and row["captured_at"] and row["as_of"] in {started.isoformat(), finished.isoformat()}
    assert {r["source"] for r in rows} <= {"overlay", "yaml", "env", "default", "preset"}
    assert "invalid" not in {r["value"] for r in rows}


def test_graph_size_is_one_row_of_totals_and_says_whether_the_graph_is_on(env, monkeypatch):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.ops_export.instance_tables import read_instance_table

    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM graph_collection_stats"))
        conn.execute(
            sa.text(
                "INSERT INTO graph_collection_stats (corpus_id, nodes_count, claims_count, edges_count, "
                "documents_with_claims) VALUES ('c1', 10, 30, 20, 4), ('c2', 1, 2, 3, 1)"
            )
        )

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "0")
    _, off = read_instance_table("graph_size")
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    _, on = read_instance_table("graph_size")

    no_ontology = {"ontology_models": 0, "ontology_node_types": 0, "ontology_edge_types": 0, "ontology_fingerprint": ""}
    assert off == [
        {"nodes": 0, "edges": 0, "claims": 0, "documents_with_claims": 0, "graph_enabled": False, **no_ontology}
    ]
    assert on == [
        {"nodes": 11, "edges": 23, "claims": 32, "documents_with_claims": 5, "graph_enabled": True, **no_ontology}
    ]


def test_graph_size_reads_the_claims_until_the_statistics_are_rebuilt(env, monkeypatch):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.ops_export.instance_tables import read_instance_table

    claims = (
        "INSERT INTO claims (id, fact_id, edge_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash) VALUES "
        "('k1', 'n1', NULL, 'f1', 'c1', 'x', 'q1', 'h1'), ('k2', 'n1', NULL, 'f2', 'c1', 'x', 'q2', 'h2'), "
        "('k3', NULL, 'e1', 'f2', 'c1', 'x', 'q3', 'h3')"
    )
    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM graph_collection_stats"))
        conn.execute(sa.text("SET LOCAL session_replication_role = replica"))
        conn.execute(sa.text("DELETE FROM claims"))
        conn.execute(sa.text(claims))
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    try:
        _, exported = read_instance_table("graph_size")
    finally:
        with get_engine().begin() as conn:
            conn.execute(sa.text("SET LOCAL session_replication_role = replica"))
            conn.execute(sa.text("DELETE FROM claims"))

    assert [{k: v for k, v in row.items() if not k.startswith("ontology_")} for row in exported] == [
        {"nodes": 1, "edges": 1, "claims": 3, "documents_with_claims": 2, "graph_enabled": True}
    ]


def test_graph_coverage_counts_each_document_once_by_its_latest_record_and_names_nothing(env, monkeypatch):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.ops_export.instance_tables import read_instance_table

    coverage = (
        "INSERT INTO extraction_coverage (id, connection_id, file_id, content_sha256, job_id, units, rows, "
        "rows_quoted, rows_tied, flagged_units, second_pass, created_at) VALUES "
        "('v1', 'k', 'f1', 'a', 'j1', 5, 10, 4, 3, 1, NULL, now() - interval '2 days'), "
        "('v2', 'k', 'f1', 'b', 'j2', 7, 20, 8, 6, 2, '{\"status\": \"done\", \"calls\": 3}'::jsonb, now()), "
        "('v3', 'k', 'f2', 'c', 'j1', 2, 0, 0, 0, 0, '{\"status\": \"not_needed\", \"calls\": 0}'::jsonb, now()), "
        "('v4', 'k', 'f4', 'd', 'j1', 100, 100, 100, 100, 100, '{\"status\": \"done\", \"calls\": 5}'::jsonb, now())"
    )
    with get_engine().begin() as conn:
        conn.execute(sa.text("SET LOCAL session_replication_role = replica"))
        for table in ("extraction_coverage", "corpus_file_sources", "corpus_files", "graph_collection_stats"):
            conn.execute(sa.text(f"DELETE FROM {table}"))
        for file_id, status, anchored in (
            ("f1", "indexed", True),
            ("f2", "indexed", True),
            ("f3", "indexed", False),
            ("f4", "failed", True),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_files (id, corpus_id, filename, sha256, file_type, processing_status) "
                    "VALUES (:id, 'c1', :id, 'x', 'txt', :status)"
                ),
                {"id": file_id, "status": status},
            )
            if anchored:
                conn.execute(
                    sa.text(
                        "INSERT INTO corpus_file_sources (corpus_file_id, corpus_id, source_stable_id, source_doc_id) "
                        "VALUES (:id, 'c1', :doc, :doc)"
                    ),
                    {"id": file_id, "doc": f"doc-{file_id}"},
                )
        conn.execute(sa.text(coverage))
        conn.execute(
            sa.text(
                "INSERT INTO graph_collection_stats (corpus_id, nodes_count, claims_count, edges_count, "
                "documents_with_claims) VALUES ('c1', 1, 1, 1, 2)"
            )
        )

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "0")
    _, off = read_instance_table("graph_coverage")
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    columns, [on] = read_instance_table("graph_coverage")

    assert on == {
        "documents_total": 2,
        "documents_extracted": 2,
        "documents_with_claims": 2,
        "units": 9,
        "flagged_units": 2,
        "rows": 20,
        "rows_quoted": 8,
        "rows_tied": 6,
        "second_pass_documents": 1,
    }
    assert off[0]["documents_with_claims"] == 0 and off[0]["documents_extracted"] == 2
    assert {column["name"] for column in columns if column["type"] != "integer"} == set()


def test_graph_onboarding_dates_each_step_of_a_source_kind_and_counts_admin_changes_before_the_first_read(env):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.ops_export.instance_tables import read_instance_table
    from src.repositories import users_repo

    users_repo().create(id="u1", email="u1@test.com", name="U1")
    users_repo().create_service_account(id="svc1", email="svc1@service.local", name="Svc")

    def day(n):
        return datetime(2026, 1, n, 12, tzinfo=UTC)

    connections = [
        ("k1", "one", "sharepoint", '{"scopes": [{"collection_id": "col1", "source_scope_id": "s"}]}', day(3)),
        ("k2", "two", "sharepoint", "not json", day(5)),
        ("k3", "three", "bigquery", "{}", day(8)),
    ]
    runs = [
        ("r1", "k1", "failed", day(3), day(3)),
        ("r2", "k1", "done", day(4), day(5)),
        ("r3", "k1", "done", day(9), day(9)),
        ("r4", "k1", "done", day(4), day(4) + timedelta(hours=1)),
    ]
    audit = [
        ("a1", "u1", "instance_config.update", "success", day(2)),
        ("a2", "u1", "instance_config.update", "success", day(4)),
        ("a3", "svc1", "instance_config.update", "success", day(4)),
        ("a4", "u1", "chat.tool_call", "success", day(4)),
        ("a5", "u1", "instance_config.update", "error", day(4)),
        ("a9", "u1", "graph.ingest", "success", day(5)),
        ("a6", "u1", "graph.search", "success", day(7)),
        ("a7", "u1", "instance_config.update", "success", day(9)),
        ("a8", "u1", "graph.edges", "success", day(10)),
    ]
    with get_engine().begin() as conn:
        conn.execute(sa.text("SET LOCAL session_replication_role = replica"))
        for table in ("extraction_runs", "claims", "source_connections", "audit_log"):
            conn.execute(sa.text(f"DELETE FROM {table}"))
        for cid, name, kind, config, created in connections:
            conn.execute(
                sa.text(
                    "INSERT INTO source_connections (id, name, source_type, config, created_at) "
                    "VALUES (:id, :name, :kind, :config, :created)"
                ),
                {"id": cid, "name": name, "kind": kind, "config": config, "created": created},
            )
        for rid, cid, status, started, finished in runs:
            conn.execute(
                sa.text(
                    "INSERT INTO extraction_runs (id, connection_id, status, started_at, finished_at, parent_run_id) "
                    "VALUES (:id, :cid, :status, :started, :finished, :parent)"
                ),
                {
                    "id": rid,
                    "cid": cid,
                    "status": status,
                    "started": started,
                    "finished": finished,
                    "parent": "r2" if rid == "r4" else None,
                },
            )
        for cid, corpus, created in (
            ("q1", "col1", day(6)),
            ("q2", "col1", day(8)),
            ("q3", "other", day(4)),
            ("q4", "col1", day(2)),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO claims (id, fact_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash, "
                    "created_at) VALUES (:id, 'n1', 'f1', :corpus, 'x', 'q', :id, :created)"
                ),
                {"id": cid, "corpus": corpus, "created": created},
            )
        for event_id, user_id, action, result, moment in audit:
            conn.execute(
                sa.text(
                    "INSERT INTO audit_log (id, user_id, action, result, timestamp) "
                    "VALUES (:id, :user_id, :action, :result, :moment)"
                ),
                {"id": event_id, "user_id": user_id, "action": action, "result": result, "moment": moment},
            )

    from src.audit_events import CATALOG
    from src.ops_export.instance_tables import GRAPH_READ_ACTIONS

    assert {CATALOG[action].category for action in GRAPH_READ_ACTIONS} == {"read"}

    columns, rows = read_instance_table("graph_onboarding")

    assert [column["name"] for column in columns] == [
        "source_kind",
        "connection_created_at",
        "first_extraction_started_at",
        "first_extraction_completed_at",
        "first_node_at",
        "first_graph_read_at",
        "admin_changes_before_first_read",
    ]
    assert {row["source_kind"]: row for row in rows} == {
        "bigquery": {
            "source_kind": "bigquery",
            "connection_created_at": day(8),
            "first_extraction_started_at": None,
            "first_extraction_completed_at": None,
            "first_node_at": None,
            "first_graph_read_at": day(10),
            "admin_changes_before_first_read": 1,
        },
        "sharepoint": {
            "source_kind": "sharepoint",
            "connection_created_at": day(3),
            "first_extraction_started_at": day(4),
            "first_extraction_completed_at": day(5),
            "first_node_at": day(6),
            "first_graph_read_at": day(7),
            "admin_changes_before_first_read": 1,
        },
    }


def test_the_extraction_runs_export_counts_pruned_runs_through_the_daily_summary(env):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import extraction_runs_repo

    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM extraction_run_days"))
        conn.execute(sa.text("DELETE FROM extraction_runs"))
        for index, age in enumerate((60, 60, 59, 58, 2)):
            conn.execute(
                sa.text(
                    "INSERT INTO extraction_runs (id, connection_id, status, phase, started_at) "
                    "VALUES (:id, 'c1', :status, 'ingest', now() - make_interval(days => :age))"
                ),
                {"id": f"r{index}", "status": "failed" if index == 1 else "done", "age": age},
            )

    def exported():
        with engine.connect() as conn:
            return conn.execute(sa.text("SELECT COALESCE(SUM(runs), 0) FROM ops_extraction_runs_daily")).scalar()

    before = exported()
    pruned = extraction_runs_repo().prune_history_batch(
        "c1", before=datetime.now(UTC) - timedelta(days=30), keep=[], limit=100
    )
    with engine.connect() as conn:
        detail = conn.execute(sa.text("SELECT count(*) FROM extraction_runs")).scalar()

    assert (before, pruned, detail, exported()) == (5, 4, 1, 5)


_ONTOLOGY_DOCUMENT = {
    "version": "0.1.0",
    "semantic_model": [
        {
            "name": "Contoso ontology",
            "datasets": [
                {"name": "engagement", "source": "ontology_node_type:engagement", "fields": [{"name": "name"}]},
                {"name": "client", "source": "ontology_node_type:client", "fields": [{"name": "name"}]},
            ],
            "relationships": [
                {
                    "name": "for_client",
                    "from": "engagement",
                    "to": "client",
                    "ai_context": {"instructions": "Use the primary client"},
                }
            ],
        }
    ],
}


def test_graph_size_counts_the_ontology_without_naming_it(env, monkeypatch):
    import json
    import re

    from src.ops_export.instance_tables import read_instance_table
    from src.repositories import semantic_model_repo

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    semantic_model_repo().upsert(
        id="sm_ontology_export",
        slug="contoso-ontology",
        name="Contoso ontology",
        description="ontology",
        document=json.dumps(_ONTOLOGY_DOCUMENT),
        document_json=_ONTOLOGY_DOCUMENT,
        spec_version="0.1.0",
        content_hash="hash1",
        source="upload",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )
    try:
        columns, [row] = read_instance_table("graph_size")
    finally:
        semantic_model_repo().delete("sm_ontology_export")

    assert (row["ontology_models"], row["ontology_node_types"], row["ontology_edge_types"]) == (1, 2, 1)
    assert re.fullmatch(r"[0-9a-f]{16}", row["ontology_fingerprint"])
    assert {c["name"] for c in columns if c["name"].startswith("ontology_")} == {
        "ontology_models",
        "ontology_node_types",
        "ontology_edge_types",
        "ontology_fingerprint",
    }
    assert "Contoso" not in json.dumps(row) and "engagement" not in json.dumps(row)


@pytest.mark.parametrize("sampled", [False, True], ids=["exact_count", "page_sample"])
def test_search_index_reports_the_embedded_share_of_chunks_and_the_vector_extension(env, monkeypatch, sampled):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.ops_export.instance_tables import read_instance_table

    chunks = (
        "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text, embedding) VALUES "
        "('sx1', 'sxc', 'sxf', 0, 'a', array_fill(0.1::real, ARRAY[384])), "
        "('sx2', 'sxc', 'sxf', 1, 'b', array_fill(0.2::real, ARRAY[384])), "
        "('sx3', 'sxc', 'sxf', 2, 'c', array_fill(0.3::real, ARRAY[384])), ('sx4', 'sxc', 'sxf', 3, 'd', NULL), "
        "('sx5', 'sxc', 'sxf', 4, 'e', ARRAY[0.1]::real[])"
    )
    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM corpus_chunks"))
        conn.execute(sa.text(chunks))
        conn.execute(sa.text("ANALYZE corpus_chunks"))
    if sampled:
        monkeypatch.setattr("src.repositories.ops_export_pg._SEARCH_INDEX_SAMPLE_ROWS", 2)
        monkeypatch.setattr("src.repositories.ops_export_pg._SEARCH_INDEX_MIN_SAMPLE_PERCENT", 100)

    _, (row,) = read_instance_table("search_index")

    with get_engine().connect() as conn:
        installed = bool(conn.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first())
    assert row["pgvector_installed"] is installed and row["postgres_major"] >= 14
    assert row["chunks_total_estimate"] == 5 and row["chunks_embedded_estimate"] == 3
    assert row["artifact_sections_embedded_percent"] == 0


def test_search_index_of_an_empty_instance_is_all_zero(env):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.ops_export.instance_tables import read_instance_table

    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM corpus_chunks"))
    _, (row,) = read_instance_table("search_index")

    assert row["chunks_total_estimate"] == 0 and row["chunks_embedded_estimate"] == 0


def test_graph_reads_daily_counts_empty_searches_and_skips_calls_without_a_result_count(env):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.ops_export.instance_tables import read_instance_table
    from src.repositories import users_repo

    users_repo().create(id="u1", email="u1@test.com", name="U1")
    users_repo().create(id="u2", email="u2@test.com", name="U2")
    users_repo().create(id="u3", email="u3@test.com", name="U3")
    users_repo().create_service_account(id="svc1", email="svc1@service.local", name="Svc")
    searches = [
        ("g7", "svc1", "success", '{"result_count": 3}'),
        ("g1", "u1", None, '{"result_count": 0}'),
        ("g2", "u1", "success", '{"result_count": 0}'),
        ("g3", "u2", "success", '{"result_count": 5}'),
        ("g4", "u3", None, '{"result_count": 12}'),
        ("g5", "u3", "success", '{"limit": 10}'),
        ("g6", "u3", "error", '{"result_count": 7}'),
    ]
    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM audit_log"))
        for event_id, user_id, result, params in searches:
            conn.execute(
                sa.text(
                    "INSERT INTO audit_log (id, user_id, action, result, params) "
                    "VALUES (:id, :user_id, 'graph.search', :result, CAST(:params AS jsonb))"
                ),
                {"id": event_id, "user_id": user_id, "result": result, "params": params},
            )

    _, exported = read_instance_table("graph_reads_daily")

    assert len(exported) == 1
    row = exported[0]
    assert (row["action"], row["calls"], row["empty_calls"], row["distinct_users"]) == ("graph.search", 5, 2, 3)
    assert (row["results_p50"], row["results_p95"]) == (3, 12)


def test_every_change_event_action_is_a_cataloged_audit_action():
    from src.audit_events import CATALOG, DYNAMIC_ACTION_PREFIXES
    from src.ops_export.change_events import CHANGE_KINDS

    unknown = [a for a in CHANGE_KINDS if a not in CATALOG and not a.startswith(DYNAMIC_ACTION_PREFIXES)]
    assert unknown == []


def test_change_events_split_actors_and_link_proposal_decisions(env, monkeypatch):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.ops_export import change_events
    from src.repositories import users_repo

    users_repo().create(id="ext1", email="ext@elsewhere.example", name="Ext")
    users_repo().create_service_account(id="svc1", email="svc1@service.local", name="Svc")
    monkeypatch.setattr("app.instance_config.get_allowed_domains", lambda: ["test.com"])
    events = [
        ("a1", "analyst1", "instance_config.update", None, "success"),
        ("a2", "ext1", "memory.proposal_decide", "improvement_proposal:prop-1", "success"),
        ("a3", None, "corporate_memory.reject", None, "success"),
        ("a4", "analyst1", "instance_config.update", None, "error"),
        ("a5", "analyst1", "chat.tool_call", None, "success"),
        ("a6", "ghost", "instance_config.update", None, "success"),
        ("a7", "svc1", "agent.update", None, "success"),
        ("bad id", "analyst1", "agent.create", None, "success"),
    ]
    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM audit_log"))
        for event_id, user_id, action, resource, result in events:
            conn.execute(
                sa.text(
                    "INSERT INTO audit_log (id, user_id, action, resource, result) "
                    "VALUES (:id, :user_id, :action, :resource, :result)"
                ),
                {"id": event_id, "user_id": user_id, "action": action, "resource": resource, "result": result},
            )

    daily = change_events.read_rows("change_events_daily")
    recent = change_events.read_rows("change_events_recent")

    assert {(r["change_kind"], r["actor_class"], r["n"], r["distinct_actors"]) for r in daily} == {
        ("configuration", "own", 1, 1),
        ("configuration", "unknown", 1, 0),
        ("memory_review", "outside", 1, 1),
        ("memory_review", "service", 1, 0),
        ("agent", "service", 1, 0),
        ("agent", "own", 1, 1),
    }
    assert {r["id"]: (r["actor_class"], r["target_id"]) for r in recent} == {
        "a1": ("own", None),
        "a2": ("outside", "prop-1"),
        "a3": ("service", None),
        "a6": ("unknown", None),
        "a7": ("service", None),
    }


def test_the_destination_is_fixed_once_provisioned(env):
    from src.repositories import ops_export_repo

    assert _provision(env).status_code == 200
    assert runner.tick(force=True)["status"] == "ok"
    calls_before = len(env.storage.calls)

    refused = env.c.post(
        "/api/admin/server-config",
        json={"sections": {"ops_export": {"instance_slug": "another-instance"}}},
        headers=env.admin,
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"] == "ops_export_destination_locked"
    assert env.c.post(f"{ADMIN}/setup", json=_body(), headers=env.admin).json()["detail"]["error"] == (
        "already_provisioned"
    )

    from app.api.admin import _load_raw_overlay, _overlay_write_lock, _write_overlay_sections
    from app.secrets import _state_dir

    with _overlay_write_lock:
        _write_overlay_sections(_state_dir() / "instance.yaml", {"ops_export": {"instance_slug": "another-instance"}})
    reset_cache()
    assert _load_raw_overlay()["ops_export"]["instance_slug"] == "another-instance"
    result = runner.tick(force=True)
    assert result["status"] == "failing" and result["reason"] == "slug_mismatch"
    assert len(env.storage.calls) == calls_before
    assert ops_export_repo().state()["provisioned_slug"] == "test-instance"


def test_a_second_run_is_refused_while_a_claim_is_held(env):
    from src.repositories import ops_export_repo

    assert _provision(env).status_code == 200
    repo = ops_export_repo()
    assert repo.claim_run("another-runner", now=datetime.now(UTC), ttl_s=600)
    assert runner.tick(force=True)["status"] == "running"
    assert env.storage.calls == []
    repo.release_run("another-runner")
    assert runner.tick(force=True)["status"] == "ok"


def test_withdrawing_consent_mid_run_stops_the_export(env):
    assert _provision(env).status_code == 200
    env.storage.after_import = lambda: env.c.delete(f"{ADMIN}/token", headers=env.admin)
    result = runner.tick(force=True)
    assert result == {"status": "disabled", "reason": "switch_off"}
    assert env.storage.order("actions_daily") == ["describe", "delete", "import"]
    assert [c[0] for c in env.storage.calls].count("describe") == 1


def _record_message(source_id: str) -> None:
    from src.product_events import emit

    emit.record(
        "chat.message_sent",
        actor="ana@example.com",
        source_ref=("chat_message", source_id),
        attrs={"chat_surface": "web", "chars": 12},
    )


def test_product_events_ride_the_export_and_leave_the_outbox_once_imported(env):
    from src.product_events import emit, sink
    from src.repositories import product_events_repo

    assert _provision(env, product_events=True).json()["product_events_enabled_by_provision"] is True
    _record_message("m1")
    pending = product_events_repo()
    assert sink.delivery_status(pending.state(), pending.backlog(), 300, datetime.now(UTC)) == ("ok", None)

    assert _run_ops_export({"force": True, "trigger": "provision"})["status"] == "ok"

    header, *data = env.storage.of("import", "agnes_event")[0]["csv"]
    row = dict(zip(header, data[0], strict=True))
    assert row["instance"] == "test-instance" and row["event"] == "chat.message_sent"
    assert row["person_id"] == emit.person_id_for("ana@example.com") and row["email_domain"] == "example.com"
    assert json.loads(row["attrs"]) == {"chars": 12, "chat_surface": "web"}
    assert product_events_repo().backlog()["count"] == 0

    assert _run_ops_export({"force": True, "trigger": "scheduler"})["status"] == "ok"
    assert len(env.storage.of("import", "agnes_event")) == 1


def test_product_events_carry_no_person_when_include_person_is_off(env):
    from app.instance_overlay import overlay_path, write_overlay_sections

    _provision(env, product_events=True)
    write_overlay_sections(overlay_path(), {"product_events": {"include_person": False}})
    reset_cache()
    _record_message("m2")

    _run_ops_export({"force": True, "trigger": "provision"})

    header, *data = env.storage.of("import", "agnes_event")[0]["csv"]
    row = dict(zip(header, data[0], strict=True))
    assert row["person_id"] == "" and row["email_domain"] == "" and row["event"] == "chat.message_sent"


def test_product_events_stay_in_the_outbox_while_the_destination_table_is_missing(env, monkeypatch):
    from src.repositories import product_events_repo

    monkeypatch.delitem(TABLES, "agnes_event")
    _provision(env, product_events=True)
    _record_message("m3")

    _run_ops_export({"force": True, "trigger": "provision"})

    assert env.storage.of("import", "agnes_event") == []
    assert product_events_repo().backlog()["count"] == 1
    assert env.c.get(f"{ADMIN}/status", headers=env.admin).json()["tables"]["agnes_event"]["status"] == "missing"


@pytest.mark.parametrize(
    ("section", "patch"),
    [
        ("product_events", {"endpoint": "https://receiver.example.com/events"}),
        ("product_events", {"enabled": False}),
        ("ops_export", {"include_product_events": False}),
    ],
    ids=["endpoint", "switch_off", "explicit_off"],
)
def test_product_events_stay_out_of_the_export_with_a_receiver_while_off_or_explicitly_excluded(env, section, patch):
    from app.instance_overlay import overlay_path, write_overlay_sections
    from src.repositories import product_events_repo

    _provision(env, product_events=True)
    _record_message("m4")
    write_overlay_sections(overlay_path(), {section: patch})
    reset_cache()

    _run_ops_export({"force": True, "trigger": "provision"})

    assert env.storage.order("agnes_event") == []
    assert product_events_repo().backlog()["count"] == 1


def test_product_events_are_not_provisioned_unless_asked_and_never_over_an_explicit_choice(env):
    from app.instance_config import get_value
    from app.instance_overlay import overlay_path, write_overlay_sections

    assert _provision(env).json()["product_events_enabled_by_provision"] is False
    write_overlay_sections(overlay_path(), {"product_events": {"enabled": False}})
    reset_cache()
    assert _provision(env, product_events=True).json()["product_events_enabled_by_provision"] is False
    assert get_value("product_events", "enabled", default=None) is False
