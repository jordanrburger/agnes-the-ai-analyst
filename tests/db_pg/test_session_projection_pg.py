from __future__ import annotations

import json
import os
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest
import sqlalchemy as sa
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from services.session_processors.usage_lib import USAGE_PROCESSOR_VERSION, MarketplaceItemLookup
from src.session_telemetry.events import SessionEvent, make_event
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


def test_a_job_a_person_waits_for_is_claimed_before_older_sweeps_and_projections(pg_factories, tmp_path):
    from app.chat import pdf_conversion
    from app.chat.sandbox_uploads import UploadEntry
    from app.worker.kinds_client_session_projection import KIND, enqueue_projection
    from src.repositories import jobs_repo

    assert enqueue_projection("s-1") is True
    jobs_repo().enqueue("workflow-sweep", {})
    entry = UploadEntry(name="a.docx", path=tmp_path / "a.docx", size=1, mtime_ns=1, inode=1)
    pdf_conversion._enqueue("anna@example.com", "chat-1", "up-1", entry)
    with pg_factories.begin() as conn:
        conn.execute(sa.text("update jobs set run_after = null"))

    kinds = [KIND, "workflow-sweep", pdf_conversion.JOB_KIND]
    claimed = [jobs_repo().claim_next(kinds=kinds, worker_id="t")["kind"] for _ in kinds]

    assert claimed == [pdf_conversion.JOB_KIND, "workflow-sweep", KIND]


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


def _settle(job: dict, result: Any) -> None:
    import asyncio

    from app.worker import runtime
    from src.repositories import jobs_repo

    if not asyncio.run(runtime._settle_typed_result(job["id"], job["kind"], job["lease_token"], result)):
        jobs_repo().complete(job["id"], "w", job["lease_token"], result)


def _claim_and_run() -> tuple[dict, Any] | None:
    from app.worker import kinds_client_session_projection as module
    from src.repositories import jobs_repo

    handlers = {
        module.KIND: module.run_client_session_projection,
        module.REPROJECTION_KIND: module.run_client_session_reprojection,
    }
    job = jobs_repo().claim_next(kinds=list(handlers), worker_id="w")
    if job is None:
        return None
    result = handlers[job["kind"]](job["payload_json"])
    _settle(job, result)
    return job, result


def _drain(limit: int = 10) -> list[tuple[dict, Any]]:
    ran: list[tuple[dict, Any]] = []
    while len(ran) < limit and (step := _claim_and_run()):
        ran.append(step)
    return ran


def _bump(engine, session_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("update client_sessions set revision = revision + 1 where id = :id"), {"id": session_id})


@pytest.fixture
def instant_steps(monkeypatch):
    from app.worker import kinds_client_session_projection as module

    monkeypatch.setattr(module, "REPROJECTION_STEP", timedelta(0))


def _projected(session_id: str) -> bool:
    from src.repositories import client_sessions_repo

    session = client_sessions_repo().get(session_id)
    return session["projected_revision"] == session["revision"]


def test_a_live_projection_runs_before_the_backfill_which_then_skips_its_session(pg_factories, instant_steps):
    from app.worker import kinds_client_session_projection as module
    from src.session_telemetry.projection import project_session

    first, second = _ingest(pg_factories, "claude_rich", PERSON), _ingest(pg_factories, "codex_basic", PERSON)
    project_session(first)
    project_session(second)
    assert module.start_reprojection()[0] == "started"
    _bump(pg_factories, second)
    assert module.enqueue_projection(second, paced=True) is True
    with pg_factories.begin() as conn:
        conn.execute(sa.text("update jobs set run_after = now() where kind = 'client-session-projection'"))
    job, result = _claim_and_run()
    assert (job["kind"], job["payload_json"]["session_id"], result["skipped"]) == (module.KIND, second, None)
    assert _projected(second) and not _projected(first)
    ran = _drain()
    assert [job["kind"] for job, _ in ran] == [module.REPROJECTION_KIND] * 2
    steps = [result for _, result in ran]
    assert {key: steps[-1][key] for key in ("total", "projected", "skipped", "failed", "drained")} == {
        "total": 2,
        "projected": 1,
        "skipped": 0,
        "failed": 0,
        "drained": True,
    }
    assert _projected(first) and _projected(second)
    assert _all(pg_factories, "select count(*) from jobs where kind = 'client-session-reprojection'") == [(1,)]


