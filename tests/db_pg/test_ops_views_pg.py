from __future__ import annotations

import asyncio
import dataclasses

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from src.db_pg import get_engine
from src.observability.llm_context import PERSONAL_PURPOSES, LlmCallContext
from src.observability.llm_record import build_record
from src.repositories import (
    chat_session_repo,
    llm_calls_repo,
    users_repo,
)

pytestmark = pytest.mark.pg_only

ACCOUNT_VIEWS = {"ops_llm_calls_recent", "ops_llm_user_daily", "ops_cap_refusals_recent"}

FORBIDDEN_COLUMNS = {
    "user_id",
    "account_id",
    "username",
    "email",
    "session_file",
    "cwd",
    "client_ip",
    "title",
    "body",
    "params",
    "path",
    "statement",
    "subject",
    "question",
    "evidence_quote",
    "task_summary",
    "task_label",
    "improvement_suggestion",
    "explicit_feedback",
    "prompt",
    "message",
    "name",
    "reason",
    "error",
}


def _query(sql: str) -> dict:
    with get_engine().connect() as conn:
        result = conn.execute(sa.text(sql))
        return {"columns": list(result.keys()), "rows": [list(row) for row in result]}


def _call(
    *,
    user_id: str,
    purpose: str = "chat_turn",
    status: str = "ok",
    error_type: str | None = None,
    model: str = "claude-sonnet-5",
    turn_id: str | None = None,
    session_id: str | None = None,
) -> dict:
    record = build_record(
        kind="completion",
        context=LlmCallContext(
            user_id=user_id, workload="chat", purpose=purpose, turn_id=turn_id, session_id=session_id
        ),
        provider="anthropic",
        upstream="anthropic",
        model_requested=model,
        model_response=None,
        usage={"input_tokens": 10, "output_tokens": 20},
        latency_ms=100,
        status=status,
        error_type=error_type,
    )
    return record.to_row()


def test_llm_and_people_views_aggregate_without_personal_rows(seeded_app_both):
    personal_purposes = [*sorted(PERSONAL_PURPOSES), "personal_future_pass"]
    llm_calls_repo().insert_batch(
        [
            _call(user_id="analyst1"),
            _call(user_id="admin1"),
            _call(user_id="analyst1", status="error", error_type="ConnectionError"),
            _call(user_id="analyst1", status="error", error_type="could not parse alice@example.com's table"),
            *[_call(user_id="analyst1", purpose=p) for p in personal_purposes],
            _call(user_id="analyst1", purpose="model_labels", model="claude-haiku-4-5@20251001"),
            _call(user_id="analyst1", purpose="model_labels", model="alice@example.com"),
            _call(user_id="analyst1", purpose="model_labels", model="alice@20251001"),
            _call(user_id="analyst1", purpose="model_labels", model="claude-alice.smith@20251001"),
        ]
    )

    body = _query(
        "SELECT purpose, error_type, SUM(calls) AS calls FROM ops_llm_daily GROUP BY 1, 2 ORDER BY 1, 2",
    )

    rows = {(r[0], r[1]): r[2] for r in body["rows"]}
    assert rows[("chat_turn", None)] == 2
    assert rows[("chat_turn", "ConnectionError")] == 1
    assert rows[("chat_turn", "other")] == 1
    assert rows[("personal_memory", None)] == len(personal_purposes)
    assert {r[0] for r in body["rows"]}.isdisjoint(personal_purposes)
    labels = _query(
        "SELECT model, SUM(calls) FROM ops_llm_daily WHERE purpose = 'model_labels' GROUP BY 1 ORDER BY 1",
    )["rows"]
    assert [(r[0], r[1]) for r in labels] == [("claude-haiku-4-5@20251001", 1), ("other", 3)]

    users_repo().create_service_account(id="ops-bot", email="ops-bot@service.local", name="Ops bot")
    summary = _query("SELECT accounts_total, persons FROM ops_users_summary")
    assert summary["rows"] == [[users_repo().count_all(), users_repo().count_people()]]
    assert summary["rows"][0][0] > summary["rows"][0][1]


def test_no_ops_view_has_a_per_user_or_text_column(seeded_app_both):
    with get_engine().connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema() "
                "AND table_name IN (SELECT table_name FROM information_schema.views WHERE table_name LIKE 'ops\\_%')"
            )
        ).all()
    views = {name for name, _ in rows}
    assert views
    assert not {
        (name, column)
        for name, column in rows
        if column in (FORBIDDEN_COLUMNS - {"account_id"} if name in ACCOUNT_VIEWS else FORBIDDEN_COLUMNS)
    }
    assert {name for name, column in rows if column == "account_id"} == ACCOUNT_VIEWS


