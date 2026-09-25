"""The `agent_runs` write path's edge cases — the ones a happy-path test misses.

Every case here is a defect found in review on the wave-1 branch, pinned so
it cannot come back. They share a shape: the run record is written from
seams whose *ordinary* behaviour is obvious and whose *edge* behaviour is
where the truth of the record is decided.

The repository behaviour lives in `tests/db_pg/test_agent_runs_pg.py`; these
are pure-function assertions that need no backend.
"""

from __future__ import annotations

import json
from datetime import UTC

import pytest

from app.worker.kinds import SCHEMA_VALIDATION_ERROR_PREFIX
from app.worker.runtime import _parse_schema_validation_error


class TestTheSchemaValidationPayloadSurvives:
    """A schema-validation failure is the one failure holding a finished,
    PAID turn — its session, usage and raw answer must reach the run row."""

    def test_the_structured_body_is_recovered(self):
        body = {
            "code": "schema_validation_failed",
            "message": "answer is not valid JSON",
            "session_id": "sess_1",
            "usage": {"input": 10_000, "output": 20, "cache_read": 5, "cache_creation": 1},
            "raw_answer": "not json at all",
        }
        parsed = _parse_schema_validation_error(f"{SCHEMA_VALIDATION_ERROR_PREFIX}{json.dumps(body)}")
        assert parsed is not None
        assert parsed["session_id"] == "sess_1"
        assert parsed["usage"]["input"] == 10_000
        assert parsed["answer"] == "not json at all"
        assert parsed["message"] == "answer is not valid JSON"

    def test_an_ordinary_error_is_left_alone(self):
        # No prefix -> the caller keeps the plain message rather than
        # inventing a session and usage that were never recorded.
        assert _parse_schema_validation_error("boom, the sandbox died") is None

    def test_a_malformed_payload_does_not_raise(self):
        assert _parse_schema_validation_error(f"{SCHEMA_VALIDATION_ERROR_PREFIX}{{not json") is None
        assert _parse_schema_validation_error(f"{SCHEMA_VALIDATION_ERROR_PREFIX}[1, 2]") is None


class TestTheJobToRunStatusMap:
    def test_the_worker_and_run_vocabularies_are_kept_apart(self):
        # A job is `completed` (it ran to the end); a run `succeeded` (it
        # produced an answer). Later waves add run statuses with no job
        # counterpart, so these must not be assumed identical.
        from app.worker.runtime import _RUN_STATUS_FOR_JOB_STATUS

        assert _RUN_STATUS_FOR_JOB_STATUS["completed"] == "succeeded"
        assert _RUN_STATUS_FOR_JOB_STATUS["failed"] == "failed"
        # Anything else is not a terminal job outcome and must not close a run.
        assert _RUN_STATUS_FOR_JOB_STATUS.get("running") is None
        assert _RUN_STATUS_FOR_JOB_STATUS.get("queued") is None