def test_a_failing_session_is_counted_and_the_backfill_moves_past_it(pg_factories, instant_steps):
    from app.worker import kinds_client_session_projection as module

    broken, sound = _ingest(pg_factories, "claude_rich", PERSON), _ingest(pg_factories, "codex_basic", PERSON)
    with pg_factories.begin() as conn:
        conn.execute(
            sa.text("update client_session_events set attrs = '[1]'::jsonb where session_id = :id"), {"id": broken}
        )
    module.start_reprojection()
    results = [result for _, result in _drain()]
    assert (results[-1]["projected"], results[-1]["failed"], results[-1]["drained"]) == (1, 1, True)
    assert _projected(sound) and not _projected(broken)


def test_re_running_the_backfill_queues_nothing_while_one_is_queued_and_resumes_a_stopped_one(
    pg_factories, instant_steps
):
    from app.worker import kinds_client_session_projection as module
    from scripts.backfill_usage_turn_days import main
    from src.repositories import client_sessions_repo, jobs_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    project_session(sid)
    with client_sessions_repo().exclusive_reprojection_start():
        assert module.start_reprojection() == ("running", {}) and _projected(sid)
    assert main(["--reproject-telemetry"]) == 0
    project_session(sid)
    assert main(["--reproject-telemetry"]) == 0
    assert module.start_reprojection()[0] == "running"
    assert _projected(sid)
    count_sql = "select count(*) from jobs where kind = 'client-session-reprojection'"
    assert _all(pg_factories, count_sql) == [(1,)]
    _bump(pg_factories, sid)
    job = jobs_repo().claim_next(kinds=[module.REPROJECTION_KIND], worker_id="w")
    assert main(["--stop-reprojection"]) == 0
    _settle(job, module.run_client_session_reprojection(job["payload_json"]))
    assert _all(pg_factories, count_sql) == [(1,)] and module.reprojection_job()["status"] == "failed"
    _bump(pg_factories, sid)
    state, job = module.start_reprojection()
    assert (state, job["payload_json"]["total"]) == ("resumed", 1) and not _projected(sid)
    _drain()
    assert module.reprojection_job()["payload_json"]["result"]["drained"] is True and _projected(sid)
    assert module.start_reprojection()[0] == "started" and not _projected(sid)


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
    from app.worker.registry import Deferred
    from src.repositories import client_sessions_repo

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    client_session_id = client_sessions_repo().get(sid)["client_session_id"]
    mark = client_sessions_repo().mark_private(client_session_id, "u-anna")
    assert enqueue_batch_purge(client_session_id, "u-anna", mark.batches_since) is True
    assert enqueue_batch_purge(client_session_id, "u-anna", mark.batches_since) is False
    [(payload,)] = _all(pg_factories, "select payload_json from jobs where kind = :k", k=KIND)

    with pg_factories.begin() as conn:
        conn.execute(sa.text("select pg_advisory_xact_lock(7301302, 0)"))
        assert isinstance(run_private_batch_purge(json.loads(payload)), Deferred)

    assert run_private_batch_purge(json.loads(payload))["deleted"] > 0
    assert _all(pg_factories, "select count(*) from telemetry_batches") == [(0,)]


_T0 = datetime(2026, 10, 26, 8, 0, tzinfo=UTC)
_OTHER_FILE = "telemetry/0-other-holder.jsonl"
_COMPARED = {
    "usage_turns": ("id", "extracted_at"),
    "usage_events": ("extracted_at",),
    "usage_session_summary": ("extracted_at",),
    "usage_turn_days": (),
}


