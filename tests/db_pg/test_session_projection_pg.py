from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from tests.session_telemetry_fixtures import batches

pytestmark = pytest.mark.integration

PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}
SERVICE = {"id": "svc1", "email": "svc@test.com", "kind": "service"}


@pytest.fixture
def pg_factories(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import use_pg, users_repo

    assert use_pg()
    users_repo().create("u-anna", "anna@example.com", "Anna")
    users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    yield pg_engine_with_schema
    db_pg.dispose()


def _ids(engine) -> set[str]:
    with engine.connect() as conn:
        return set(conn.execute(sa.text("select id from client_sessions")).scalars())


def _ingest(engine, name: str, user: dict) -> str:
    before = _ids(engine)
    for signal, body in batches(name):
        ingest(signal, body, token_user=user, token_id="tok")
    (sid,) = _ids(engine) - before
    return sid


def _all(engine, sql: str, **params) -> list:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql), params)]


def test_a_telemetry_session_appears_once_with_its_subagent_tokens(pg_factories):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool", PERSON)
    session = client_sessions_repo().get(sid)
    result = project_session(sid)
    sf = f"telemetry/{session['client_session_id']}.jsonl"
    assert result["session_file"] == sf and result["skipped"] is None
    stored = client_sessions_repo().events(sid)
    expected = sum(r["input_tokens"] or 0 for r in stored if r["kind"] == "usage")
    [(username, user_id, origin, tokens)] = _all(
        pg_factories, "select username, user_id, origin, input_tokens from usage_session_summary"
    )
    assert (username, user_id, origin, tokens) == ("anna@example.com", "u-anna", "telemetry", expected)
    turns = _all(
        pg_factories, "select agent, surface, user_id, input_tokens from usage_turns where session_file = :sf", sf=sf
    )
    assert {t[0] for t in turns} == {None, "general-purpose"}
    assert {t[1] for t in turns} == {"claude_code"} and {t[2] for t in turns} == {"u-anna"}
    assert sum(t[3] for t in turns) == expected
    assert (
        _all(
            pg_factories,
            "select count(*) from usage_events where session_file = :sf and username = 'anna@example.com'",
            sf=sf,
        )[0][0]
        > 0
    )
    assert client_sessions_repo().get(sid)["legacy_key"] == sf


def test_projection_is_idempotent_and_skips_an_unchanged_session(pg_factories):
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    project_session(sid)
    count_sql = (
        "select (select count(*) from usage_turns), (select count(*) from usage_events), "
        "(select count(*) from usage_session_summary)"
    )
    counts = _all(pg_factories, count_sql)
    assert project_session(sid)["skipped"] == "up_to_date"
    assert _all(pg_factories, count_sql) == counts


def test_a_re_projection_leaves_no_row_the_session_no_longer_produces(pg_factories):
    from src.repositories import usage_repo, usage_turns_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    sf = project_session(sid)["session_file"]
    usage_turns_repo().insert_batch([{"session_file": sf, "turn_uuid": "stale", "surface": "claude_code"}])
    usage_repo().upsert_events(
        [
            {
                "id": "stale-event",
                "session_id": "x",
                "session_file": sf,
                "username": "a@x",
                "event_type": "tool_use",
                "source": "builtin",
                "occurred_at": "2026-10-01T00:00:00+00:00",
            }
        ],
        processor_version=13,
    )
    with pg_factories.begin() as conn:
        conn.execute(sa.text("update client_sessions set revision = revision + 1 where id = :id"), {"id": sid})
    assert project_session(sid)["skipped"] is None
    assert _all(pg_factories, "select count(*) from usage_turns where turn_uuid = 'stale'") == [(0,)]
    assert _all(pg_factories, "select count(*) from usage_events where id = 'stale-event'") == [(0,)]


def test_an_unassigned_session_is_listed_without_a_user_and_moves_on_assignment(pg_factories):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "codex_basic", SERVICE)
    sf = project_session(sid)["session_file"]
    assert _all(pg_factories, "select username, user_id, origin from usage_session_summary") == [
        (None, None, "telemetry")
    ]
    assert _all(pg_factories, "select count(*) from usage_events") == [(0,)]
    counts_sql = "select tool_calls, tool_errors, distinct_tools from usage_session_summary"
    unassigned_counts = _all(pg_factories, counts_sql)
    assert unassigned_counts[0][0] > 0
    assert {r[0] for r in _all(pg_factories, "select user_id from usage_turns")} == {None}
    assert {r[0] for r in _all(pg_factories, "select surface from usage_turns")} == {"codex"}
    identity = client_sessions_repo().get(sid)["identity_id"]
    assert client_sessions_repo().assign_identity_sessions(identity, "u-anna", "u-admin") == [sid]
    project_session(sid)
    assert _all(pg_factories, "select username, user_id from usage_session_summary") == [("anna@example.com", "u-anna")]
    assert _all(pg_factories, counts_sql) == unassigned_counts
    assert {r[0] for r in _all(pg_factories, "select user_id from usage_turns where session_file = :sf", sf=sf)} == {
        "u-anna"
    }
    assert _all(pg_factories, "select count(*) from usage_events where username = 'anna@example.com'")[0][0] > 0


def _jobs(engine) -> list[tuple[str, str]]:
    rows = _all(
        engine, "select status, payload_json from jobs where kind = 'client-session-projection' order by status"
    )
    return [(status, json.loads(payload)["session_id"]) for status, payload in rows]