class TestTheBackfillReadsTheStatusTheJobsTableActuallyWrites:
    """`complete()` writes `done`; `completed` exists only in the public job
    serialization. Filtering on the API's word skipped every successful
    historical run and reconstructed only failures."""

    def test_done_maps_to_succeeded(self):
        from scripts.backfill_agent_runs import _STATUS_MAP

        assert _STATUS_MAP["done"] == "succeeded"
        assert _STATUS_MAP["failed"] == "failed"
        # The API's word must not be the one we filter on.
        assert "completed" not in _STATUS_MAP

    def test_the_batch_query_selects_both_terminal_statuses(self):
        from scripts.backfill_agent_runs import _NEXT_BATCH_SQL

        sql = str(_NEXT_BATCH_SQL)
        assert "'done'" in sql and "'failed'" in sql
        assert "'completed'" not in sql

    def test_a_successful_job_row_maps_to_a_succeeded_run(self):
        from datetime import datetime, timedelta

        from scripts.backfill_agent_runs import _row_params

        class _Row:
            id = "job_1"
            status = "done"
            payload_json = {
                "agent_id": "ag_1",
                "owner_user_id": "u_1",
                "prompt": "Review the skills.",
                "metadata": {"schedule_id": "sch_1"},
                "result": {"answer": "Reviewed 23 skills. Three are stale.", "session_id": "sess_1"},
            }
            created_at = datetime(2026, 9, 10, 2, 0, tzinfo=UTC)
            updated_at = created_at + timedelta(seconds=90)
            error = None

        params = _row_params(_Row())
        assert params is not None
        assert params["status"] == "succeeded"
        assert params["trigger_kind"] == "schedule" and params["trigger_ref"] == "sch_1"
        assert params["session_id"] == "sess_1"
        assert params["summary"] == "Reviewed 23 skills."
        assert params["duration_ms"] == 90_000
        # Reconstructed rows say so — per-run cost and true start time are
        # not recoverable from a job row.
        assert json.loads(params["outcome_json"]) == {"backfilled": True}

    def test_a_job_with_no_owner_is_skipped_rather_than_misattributed(self):
        from scripts.backfill_agent_runs import _row_params

        class _Row:
            id = "job_2"
            status = "done"
            payload_json = {"agent_id": "ag_1"}  # no owner_user_id
            created_at = None
            updated_at = None
            error = None

        assert _row_params(_Row()) is None


class TestPricingNeverDecidesWhetherTheRunIsRecorded:
    """Cost is an enrichment of the run row, not a precondition for it.

    Both close paths build the cost as a KEYWORD ARGUMENT, which Python
    evaluates before entering the frame meant to swallow a repository
    failure. A raising price lookup therefore escaped the guard: on the
    synchronous path it turned a completed, already-charged turn into a
    500 with its idempotency reservation unfulfilled; on the worker path
    it skipped the close entirely and stranded the run non-terminal.
    """

    def test_a_failing_price_lookup_is_swallowed(self, monkeypatch):
        from app.chat import agent_usage
        from app.chat.agent_run_close import measured_cost_usd

        def boom(agent_id, session_id):
            raise RuntimeError("llm_usage is unreachable")

        monkeypatch.setattr(agent_usage, "cost_usd_for_session", boom)
        assert measured_cost_usd("agent_1", "sess_1") is None

    def test_a_run_with_no_session_is_not_priced(self, monkeypatch):
        # Nothing to sum, and no reason to touch the usage table for it.
        from app.chat import agent_usage
        from app.chat.agent_run_close import measured_cost_usd

        def never(agent_id, session_id):  # pragma: no cover - must not run
            raise AssertionError("priced a run that has no session")

        monkeypatch.setattr(agent_usage, "cost_usd_for_session", never)
        assert measured_cost_usd("agent_1", None) is None
        assert measured_cost_usd("agent_1", "") is None
        assert measured_cost_usd(None, "sess_1") is None

    def test_a_working_lookup_is_passed_through(self, monkeypatch):
        from app.chat import agent_usage
        from app.chat.agent_run_close import measured_cost_usd

        monkeypatch.setattr(agent_usage, "cost_usd_for_session", lambda a, s: 0.25)
        assert measured_cost_usd("agent_1", "sess_1") == 0.25

    def test_the_sync_close_still_records_the_run_when_pricing_fails(self, monkeypatch):
        """End to end on the synchronous seam: the row lands, unpriced."""
        from app.api import agent_runtime as runtime
        from app.chat import agent_usage

        closed: list[dict] = []

        class FakeRepo:
            def close_run(self, run_id, status, **kw):
                closed.append({"id": run_id, "status": status, **kw})
                return True

        def boom(agent_id, session_id):
            raise RuntimeError("llm_usage is unreachable")

        monkeypatch.setattr(runtime, "agent_runs_repo", lambda: FakeRepo())
        monkeypatch.setattr(agent_usage, "cost_usd_for_session", boom)

        # Escaping here would propagate out of `_close_sync_run` and 500 a
        # turn the caller has already been charged for.
        runtime._close_sync_run(
            "run_1",
            {"id": "agent_1"},
            {"answer": "hi", "chat_id": "sess_1"},
            {"input": 1, "output": 2},
            200,
            {},
        )

        assert len(closed) == 1, "the unpriced run must still be recorded"
        assert closed[0]["status"] == "succeeded"
        assert closed[0]["cost_usd"] is None
        assert closed[0]["tokens_input"] == 1