def _stream(rng: random.Random, csid: str) -> list[SessionEvent]:
    out: list[tuple[float, int, SessionEvent]] = []

    def emit(arrival: float, event: SessionEvent) -> None:
        out.append((arrival, len(out), event))

    clock = 0.0
    requests: list[str] = []
    for turn in range(rng.randint(4, 14)):
        clock += rng.choice([5.0, 40.0, 200.0, 700.0, 1500.0])
        at = _T0 + timedelta(seconds=clock)
        command = {"command_name": rng.choice(["review", "x:y"])} if rng.random() < 0.4 else {}
        emit(clock, make_event("claude_code", csid, f"p:{csid}-{turn}", "prompt", at, content="hi", attrs=command))
        for step in range(rng.randint(1, 3)):
            agent = rng.choice([None, None, "agent-1", "agent-2"])
            named = {"agent-1": "explorer", "agent-2": "planner"}.get(agent or "") if rng.random() < 0.4 else agent
            start = at + timedelta(seconds=rng.uniform(0, 60))
            end = start + timedelta(seconds=rng.uniform(1, 90))
            request = f"req-{csid}-{turn}-{step}" if rng.random() < 0.85 else None
            counts = [rng.randint(0, 50) for _ in range(4)]
            key = f"u:{request}" if request else f"u:h:{csid}-{turn}-{step}"
            reported = clock + (end - at).total_seconds() + rng.uniform(0, 20)
            emit(
                reported,
                make_event(
                    "claude_code",
                    csid,
                    key,
                    "usage",
                    start,
                    model=rng.choice(["m1", "m2"]),
                    input_tokens=counts[0],
                    output_tokens=counts[1],
                    cache_read_tokens=counts[2],
                    cache_write_tokens=counts[3],
                    agent=named,
                    ref=request,
                ),
            )
            if request:
                requests.append(request)
            if rng.random() < 0.7:
                kind = rng.choice(["response", "response", "thinking"])
                ref = request if rng.random() < 0.8 else f"turn-{turn}"
                emit(
                    reported + rng.uniform(0, 5),
                    make_event(
                        "claude_code", csid, f"m:{csid}-{turn}-{step}", kind, end, content="ok", ref=ref, agent=named
                    ),
                )
            if requests and rng.random() < 0.1:
                emit(
                    reported + rng.uniform(0, 5),
                    make_event(
                        "claude_code",
                        csid,
                        f"m:{csid}-{turn}-{step}-late",
                        "thinking",
                        end,
                        content="aside",
                        ref=rng.choice(requests),
                        agent=rng.choice([named, "agent-3"]),
                    ),
                )
            for call in range(rng.randint(0, 3)):
                tool = rng.choice(["Bash", "Read", "Skill", "Task", "mcp__x__y"])
                tool_id = f"tu-{csid}-{turn}-{step}-{call}"
                tool_start = end + timedelta(seconds=rng.uniform(0, 5))
                tool_end = tool_start + timedelta(seconds=rng.choice([0.5, 30.0, 400.0, 1200.0]))
                content = None
                if tool == "Skill":
                    content = json.dumps(
                        {"skill": rng.choice(["s1", "x:y"]), **({"name": "nul\x00name"} if rng.random() < 0.2 else {})}
                    )
                elif tool == "Task":
                    content = json.dumps({"subagent_type": rng.choice(["explorer", "planner"])})
                failed = rng.random() < 0.2
                done = reported + (tool_end - end).total_seconds()
                emit(
                    done + rng.uniform(0, 10),
                    make_event(
                        "claude_code",
                        csid,
                        f"t:{tool_id}",
                        "tool_call",
                        tool_start,
                        tool_name=tool,
                        ref=tool_id,
                        content=content,
                        is_error=failed,
                    ),
                )
                emit(
                    done + rng.uniform(0, 10),
                    make_event(
                        "claude_code",
                        csid,
                        f"r:{tool_id}",
                        "tool_result",
                        tool_end,
                        tool_name=tool,
                        ref=tool_id,
                        is_error=failed,
                    ),
                )
                if rng.random() < 0.7:
                    marker = {"agent_id": agent} if agent else {}
                    span_agent = named if rng.random() < 0.5 else agent
                    span_at = done + rng.uniform(0, 30)
                    emit(
                        span_at,
                        make_event(
                            "claude_code",
                            csid,
                            f"t:{tool_id}",
                            "tool_call",
                            tool_start,
                            tool_name=tool,
                            ref=tool_id,
                            agent=span_agent,
                            attrs=marker,
                        ),
                    )
                    emit(
                        span_at,
                        make_event(
                            "claude_code",
                            csid,
                            f"r:{tool_id}",
                            "tool_result",
                            tool_end + timedelta(seconds=1),
                            tool_name=tool,
                            ref=tool_id,
                            agent=span_agent,
                            content="out",
                            is_error=failed if rng.random() < 0.8 else None,
                            attrs=marker,
                        ),
                    )
            if rng.random() < 0.05:
                emit(clock, make_event("claude_code", csid, f"e:{csid}-{turn}-{step}", "error", at, content="boom"))
    return [event for _arrival, _order, event in sorted(out, key=lambda item: item[:2])]