def test_telemetry_arriving_while_a_projection_runs_queues_another(pg_factories):
    from app.worker.kinds_client_session_projection import enqueue_projection

    assert enqueue_projection("s-1") is True
    assert enqueue_projection("s-1") is False
    with pg_factories.begin() as conn:
        conn.execute(sa.text("update jobs set status = 'running' where kind = 'client-session-projection'"))
    assert enqueue_projection("s-1") is True
    assert enqueue_projection("s-2") is True
    assert sorted(_jobs(pg_factories)) == [("queued", "s-1"), ("queued", "s-2"), ("running", "s-1")]


def test_a_revision_that_moves_during_the_build_is_projected_before_the_job_ends(pg_factories, monkeypatch):
    from src.repositories import client_sessions_repo
    from src.session_telemetry import projection

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    real, calls = projection.build_projection, []

    def moving(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            with pg_factories.begin() as conn:
                conn.execute(sa.text("update client_sessions set revision = revision + 1 where id = :id"), {"id": sid})
        return real(*args, **kwargs)

    monkeypatch.setattr(projection, "build_projection", moving)
    assert projection.project_session(sid)["skipped"] is None and len(calls) == 2
    session = client_sessions_repo().get(sid)
    assert session["projected_revision"] == session["revision"]


def test_a_session_deleted_during_projection_leaves_no_rows(pg_factories, monkeypatch):
    from src.repositories import client_sessions_repo
    from src.session_telemetry import projection

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    real = projection.build_projection

    def deleting(*args, **kwargs):
        client_sessions_repo().purge_owner("u-anna")
        return real(*args, **kwargs)

    monkeypatch.setattr(projection, "build_projection", deleting)
    assert projection.project_session(sid) == {"skipped": "session_gone"}
    assert _all(
        pg_factories,
        "select (select count(*) from usage_session_summary), (select count(*) from usage_turns), "
        "(select count(*) from usage_events)",
    ) == [(0, 0, 0)]


def test_the_handler_skips_cleanly(pg_factories):
    from app.worker.kinds_client_session_projection import run_client_session_projection

    assert run_client_session_projection({}) == {"skipped": "no_session_id"}
    assert run_client_session_projection({"session_id": "gone"}) == {"skipped": "session_gone"}


def test_a_usage_reprocess_requeues_the_telemetry_session(pg_factories):
    from app.api.admin_usage import _requeue_projections
    from src.repositories import client_sessions_repo, usage_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    project_session(sid)
    usage_repo().reset_all(clear_processors=["usage"])
    assert _all(pg_factories, "select count(*) from usage_session_summary") == [(0,)]
    assert _requeue_projections() == {"projections_requeued": 1, "projections_failed": 0}
    assert client_sessions_repo().get(sid)["projected_revision"] is None
    assert _jobs(pg_factories) == [("queued", sid)]
    assert project_session(sid)["skipped"] is None
    assert _all(pg_factories, "select count(*) from usage_session_summary") == [(1,)]


def test_a_failed_enqueue_is_counted_and_a_second_reprocess_repairs_it(pg_factories, monkeypatch):
    from app.api.admin_usage import _requeue_projections
    from app.worker import kinds_client_session_projection as module
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    project_session(sid)
    real = module.enqueue_projection

    def flaky(session_id):
        raise RuntimeError("queue down")

    monkeypatch.setattr(module, "enqueue_projection", flaky)
    assert _requeue_projections() == {"projections_requeued": 0, "projections_failed": 1}
    assert _jobs(pg_factories) == []
    monkeypatch.setattr(module, "enqueue_projection", real)
    assert _requeue_projections() == {"projections_requeued": 1, "projections_failed": 0}
    assert _jobs(pg_factories) == [("queued", sid)]


def test_the_reprocess_response_reports_the_requeue(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    client.headers["Authorization"] = f"Bearer {admin_token}"
    response = client.post("/api/admin/telemetry/reprocess")
    assert response.status_code == 200
    body = response.json()
    assert body["projections_requeued"] == 0 and body["projections_failed"] == 0


@pytest.mark.parametrize(
    ("client_session_id", "expected"),
    [
        ("e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7", "telemetry/e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7.jsonl"),
        ("chat-123", None),
        ("a/b", None),
        ("x" * 151, None),
    ],
)
def test_the_session_key(client_session_id, expected):
    import hashlib

    from src.session_telemetry.projection import session_file_for

    hashed = f"telemetry/{hashlib.sha256(client_session_id.encode()).hexdigest()[:32]}.jsonl"
    assert session_file_for(client_session_id) == (expected or hashed)


def test_a_private_mark_queues_one_batch_purge_that_the_worker_runs(pg_factories):
    from app.worker.kinds_private_batch_purge import KIND, enqueue_batch_purge, run_private_batch_purge
    from src.repositories import client_sessions_repo

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    client_session_id = client_sessions_repo().get(sid)["client_session_id"]
    mark = client_sessions_repo().mark_private(client_session_id, "u-anna")
    assert enqueue_batch_purge(client_session_id, "u-anna", mark.batches_since, mark.session_ids) is True
    assert enqueue_batch_purge(client_session_id, "u-anna", mark.batches_since, mark.session_ids) is False
    [(payload,)] = _all(pg_factories, "select payload_json from jobs where kind = :k", k=KIND)

    with pg_factories.begin() as conn:
        conn.execute(sa.text("update jobs set status = 'running' where kind = :k"), {"k": KIND})
    with pg_factories.begin() as conn:
        conn.execute(sa.text("select pg_advisory_xact_lock(7301302, 0)"))
        assert run_private_batch_purge(json.loads(payload)) == {"deferred": "purge_slot_busy"}
    assert sorted(_all(pg_factories, "select status from jobs where kind = :k", k=KIND)) == [("queued",), ("running",)]

    assert run_private_batch_purge(json.loads(payload))["deleted"] > 0
    assert _all(pg_factories, "select count(*) from telemetry_batches") == [(0,)]
