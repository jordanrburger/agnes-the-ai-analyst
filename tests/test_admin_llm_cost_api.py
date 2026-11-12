"""``GET /api/admin/telemetry/llm-cost|llm-calls|feedback|web-journeys`` —
admin gate and the typed 501 on the frozen DuckDB backend (LLM observability
design 2026-09-08 §3.4/§3.5; web-journeys is #2951 phase 1).

``llm_calls_repo()``, ``chat_message_feedback_repo()`` and
``web_journeys_repo()`` are Postgres-only under the A3 ratchet, resolved as
FastAPI dependencies, so on a DuckDB-backed instance every one of these four
routes fails clean BEFORE any query parameter is even looked at — a bad
``window``/``by`` still 501s here, never a 400. The 400s themselves, and the
actual grouping/paging/filtering, are asserted on Postgres in
``tests/db_pg/test_admin_llm_cost_pg.py``; web-journeys' percentile math is
asserted on Postgres in ``tests/db_pg/test_web_journeys_pg.py`` (the route
above it is a thin, storage-agnostic projection, covered below with a faked
repo instead of a second live-Postgres suite).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import build_record
from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("path", "token_key", "expected"),
    [
        pytest.param("/api/admin/telemetry/llm-cost", "analyst_token", 403, id="llm-cost-non_admin"),
        pytest.param("/api/admin/telemetry/llm-cost", None, 401, id="llm-cost-anonymous"),
        pytest.param("/api/admin/telemetry/llm-calls", "analyst_token", 403, id="llm-calls-non_admin"),
        pytest.param("/api/admin/telemetry/llm-calls", None, 401, id="llm-calls-anonymous"),
        pytest.param("/api/admin/telemetry/feedback", "analyst_token", 403, id="feedback-non_admin"),
        pytest.param("/api/admin/telemetry/feedback", None, 401, id="feedback-anonymous"),
        pytest.param("/api/admin/telemetry/web-journeys", "analyst_token", 403, id="web-journeys-non_admin"),
        pytest.param("/api/admin/telemetry/web-journeys", None, 401, id="web-journeys-anonymous"),
    ],
)
def test_telemetry_route_gate(seeded_app, path, token_key, expected):
    c: TestClient = seeded_app["client"]
    headers = _auth(seeded_app[token_key]) if token_key else {}
    assert c.get(path, headers=headers).status_code == expected


class TestLlmCostGating:
    def test_answers_a_typed_501_on_duckdb(self, seeded_app):
        c: TestClient = seeded_app["client"]
        r = c.get("/api/admin/telemetry/llm-cost", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 501, r.text
        assert r.json()["error"] == "requires_postgres_backend"

    def test_a_bad_window_or_by_still_501s_before_validation(self, seeded_app):
        c: TestClient = seeded_app["client"]
        r = c.get(
            "/api/admin/telemetry/llm-cost",
            params={"window": "nonsense", "by": "nonsense"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 501, r.text
        assert r.json()["error"] == "requires_postgres_backend"


class TestLlmCallsGating:
    def test_answers_a_typed_501_on_duckdb_even_with_no_id(self, seeded_app):
        """No session/turn/job/user id given — on Postgres this would be a
        400 (the ``one of ... is required`` check), but the repo dependency
        raises first on DuckDB, so it is a 501 here regardless."""
        c: TestClient = seeded_app["client"]
        r = c.get("/api/admin/telemetry/llm-calls", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 501, r.text
        assert r.json()["error"] == "requires_postgres_backend"


class TestFeedbackGating:
    def test_answers_a_typed_501_on_duckdb(self, seeded_app):
        c: TestClient = seeded_app["client"]
        r = c.get("/api/admin/telemetry/feedback", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 501, r.text
        assert r.json()["error"] == "requires_postgres_backend"


class _StubChatRepo:
    """Minimal stand-in for ChatRepository.cost_breakdown — lets the
    chat-cost note assertion below run without needing a live Postgres."""

    def cost_breakdown(self, *, since=None, user_email=None, limit=50):
        return []


class TestChatCostNotesPointAtLlmCost:
    def test_chat_cost_notes_mention_the_cross_workload_view(self, seeded_app):
        c: TestClient = seeded_app["client"]
        c.app.state.chat_repo = _StubChatRepo()  # restored by the fixture's teardown
        r = c.get("/api/admin/telemetry/chat-cost", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200, r.text
        notes = r.json()["notes"]
        assert any("llm-cost" in n for n in notes), notes


class TestWebJourneysGating:
    def test_answers_a_typed_501_on_duckdb(self, seeded_app):
        c: TestClient = seeded_app["client"]
        r = c.get("/api/admin/telemetry/web-journeys", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 501, r.text
        assert r.json()["error"] == "requires_postgres_backend"

    def test_a_bad_window_still_501s_before_validation(self, seeded_app):
        c: TestClient = seeded_app["client"]
        r = c.get(
            "/api/admin/telemetry/web-journeys",
            params={"window": "nonsense"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 501, r.text
        assert r.json()["error"] == "requires_postgres_backend"


class _StubWebJourneysRepo:
    """A fake ``web_journeys_repo()`` standing in for Postgres — lets the
    route's own projection logic (dropping ``low_sample`` from each journey
    dict, turning it into a note, the empty-window note) run provably
    without a live Postgres. The percentile math itself is
    ``tests/db_pg/test_web_journeys_pg.py``'s job, not this route's."""

    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def summary(self, since):
        return self._rows


class TestWebJourneysProjection:
    def _get(self, seeded_app, rows: list[dict], window: str = "7d"):
        from app.api.admin_usage import _web_journeys_repo

        c: TestClient = seeded_app["client"]
        c.app.dependency_overrides[_web_journeys_repo] = lambda: _StubWebJourneysRepo(rows)
        try:
            return c.get(
                "/api/admin/telemetry/web-journeys",
                params={"window": window},
                headers=_auth(seeded_app["admin_token"]),
            )
        finally:
            c.app.dependency_overrides.pop(_web_journeys_repo, None)

    def test_bad_window_is_400_past_the_repo_dependency(self, seeded_app):
        r = self._get(seeded_app, [], window="nonsense")
        assert r.status_code == 400, r.text

    def test_empty_window_notes_no_samples(self, seeded_app):
        r = self._get(seeded_app, [])
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["journeys"] == []
        assert any("No web-journey samples" in n for n in body["notes"])

    def test_low_sample_journey_is_listed_but_flagged_in_notes(self, seeded_app):
        rows = [
            {
                "journey": "chat_open",
                "n": 3,
                "p50_ms": None,
                "p75_ms": None,
                "p95_ms": None,
                "long_tasks_mean": None,
                "long_task_ms_p95": None,
                "layout_shift_p75": None,
                "low_sample": True,
            }
        ]
        r = self._get(seeded_app, rows)
        assert r.status_code == 200, r.text
        body = r.json()
        assert len(body["journeys"]) == 1
        assert body["journeys"][0]["journey"] == "chat_open"
        assert "low_sample" not in body["journeys"][0]
        assert any("chat_open" in n and "fewer than 5" in n for n in body["notes"])

    def test_a_normal_sample_journey_carries_no_low_sample_note(self, seeded_app):
        rows = [
            {
                "journey": "chat_load",
                "n": 50,
                "p50_ms": 100.0,
                "p75_ms": 150.0,
                "p95_ms": 300.0,
                "long_tasks_mean": 0.5,
                "long_task_ms_p95": 80.0,
                "layout_shift_p75": 0.02,
                "low_sample": False,
            }
        ]
        r = self._get(seeded_app, rows)
        assert r.status_code == 200, r.text
        body = r.json()
        expected = {k: v for k, v in rows[0].items() if k != "low_sample"}
        assert body["journeys"] == [expected]
        assert body["notes"] == []


COST_PATH = "/api/admin/telemetry/llm-cost"


def _h(app):
    return {"Authorization": f"Bearer {app['admin_token']}"}


def _seed(*calls):
    from src.repositories import llm_calls_repo

    rows = []
    for workload, purpose, model, tokens, status, error_type in calls:
        usage = {"input_tokens": tokens, "output_tokens": 10, "cache_read_tokens": 0, "cache_creation_tokens": 0}
        record = build_record(
            kind="generation",
            context=LlmCallContext(workload=workload, purpose=purpose),
            provider="anthropic",
            upstream="anthropic",
            model_requested=model,
            model_response=model,
            usage=usage,
            latency_ms=5,
            status=status,
            error_type=error_type,
        )
        rows.append(record.to_row())
    llm_calls_repo().insert_batch(rows)


def _pg_only(app):
    if app["backend"] != "pg":
        pytest.skip("llm_calls is Postgres-only")


def _cost(app, by="workload"):
    resp = app["client"].get(COST_PATH, params={"window": "all", "by": by}, headers=_h(app))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _group(body, key):
    return next(g for g in body["groups"] if g["key"] == key)


def test_llm_cost_counts_failures_apart(seeded_app_both):
    _pg_only(seeded_app_both)
    _seed(
        ("session_analysis", "session_facets", "claude-haiku-5-5", 100, "ok", None),
        ("session_analysis", "session_facets", "claude-haiku-5-5", 0, "error", "LLMModelNotFoundError"),
        ("session_analysis", "session_facets", "claude-haiku-5-5", 50, "incomplete", None),
    )
    group = _group(_cost(seeded_app_both, by="model"), "claude-haiku-5-5")
    assert group["calls"] == 1
    assert group["failed_calls"] == 1
    assert group["incomplete_calls"] == 1
    assert group["error_types"] == ["LLMModelNotFoundError"]
    assert group["input_tokens"] == 150


def test_llm_cost_error_types_come_from_failed_calls_only(seeded_app_both):
    _pg_only(seeded_app_both)
    _seed(("session_analysis", "session_facets", "claude-haiku-5-5", 50, "incomplete", "Interrupted"))
    group = _group(_cost(seeded_app_both, by="model"), "claude-haiku-5-5")
    assert group["failed_calls"] == 0
    assert group["incomplete_calls"] == 1
    assert group["error_types"] == []


def test_llm_cost_model_with_only_failures(seeded_app_both):
    _pg_only(seeded_app_both)
    _seed(("session_analysis", "session_facets", "claude-haiku-5.5", 0, "error", "LLMModelNotFoundError"))
    body = _cost(seeded_app_both, by="model")
    group = _group(body, "claude-haiku-5.5")
    assert (group["calls"], group["failed_calls"]) == (0, 1)
    assert body["totals"]["failed_calls"] == 1
    assert body["totals"]["incomplete_calls"] == 0