def _rows(engine, session_file: str) -> dict[str, list[tuple]]:
    snapshot = {}
    with engine.connect() as conn:
        for table, skipped in _COMPARED.items():
            rows = conn.execute(sa.text(f"select * from {table} where session_file = :f"), {"f": session_file})
            snapshot[table] = sorted(
                (tuple((k, repr(v)) for k, v in row.items() if k not in skipped) for row in rows.mappings()),
            )
    return snapshot


class _Lookup(MarketplaceItemLookup):
    plugins: ClassVar[set[str]] = set()

    def __init__(self) -> None:
        super().__init__()
        self._curated_plugins = self._curated_plugins | type(self).plugins


_FILE_FIELDS = (
    "model",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "agent",
    "tool_name",
    "ref",
    "is_error",
    "content",
)
_ACTIONS = (
    *["deliver"] * 6,
    *["deliver_and_project"] * 8,
    "verify_owner",
    "assign_identity",
    "mark_private",
    "reprocess",
    *["toggle_lookup"] * 4,
    "hold_elsewhere",
    "release_elsewhere",
    "merge_upload",
    "flip_reattribution",
    "flip_merged",
)


class _Scenario:
    def __init__(self, engine: Any, switch: dict[str, bool], seed: int, owner: str) -> None:
        from src.repositories import client_sessions_repo
        from src.repositories.client_sessions_pg import Owner

        self.engine, self.switch, self.store = engine, switch, client_sessions_repo()
        self.rng = random.Random(seed)
        self.csid = f"prop-{uuid.uuid4().hex[:12]}"
        self.pending = _stream(self.rng, self.csid)
        self.session_id: str | None = None
        self.paths: list[tuple[str, str | None]] = []
        self.reattributed: list[int] = []
        self.merged_incremental = 0
        self.switch.update(reattribution=True, merged=True)
        self.identity = f"ident-{self.csid}" if owner == "identity" else None
        if self.identity:
            with engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "insert into client_identities (id, kind, value, first_seen_at, last_seen_at) "
                        "values (:id, 'email', :v, now(), now())"
                    ),
                    {"id": self.identity, "v": f"{self.csid}@example.com"},
                )
            self.owner = Owner(None, None, self.identity)
        else:
            self.owner = Owner("u-anna", "token" if owner == "verified" else "client")
        _Lookup.plugins = set()

    def deliver(self) -> None:
        size = self.rng.choice([1, 2, 4, 8, 16, 30])
        batch, self.pending = self.pending[:size], self.pending[size:]
        if batch:
            skew = timedelta(seconds=self.rng.choice([-3600, 0, 30, 600]))
            received_at = max(event.occurred_at for event in batch) + skew
            [result] = self.store.append(batch, source="telemetry", owner=self.owner, received_at=received_at)
            self.session_id = result.session_id

    def deliver_and_project(self) -> None:
        self.deliver()
        self.project()

    def project(self) -> None:
        from src.session_telemetry.projection import project_session

        if self.session_id is None:
            return
        session = self.store.get(self.session_id)
        stored = self.store.projection_checkpoint(self.session_id)
        moved = stored is not None and stored["lookup_fingerprint"] != _Lookup().fingerprint
        self.switch["on"] = True
        result = project_session(self.session_id)
        if result["skipped"]:
            return
        self.paths.append((result["projection"], result["fallback"]))
        if self.switch["merged"]:
            assert result["fallback"] != "merged_upload", result
            self.merged_incremental += bool(session["has_file"]) and result["projection"] == "incremental"
        elif session["has_file"]:
            assert result["fallback"] == "merged_upload", result
        if self.switch["reattribution"]:
            assert result["fallback"] != "changed_lookup_fingerprint", result
            self.reattributed.append(result["reattributed"])
        else:
            assert "reattributed" not in result, result
            assert not moved or result["projection"] == "full", result
        session_file = self.store.get(self.session_id)["legacy_key"]
        got = _rows(self.engine, session_file)
        self.switch["on"] = False
        with self.engine.begin() as conn:
            conn.execute(
                sa.text("update client_sessions set projected_revision = null where id = :id"), {"id": self.session_id}
            )
        project_session(self.session_id)
        assert _rows(self.engine, session_file) == got, result

    def verify_owner(self) -> None:
        from src.repositories.client_sessions_pg import Owner

        if self.owner.source == "client":
            self.owner = Owner("u-anna", "upload")

    def assign_identity(self) -> None:
        from src.repositories.client_sessions_pg import Owner

        if self.identity and self.owner.identity_id:
            self.store.assign_identity_sessions(self.identity, "u-anna", "u-anna")
            self.owner = Owner(None, None, None)

    def mark_private(self) -> None:
        owner = self.store.get(self.session_id)["owner_user_id"] if self.session_id else None
        if owner:
            self.store.mark_private(self.csid, owner)

    def reprocess(self) -> None:
        self.store.forget_projections()

    def toggle_lookup(self) -> None:
        _Lookup.plugins = set() if _Lookup.plugins else {"x"}

    def flip_reattribution(self) -> None:
        self.switch["reattribution"] = not self.switch["reattribution"]

    def flip_merged(self) -> None:
        self.switch["merged"] = not self.switch["merged"]

    def merge_upload(self) -> None:
        from src.repositories.client_sessions_pg import Owner

        if not self.session_id:
            return
        events = [make_event("claude_code", self.csid, f"p:file-{self.csid}", "prompt", _T0, content="from file")]
        rows = self.store.events(self.session_id)
        for row in self.rng.sample(rows, min(len(rows), self.rng.choice([1, 5, 20]))):
            attrs = dict(row.get("attrs") or {})
            if self.rng.random() < 0.7:
                attrs["cwd"] = self.rng.choice(["/w/a", "/w/b"])
            if row["kind"] == "usage" and self.rng.random() < 0.7:
                attrs["message_id"] = "msg-" + row["event_key"]
            fields = {name: row[name] for name in _FILE_FIELDS if row.get(name) is not None}
            events.append(
                make_event(
                    "claude_code", self.csid, row["event_key"], row["kind"], row["occurred_at"], attrs=attrs, **fields
                )
            )
        self.store.append_adopting_key(
            events,
            legacy_key=f"u-anna/{self.csid}.jsonl",
            source="file",
            owner=Owner("u-anna", "upload"),
            drop_hashed_usage=True,
        )

    def hold_elsewhere(self) -> None:
        from src.repositories import usage_turns_repo

        keys = [event.event_key for event in self.pending if event.kind == "usage"]
        if self.session_id:
            keys += [r["event_key"] for r in self.store.events(self.session_id) if r["kind"] == "usage"]
        if keys:
            turn = self.rng.choice(keys)
            usage_turns_repo().supersede_for_session_file(
                _OTHER_FILE,
                [{"session_file": _OTHER_FILE, "turn_uuid": turn, "user_id": "u-anna", "input_tokens": 1}],
                surface="claude_code",
                processor_version=USAGE_PROCESSOR_VERSION,
                user_id="u-anna",
            )

    def release_elsewhere(self) -> None:
        from src.repositories import usage_turns_repo

        usage_turns_repo().delete_for_session_files([_OTHER_FILE])


