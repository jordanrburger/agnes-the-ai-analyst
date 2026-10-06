from __future__ import annotations

import pytest

from app.coordination.factory import reset_coordination_for_tests


@pytest.fixture(autouse=True)
def _fresh_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


class TestFailureAttentionReason:
    def test_a_run_budget_refusal_has_a_sentence_for_the_owner(self):
        from src.agent_runs import failure_attention_reason

        reason = failure_attention_reason("run_budget_exhausted")
        assert reason
        assert "run budget" in reason

    @pytest.mark.parametrize("code", [None, "", "engine_error", "job_failed", "rate_limited"])
    def test_other_failures_carry_none(self, code):
        from src.agent_runs import failure_attention_reason

        assert failure_attention_reason(code) is None


class TestClosersRecordTheReason:
    def test_the_job_closer_records_it(self, monkeypatch):
        from app.chat.agent_run_close import close_agent_run_for_job
        from src import repositories

        calls: list[dict] = []

        class FakeRepo:
            def close_by_job_id(self, job_id, status, **kw):
                calls.append({"status": status, **kw})
                return True

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRepo())
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={
                "answer": "",
                "session_id": "s1",
                "timed_out": False,
                "error": {"kind": "run_budget_exhausted", "message": "budget spent"},
            },
        )
        assert calls[0]["status"] == "failed"
        assert calls[0]["error_code"] == "run_budget_exhausted"
        assert "run budget" in calls[0]["attention_reason"]

    def test_the_job_closer_leaves_an_engine_error_without_one(self, monkeypatch):
        from app.chat.agent_run_close import close_agent_run_for_job
        from src import repositories

        calls: list[dict] = []

        class FakeRepo:
            def close_by_job_id(self, job_id, status, **kw):
                calls.append({"status": status, **kw})
                return True

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRepo())
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={"answer": "", "session_id": "s1", "error": {"kind": "engine_error", "message": "x"}},
        )
        assert calls[0]["error_code"] == "engine_error"
        assert calls[0]["attention_reason"] is None

    def test_the_sync_closer_records_it(self, monkeypatch):
        from app.api import agent_runtime as runtime

        closed: list[dict] = []

        class FakeRepo:
            def close_run(self, run_id, status, **kw):
                closed.append({"status": status, **kw})
                return True

        monkeypatch.setattr(runtime, "agent_runs_repo", lambda: FakeRepo())
        monkeypatch.setattr(runtime, "measured_cost_usd", lambda *a, **k: None)
        runtime._close_sync_run(
            "run_1",
            {"id": "agent_1"},
            {"answer": "", "chat_id": "s1"},
            {"input": 1},
            502,
            {"code": "run_budget_exhausted", "message": "budget spent"},
        )
        assert closed[0]["status"] == "failed"
        assert closed[0]["error_code"] == "run_budget_exhausted"
        assert "run budget" in closed[0]["attention_reason"]

    def test_the_chat_turn_closer_records_it(self, monkeypatch):
        from app.chat.agent_run_chat import ChatRun, close_chat_run
        from src import repositories

        closed: list[dict] = []

        class FakeRepo:
            def close_run(self, run_id, status, **kw):
                closed.append({"status": status, **kw})
                return True

            def acknowledge(self, *a, **k):
                return True

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRepo())
        close_chat_run(
            ChatRun(run_id="run_1", owner_is_chatting=True, owner_user_id="o1"),
            status="failed",
            error_code="run_budget_exhausted",
        )
        assert "run budget" in closed[0]["attention_reason"]