class TestAnExhaustedWaitEndsTheRun:
    """A job bounds one WAIT leg, not the turn — but nothing enqueues
    another leg on its own, so a run parked `running` here has no future
    writer and would sit in-progress forever. It must end, and it must not
    claim an answer it never received."""

    def _closed(self, monkeypatch):
        from src import repositories

        calls: list[dict] = []

        class FakeRepo:
            def get_by_job_id(self, job_id):  # pragma: no cover - must not be needed
                raise AssertionError("the exhausted-wait path should close by job id")

            def close_by_job_id(self, job_id, status, **kw):
                calls.append({"job_id": job_id, "status": status, **kw})
                return True

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRepo())
        return calls

    def test_it_closes_failed_rather_than_parking_the_run(self, monkeypatch):
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={
                "answer": "",
                "session_id": "sess_1",
                "timed_out": True,
                "usage": {"input": 900, "output": 0},
            },
        )
        assert len(calls) == 1
        assert calls[0]["status"] == "failed"
        assert calls[0]["error_code"] == "wait_exhausted"
        # The chat stays reachable from the run, and the tokens the turn
        # already spent are not thrown away just because no answer arrived.
        assert calls[0]["session_id"] == "sess_1"
        assert calls[0]["tokens_input"] == 900
        assert not calls[0]["summary"], "a run with no answer must not invent one"

    def test_a_timeout_that_still_produced_an_answer_succeeds(self, monkeypatch):
        # The `done` frame can land just after the last assistant_message
        # but before the wait expires. That answer is real — serve it.
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={"answer": "the report is ready", "session_id": "sess_1", "timed_out": True},
        )
        assert calls[0]["status"] == "succeeded"
        assert calls[0]["summary"] == "the report is ready"