def test_per_row_views_never_carry_free_text_or_personal_calls(seeded_app_both):
    personal = min(PERSONAL_PURPOSES)
    llm_calls_repo().insert_batch(
        [
            _call(user_id="analyst1", status="error", error_type="could not parse alice@example.com's table"),
            _call(user_id="analyst1", status="error", error_type="ConnectionError"),
            _call(user_id="analyst1", status="error", error_type="ConnectionError", purpose=personal),
        ]
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                'INSERT INTO audit_log (id, "timestamp", user_id, action, resource, result, correlation_id) VALUES '
                "('a1', now(), 'analyst1', 'table.read', 'my secret plan', 'error: bad alice@example.com', 'corr-1'), "
                "('a2', now(), 'analyst1', 'table.read', 'table:orders', 'denied', 'corr-2')"
            )
        )

    errors = _query("SELECT error_type FROM ops_llm_errors_recent ORDER BY 1")
    calls = _query("SELECT purpose FROM ops_llm_calls_recent")
    audit = _query("SELECT result, resource, correlation_id FROM ops_audit_errors_recent ORDER BY 3")

    assert errors["rows"] == [["ConnectionError"], ["other"]]
    assert personal not in {r[0] for r in calls["rows"]}
    assert len(calls["rows"]) == 2
    assert audit["rows"] == [["other", None, "corr-1"], ["denied", "table", "corr-2"]]


def test_turn_outcomes_and_error_links(seeded_app_both):
    sessions = chat_session_repo()
    sessions.create_session(user_email="analyst1@example.com", surface=Surface.WEB, session_id="s-open")
    sessions.create_session(
        user_email="analyst1@example.com", surface=Surface.WEB, session_id="s-private", private=True
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_turns (chat_id, turn_id, seq, generation, user_email, exec_state, outcome, "
                "outcome_reason, outcome_at, created_at) VALUES "
                "('s-open', 't-open', 1, 1, 'analyst1@example.com', 'ended', 'failed', 'engine_error: bob', "
                "now(), now() - interval '5 seconds'), "
                "('s-private', 't-private', 1, 1, 'analyst1@example.com', 'ended', 'failed', 'x', now(), now())"
            )
        )
    llm_calls_repo().insert_batch(
        [
            _call(user_id="analyst1", purpose="completion", status="error", turn_id="t-open", session_id="s-open"),
            _call(user_id="analyst1", purpose="completion", turn_id="t-open", session_id="s-open"),
            _call(user_id="analyst1", purpose="memory_check", status="error"),
            _call(
                user_id="analyst1", purpose="completion", status="error", turn_id="t-private", session_id="s-private"
            ),
        ]
    )

    turns = _query(
        "SELECT turn_id, session_id, outcome, outcome_reason, calls, failed_calls, model, input_tokens, output_tokens "
        "FROM ops_turn_outcomes_recent",
    )
    links = _query(
        "SELECT turn_id, calls_same_purpose_in_turn, ok_after FROM ops_llm_error_links_recent "
        "ORDER BY turn_id NULLS LAST",
    )

    daily = _query(
        "SELECT outcome, outcome_reason, turns, turns_with_failed_calls, calls, failed_calls "
        "FROM ops_turn_outcomes_daily",
    )

    assert turns["rows"] == [["t-open", "s-open", "failed", "other", 2, 1, "claude-sonnet-5", 20, 40]]
    assert daily["rows"] == [["failed", "other", 1, 1, 2, 1]]
    assert links["rows"] == [
        ["t-open", 2, 1],
        [None, None, None],
        [None, None, None],
    ]


