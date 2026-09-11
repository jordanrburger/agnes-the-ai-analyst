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
        from datetime import datetime, timedelta, timezone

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
            created_at = datetime(2026, 9, 10, 2, 0, tzinfo=timezone.utc)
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