class TestATurnThatEndedOnAnErrorIsNotASuccess:
    """Found driving the /agents builder's Runs panel: a trigger fired, the
    engine refused the turn, the provider emitted an `error` frame then
    `done` — and the run showed `succeeded` with no answer. An unattended
    run's owner reads the run row, not the transcript."""

    def _closed(self, monkeypatch):
        from src import repositories

        calls: list[dict] = []

        class FakeRepo:
            def close_by_job_id(self, job_id, status, **kw):
                calls.append({"job_id": job_id, "status": status, **kw})
                return True

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRepo())
        return calls

    def test_the_sink_keeps_the_last_error_frame(self):
        import asyncio

        from app.chat.headless import HeadlessSink

        async def drive():
            sink = HeadlessSink()
            await sink.send_json({"type": "error", "kind": "engine_error", "message": "engine refused the turn"})
            await sink.send_json({"type": "done"})
            return sink

        sink = asyncio.run(drive())
        assert sink.answer == ""
        assert sink.error == {"kind": "engine_error", "message": "engine refused the turn"}
        assert sink.done_event.is_set()

    def test_an_error_with_no_answer_closes_the_run_failed(self, monkeypatch):
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={
                "answer": "",
                "session_id": "sess_1",
                "timed_out": False,
                "error": {"kind": "engine_error", "message": "engine turn failed: no bearer"},
            },
        )
        assert calls[0]["status"] == "failed"
        assert calls[0]["error_code"] == "engine_error"
        assert calls[0]["error_message"] == "engine turn failed: no bearer"
        assert calls[0]["session_id"] == "sess_1"

    def test_a_failed_turn_job_closes_the_run_with_its_own_kind_and_session(self, monkeypatch):
        import json as _json

        from app.chat.agent_run_close import close_agent_run_for_job
        from app.worker.kinds import TURN_FAILED_ERROR_PREFIX

        calls = self._closed(monkeypatch)
        body = {
            "code": "run_budget_exhausted",
            "message": "budget spent",
            "session_id": "sess_9",
            "usage": {"input": 5},
        }
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"}, "failed", error=TURN_FAILED_ERROR_PREFIX + _json.dumps(body)
        )
        assert calls[0]["status"] == "failed"
        assert calls[0]["error_code"] == "run_budget_exhausted"
        assert calls[0]["error_message"] == "budget spent"
        assert calls[0]["session_id"] == "sess_9"
        assert calls[0]["tokens_input"] == 5

    def test_an_error_the_turn_recovered_from_still_succeeds(self, monkeypatch):
        # e.g. a crashed runner respawned and answered after all.
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={"answer": "done", "session_id": "s", "error": {"kind": "subprocess_crashed", "message": "x"}},
        )
        assert calls[0]["status"] == "succeeded"
        assert calls[0]["error_code"] is None

    def test_the_worker_handler_carries_the_error_only_without_an_answer(self, monkeypatch):
        import asyncio
        import threading

        from app.chat import agent_usage, headless
        from app.chat import manager as chat_manager
        from app.worker import kinds

        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever, daemon=True)
        t.start()
        try:
            err = {"kind": "engine_error", "message": "boom"}
            outcomes = iter(
                [
                    {"chat_id": "c1", "answer": "", "timed_out": False, "error": err},
                    {"chat_id": "c2", "answer": "hi", "timed_out": False, "error": err},
                ]
            )

            async def fake_one_shot(manager, **kw):
                return next(outcomes)

            monkeypatch.setattr(chat_manager, "get_current_chat_manager", lambda: object())
            monkeypatch.setattr(chat_manager, "get_current_chat_loop", lambda: loop)
            monkeypatch.setattr(headless, "run_one_shot", fake_one_shot)
            monkeypatch.setattr(agent_usage, "usage_for_session", lambda a, c: {})
            monkeypatch.setattr(kinds, "_flush_usage_accumulator", lambda: None)
            payload = {"mode": "fresh", "owner_email": "o@x", "agent_id": "a1", "prompt": "p"}
            # No answer: the job FAILS, with the engine's kind and the session.
            with pytest.raises(RuntimeError) as exc:
                kinds._run_agent_response(payload)
            body = str(exc.value)
            assert body.startswith(kinds.TURN_FAILED_ERROR_PREFIX)
            parsed = json.loads(body[len(kinds.TURN_FAILED_ERROR_PREFIX) :])
            assert parsed["code"] == "engine_error" and parsed["message"] == "boom" and parsed["session_id"] == "c1"
            # An answer despite the error frame: the job completes normally.
            assert "error" not in kinds._run_agent_response(payload)
        finally:
            loop.call_soon_threadsafe(loop.stop)
            t.join(timeout=5)


class TestAStructuredOutputRunKeepsTheEngineError:
    def test_a_failed_structured_turn_reports_the_engine_error_not_a_schema_error(self, monkeypatch):
        import asyncio
        import threading

        from app.chat import agent_usage, headless
        from app.chat import manager as chat_manager
        from app.worker import kinds

        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever, daemon=True)
        t.start()
        try:
            err = {"kind": "run_budget_exhausted", "message": "budget spent"}

            async def fake_one_shot(manager, **kw):
                return {"chat_id": "c1", "answer": "", "timed_out": False, "error": err}

            monkeypatch.setattr(chat_manager, "get_current_chat_manager", lambda: object())
            monkeypatch.setattr(chat_manager, "get_current_chat_loop", lambda: loop)
            monkeypatch.setattr(headless, "run_one_shot", fake_one_shot)
            monkeypatch.setattr(agent_usage, "usage_for_session", lambda a, c: {})
            monkeypatch.setattr(kinds, "_flush_usage_accumulator", lambda: None)
            payload = {
                "mode": "fresh",
                "owner_email": "o@x",
                "agent_id": "a1",
                "prompt": "p",
                "response_format": {"type": "json_schema", "json_schema": {"name": "x", "schema": {"type": "object"}}},
            }
            with pytest.raises(RuntimeError) as exc:
                kinds._run_agent_response(payload)
            assert str(exc.value).startswith(kinds.TURN_FAILED_ERROR_PREFIX)
            assert '"code": "run_budget_exhausted"' in str(exc.value)
            assert kinds.SCHEMA_VALIDATION_ERROR_PREFIX not in str(exc.value)
        finally:
            loop.call_soon_threadsafe(loop.stop)
            t.join(timeout=5)