def test_cost_columns_and_check_cost_views(seeded_app_both):
    usage = {"input_tokens": 10, "output_tokens": 20, "cache_read_tokens": 400, "cache_creation_tokens": 50}

    def cached_call(batch: bool) -> dict:
        return build_record(
            kind="completion",
            context=LlmCallContext(user_id="analyst1", workload="session_analysis", purpose="cached_probe"),
            provider="anthropic",
            upstream="anthropic",
            model_requested="claude-sonnet-5",
            model_response=None,
            usage=usage,
            latency_ms=100,
            status="ok",
            batch=batch,
        ).to_row()

    calls = [cached_call(False), cached_call(True)]
    llm_calls_repo().insert_batch(calls)
    cache_cost = sum(
        (400 * c["priced_as"]["cache_read_per_mtok"] + 50 * c["priced_as"]["cache_write_per_mtok"])
        / 1_000_000
        * c["priced_as"]["batch_multiplier"]
        for c in calls
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) VALUES "
                "('prop-org', 'create', 'unverified', 's', CAST('{\"scope\": \"all\"}' AS jsonb)), "
                "('prop-own', 'create', 'unverified', 's', CAST('{\"scope\": \"user:analyst1\"}' AS jsonb))"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_checks (id, question, expectations, origin, proposal_id, status, runs_per_check) "
                "VALUES ('chk-org', 'q', CAST('{}' AS jsonb), 'authored', 'prop-org', 'active', 3), "
                "('chk-own', 'q', CAST('{}' AS jsonb), 'authored', 'prop-own', 'active', 3)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_evaluations (id, proposal_id, trigger, status, runs_per_arm, margin, "
                "baseline_rate, candidate_rate, cost_usd) VALUES "
                "('ev-org', 'prop-org', 'proposal', 'unverified', 3, 0.1, 0, 0, 0.5), "
                "('ev-own', 'prop-own', 'proposal', 'unverified', 3, 0.1, 0, 0, 9)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_runs (id, evaluation_id, check_id, arm, role, passes, attempts) VALUES "
                "('run-org', 'ev-org', 'chk-org', 'baseline', 'proposal', 0, 3), "
                "('run-org-c', 'ev-org', 'chk-org', 'candidate', 'proposal', 0, 2), "
                "('run-own', 'ev-own', 'chk-own', 'baseline', 'proposal', 0, 3)"
            )
        )

    daily = _query(
        "SELECT calls, cache_read_tokens, cache_creation_tokens, provider, batch_calls, cache_cost_usd "
        "FROM ops_llm_daily WHERE purpose = 'cached_probe'",
    )
    recent = _query(
        "SELECT batch, cache_read_tokens, provider FROM ops_llm_calls_recent "
        "WHERE purpose = 'cached_probe' ORDER BY batch",
    )
    proposals = _query(
        "SELECT id, check_evaluations, check_runs_per_arm, check_attempts, check_cost_usd, "
        "check_samples_baseline, check_samples_candidate FROM ops_proposals_recent",
    )
    checks = _query(
        "SELECT trigger_kind, status, evaluations, no_signal, attempts, cost_usd FROM ops_memory_checks_daily",
    )

    assert daily["rows"] == [[2, 800, 100, "anthropic", 1, pytest.approx(cache_cost, abs=1e-6)]]
    assert recent["rows"] == [[False, 400, "anthropic"], [True, 400, "anthropic"]]
    assert proposals["rows"] == [["prop-org", 1, 3, 5, 0.5, 3, 2]]
    assert checks["rows"] == [["proposal", "unverified", 1, 1, 5, 0.5]]


def test_memory_views_show_organisation_memory_only(seeded_app_both):
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_signals (id, source, thread_id, signal_ordinal, prompt_version, signal_kind, subject, "
                "statement, origin, owner_user_id) VALUES "
                "('sig-org', 'chat', 't1', 0, 5, 'correction', 'secret subject', 'secret statement', 'session_analysis', NULL), "
                "('sig-own', 'chat', 't2', 0, 6, 'correction', 'mine', 'mine', 'personal_capture', 'analyst1'), "
                "('sig-orphan', 'chat', 't3', 0, 6, 'correction', 'mine', 'mine', 'personal_capture', NULL)"
            )
        )
        conn.execute(sa.text("UPDATE memory_signals SET consumed_by_proposal_id = 'prop-own' WHERE id = 'sig-org'"))
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) VALUES "
                "('prop-org', 'create', 'unverified', 'secret subject', "
                'CAST(\'{"scope": "all", "title": "secret title"}\' AS jsonb)), '
                "('prop-own', 'create', 'unverified', 'mine', CAST('{\"scope\": \"user:analyst1\"}' AS jsonb))"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) VALUES "
                "('prop-gone', 'create', 'unverified', 'mine', CAST('{\"scope\": \"user:analyst1\"}' AS jsonb))"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_items (id, current_revision, provenance, scope_kind, scope_user_id) VALUES "
                "('item-org', 1, 'session', 'all', NULL), ('item-own', 1, 'session', 'user', 'analyst1')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, scope, proposal_id) VALUES "
                "('rev-org', 'item-org', 1, 'secret title', 'secret statement', 'all', 'prop-org'), "
                "('rev-own', 'item-own', 1, 'mine', 'mine', 'user:analyst1', 'prop-own')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_checks (id, question, expectations, origin, proposal_id, item_id, status, "
                "runs_per_check) VALUES "
                "('chk-org', 'q', CAST('{}' AS jsonb), 'authored', 'prop-org', NULL, 'active', 1), "
                "('chk-own', 'q', CAST('{}' AS jsonb), 'authored', 'prop-own', NULL, 'active', 1), "
                "('chk-mixed', 'q', CAST('{}' AS jsonb), 'authored', 'prop-own', 'item-org', 'active', 1), "
                "('chk-gone', 'q', CAST('{}' AS jsonb), 'authored', 'prop-gone', NULL, 'active', 1), "
                "('chk-none', 'q', CAST('{}' AS jsonb), 'authored', NULL, NULL, 'active', 1)"
            )
        )
        conn.execute(sa.text("DELETE FROM improvement_proposals WHERE id = 'prop-gone'"))
        conn.execute(
            sa.text(
                "INSERT INTO memory_item_usage (source, thread_id, item_id, revision, kind) VALUES "
                "('chat', 'u1', 'item-org', 1, 'delivered'), ('chat', 'u2', 'item-own', 1, 'delivered')"
            )
        )

    signals = _query("SELECT id FROM ops_signals_recent")
    counts = _query("SELECT SUM(n) FROM ops_signal_counts")
    proposals = _query("SELECT id, scope FROM ops_proposals_recent")
    items = _query("SELECT id, scope, proposal_id FROM ops_memory_items_recent")
    checks = _query("SELECT id FROM ops_memory_checks_active ORDER BY 1")
    consumed = _query("SELECT consumed_by_proposal_id FROM ops_signals_recent")
    delivered = _query("SELECT SUM(items_delivered) FROM ops_memory_delivered_daily")

    assert signals["rows"] == [["sig-org"]]
    assert counts["rows"] == [[1]]
    assert proposals["rows"] == [["prop-org", "all"]]
    assert items["rows"] == [["item-org", "all", "prop-org"]]
    assert checks["rows"] == [["chk-org"]]
    assert consumed["rows"] == [[None]]
    assert delivered["rows"] == [[1]]


