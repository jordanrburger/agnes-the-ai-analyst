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

from fastapi.testclient import TestClient


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestLlmCostGating:
    def test_non_admin_is_refused(self, seeded_app):
        c: TestClient = seeded_app["client"]
        r = c.get("/api/admin/telemetry/llm-cost", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code in (401, 403)

    def test_anonymous_is_refused(self, seeded_app):
        c: TestClient = seeded_app["client"]
        assert c.get("/api/admin/telemetry/llm-cost").status_code in (401, 403)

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
    def test_non_admin_is_refused(self, seeded_app):
        c: TestClient = seeded_app["client"]
        r = c.get("/api/admin/telemetry/llm-calls", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code in (401, 403)

    def test_answers_a_typed_501_on_duckdb_even_with_no_id(self, seeded_app):
        """No session/turn/job/user id given — on Postgres this would be a
        400 (the ``one of ... is required`` check), but the repo dependency
        raises first on DuckDB, so it is a 501 here regardless."""
        c: TestClient = seeded_app["client"]
        r = c.get("/api/admin/telemetry/llm-calls", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 501, r.text
        assert r.json()["error"] == "requires_postgres_backend"


class TestFeedbackGating:
    def test_non_admin_is_refused(self, seeded_app):
        c: TestClient = seeded_app["client"]
        r = c.get("/api/admin/telemetry/feedback", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code in (401, 403)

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
    def test_non_admin_is_refused(self, seeded_app):
        c: TestClient = seeded_app["client"]
        r = c.get("/api/admin/telemetry/web-journeys", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code in (401, 403)

    def test_anonymous_is_refused(self, seeded_app):
        c: TestClient = seeded_app["client"]
        assert c.get("/api/admin/telemetry/web-journeys").status_code in (401, 403)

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