class TestADispatchFailureNeverStrandsARun:
    """The run row is opened BEFORE dispatch, so anything raising between
    that open and a terminal write owns a row with no job id — no worker
    will ever find it, and no later request knows it exists."""

    def test_an_unenumerated_failure_abandons_the_run_and_re_raises(self, monkeypatch):
        from app.api import agent_runtime as runtime

        closed: list[dict] = []

        class FakeRepo:
            def close_run(self, run_id, status, **kw):
                closed.append({"id": run_id, "status": status, **kw})
                return True

        monkeypatch.setattr(runtime, "agent_runs_repo", lambda: FakeRepo())

        with pytest.raises(RuntimeError, match="the jobs table is unreachable"):
            with runtime._abandon_run_on_dispatch_failure("run_1"):
                raise RuntimeError("the jobs table is unreachable")

        assert len(closed) == 1, "a failed dispatch must not leave the run queued"
        assert closed[0]["id"] == "run_1"
        assert closed[0]["error_code"] == "dispatch_failed"
        assert "the jobs table is unreachable" in closed[0]["error_message"]

    def test_a_clean_dispatch_writes_nothing(self, monkeypatch):
        from app.api import agent_runtime as runtime

        def never():  # pragma: no cover - must not run
            raise AssertionError("a successful dispatch must not touch the run row")

        monkeypatch.setattr(runtime, "agent_runs_repo", never)
        with runtime._abandon_run_on_dispatch_failure("run_1"):
            pass

    def test_a_run_that_was_never_opened_is_not_invented(self, monkeypatch):
        from app.api import agent_runtime as runtime

        def never():  # pragma: no cover - must not run
            raise AssertionError("there is no run row to close")

        monkeypatch.setattr(runtime, "agent_runs_repo", never)
        with pytest.raises(RuntimeError), runtime._abandon_run_on_dispatch_failure(None):
            raise RuntimeError("boom")


class TestReconciliationCoversTheWholeBindingWindow:
    """A job enqueue wakes an idle worker at once, so the worker can reach a
    job before the run row knows its id. Reconciliation has to cover BOTH
    states the job can already be in by then, not only the terminal one."""

    def _repos(self, monkeypatch, job_status, *, payload=None):
        from src import repositories

        marked: list[str] = []
        closed: list[dict] = []

        class FakeJobs:
            def get(self, job_id):
                return {
                    "id": job_id,
                    "kind": "agent_response",
                    "status": job_status,
                    "payload_json": payload or {},
                    "error": None,
                }

        class FakeRuns:
            def mark_running_by_job_id(self, job_id):
                marked.append(job_id)
                return True

            def close_by_job_id(self, job_id, status, **kw):
                closed.append({"job_id": job_id, "status": status, **kw})
                return True

        monkeypatch.setattr(repositories, "jobs_repo", lambda: FakeJobs())
        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRuns())
        return marked, closed

    def test_a_job_already_running_moves_its_run_off_queued(self, monkeypatch):
        from app.chat.agent_run_close import reconcile_run_with_job

        marked, closed = self._repos(monkeypatch, "running")
        reconcile_run_with_job("job_1")
        # Without this the run sits `queued` for the whole execution and
        # then jumps straight to a terminal status: the worker's own
        # mark_running fired before the binding existed and found no row.
        assert marked == ["job_1"]
        assert closed == [], "a running job must not be closed early"

    def test_a_still_queued_job_is_left_alone(self, monkeypatch):
        from app.chat.agent_run_close import reconcile_run_with_job

        marked, closed = self._repos(monkeypatch, "queued")
        reconcile_run_with_job("job_1")
        assert marked == [] and closed == []

    def test_a_finished_job_closes_its_run(self, monkeypatch):
        from app.chat.agent_run_close import reconcile_run_with_job

        marked, closed = self._repos(
            monkeypatch, "done", payload={"result": {"answer": "done", "session_id": "sess_1"}}
        )
        reconcile_run_with_job("job_1")
        assert marked == []
        assert closed and closed[0]["status"] == "succeeded"


