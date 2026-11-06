"""``llm_calls`` — the LLM observability ledger, on Postgres.

PG-side by necessity, not by preference: ``llm_calls`` is a Postgres-only
table (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"), so
Postgres is the only backend on which any of this can run at all. There is
no DuckDB sibling to parametrize against, matching
``tests/db_pg/test_semantic_feedback_pg.py``'s PG-only shape.

Design: ``docs/superpowers/specs/2026-09-08-llm-observability-design.md``
§3.7; plan: ``docs/superpowers/plans/2026-09-08-llm-observability.md`` Task 6.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import build_record

REPO_ROOT = Path(__file__).resolve().parents[2]

_USAGE = {"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 400, "cache_creation_tokens": 5}


def _routing_intent(engine, session_id, turn_id, call_id, policy_source="auto"):
    import json
    from uuid import uuid4

    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO audit_log (id, timestamp, action, resource, params, correlation_id) "
                "VALUES (:id, :now, 'copilot.model_selected', :resource, CAST(:params AS JSONB), :decision)"
            ),
            {
                "id": str(uuid4()),
                "now": datetime.now(UTC),
                "resource": f"chat:{session_id}",
                "decision": str(uuid4()),
                "params": json.dumps(
                    {
                        "schema_version": 1,
                        "call_id": call_id,
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "tier": "light",
                        "reason": "routine",
                        "model": "claude-haiku-5-5",
                        "reasoning_effort": "low",
                        "policy_source": policy_source,
                    }
                ),
            },
        )


@pytest.mark.parametrize(
    "boundary", ["complete", "lagged", "wrong-session", "wrong-turn", "cut", "no-usage", "native-floor"]
)
@pytest.mark.parametrize("policy_source", ["auto", "fixed"])
def test_routed_usage_uses_committed_call_prices_and_exact_scope(
    repo, pg_engine_at_head, monkeypatch, boundary, policy_source
):
    from app.chat.types import Surface
    from src import db_pg
    from src.repositories import agent_runs_repo, chat_session_repo
    from src.routed_usage import routed_run_usage, routed_turn_usage
    from tests.db_pg._schema_replay import url_string

    monkeypatch.setenv("AGNES_DB_URL", url_string(pg_engine_at_head))
    db_pg.dispose()
    session = chat_session_repo().create_session(user_email="routing@test.com", surface=Surface.WEB)
    first = _row(session_id=session.id, turn_id="routed", agent_id="ag_routed", model="claude-haiku-5-5")
    first.update(cost_usd=0.17, model_response="claude-sonnet-5-5")
    second = _row(session_id=session.id, turn_id="routed", agent_id="ag_routed", model="claude-opus-5-5")
    second["cost_usd"] = 0.83
    _routing_intent(pg_engine_at_head, session.id, "routed", first["id"], policy_source)
    _routing_intent(pg_engine_at_head, session.id, "routed", first["id"], policy_source)
    _routing_intent(pg_engine_at_head, session.id, "routed", second["id"], policy_source)
    if boundary == "wrong-session":
        second["session_id"] = "other"
    if boundary == "wrong-turn":
        second["turn_id"] = "other"
    if boundary == "cut":
        second["stream_complete"] = False
    if boundary == "no-usage":
        for key in _USAGE:
            second[key] = 0
    repo.insert_batch([first] if boundary == "lagged" else [first, second])
    runs = agent_runs_repo()
    runs.open_run(
        id="run_routed",
        agent_id="ag_routed",
        owner_user_id="routing_user",
        trigger_kind="api",
        prompt="Check the data",
        session_id=session.id,
        turn_id="routed",
    )
    active = routed_run_usage([runs.get("run_routed")])["run_routed"]
    assert active["cost_complete"] is False
    assert active["cost_accounting"] == "partial"
    native = {
        "complete": (200, 20, 800, 10),
        "lagged": (250, 5, 600, 1),
        "native-floor": (250, 5, 600, 1),
    }.get(boundary, (None, None, None, None))
    runs.close_run(
        "run_routed",
        "succeeded",
        cost_usd=99,
        tokens_input=native[0],
        tokens_output=native[1],
        tokens_cache_read=native[2],
        tokens_cache_creation=native[3],
    )
    run = runs.get("run_routed")
    try:
        result = routed_run_usage([run])[run["id"]]
        if boundary not in {"lagged", "native-floor"}:
            assert routed_turn_usage(session.id, "routed") == result
        assert result["expected_call_ids"] == sorted([first["id"], second["id"]])
        assert result["cost_complete"] is (boundary == "complete")
        assert result["model"] == ("mixed" if boundary == "complete" else "routed")
        assert result["cost_usd"] == (1.0 if boundary in {"complete", "cut", "native-floor"} else 0.17)
        assert result["cost_accounting"] == ("recorded" if boundary == "complete" else "partial")
        assert set(result["models"]) == (
            {"claude-sonnet-5-5", "claude-opus-5-5"}
            if boundary in {"complete", "cut", "no-usage", "native-floor"}
            else {"claude-sonnet-5-5"}
        )
        expected_usage = {
            "complete": (200, 20, 800, 10),
            "cut": (200, 20, 800, 10),
            "lagged": (250, 10, 600, 5),
            "native-floor": (250, 20, 800, 10),
        }.get(boundary, (100, 10, 400, 5))
        assert tuple(result["usage"][kind] for kind in _USAGE) == expected_usage
        assert routed_run_usage([{**run, "id": "legacy"}]) == {}
        assert routed_turn_usage(session.id, "legacy") is None
        assert routed_turn_usage("other", "routed") is None
        with pg_engine_at_head.begin() as conn:
            conn.execute(sa.text("DELETE FROM llm_calls WHERE session_id = :sid"), {"sid": session.id})
        missing = routed_run_usage([run])[run["id"]]
        if boundary not in {"complete", "lagged", "native-floor"}:
            assert routed_turn_usage(session.id, "routed") == missing
        assert missing["cost_usd"] is None
        assert missing["cost_complete"] is False
        assert missing["models"] == []
        assert missing["model"] == "routed"
        assert tuple(missing["usage"][kind] for kind in _USAGE) == tuple(value or 0 for value in native)
        with pg_engine_at_head.begin() as conn:
            conn.execute(sa.text("DELETE FROM chat_sessions WHERE id = :sid"), {"sid": session.id})
        assert routed_turn_usage(session.id, "routed") is None
        assert routed_run_usage([run]) == {}
    finally:
        db_pg.dispose()


@pytest.mark.parametrize("provenance", ["durable", "legacy"])
def test_routed_intents_survive_audit_retention_and_export_turns_without_assistant(repo, pg_engine_at_head, provenance):
    from app.chat.types import Surface
    from src.conversation_export import _routed_export_calls, _totals
    from src.repositories import audit_repo, chat_message_repo, chat_session_repo

    session = chat_session_repo().create_session(user_email="intent@test.com", surface=Surface.WEB)
    call = _row(session_id=session.id, turn_id="failed-before-assistant")
    if provenance == "durable":
        repo.record_intent(call["id"], session.id, "failed-before-assistant", "fixed")
        repo.record_intent(call["id"], session.id, "failed-before-assistant", "fixed")
        with pytest.raises(ValueError, match="Conflicting"):
            repo.record_intent(call["id"], session.id, "another-turn", "fixed")
    else:
        _routing_intent(pg_engine_at_head, session.id, "failed-before-assistant", call["id"], "fixed")
        with pg_engine_at_head.begin() as conn:
            conn.execute(
                sa.text("UPDATE audit_log SET timestamp=now() - interval '31 days' WHERE resource=:resource"),
                {"resource": "chat:" + session.id},
            )
    chat_message_repo().append_message(
        session_id=session.id,
        role="assistant",
        content="Earlier fixed reply",
        model="claude-haiku-5-5",
        turn_id="earlier-reply",
        tokens_in=10,
        tokens_out=2,
    )
    repo.record_intent("pending-earlier-reply", session.id, "earlier-reply", "fixed")
    before = chat_message_repo().cost_breakdown(session_id=session.id, limit=None)
    assert before[0]["cost_source"] == "call_ledger" and before[0]["cost_complete"] is False
    audit_repo().prune_older_than(30)
    assert repo.routed_turn_ids(session.id) == ["earlier-reply", "failed-before-assistant"]
    after = chat_message_repo().cost_breakdown(session_id=session.id, limit=None)
    assert after == before
    statements = []

    def capture_statement(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    sa.event.listen(repo._engine, "before_cursor_execute", capture_statement)
    try:
        exported = _routed_export_calls(repo, session.id, [], None)
        assert len(statements) == 2
        statements.clear()
        assert chat_message_repo().cost_breakdown(session_id=session.id, limit=None) == before
        assert len(statements) == 2
    finally:
        sa.event.remove(repo._engine, "before_cursor_execute", capture_statement)
    assert exported["total_cost"] is None and exported["routed_cost_complete"] is False
    repo.insert_batch([call])
    exported = _routed_export_calls(repo, session.id, [], None)
    assert exported["total_cost"] == float(call["cost_usd"])
    assert exported["routed_cost_complete"] is False
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("UPDATE llm_calls SET created_at=now()-interval '31 days' WHERE session_id=:session"),
            {"session": session.id},
        )
        conn.execute(
            sa.text("UPDATE llm_call_intents SET created_at=now()-interval '90 days' WHERE session_id=:session"),
            {"session": session.id},
        )
    assert repo.prune_older_than(30) == 1
    retained = _routed_export_calls(repo, session.id, [], None)
    assert retained["total_cost"] is None and retained["routed_cost_complete"] is False
    assert repo.routed_turn_ids(session.id) == ["earlier-reply", "failed-before-assistant"]
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("DELETE FROM llm_call_intents WHERE session_id=:session"), {"session": session.id})
    transcript = [
        {"model": "routed", "tokens_in": 123, "tokens_out": 45, "cache_read_tokens": 7, "cache_creation_tokens": 11}
    ]
    for recorded in (None, {"total_cost": None}):
        unavailable = _routed_export_calls(repo, session.id, transcript, recorded)
        totals, status = _totals(unavailable, transcript)
        assert unavailable["routed_cost_complete"] is False
        assert (
            totals["total_prompt_tokens"],
            totals["total_completion_tokens"],
            totals["llm_cache_read_tokens"],
            totals["llm_cache_creation_tokens"],
            totals["llm_run_count"],
            totals["total_cost"],
            status,
        ) == (123, 45, 7, 11, 1, None, "unavailable")
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("DELETE FROM chat_sessions WHERE id=:session"), {"session": session.id})
        assert conn.execute(sa.text("SELECT count(*) FROM llm_call_intents")).scalar_one() == 0
    assert repo.routed_turn_ids(session.id) == []


def _row(**kw):
    ctx = LlmCallContext(**{k: kw.pop(k) for k in list(kw) if k in LlmCallContext.__dataclass_fields__})
    return build_record(
        kind=kw.pop("kind", "generation"),
        context=ctx,
        provider="anthropic",
        upstream="anthropic",
        model_requested=kw.pop("model", "claude-haiku-4-5"),
        model_response=None,
        usage=kw.pop("usage", _USAGE),
        latency_ms=7,
        status=kw.pop("status", "ok"),
        **kw,
    ).to_row()


@pytest.fixture
def repo(pg_engine_at_head, monkeypatch):
    from src import db_pg
    from src.repositories import llm_calls_repo
    from tests.db_pg._schema_replay import url_string

    monkeypatch.setenv("AGNES_DB_URL", url_string(pg_engine_at_head))
    db_pg.dispose()
    try:
        yield llm_calls_repo()
    finally:
        db_pg.dispose()


def test_insert_batch_is_idempotent_on_id(repo):
    row = _row(workload="chat", session_id="s1", turn_id="t1", user_id="u1")
    assert repo.insert_batch([row]) == 1
    assert repo.insert_batch([row]) == 0
    assert repo.count() == 1


def test_list_calls_filters_and_pages_newest_first(repo):
    now = datetime.now(UTC)
    rows = [
        _row(workload="chat", session_id="s1", turn_id="t1", created_at=now - timedelta(minutes=i)) for i in range(3)
    ]
    rows.append(_row(workload="extraction", job_id="j1", created_at=now))
    repo.insert_batch(rows)
    got = repo.list_calls(session_id="s1", limit=2)
    assert [r["turn_id"] for r in got] == ["t1", "t1"] and got[0]["created_at"] > got[1]["created_at"]
    older = repo.list_calls(session_id="s1", before=datetime.fromisoformat(got[-1]["created_at"]))
    assert len(older) == 1
    assert [r["job_id"] for r in repo.list_calls(job_id="j1")] == ["j1"]
    assert repo.list_calls(turn_id="t1")[0]["priced_as"]["price_key"] == "claude-haiku-4-5"


def test_list_calls_keyset_cursor_pages_rows_sharing_one_timestamp(repo):
    """Three rows sharing the EXACT same ``created_at`` must each be
    returned exactly once across limit=1 pages when the caller carries
    ``before``/``before_id`` together — a plain ``created_at < :before``
    cursor would skip or repeat rows at that boundary."""
    same_ts = datetime.now(UTC)
    rows = [_row(workload="chat", session_id="s-tied", turn_id=f"t{i}", created_at=same_ts) for i in range(3)]
    repo.insert_batch(rows)

    seen_ids: list[str] = []
    before, before_id = None, None
    for _ in range(4):  # 3 pages of real rows + one empty page to confirm termination
        page = repo.list_calls(session_id="s-tied", limit=1, before=before, before_id=before_id)
        if not page:
            break
        seen_ids.append(page[0]["id"])
        before = datetime.fromisoformat(page[0]["created_at"])
        before_id = page[0]["id"]

    assert len(seen_ids) == 3
    assert len(set(seen_ids)) == 3  # each row exactly once, none skipped or repeated
    assert set(seen_ids) == {r["id"] for r in rows}


def test_cost_summary_groups_and_sums(repo):
    repo.insert_batch(
        [
            _row(workload="chat", user_id="u1", model="claude-haiku-4-5"),
            _row(workload="chat", user_id="u2", model="claude-sonnet-5"),
            _row(workload="builder", user_id="u1", purpose="entity_builder_turn"),
        ]
    )
    by_workload = {r["key"]: r for r in repo.cost_summary(since=None, by="workload")}
    assert by_workload["chat"]["calls"] == 2 and by_workload["builder"]["calls"] == 1
    assert by_workload["chat"]["cache_read_tokens"] == 800
    assert sorted(by_workload["chat"]["priced_models"]) == ["claude-haiku-4-5", "claude-sonnet-5"]
    assert isinstance(by_workload["chat"]["cost_usd"], float) and by_workload["chat"]["cost_usd"] > 0
    assert {r["key"] for r in repo.cost_summary(since=None, by="user")} == {"u1", "u2"}
    assert {r["key"] for r in repo.cost_summary(since=None, by="model")} == {"claude-haiku-4-5", "claude-sonnet-5"}
    assert {r["key"] for r in repo.cost_summary(since=None, by="purpose")} >= {"entity_builder_turn"}
    since = datetime.now(UTC) + timedelta(minutes=1)
    assert repo.cost_summary(since=since, by="workload") == []
    with pytest.raises(ValueError):
        repo.cost_summary(since=None, by="user_id; DROP TABLE llm_calls")


def test_prune_older_than(repo):
    old = datetime.now(UTC) - timedelta(days=40)
    repo.insert_batch([_row(created_at=old), _row()])
    assert repo.prune_older_than(30) == 1 and repo.count() == 1


class TestLedgerEndToEndOnPostgres:
    """Step 7 — the real sinks (``trace_generation`` and
    ``UsageAccumulator``) actually write through ``llm_calls_repo()`` when
    the active backend is this Postgres instance."""

    @pytest.fixture(autouse=True)
    def _point_at_pg(self, repo, pg_engine_at_head, monkeypatch):
        monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
        from src import db_pg

        db_pg.dispose()
        db_pg.get_engine()
        yield
        db_pg.dispose()

    def test_trace_generation_writes_a_real_row(self, repo):
        from src.observability.llm_tracing import trace_generation

        with trace_generation(provider="anthropic", model="claude-haiku-4-5", purpose="e2e") as cap:
            cap.set_tokens(5, 1)

        rows = repo.list_calls(limit=10)
        assert any(r["purpose"] == "e2e" for r in rows)

    def test_usage_accumulator_flush_writes_llm_calls_rows(self, repo):
        from app.api.broker_agent_policy import UsageAccumulator

        acc = UsageAccumulator()
        acc.add_call(_row(workload="chat", purpose="flush-e2e"))
        acc.flush()

        rows = repo.list_calls(limit=10)
        assert any(r["purpose"] == "flush-e2e" for r in rows)


def test_has_error_counts_an_incomplete_stream_not_just_an_error(repo):
    """``has_error`` feeds the corpus's "was this answer bad" question. A
    stream the model never finished returned HTTP 200 and is filed as
    ``incomplete`` (not ``error``) -- it still has to count, or a session
    whose only fault was a half-delivered answer reads as clean (review
    finding)."""
    repo.insert_batch([_row(session_id="s_incomplete", status="incomplete", error_type="stream_incomplete")])
    repo.insert_batch([_row(session_id="s_clean", status="ok")])

    out = repo.statuses_for_sessions(["s_incomplete", "s_clean"])

    assert out["s_incomplete"]["has_error"] is True
    assert out["s_incomplete"]["last_run_status"] == "incomplete"
    assert out["s_incomplete"]["error_types"] == ["stream_incomplete"]
    assert out["s_clean"]["has_error"] is False
    assert out["s_clean"]["last_run_status"] == "ok"


def test_latest_turn_model_is_the_token_dominant_model_of_the_newest_turn(repo):
    base = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
    big = {**_USAGE, "input_tokens": 50_000}
    bigger = {**_USAGE, "input_tokens": 80_000}
    small = {**_USAGE, "input_tokens": 200}
    rows = [
        {**_row(workload="chat", turn_id="t1", model="claude-opus-5-5", usage=big), "created_at": base},
        {
            **_row(workload="chat", turn_id="t2", model="claude-opus-4-6", usage=big),
            "created_at": base + timedelta(minutes=1),
        },
        {
            **_row(workload="chat", turn_id="t2", model="claude-haiku-4-5", usage=small),
            "created_at": base + timedelta(minutes=2),
        },
        {
            **_row(workload="chat", turn_id="t2", model="claude-sonnet-5", usage=big, status="error"),
            "created_at": base + timedelta(minutes=3),
        },
        {
            **_row(workload="chat", turn_id="t3", agent_id="a1", model="claude-sonnet-5", usage=big),
            "created_at": base + timedelta(minutes=4),
        },
        {
            **_row(workload="agent_api", turn_id="t4", model="claude-haiku-4-5", usage=big),
            "created_at": base + timedelta(minutes=5),
        },
        {
            **_row(workload="agent_api", turn_id="t2", model="claude-sonnet-5", usage=big),
            "created_at": base + timedelta(minutes=6),
        },
        {
            **_row(workload="chat", turn_id="t2", agent_id="a1", model="claude-sonnet-5", usage=bigger),
            "created_at": base + timedelta(minutes=7),
        },
    ]
    repo.insert_batch(rows)
    picked = repo.latest_turn_model(workload="chat", without_agent=True)
    assert (picked["model"], picked["calls"]) == ("claude-opus-4-6", 1)
    assert picked["created_at"] == (base + timedelta(minutes=1)).isoformat()
    assert repo.latest_turn_model(workload="chat")["model"] == "claude-sonnet-5"
    assert repo.latest_turn_model(workload="extraction") is None