@pytest.mark.timeout(300)
@pytest.mark.parametrize("margin", [timedelta(minutes=15), timedelta(0)], ids=["15min", "zero"])
def test_an_incremental_projection_leaves_the_rows_a_full_projection_writes(pg_factories, monkeypatch, margin):
    import app.switches
    from src.session_telemetry import projection

    real = app.switches.switch_value
    switch = {"on": False}
    names = {
        "session_projection_incremental": "on",
        "session_projection_reattribution": "reattribution",
        "session_projection_merged_incremental": "merged",
    }
    monkeypatch.setattr(app.switches, "switch_value", lambda name: switch[names[name]] if name in names else real(name))
    monkeypatch.setattr(projection, "MarketplaceItemLookup", _Lookup)
    monkeypatch.setattr(projection, "CHECKPOINT_MARGIN", margin)
    paths: list[tuple[str, str | None]] = []
    reattributed: list[int] = []
    merged_incremental: list[int] = []

    @example(
        seed=6,
        owner="verified",
        actions=["hold_elsewhere", *["deliver_and_project"] * 4, "release_elsewhere", *["deliver_and_project"] * 3],
    )
    @example(
        seed=29,
        owner="verified",
        actions=[
            *["deliver_and_project"] * 6,
            "toggle_lookup",
            *["deliver_and_project"] * 3,
            "merge_upload",
            *["deliver_and_project"] * 8,
        ],
    )
    @given(
        seed=st.integers(0, 2**32 - 1),
        owner=st.sampled_from(["verified", "claimed", "identity"]),
        actions=st.lists(st.sampled_from(_ACTIONS), min_size=5, max_size=60),
    )
    @settings(
        max_examples=int(os.environ.get("AGNES_STATEFUL_EXAMPLES", "25")),
        deadline=None,
        database=None,
        derandomize=bool(os.environ.get("CI")),
        suppress_health_check=list(HealthCheck),
    )
    def run(seed, owner, actions):
        scenario = _Scenario(pg_factories, switch, seed, owner)
        for action in actions:
            getattr(scenario, action)()
        while scenario.pending:
            scenario.deliver_and_project()
        scenario.project()
        paths.extend(scenario.paths)
        reattributed.extend(scenario.reattributed)
        merged_incremental.append(scenario.merged_incremental)

    run()
    assert {"incremental", "full"} <= {path for path, _reason in paths}, paths
    assert not margin or "elsewhere_changed" in {reason for _path, reason in paths}, paths
    assert not margin or max(reattributed, default=0) > 0, reattributed
    assert not margin or sum(merged_incremental) > 0, paths


def test_with_the_switch_off_a_projection_keeps_no_checkpoint(pg_factories):
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    result = project_session(sid)
    assert set(result) == {"session_file", "turns", "events", "skipped"}
    assert _all(pg_factories, "select count(*) from client_session_projections") == [(0,)]