class TestABindingThatDidNotHappenIsNotPretendedAway:
    """`job_id` is the ONLY link the worker has back to the run — it marks
    running, closes and reconciles by job id. A binding that silently did
    not happen therefore does not degrade gracefully; it manufactures a row
    nothing can ever reach."""

    def _runtime(self, monkeypatch, *, attach):
        from app.api import agent_runtime as runtime

        closed: list[dict] = []

        class FakeRepo:
            def attach_job(self, run_id, job_id):
                return attach(run_id, job_id)

            def close_run(self, run_id, status, **kw):
                closed.append({"id": run_id, "status": status, **kw})
                return True

        monkeypatch.setattr(runtime, "agent_runs_repo", lambda: FakeRepo())
        return runtime, closed

    def test_a_binding_that_updated_no_row_retires_the_run(self, monkeypatch):
        runtime, closed = self._runtime(monkeypatch, attach=lambda r, j: False)
        monkeypatch.setattr(runtime, "reconcile_run_with_job", lambda j: (_ for _ in ()).throw(AssertionError()))
        runtime._bind_run_to_job("run_1", "job_1")
        assert len(closed) == 1, "an unbindable run must not be left queued behind a job"
        assert closed[0]["error_code"] == "attach_failed"

    def test_a_raising_binding_retires_the_run_too(self, monkeypatch):
        def boom(run_id, job_id):
            raise RuntimeError("the runs table is unreachable")

        runtime, closed = self._runtime(monkeypatch, attach=boom)
        monkeypatch.setattr(runtime, "reconcile_run_with_job", lambda j: (_ for _ in ()).throw(AssertionError()))
        runtime._bind_run_to_job("run_1", "job_1")
        assert len(closed) == 1
        assert closed[0]["error_code"] == "attach_failed"

    def test_a_successful_binding_reconciles_and_keeps_the_run(self, monkeypatch):
        reconciled: list[str] = []
        runtime, closed = self._runtime(monkeypatch, attach=lambda r, j: True)
        monkeypatch.setattr(runtime, "reconcile_run_with_job", reconciled.append)
        runtime._bind_run_to_job("run_1", "job_1")
        assert reconciled == ["job_1"]
        assert closed == []