def test_account_id_reaches_the_views_for_people_only(seeded_app_both):
    from app.chat.manager import ChatManager, enforce_sender_limits
    from app.chat.tool_runtime import chat_config
    from app.coordination.factory import reset_coordination_for_tests

    users_repo().create_service_account(id="ops-bot", email="ops-bot@service.local", name="Ops bot")
    person = "analyst1"
    llm_calls_repo().insert_batch(
        [
            _call(user_id=person),
            _call(user_id=person),
            _call(user_id="ops-bot"),
            _call(user_id=None),
            _call(user_id=person, purpose=min(PERSONAL_PURPOSES)),
            _call(user_id=person, purpose="standing_instruction_capture"),
        ]
    )

    calls = _query("SELECT account_id FROM ops_llm_calls_recent")["rows"]
    assert sorted(r[0] or "" for r in calls) == ["", "", person, person]
    daily = _query("SELECT account_id, calls, output_tokens FROM ops_llm_user_daily")["rows"]
    assert daily == [[person, 2, 40]]

    sessions = chat_session_repo()
    sessions.create_session(user_email="analyst@test.com", surface=Surface.WEB, session_id="s-cap")
    reset_coordination_for_tests()
    config = dataclasses.replace(chat_config(), daily_anthropic_spend_usd=5.0)
    for email in ("analyst@test.com", "ops-bot@service.local", "nobody@example.com"):
        ChatManager._record_daily_spend(email, 5.2)
        with pytest.raises(RuntimeError, match="daily_budget_exhausted"):
            asyncio.run(enforce_sender_limits(sessions, config, email, "s-cap"))
    reset_coordination_for_tests()
    refusals = _query("SELECT account_id, cap_usd, spent_usd, surface, harness FROM ops_cap_refusals_recent")["rows"]
    assert refusals == [[person, 5.0, 5.2, "web", config.harness]]


def test_cap_refusals_follow_the_llm_calls_retention_and_the_account_purge(seeded_app_both):
    from src.audit_retention import prune_trail
    from src.repositories import chat_cap_refusals_repo

    refusals = chat_cap_refusals_repo()
    refusals.record("analyst1", 5.0, 5.2, "web", "claude")
    refusals.record("other-user", 5.0, 5.2, "web", "claude")
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_cap_refusals (id, created_at, user_id, cap_usd, spent_usd) "
                "VALUES ('old', now() - interval '40 days', 'analyst1', 5, 5)"
            )
        )

    assert prune_trail("llm_calls", retention_days=30)["pruned"] == 1
    assert refusals.delete_for_user("analyst1") == 1
    assert _query("SELECT user_id FROM chat_cap_refusals")["rows"] == [["other-user"]]