class TestTheValidatedAnswerReachesOutcomeJson:
    """The point of `response_format` on a schedule (Part A) is a durable
    outcome a LATER scheduled run can read back via `GET /api/v1/agents/
    {slug}/runs/{run_id}`. `_run_agent_response` (app/worker/kinds.py)
    already validates the final answer against `response_format` and folds
    the parsed object into its own result as `result["parsed"]` on success —
    this is the read-back half: `close_agent_run_for_job` must persist that
    into `agent_runs.outcome_json`, and must never persist an unvalidated
    or invalid shape."""

    def _closed(self, monkeypatch):
        import src.repositories as repositories

        calls: list[dict] = []

        class FakeRepo:
            def close_by_job_id(self, job_id, status, **kw):
                calls.append({"job_id": job_id, "status": status, **kw})
                return True

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRepo())
        return calls

    def test_a_validated_answer_is_persisted_as_the_outcome(self, monkeypatch):
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={
                "answer": '{"summary": "ok"}',
                "session_id": "sess_1",
                "usage": {"input": 10, "output": 5},
                "timed_out": False,
                "parsed": {"summary": "ok"},
            },
        )
        assert calls[0]["status"] == "succeeded"
        assert calls[0]["outcome"] == {"summary": "ok"}

    def test_a_run_flagged_needs_attention_keeps_its_validated_outcome(self, monkeypatch):
        """`needs_attention` (an unattended turn auto-denied a tool call) flags a
        run that COMPLETED with an answer for review — the validated answer is
        real, so the demotion must not drop it."""
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={
                "answer": '{"summary": "ok"}',
                "session_id": "sess_1",
                "usage": {},
                "timed_out": False,
                "parsed": {"summary": "ok"},
                "unattended_denials": 1,
                "unattended_denied_tool": "Bash",
            },
        )
        assert calls[0]["status"] == "needs_attention"
        assert calls[0]["attention_reason"]
        assert calls[0]["outcome"] == {"summary": "ok"}

    def test_an_outcome_the_store_refuses_costs_the_run_its_outcome_not_its_status(self, monkeypatch):
        """The outcome is written from model output; a value the JSON column
        cannot take must never keep a finished run non-terminal."""
        import src.repositories as repositories
        from app.chat.agent_run_close import close_agent_run_for_job

        calls: list[dict] = []

        class RefusingRepo:
            def close_by_job_id(self, job_id, status, **kw):
                calls.append({"job_id": job_id, "status": status, **kw})
                if kw.get("outcome") is not None:
                    raise RuntimeError("cannot store this value")
                return True

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: RefusingRepo())
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={
                "answer": '{"a": 1}',
                "session_id": "sess_1",
                "usage": {},
                "timed_out": False,
                "parsed": {"a": 1},
            },
        )
        assert [c["outcome"] for c in calls] == [{"a": 1}, None]
        assert calls[-1]["status"] == "succeeded"

    def test_no_response_format_means_no_outcome(self, monkeypatch):
        """A run with no schema requested never sets result["parsed"] at
        all — a bare text answer must not be manufactured into an outcome."""
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "completed",
            result={"answer": "plain text answer", "session_id": "sess_1", "usage": {}},
        )
        assert calls[0]["status"] == "succeeded"
        assert calls[0]["outcome"] is None

    def test_a_schema_validation_failure_does_not_persist_an_invalid_shape(self, monkeypatch):
        """A validation failure never reaches this branch with a `parsed`
        result at all — `_run_agent_response` raised instead of returning
        one — so the raw, unvalidated answer must never land in
        outcome_json under the guise of a successful outcome."""
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        error_body = {
            "code": "schema_validation_failed",
            "message": "answer does not match schema",
            "session_id": "sess_1",
            "usage": {"input": 10, "output": 5},
            "raw_answer": '{"summary": 123}',
        }
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "failed",
            error=f"{SCHEMA_VALIDATION_ERROR_PREFIX}{json.dumps(error_body)}",
        )
        assert calls[0]["status"] == "failed"
        assert calls[0]["error_code"] == "schema_validation_failed"
        assert calls[0]["outcome"] is None

    def test_an_evaluator_outage_files_the_paid_turn_under_its_own_code(self, monkeypatch):
        """The answer could not be CHECKED because the evaluator itself failed: the run failed for
        that, and the finished, paid turn's session, usage and answer must not be lost with it."""
        from app.chat.agent_run_close import close_agent_run_for_job
        from app.worker.kinds import EVALUATOR_UNAVAILABLE_ERROR_PREFIX

        calls = self._closed(monkeypatch)
        error_body = {
            "code": "evaluator_unavailable",
            "message": "the answer could not be checked against the schema: the evaluator could not be started",
            "session_id": "sess_1",
            "usage": {"input": 10, "output": 5},
            "raw_answer": '{"summary": "the quarter went well"}',
        }
        close_agent_run_for_job(
            {"id": "job_1", "kind": "agent_response"},
            "failed",
            error=f"{EVALUATOR_UNAVAILABLE_ERROR_PREFIX}{json.dumps(error_body)}",
        )
        assert calls[0]["status"] == "failed"
        assert calls[0]["error_code"] == "evaluator_unavailable"
        assert calls[0]["session_id"] == "sess_1"
        assert calls[0]["outcome"] is None
        assert "the quarter went well" in (calls[0]["summary"] or "")

    def test_an_ordinary_failure_has_no_outcome_either(self, monkeypatch):
        from app.chat.agent_run_close import close_agent_run_for_job

        calls = self._closed(monkeypatch)
        close_agent_run_for_job({"id": "job_1", "kind": "agent_response"}, "failed", error="boom")
        assert calls[0]["status"] == "failed"
        assert calls[0]["outcome"] is None
