"""``agent_runs`` — the record of one agent execution, on Postgres.

PG-side by necessity, not preference: ``agent_runs`` is a Postgres-only
table (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"), so
Postgres is the only backend any of this can run on. No DuckDB sibling to
parametrize against, hence the PG-only shape of
``tests/db_pg/test_semantic_feedback_pg.py`` rather than the cross-engine
contract shape.

What is pinned here is the behaviour the write path depends on, not the
column list: the terminal-close guard (several worker paths funnel into one
close and must not double-write), attention as a DERIVED predicate, and
keyset paging that cannot drop a row when a run opens mid-scroll.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.repositories import agent_runs_pg

REPO_ROOT = Path(__file__).resolve().parents[2]

_T0 = datetime(2026, 9, 10, 2, 0, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine_at_head):
    from src.repositories.agent_runs_pg import AgentRunsPgRepository

    return AgentRunsPgRepository(pg_engine_at_head)


def _open(repo, run_id="run_1", *, agent="ag_1", owner="u_owner", kind="schedule", started=None, **kw):
    repo.open_run(
        id=run_id,
        agent_id=agent,
        owner_user_id=owner,
        trigger_kind=kind,
        prompt="Review the installed skills.",
        started_at=started or _T0,
        **kw,
    )
    return run_id


def _live_agent(pg_engine_at_head, agent="ag_1", *, owner="u_owner"):
    """An agent row the schedule can belong to. Attention is scoped to what
    the owner can still SEE, and the Schedules page lists a schedule only
    while its agent is live — so the badge's predicate joins agents too."""
    from src.repositories.agents_pg import AgentsPgRepository

    repo = AgentsPgRepository(pg_engine_at_head)
    if repo.get_by_id(agent) is None:
        repo.create(id=agent, owner_user_id=owner, name=agent, slug=agent, status="ready")
    return agent


def _live_schedule(pg_engine_at_head, sid="sch_1", *, agent="ag_1"):
    """A schedule row for attention runs to hang off: the badge counts only
    runs whose schedule still exists (there is nothing else to open, pause or
    edit), so every attention test needs one — on a live agent."""
    from src.repositories.agent_schedules_pg import AgentSchedulesPgRepository

    _live_agent(pg_engine_at_head, agent)
    AgentSchedulesPgRepository(pg_engine_at_head).create(
        id=sid, agent_id=agent, name=sid, schedule="daily 06:00", prompt="p"
    )
    return sid


@pytest.mark.parametrize("kind", ["schedule", "api"])
def test_closing_run_does_not_create_retired_scheduled_result_jobs(repo, pg_engine_at_head, kind):
    import sqlalchemy as sa

    from app.chat.agent_run_close import run_close_terms

    run_id = _open(repo, kind=kind)
    _, fields = run_close_terms(
        {"id": "source-job", "payload_json": {"origin": kind}}, "completed", result={"answer": "Saved result"}
    )
    assert repo.close_run(run_id, "succeeded", **fields)
    assert not repo.close_run(run_id, "succeeded", **fields)
    with pg_engine_at_head.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT count(*) FROM jobs WHERE kind='agent-schedule-result-post'")).scalar_one() == 0
        )


def test_terminal_run_close_rolls_back_with_its_transaction(repo, pg_engine_at_head):
    run_id = _open(repo)
    with pytest.raises(RuntimeError, match="abort close"), pg_engine_at_head.begin() as conn:
        assert agent_runs_pg.close_run_row_on(conn, run_id, "succeeded")
        raise RuntimeError("abort close")
    assert repo.get(run_id)["status"] == "queued"


class TestOpeningARun:
    def test_a_run_exists_from_dispatch_not_from_completion(self, repo):
        # The whole point of opening at dispatch: a queued run is a VISIBLE
        # run, not a gap that only becomes real once a worker finishes it.
        _open(repo, "run_1", kind="schedule", trigger_ref="sch_nightly", job_id="job_1")
        row = repo.get("run_1")
        assert row is not None
        assert row["status"] == "queued"
        assert row["trigger_kind"] == "schedule"
        assert row["trigger_ref"] == "sch_nightly"
        assert row["job_id"] == "job_1"
        assert row["started_at"] is not None
        # Nothing terminal has happened yet.
        assert row["finished_at"] is None
        assert row["duration_ms"] is None
        assert row["summary"] is None

    def test_get_by_job_id_finds_the_run_the_worker_holds(self, repo):
        # The worker knows a job id, never a run id — this lookup is what
        # makes the close path possible at all.
        _open(repo, "run_1", job_id="job_abc")
        assert repo.get_by_job_id("job_abc")["id"] == "run_1"
        assert repo.get_by_job_id("job_missing") is None

    def test_get_by_job_id_returns_the_newest_when_a_job_id_repeats(self, repo):
        # `job_id` carries no uniqueness constraint, so the lookup must be
        # deterministic rather than whichever row the planner happens to hit.
        _open(repo, "run_old", job_id="job_x", started=_T0)
        _open(repo, "run_new", job_id="job_x", started=_T0 + timedelta(hours=1))
        assert repo.get_by_job_id("job_x")["id"] == "run_new"

    def test_attach_job_binds_a_job_opened_after_the_run(self, repo):
        # The sync /responses path only learns a job id if its wait times out
        # and degrades to background — the run was already open by then.
        _open(repo, "run_1", kind="api")
        assert repo.get("run_1")["job_id"] is None
        repo.attach_job("run_1", "job_late")
        assert repo.get("run_1")["job_id"] == "job_late"


class TestClosingARun:
    def test_close_records_the_outcome_and_derives_duration(self, repo):
        _open(repo, "run_1", started=_T0)
        closed = repo.close_run(
            "run_1",
            "succeeded",
            summary="Reviewed 23 skills.",
            session_id="sess_1",
            outcome={"answer_chars": 812},
            tokens_input=128_000,
            tokens_output=3_400,
            tokens_cache_read=96_000,
            tokens_cache_creation=1_200,
            cost_usd=0.41,
            finished_at=_T0 + timedelta(seconds=252),
        )
        assert closed is True
        row = repo.get("run_1")
        assert row["status"] == "succeeded"
        assert row["summary"] == "Reviewed 23 skills."
        assert row["session_id"] == "sess_1"
        assert row["outcome_json"] == {"answer_chars": 812}
        assert row["tokens_cache_read"] == 96_000
        # Money is NUMERIC in the column and must read back as a plain float,
        # because every consumer is a JSON response body.
        assert isinstance(row["cost_usd"], float)
        assert row["cost_usd"] == pytest.approx(0.41)
        # Derived in SQL from the row's own started_at — the caller does not
        # reliably know when the run was opened.
        assert row["duration_ms"] == 252_000

    def test_the_refused_tool_is_kept_as_data(self, repo):
        """0173: "Allow the tool it needed" opens the approvals list on it."""
        _open(repo, "run_1", started=_T0)
        repo.close_run(
            "run_1", "needs_attention", attention_reason="auto-denied", attention_tool="mcp__agnes__artifact_comment"
        )
        assert repo.get("run_1")["attention_tool"] == "mcp__agnes__artifact_comment"
        _open(repo, "run_2", started=_T0)
        repo.close_run("run_2", "succeeded")
        assert repo.get("run_2")["attention_tool"] is None

    @pytest.mark.parametrize(
        "outcome",
        ["hello", "true", "123", "null", '{"a": 1}', "", 7, 3.5, True, False, 0, ["a", 1], {"n": None}],
    )
    def test_any_validated_json_value_reads_back_unchanged(self, repo, outcome):
        """A schema-validated answer is ANY JSON value. The JSON column comes back
        already decoded, so a string outcome must not be parsed a second time
        (`"true"` -> True, `"hello"` -> None)."""
        _open(repo, "run_1")
        assert repo.close_run("run_1", "succeeded", outcome=outcome) is True
        read = repo.get("run_1")["outcome_json"]
        assert read == outcome
        assert type(read) is type(outcome)

    def test_an_outcome_the_column_cannot_store_does_not_keep_the_run_open(self, repo):
        from sqlalchemy.exc import DataError

        from app.chat.agent_run_close import close_run_with_outcome_fallback

        _open(repo, "run_1")
        # The premise: Postgres refuses a NUL inside a JSON string, and the failed
        # UPDATE takes the terminal status down with it.
        with pytest.raises(DataError):
            repo.close_run("run_1", "succeeded", outcome="a\u0000b")
        assert repo.get("run_1")["status"] == "queued"
        # The fallback closes the run WITHOUT the outcome instead of stranding it.
        assert close_run_with_outcome_fallback(repo.close_run, "run_1", "succeeded", outcome="a\u0000b", summary="done")
        row = repo.get("run_1")
        assert row["status"] == "succeeded"
        assert row["summary"] == "done"
        assert row["outcome_json"] is None

    def test_a_second_close_cannot_overwrite_a_committed_outcome(self, repo):
        # Four worker paths reach a terminal agent_response outcome, and a
        # late shutdown notify can arrive after a result is already
        # committed. The guard is what makes that harmless.
        _open(repo, "run_1")
        assert repo.close_run("run_1", "succeeded", summary="First and final.") is True
        assert repo.close_run("run_1", "failed", summary="Late duplicate.", error_code="boom") is False
        row = repo.get("run_1")
        assert row["status"] == "succeeded"
        assert row["summary"] == "First and final."
        assert row["error_code"] is None

    def test_close_by_job_id_is_the_workers_entry_point(self, repo):
        _open(repo, "run_1", job_id="job_1", started=_T0)
        assert repo.close_by_job_id("job_1", "failed", error_code="budget_exhausted") is True
        row = repo.get("run_1")
        assert row["status"] == "failed"
        assert row["error_code"] == "budget_exhausted"

    def test_close_by_job_id_is_a_no_op_for_an_unknown_job(self, repo):
        # A job with no run row (anything enqueued before this table existed)
        # must not raise into the worker's finalization path.
        assert repo.close_by_job_id("job_never_seen", "succeeded") is False

    def test_close_preserves_values_it_was_not_given(self, repo):
        # COALESCE semantics: a close that knows the session but not the cost
        # must not blank a cost an earlier write recorded.
        _open(repo, "run_1")
        repo.close_run("run_1", "running", session_id="sess_1", tokens_input=10)
        # (`running` is non-terminal, so a real close still lands.)
        repo.close_run("run_1", "succeeded", summary="Done.")
        row = repo.get("run_1")
        assert row["session_id"] == "sess_1"
        assert row["tokens_input"] == 10
        assert row["summary"] == "Done."

    def test_mark_running_by_job_id_is_what_the_worker_can_reach(self, repo):
        # A worker holds a job id, never a run id — without this the
        # advertised `running` state could never occur for a scheduled or
        # background run.
        _open(repo, "run_1", job_id="job_1")
        assert repo.mark_running_by_job_id("job_1") is True
        assert repo.get("run_1")["status"] == "running"
        # Idempotent, and silent about a job with no run.
        assert repo.mark_running_by_job_id("job_1") is False
        assert repo.mark_running_by_job_id("job_unknown") is False

    def test_mark_running_only_advances_a_queued_run(self, repo):
        _open(repo, "run_1")
        assert repo.mark_running("run_1") is True
        assert repo.get("run_1")["status"] == "running"
        assert repo.mark_running("run_1") is False


class TestAttention:
    def test_a_question_and_a_failure_both_ask_for_the_owner(self, repo, pg_engine_at_head):
        """Two schedules, one asking each: the list has both runs and the
        COUNT is two — it counts schedules (distinct causes), not runs."""
        sid = _live_schedule(pg_engine_at_head)
        sid2 = _live_schedule(pg_engine_at_head, "sch_2")
        _open(repo, "run_ask", trigger_ref=sid)
        _open(repo, "run_bad", trigger_ref=sid2)
        _open(repo, "run_ok", trigger_ref=sid)
        repo.close_run("run_ask", "needs_input", attention_reason="Open revisions for all three?")
        repo.close_run("run_bad", "failed", error_code="budget_exhausted")
        repo.close_run("run_ok", "succeeded")

        ids = {r["id"] for r in repo.list_attention_for_owner("u_owner")}
        assert ids == {"run_ask", "run_bad"}
        assert repo.count_attention_for_owner("u_owner") == 2

    def test_only_a_run_the_activity_page_can_show_asks_for_the_owner(self, repo, pg_engine_at_head):
        """The badge counts runs a reader can act on from /agents/schedules —
        a schedule's, while that schedule exists. A chat turn that failed did
        so in front of the person typing it; an API caller got its error
        back; a webhook or delegation records no run yet and has no row; a
        deleted schedule's run has nothing left to pause, edit or open.
        Counting any of them lit the rail with a number the page could not
        show. Per-row `needs_attention` stays true — the run is still failed
        and unacknowledged — it is the OWNER-level set that is narrowed."""
        from src.agent_runs import ATTENTION_TRIGGER_KINDS, needs_attention

        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_live", trigger_ref=sid)
        _open(repo, "run_orphan", trigger_ref="sch_deleted")
        _open(repo, "run_chat", kind="chat")
        _open(repo, "run_api", kind="api")
        _open(repo, "run_manual", kind="manual")
        _open(repo, "run_hook", kind="webhook")
        _open(repo, "run_deleg", kind="delegation")
        for rid in ("run_live", "run_orphan", "run_chat", "run_api", "run_manual", "run_hook", "run_deleg"):
            repo.close_run(rid, "failed", error_code="boom")

        assert [r["id"] for r in repo.list_attention_for_owner("u_owner")] == ["run_live"]
        assert repo.count_attention_for_owner("u_owner") == 1
        assert needs_attention(repo.get("run_chat")) is True, "the row itself still says so"
        assert needs_attention(repo.get("run_orphan")) is True
        assert set(ATTENTION_TRIGGER_KINDS) == {"schedule"}

    def test_the_count_is_schedules_not_runs(self, repo, pg_engine_at_head):
        """One schedule failing every night against one dead token is one
        problem — a count that climbed by one per morning was counting the
        same broken thing repeatedly. The LIST still carries every run."""
        sid = _live_schedule(pg_engine_at_head)
        for i in range(3):
            _open(repo, f"run_{i}", trigger_ref=sid)
            repo.close_run(f"run_{i}", "failed", error_code="boom")

        assert len(repo.list_attention_for_owner("u_owner")) == 3
        assert repo.count_attention_for_owner("u_owner") == 1

    def test_deleting_the_schedule_stops_its_old_failures_asking(self, repo, pg_engine_at_head):
        from src.repositories.agent_schedules_pg import AgentSchedulesPgRepository

        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_bad", trigger_ref=sid)
        repo.close_run("run_bad", "failed", error_code="boom")
        assert repo.count_attention_for_owner("u_owner") == 1

        AgentSchedulesPgRepository(pg_engine_at_head).delete(sid)

        assert repo.count_attention_for_owner("u_owner") == 0

    def test_runs_are_counted_per_schedule_whatever_their_outcome(self, repo, pg_engine_at_head):
        """`run_count` is every run recorded for the schedule — the number an
        opened row uses to say how many lie behind the few it shows — so it
        counts successes and acknowledged failures alike, unlike attention."""
        sid = _live_schedule(pg_engine_at_head)
        # The failure is the NEWEST run: a failure a later success followed
        # would stop asking (TestALaterSuccessClearsEarlierFailures).
        for i, status in enumerate(["succeeded", "succeeded", "failed"]):
            _open(repo, f"run_{i}", trigger_ref=sid, started=_T0 + timedelta(hours=i))
            repo.close_run(f"run_{i}", status, error_code="boom" if status == "failed" else None)
        _open(repo, "run_manual", kind="manual", started=_T0 + timedelta(hours=9))

        assert repo.count_runs_by_schedule("u_owner") == {sid: 3}
        assert repo.count_attention_by_schedule("u_owner") == {sid: 1}

    def test_the_span_covers_exactly_the_runs_still_asking(self, repo, pg_engine_at_head):
        """When a schedule's unseen problems started and last happened — over
        the same runs `count_attention_by_schedule` counts, not the capped
        list, so an old first failure is never lost to paging."""
        sid = _live_schedule(pg_engine_at_head)
        for i, status in enumerate(["failed", "failed", "failed"]):
            _open(repo, f"run_{i}", trigger_ref=sid, started=_T0 + timedelta(hours=i))
            repo.close_run(f"run_{i}", status, error_code="boom")
        repo.acknowledge("run_0", "u_owner")

        span = repo.attention_span_by_schedule("u_owner")

        assert span == {sid: (_T0 + timedelta(hours=1), _T0 + timedelta(hours=2))}
        assert set(span) == set(repo.count_attention_by_schedule("u_owner"))

    def test_deleting_the_agent_stops_its_schedules_asking_even_if_a_row_survives(self, repo, pg_engine_at_head):
        """The Schedules page lists a schedule only while its agent is live.
        If the agent is soft-deleted but its schedule row outlives the cascade
        (a half-finished delete), the badge must not keep saying "1" over a
        table that has nothing to show for it."""
        from src.repositories.agents_pg import AgentsPgRepository

        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_bad", trigger_ref=sid)
        repo.close_run("run_bad", "failed", error_code="boom")
        assert repo.count_attention_for_owner("u_owner") == 1

        AgentsPgRepository(pg_engine_at_head).soft_delete("ag_1")

        assert repo.count_attention_for_owner("u_owner") == 0
        assert repo.list_attention_for_owner("u_owner") == []

    def test_acknowledging_clears_it_without_changing_the_outcome(self, repo, pg_engine_at_head):
        sid = _live_schedule(pg_engine_at_head)
        from src.agent_runs import needs_attention

        _open(repo, "run_ask", trigger_ref=sid)
        repo.close_run("run_ask", "needs_input", attention_reason="Which two?")
        assert needs_attention(repo.get("run_ask")) is True

        assert repo.acknowledge("run_ask", "u_owner") is True
        row = repo.get("run_ask")
        # The run still failed/asked — acknowledging is about the human, not
        # about rewriting what happened.
        assert row["status"] == "needs_input"
        assert row["attention_reason"] == "Which two?"
        assert row["acknowledged_by"] == "u_owner"
        assert needs_attention(row) is False
        assert repo.count_attention_for_owner("u_owner") == 0
        # Idempotent: a second acknowledge is not a second event.
        assert repo.acknowledge("run_ask", "u_someone_else") is False
        assert repo.get("run_ask")["acknowledged_by"] == "u_owner"

    def test_attention_is_scoped_to_one_owner(self, repo, pg_engine_at_head):
        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_mine", owner="u_owner", trigger_ref=sid)
        _open(repo, "run_theirs", owner="u_other", trigger_ref=sid)
        repo.close_run("run_mine", "failed")
        repo.close_run("run_theirs", "failed")
        assert [r["id"] for r in repo.list_attention_for_owner("u_owner")] == ["run_mine"]
        assert repo.count_attention_for_owner("u_other") == 1


class TestALaterSuccessClearsEarlierFailures:
    """Decision D1 (docs/superpowers/plans/2026-09-25-scheduled-agents-ux.md):
    once a schedule's run succeeds, its EARLIER unseen failures stop asking.
    They stay in the history, stamped as cleared by the later run, so what
    happened is never rewritten — only who still needs to be told."""

    def _fail(self, repo, rid, sid, hours, status="failed"):
        _open(repo, rid, trigger_ref=sid, started=_T0 + timedelta(hours=hours))
        repo.close_run(rid, status, error_code="boom" if status == "failed" else None)

    def test_a_success_clears_the_earlier_failures_of_its_schedule(self, repo, pg_engine_at_head):
        from src.agent_runs import SUPERSEDED_BY, needs_attention

        sid = _live_schedule(pg_engine_at_head)
        self._fail(repo, "run_1", sid, 1)
        self._fail(repo, "run_2", sid, 2, status="needs_attention")
        assert repo.count_attention_for_owner("u_owner") == 1

        self._fail(repo, "run_ok", sid, 3, status="succeeded")

        assert repo.count_attention_for_owner("u_owner") == 0
        assert repo.list_attention_for_owner("u_owner") == []
        for rid in ("run_1", "run_2"):
            row = repo.get(rid)
            assert needs_attention(row) is False
            assert row["acknowledged_by"] == SUPERSEDED_BY
        assert repo.get("run_1")["status"] == "failed", "the history is not rewritten"

    def test_it_leaves_other_schedules_alone(self, repo, pg_engine_at_head):
        sid = _live_schedule(pg_engine_at_head)
        other = _live_schedule(pg_engine_at_head, "sch_2")
        self._fail(repo, "run_other", other, 1)
        self._fail(repo, "run_ok", sid, 2, status="succeeded")
        assert repo.count_attention_by_schedule("u_owner") == {other: 1}

    def test_a_failure_that_started_after_the_success_keeps_asking(self, repo, pg_engine_at_head):
        """Two runs overlapping: the success started first and finished last.
        The later-started failure is news the success does not answer."""
        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_ok", trigger_ref=sid, started=_T0 + timedelta(hours=1))
        self._fail(repo, "run_late", sid, 2)
        repo.close_run("run_ok", "succeeded")
        assert repo.count_attention_by_schedule("u_owner") == {sid: 1}

    @pytest.mark.parametrize("status", ["failed", "needs_attention", "needs_input", "cancelled"])
    def test_only_a_success_clears(self, repo, pg_engine_at_head, status):
        sid = _live_schedule(pg_engine_at_head)
        self._fail(repo, "run_1", sid, 1)
        _open(repo, "run_2", trigger_ref=sid, started=_T0 + timedelta(hours=2))
        repo.close_run("run_2", status, error_code="boom")
        assert repo.get("run_1")["acknowledged_at"] is None

    def test_a_person_s_dismissal_is_kept(self, repo, pg_engine_at_head):
        sid = _live_schedule(pg_engine_at_head)
        self._fail(repo, "run_1", sid, 1)
        repo.acknowledge("run_1", "u_owner")
        self._fail(repo, "run_ok", sid, 2, status="succeeded")
        assert repo.get("run_1")["acknowledged_by"] == "u_owner"

    def test_a_success_of_a_non_schedule_run_clears_nothing(self, repo, pg_engine_at_head):
        """Chat and API runs never asked for attention at the owner level, and
        their `trigger_ref` is a session id — a different namespace."""
        sid = _live_schedule(pg_engine_at_head)
        self._fail(repo, "run_1", sid, 1)
        _open(repo, "run_chat", kind="chat", trigger_ref=sid, started=_T0 + timedelta(hours=2))
        repo.close_run("run_chat", "succeeded")
        assert repo.count_attention_for_owner("u_owner") == 1

    def test_the_worker_s_job_close_clears_too(self, repo, pg_engine_at_head, monkeypatch):
        """End to end through the path a scheduled run actually closes on —
        `close_agent_run_for_job` → `close_by_job_id` → `close_run` — not only
        the repo method, so the clearing cannot live on a path nothing uses."""
        from app.chat.agent_run_close import close_agent_run_for_job
        from src import repositories

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: repo)
        sid = _live_schedule(pg_engine_at_head)
        self._fail(repo, "run_1", sid, 1)
        _open(repo, "run_ok", trigger_ref=sid, started=_T0 + timedelta(hours=2), job_id="job_ok")

        close_agent_run_for_job(
            {"kind": "agent_response", "id": "job_ok", "payload_json": {}},
            "completed",
            result={"answer": "All clear.", "usage": {}},
        )

        assert repo.get("run_ok")["status"] == "succeeded"
        assert repo.count_attention_for_owner("u_owner") == 0

    def test_clearing_rides_the_close_and_does_not_repeat(self, repo, pg_engine_at_head):
        """A second close of an already-terminal run is refused by the guard,
        so it cannot clear anything a person has re-opened since."""
        sid = _live_schedule(pg_engine_at_head)
        self._fail(repo, "run_ok", sid, 2, status="succeeded")
        self._fail(repo, "run_after", sid, 3)
        assert repo.close_run("run_ok", "succeeded") is False
        assert repo.count_attention_for_owner("u_owner") == 1


class TestARunSomeoneStartedIsNotNews:
    """Decision D5: a Run now that fails is watched by the person who clicked
    it, so it does not light the badge — a sweep's failure still does."""

    def test_a_run_now_failure_asks_nobody(self, repo, pg_engine_at_head):
        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_now", trigger_ref=sid, triggered_by_user_id="u_owner")
        repo.close_run("run_now", "failed", error_code="boom")
        assert repo.count_attention_for_owner("u_owner") == 0
        assert repo.count_attention_by_schedule("u_owner") == {}

    def test_a_sweep_failure_still_does(self, repo, pg_engine_at_head):
        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_swept", trigger_ref=sid)
        repo.close_run("run_swept", "failed", error_code="boom")
        assert repo.count_attention_for_owner("u_owner") == 1

    def test_a_watched_failure_is_never_labelled_cleared(self, repo, pg_engine_at_head):
        """A Run now that failed never asked, so a later success must not
        stamp it — it would read "Cleared by a later run" about a run nobody
        was ever told about."""
        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_now", trigger_ref=sid, triggered_by_user_id="u_owner", started=_T0)
        repo.close_run("run_now", "failed", error_code="boom")
        _open(repo, "run_ok", trigger_ref=sid, started=_T0 + timedelta(hours=1))
        repo.close_run("run_ok", "succeeded")
        assert repo.get("run_now")["acknowledged_at"] is None

    def test_a_run_now_success_still_clears_earlier_sweep_failures(self, repo, pg_engine_at_head):
        """Pressing Run now after fixing the cause and seeing it succeed is
        the problem answered — D1 applies whoever started the run."""
        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_swept", trigger_ref=sid, started=_T0)
        repo.close_run("run_swept", "failed", error_code="boom")
        _open(repo, "run_now", trigger_ref=sid, triggered_by_user_id="u_owner", started=_T0 + timedelta(hours=1))
        repo.close_run("run_now", "succeeded")
        assert repo.count_attention_for_owner("u_owner") == 0


class TestTheRowAndTheBadgeAgree:
    """`asks_owner` (per row) and `_ATTENTION_SQL` (the badge) are two
    spellings of one rule; on the same runs they must give the same answer,
    or a page would mark a run the badge is not counting."""

    def test_one_answer_on_every_kind_of_run(self, repo, pg_engine_at_head):
        from src.agent_runs import asks_owner

        sid = _live_schedule(pg_engine_at_head)
        # The success comes FIRST: a later one would clear the rest (D1).
        cases = [
            ("r_ok", {"trigger_ref": sid}, "succeeded"),
            ("r_sweep", {"trigger_ref": sid}, "failed"),
            ("r_ask", {"trigger_ref": sid}, "needs_input"),
            ("r_flag", {"trigger_ref": sid}, "needs_attention"),
            ("r_now", {"trigger_ref": sid, "triggered_by_user_id": "u_owner"}, "failed"),
            ("r_chat", {"kind": "chat"}, "failed"),
            ("r_api", {"kind": "api"}, "failed"),
            ("r_hook", {"kind": "webhook", "triggered_by_user_id": "u_owner"}, "failed"),
            ("r_seen", {"trigger_ref": sid}, "failed"),
        ]
        for i, (rid, kw, status) in enumerate(cases):
            _open(repo, rid, started=_T0 - timedelta(hours=20 - i), **kw)
            repo.close_run(rid, status, error_code="boom" if status == "failed" else None)
        repo.acknowledge("r_seen", "u_owner")

        counted = {r["id"] for r in repo.list_attention_for_owner("u_owner")}
        per_row = {rid for rid, _, _ in cases if asks_owner(repo.get(rid))}

        assert per_row == counted == {"r_sweep", "r_ask", "r_flag"}


class TestDismissingManyAtOnce:
    """`acknowledge_attention_for_owner` — "Dismiss all", and a row's Dismiss,
    as one statement over exactly the set the badge counts."""

    def test_it_clears_everything_the_badge_counts(self, repo, pg_engine_at_head):
        sid, sid2 = _live_schedule(pg_engine_at_head), _live_schedule(pg_engine_at_head, "sch_2")
        for i, ref in enumerate([sid, sid, sid2]):
            _open(repo, f"run_{i}", trigger_ref=ref, started=_T0 + timedelta(hours=i))
            repo.close_run(f"run_{i}", "failed", error_code="boom")

        assert repo.acknowledge_attention_for_owner("u_owner", "u_owner") == 3
        assert repo.count_attention_for_owner("u_owner") == 0
        assert repo.get("run_0")["status"] == "failed"
        assert repo.get("run_0")["acknowledged_by"] == "u_owner"

    def test_one_schedule_only(self, repo, pg_engine_at_head):
        sid, sid2 = _live_schedule(pg_engine_at_head), _live_schedule(pg_engine_at_head, "sch_2")
        for rid, ref in (("run_a", sid), ("run_b", sid2)):
            _open(repo, rid, trigger_ref=ref)
            repo.close_run(rid, "failed", error_code="boom")

        assert repo.acknowledge_attention_for_owner("u_owner", "u_owner", trigger_ref=sid) == 1
        assert repo.count_attention_by_schedule("u_owner") == {sid2: 1}

    def test_it_never_reaches_what_the_badge_does_not_count(self, repo, pg_engine_at_head):
        """Another owner's runs, a chat turn's failure and a deleted schedule's
        run are outside the predicate, so a bulk dismiss cannot touch them."""
        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_theirs", owner="u_other", trigger_ref=sid)
        _open(repo, "run_chat", kind="chat")
        _open(repo, "run_orphan", trigger_ref="sch_deleted")
        for rid in ("run_theirs", "run_chat", "run_orphan"):
            repo.close_run(rid, "failed", error_code="boom")

        assert repo.acknowledge_attention_for_owner("u_owner", "u_owner") == 0
        for rid in ("run_theirs", "run_chat", "run_orphan"):
            assert repo.get(rid)["acknowledged_at"] is None

    def test_a_second_call_is_a_no_op(self, repo, pg_engine_at_head):
        sid = _live_schedule(pg_engine_at_head)
        _open(repo, "run_1", trigger_ref=sid)
        repo.close_run("run_1", "failed", error_code="boom")
        repo.acknowledge_attention_for_owner("u_owner", "u_owner")
        assert repo.acknowledge_attention_for_owner("u_owner", "someone") == 0
        assert repo.get("run_1")["acknowledged_by"] == "u_owner"


class TestNewestAskingRunPerSchedule:
    def test_every_asking_schedule_gets_its_newest_run_uncapped(self, repo, pg_engine_at_head):
        """Under the capped owner-wide list, one schedule's burst pushed
        another's older problem off the page (Devin Review on #3066)."""
        import sqlalchemy as sa

        with pg_engine_at_head.begin() as c:
            c.execute(
                sa.text(
                    "INSERT INTO agents (id, owner_user_id, name, slug, status, created_at, updated_at) VALUES ('ag_n','u_owner','n','n','ready',now(),now()) ON CONFLICT DO NOTHING"
                )
            )
            for sid in ("s_old", "s_burst"):
                c.execute(
                    sa.text(
                        "INSERT INTO agent_schedules (id, agent_id, name, schedule, prompt, enabled, created_at, updated_at) VALUES (:i,'ag_n',:i,'every 1h','p',true,now(),now()) ON CONFLICT DO NOTHING"
                    ),
                    {"i": sid},
                )
        for rid, ref, hours in (("old_1", "s_old", 50), ("burst_1", "s_burst", 2), ("burst_2", "s_burst", 1)):
            repo.open_run(
                id=rid,
                agent_id="ag_n",
                owner_user_id="u_owner",
                trigger_kind="schedule",
                prompt="p",
                trigger_ref=ref,
                started_at=_T0 + timedelta(hours=100 - hours),
            )
            repo.close_run(rid, "failed", error_code="boom")
        newest = repo.newest_attention_by_schedule("u_owner")
        assert newest["s_old"]["id"] == "old_1"
        assert newest["s_burst"]["id"] == "burst_2"


class TestListing:
    def test_runs_come_back_newest_first_for_one_agent_only(self, repo):
        for i in range(3):
            _open(repo, f"run_{i}", agent="ag_1", started=_T0 + timedelta(hours=i))
        _open(repo, "run_other", agent="ag_2")
        assert [r["id"] for r in repo.list_for_agent("ag_1")] == ["run_2", "run_1", "run_0"]

    def test_filters_narrow_by_status_and_trigger(self, repo):
        _open(repo, "run_sched", kind="schedule")
        _open(repo, "run_manual", kind="manual")
        repo.close_run("run_sched", "failed")
        repo.close_run("run_manual", "succeeded")
        assert [r["id"] for r in repo.list_for_agent("ag_1", status="failed")] == ["run_sched"]
        assert [r["id"] for r in repo.list_for_agent("ag_1", trigger_kind="manual")] == ["run_manual"]

    def test_chat_turns_do_not_drown_out_what_ran_unattended(self, repo):
        """#2594 made a chat turn a run, which is most of the rows on a busy
        instance. The kind is what keeps "what did my agents do overnight" a
        question this table can still answer."""
        _open(repo, "run_chat", kind="chat", session_id="chat_abc")
        _open(repo, "run_sched", kind="schedule")
        assert [r["id"] for r in repo.list_for_agent("ag_1", trigger_kind="chat")] == ["run_chat"]
        assert [r["id"] for r in repo.list_for_agent("ag_1", trigger_kind="schedule")] == ["run_sched"]
        # The transcript stays reachable from the chat run.
        assert repo.get("run_chat")["session_id"] == "chat_abc"

    def test_keyset_paging_does_not_drop_a_row_when_a_run_opens_mid_scroll(self, repo):
        # The reason this is keyset and not OFFSET: with OFFSET, a run opened
        # between page 1 and page 2 shifts every later row down one and the
        # row on the boundary is never served.
        for i in range(4):
            _open(repo, f"run_{i}", started=_T0 + timedelta(hours=i))
        page1 = repo.list_for_agent("ag_1", limit=2)
        assert [r["id"] for r in page1] == ["run_3", "run_2"]

        _open(repo, "run_new", started=_T0 + timedelta(hours=9))  # arrives at the TOP

        last = page1[-1]
        page2 = repo.list_for_agent("ag_1", limit=2, before_started_at=last["started_at"], before_id=last["id"])
        assert [r["id"] for r in page2] == ["run_1", "run_0"]

    def test_a_page_can_be_asked_for_one_more_than_it_returns(self, repo):
        # How the endpoint decides `has_more` without lying on the last page:
        # it requests page_size + 1 and reports whether the extra row existed.
        for i in range(3):
            _open(repo, f"run_{i}", started=_T0 + timedelta(hours=i))
        assert len(repo.list_for_agent("ag_1", limit=3)) == 3  # extra row absent -> last page
        assert len(repo.list_for_agent("ag_1", limit=2 + 1)) == 3  # extra row present -> more to come

    def test_the_largest_page_can_still_prove_there_is_more_behind_it(self, repo, monkeypatch):
        # The sentinel above is only useful if it survives the clamp. Both
        # bounds used to be MAX_LIMIT, so a caller on the largest page asked
        # for MAX_LIMIT + 1 and got MAX_LIMIT back: `has_more` was then
        # always false and run MAX_LIMIT + 1 unreachable, forever.
        #
        # The bounds are shrunk rather than inserting the real 201 rows: the
        # clamp is what is under test, not the constant, and a 4-row page
        # distinguishes `min(limit, MAX_LIMIT)` from `min(limit, MAX_FETCH)`
        # exactly as well as a 200-row one — for a fortieth of the writes
        # against a Postgres shared with every other test in the shard.
        monkeypatch.setattr(agent_runs_pg, "MAX_LIMIT", 4)
        monkeypatch.setattr(agent_runs_pg, "MAX_FETCH", 5)

        for i in range(5):
            _open(repo, f"run_{i:04d}", started=_T0 + timedelta(minutes=i))
        assert len(repo.list_for_agent("ag_1", limit=5)) == 5

    def test_a_caller_still_cannot_fetch_more_than_the_sentinel(self, repo, monkeypatch):
        monkeypatch.setattr(agent_runs_pg, "MAX_LIMIT", 4)
        monkeypatch.setattr(agent_runs_pg, "MAX_FETCH", 5)

        for i in range(8):
            _open(repo, f"run_{i:04d}", started=_T0 + timedelta(minutes=i))
        assert len(repo.list_for_agent("ag_1", limit=10_000)) == 5

    def test_limit_is_bounded_so_a_caller_cannot_ask_for_the_table(self, repo):
        from src.repositories.agent_runs_pg import MAX_FETCH, MAX_LIMIT

        for i in range(3):
            _open(repo, f"run_{i}", started=_T0 + timedelta(minutes=i))
        assert len(repo.list_for_agent("ag_1", limit=10**6)) == 3
        assert len(repo.list_for_agent("ag_1", limit=0)) == 1  # clamped up to 1, never a 0-row page
        assert MAX_LIMIT >= 1
        # The fetch cap is one ABOVE the page cap on purpose: the endpoint
        # proves `has_more` by asking for one row past the page it returns,
        # and clamping both to the same number made that row unrequestable
        # at the largest page — so the caller was told there was nothing
        # more while runs sat unreachable behind it.
        assert MAX_FETCH == MAX_LIMIT + 1

    def test_deleting_an_agent_takes_its_runs(self, repo):
        _open(repo, "run_1", agent="ag_1")
        _open(repo, "run_2", agent="ag_1")
        _open(repo, "run_keep", agent="ag_2")
        assert repo.delete_for_agent("ag_1") == 2
        assert repo.get("run_1") is None
        assert repo.get("run_keep") is not None


def test_list_for_agent_filters_to_one_trigger_ref(repo):
    """ "How has THIS schedule been doing" — the activity view's expanded row.

    Paired with `trigger_kind` by callers because the ref's namespace is the
    kind: a schedule id for `schedule`, a session id for `delegation`.
    """
    for i, (ref, kind) in enumerate([("sched_a", "schedule"), ("sched_b", "schedule"), (None, "manual")]):
        repo.open_run(
            id=f"run_{i}",
            agent_id="a1",
            owner_user_id="u1",
            trigger_kind=kind,
            trigger_ref=ref,
            prompt="p",
            started_at=datetime(2026, 3, 15, 6, i, tzinfo=UTC),
        )

    rows = repo.list_for_agent("a1", trigger_kind="schedule", trigger_ref="sched_a")

    assert [r["id"] for r in rows] == ["run_0"]
    assert repo.list_for_agent("a1", trigger_ref="no-such-schedule") == []


def test_list_for_agent_filters_to_who_started_the_run(repo):
    for run_id, by in (("r_dana", "u_dana"), ("r_tomas", "u_tomas"), ("r_sched", None)):
        repo.open_run(
            id=run_id,
            agent_id="a_who",
            owner_user_id="u_dana",
            trigger_kind="manual",
            prompt="p",
            triggered_by_user_id=by,
        )

    assert [r["id"] for r in repo.list_for_agent("a_who", triggered_by_user_id="u_tomas")] == ["r_tomas"]
    assert len(repo.list_for_agent("a_who")) == 3


class TestScheduleHealthForAgents:
    def test_counts_the_last_week_of_scheduled_runs_per_agent(self, repo):
        now = _T0 + timedelta(days=10)
        _open(repo, "old", trigger_ref="s1", started=now - timedelta(days=8))
        repo.close_run("old", "failed", error_code="boom")
        for i, status in enumerate(["succeeded", "failed", "failed", "succeeded"]):
            _open(repo, f"r{i}", trigger_ref="s1", started=now - timedelta(days=3, hours=-i))
            repo.close_run(f"r{i}", status, error_code="boom" if status == "failed" else None)
        _open(repo, "chat", kind="manual", started=now - timedelta(hours=1))
        repo.close_run("chat", "failed", error_code="boom")
        _open(repo, "other", agent="ag_2", trigger_ref="s2", started=now - timedelta(days=1))

        found = repo.schedule_health_for_agents(["ag_1", "ag_2", "ag_none"], since=now - timedelta(days=7))

        assert set(found) == {"ag_1", "ag_2"}
        one = found["ag_1"]
        assert (one["runs"], one["failed"]) == (4, 2)
        assert one["last_finished_status"] == "succeeded"
        assert one["last_status"] == "succeeded"
        assert one["last_run_at"] == now - timedelta(days=3, hours=-3)
        assert found["ag_2"]["last_status"] == "queued"
        assert found["ag_2"]["last_run_at"] == now - timedelta(days=1)
        assert found["ag_2"]["last_finished_status"] is None

    def test_the_newest_finished_run_decides_failing_even_with_one_going(self, repo):
        now = _T0 + timedelta(days=1)
        _open(repo, "a", trigger_ref="s1", started=now - timedelta(hours=3))
        repo.close_run("a", "failed", error_code="boom")
        _open(repo, "b", trigger_ref="s1", started=now - timedelta(hours=2))

        found = repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))

        assert found["ag_1"]["last_finished_status"] == "failed"
        assert found["ag_1"]["last_status"] == "queued"
        assert found["ag_1"]["last_run_at"] == now - timedelta(hours=2)

    def test_an_old_run_left_going_does_not_count_once_a_newer_one_finished(self, repo):
        now = _T0 + timedelta(days=1)
        _open(repo, "orphan", trigger_ref="s1", started=now - timedelta(hours=9))
        _open(repo, "newer", trigger_ref="s1", started=now - timedelta(hours=1))
        repo.close_run("newer", "succeeded")

        found = repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))

        assert found["ag_1"]["last_status"] == "succeeded"
        assert found["ag_1"]["last_run_at"] == now - timedelta(hours=1)

    def test_any_schedule_whose_newest_run_is_still_going_counts(self, repo, pg_engine):
        now = _T0 + timedelta(days=1)
        morning = _live_schedule(pg_engine, "sch_morning")
        hourly = _live_schedule(pg_engine, "sch_hourly")
        _open(repo, "m1", trigger_ref=morning, started=now - timedelta(hours=7))
        _open(repo, "h1", trigger_ref=hourly, started=now - timedelta(minutes=5))
        repo.close_run("h1", "succeeded")
        _open(repo, "gone", trigger_ref="sch_deleted", started=now - timedelta(hours=9))
        _open(repo, "gone2", trigger_ref="sch_deleted", started=now - timedelta(hours=8))
        repo.close_run("gone2", "succeeded")

        found = repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))

        assert found["ag_1"]["last_status"] == "succeeded"
        assert found["ag_1"]["oldest_active_at"] == now - timedelta(hours=7)

    def test_a_schedule_whose_newest_run_finished_is_not_going(self, repo, pg_engine):
        now = _T0 + timedelta(days=1)
        sid = _live_schedule(pg_engine)
        _open(repo, "orphan", trigger_ref=sid, started=now - timedelta(hours=9))
        _open(repo, "newer", trigger_ref=sid, started=now - timedelta(hours=1))
        repo.close_run("newer", "succeeded")

        found = repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))

        assert found["ag_1"]["oldest_active_at"] is None

    def test_a_failure_the_owner_marked_handled_is_not_unhandled(self, repo, pg_engine):
        now = _T0 + timedelta(days=1)
        morning = _live_schedule(pg_engine, "sch_morning")
        hourly = _live_schedule(pg_engine, "sch_hourly")
        _open(repo, "m1", trigger_ref=morning, started=now - timedelta(hours=3))
        repo.close_run("m1", "failed", error_code="boom")
        _open(repo, "h1", trigger_ref=hourly, started=now - timedelta(hours=2))
        repo.close_run("h1", "failed", error_code="boom")
        repo.acknowledge("m1", "u_owner")

        found = repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))
        assert found["ag_1"]["failed_unhandled"] is True

        repo.acknowledge("h1", "u_owner")

        found = repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))
        assert found["ag_1"]["failed_unhandled"] is False
        assert found["ag_1"]["last_finished_status"] == "failed"

    def test_marking_a_schedule_handled_clears_a_failed_try_again(self, repo, pg_engine):
        now = _T0 + timedelta(days=1)
        sid = _live_schedule(pg_engine)
        _open(repo, "sched", trigger_ref=sid, started=now - timedelta(hours=3))
        repo.close_run("sched", "failed", error_code="boom")
        _open(repo, "retry", trigger_ref=sid, started=now - timedelta(hours=1), triggered_by_user_id="u_owner")
        repo.close_run("retry", "failed", error_code="boom")
        assert repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))["ag_1"]["failed_unhandled"]

        assert repo.acknowledge_attention_for_owner("u_owner", "u_owner", trigger_ref=sid) == 1

        found = repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))["ag_1"]
        assert found["failed_unhandled"] is False
        assert found["owner_notified"] is False
        assert repo.get("retry")["acknowledged_by"] == "u_owner"

    def test_marking_one_schedule_handled_leaves_the_others_failures(self, repo, pg_engine):
        now = _T0 + timedelta(days=1)
        one = _live_schedule(pg_engine, "sch_one")
        two = _live_schedule(pg_engine, "sch_two")
        _open(repo, "r1", trigger_ref=one, started=now - timedelta(hours=2), triggered_by_user_id="u_owner")
        repo.close_run("r1", "failed", error_code="boom")
        _open(repo, "r2", trigger_ref=two, started=now - timedelta(hours=1), triggered_by_user_id="u_owner")
        repo.close_run("r2", "failed", error_code="boom")

        repo.acknowledge_attention_for_owner("u_owner", "u_owner", trigger_ref=one)

        assert repo.get("r1")["acknowledged_at"] is not None
        assert repo.get("r2")["acknowledged_at"] is None

    def test_owner_notified_ignores_runs_whose_schedule_is_gone(self, repo, pg_engine):
        now = _T0 + timedelta(days=1)
        _live_agent(pg_engine)
        _open(repo, "orphan", trigger_ref="sch_deleted", started=now - timedelta(hours=1))
        repo.close_run("orphan", "failed", error_code="boom")

        found = repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))

        assert found["ag_1"]["owner_notified"] is False

    def test_no_agents_asks_nothing(self, repo):
        assert repo.schedule_health_for_agents([], since=_T0) == {}

    def test_owner_notified_while_a_run_still_asks_the_owner(self, repo, pg_engine):
        sid = _live_schedule(pg_engine)
        now = _T0 + timedelta(days=1)
        for i in range(2):
            _open(repo, f"f{i}", trigger_ref=sid, started=now - timedelta(hours=3 - i))
            repo.close_run(f"f{i}", "failed", error_code="boom")
        repo.acknowledge("f0", "u_owner")

        found = repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))

        assert found["ag_1"]["owner_notified"] is True
        assert found["ag_1"]["failed"] == 2

        repo.acknowledge("f1", "u_owner")

        assert (
            repo.schedule_health_for_agents(["ag_1"], since=now - timedelta(days=7))["ag_1"]["owner_notified"] is False
        )


def test_latest_for_trigger_returns_the_newest_run_a_schedule_caused(repo):
    """What "did it work last time" reads. Ordered by the same
    `(started_at, id)` pair as every other read, so "newest" means one thing —
    and the tiebreak matters, because a sweep dispatching two ticks inside one
    second would otherwise return an arbitrary one of them."""
    for i in range(3):
        repo.open_run(
            id=f"run_{i}",
            agent_id="a1",
            owner_user_id="u1",
            trigger_kind="schedule",
            trigger_ref="sched_a",
            prompt="p",
            started_at=datetime(2026, 3, 15, 6, i, tzinfo=UTC),
        )

    latest = repo.latest_for_trigger("schedule", "sched_a")

    assert latest is not None and latest["id"] == "run_2"


def test_latest_for_trigger_does_not_match_across_kinds(repo):
    """A schedule id and a session id are different namespaces; matching on
    the ref alone would trust them never to collide."""
    repo.open_run(
        id="run_d",
        agent_id="a1",
        owner_user_id="u1",
        trigger_kind="delegation",
        trigger_ref="shared_id",
        prompt="p",
        started_at=datetime(2026, 3, 15, 6, 0, tzinfo=UTC),
    )

    assert repo.latest_for_trigger("schedule", "shared_id") is None
    assert repo.latest_for_trigger("delegation", "shared_id") is not None


def test_latest_for_trigger_is_none_when_nothing_has_run(repo):
    assert repo.latest_for_trigger("schedule", "never_fired") is None


class TestMergingAnOutcome:
    """``merge_outcome`` — the external-outcome endpoint's write
    (autonomous-coding-agents design §G). It adds keys to ``outcome_json``;
    it never replaces what the run itself recorded."""

    def test_merge_keeps_the_runs_own_outcome(self, repo):
        _open(repo, "run_1")
        repo.close_run("run_1", "succeeded", outcome={"pr": 12})
        assert repo.merge_outcome("run_1", {"external_outcome": {"kind": "pr_merged"}}) is True
        assert repo.get("run_1")["outcome_json"] == {"pr": 12, "external_outcome": {"kind": "pr_merged"}}

    def test_a_later_merge_replaces_the_same_key(self, repo):
        _open(repo, "run_1")
        repo.merge_outcome("run_1", {"external_outcome": {"kind": "pr_merged"}})
        repo.merge_outcome("run_1", {"external_outcome": {"kind": "reverted"}})
        assert repo.get("run_1")["outcome_json"] == {"external_outcome": {"kind": "reverted"}}

    def test_a_non_object_outcome_is_kept_under_value(self, repo):
        _open(repo, "run_1")
        repo.close_run("run_1", "succeeded", outcome=["a", "b"])  # type: ignore[arg-type]
        repo.merge_outcome("run_1", {"external_outcome": {"kind": "custom"}})
        assert repo.get("run_1")["outcome_json"] == {"value": ["a", "b"], "external_outcome": {"kind": "custom"}}

    def test_an_outcome_reported_before_the_close_survives_it(self, repo):
        _open(repo, "run_1")
        repo.merge_outcome("run_1", {"external_outcome": {"kind": "pr_merged"}})
        assert repo.close_run("run_1", "succeeded", outcome={"pr": 42}) is True
        assert repo.get("run_1")["outcome_json"] == {"pr": 42, "external_outcome": {"kind": "pr_merged"}}

    def test_an_early_outcome_survives_a_non_object_close(self, repo):
        _open(repo, "run_1")
        repo.merge_outcome("run_1", {"external_outcome": {"kind": "pr_merged"}})
        repo.close_run("run_1", "succeeded", outcome=["a"])  # type: ignore[arg-type]
        assert repo.get("run_1")["outcome_json"] == {"value": ["a"], "external_outcome": {"kind": "pr_merged"}}

    def test_a_close_without_an_outcome_keeps_the_early_one(self, repo):
        _open(repo, "run_1")
        repo.merge_outcome("run_1", {"external_outcome": {"kind": "pr_merged"}})
        repo.close_run("run_1", "failed", error_code="x")
        assert repo.get("run_1")["outcome_json"] == {"external_outcome": {"kind": "pr_merged"}}

    def test_an_unknown_run_is_a_no_op(self, repo):
        assert repo.merge_outcome("run_nope", {"external_outcome": {}}) is False

    def test_the_first_step_refusal_wins_and_survives_the_close(self, repo):
        _open(repo, "run_1", session_id="s1")
        assert repo.latch_step_refusal("s1", {"code": "a", "tool": "t1"}) is True
        assert repo.latch_step_refusal("s1", {"code": "b", "tool": "t2"}) is False
        repo.merge_outcome("run_1", {"external_outcome": {"kind": "pr_merged"}})
        assert repo.close_run("run_1", "succeeded", outcome={"pr": 1}) is True
        assert repo.get("run_1")["outcome_json"] == {
            "pr": 1,
            "external_outcome": {"kind": "pr_merged"},
            "_agnes_step_refusal": {"code": "a", "tool": "t1"},
        }

    def test_a_refusal_latched_before_a_non_object_close_is_kept(self, repo):
        _open(repo, "run_1", session_id="s1")
        repo.latch_step_refusal("s1", {"code": "a", "tool": "t1"})
        repo.close_run("run_1", "succeeded", outcome=["x"])  # type: ignore[arg-type]
        assert repo.get("run_1")["outcome_json"] == {"value": ["x"], "_agnes_step_refusal": {"code": "a", "tool": "t1"}}

    def test_a_refusal_latched_after_the_run_closed_still_lands(self, repo):
        _open(repo, "run_1", session_id="s1")
        assert repo.close_run("run_1", "succeeded", outcome={"pr": 1}) is True
        assert repo.latch_step_refusal("s1", {"code": "a", "tool": "t1"}) is True
        assert repo.get("run_1")["outcome_json"] == {"pr": 1, "_agnes_step_refusal": {"code": "a", "tool": "t1"}}

    def test_a_step_answer_cannot_forge_or_block_the_step_refusal(self, repo):
        _open(repo, "run_1", session_id="s1", kind="event", trigger_ref="workflow:r1")
        repo.close_run("run_1", "succeeded", outcome={"_agnes_step_refusal": {"code": "forged"}, "ok": True})
        assert repo.get("run_1")["outcome_json"] == {"ok": True}
        assert repo.latch_step_refusal("s1", {"code": "a", "tool": "t1"}) is True
        assert repo.get("run_1")["outcome_json"] == {"ok": True, "_agnes_step_refusal": {"code": "a", "tool": "t1"}}

    def test_an_ordinary_run_keeps_a_field_with_that_name(self, repo):
        _open(repo, "run_1", session_id="s1")
        repo.close_run("run_1", "succeeded", outcome={"_agnes_step_refusal": "mine", "ok": True})
        assert repo.get("run_1")["outcome_json"] == {"_agnes_step_refusal": "mine", "ok": True}


class TestStepDataReads:
    def test_reads_are_kept_within_the_step_limits_and_survive_the_close(self, repo):
        _open(repo, "run_1", session_id="s1", kind="event", trigger_ref="workflow:r1")
        assert repo.step_data_reads("s1") == []
        assert repo.record_step_data_read("s1", {"kind": "query", "rows": 3}, max_queries=2, max_rows=10) is True
        assert repo.record_step_data_read("s1", {"kind": "query", "rows": 8}, max_queries=2, max_rows=10) is False
        assert repo.record_step_data_read("s1", {"kind": "query", "rows": 7}, max_queries=2, max_rows=10) is True
        assert repo.record_step_data_read("s1", {"kind": "query", "rows": 0}, max_queries=2, max_rows=10) is False
        repo.close_run("run_1", "succeeded", outcome={"_agnes_data_reads": [{"forged": True}], "ok": True})
        assert repo.get("run_1")["outcome_json"] == {
            "ok": True,
            "_agnes_data_reads": [{"kind": "query", "rows": 3}, {"kind": "query", "rows": 7}],
        }

    def test_a_session_outside_a_workflow_has_no_step_reads(self, repo):
        _open(repo, "run_1", session_id="s1")
        assert repo.step_data_reads("s1") is None
        assert repo.record_step_data_read("s1", {"rows": 1}, max_queries=5, max_rows=5) is None


class TestRunReport:
    def test_close_stores_the_report(self, repo):
        _open(repo, "run_1")
        repo.close_run(
            "run_1", "succeeded", summary="Two tables changed.", report_kind="findings", headline="Two tables"
        )
        row = repo.get("run_1")
        assert (row["report_kind"], row["headline"]) == ("findings", "Two tables")

    def test_an_unknown_report_kind_is_refused_by_the_database(self, repo):
        import sqlalchemy as sa

        _open(repo, "run_1")
        with pytest.raises(sa.exc.DBAPIError):
            repo.close_run("run_1", "succeeded", report_kind="bogus")

    def test_window_lists_the_owners_schedule_runs_oldest_first(self, repo):
        _open(repo, "r_in", trigger_ref="s1", started=_T0)
        repo.close_run("r_in", "succeeded", finished_at=_T0 + timedelta(minutes=5))
        _open(repo, "r_late", trigger_ref="s1", started=_T0 + timedelta(days=2))
        repo.close_run("r_late", "succeeded", finished_at=_T0 + timedelta(days=2, minutes=5))
        _open(repo, "r_live", trigger_ref="s1", started=_T0 + timedelta(hours=1))
        _open(repo, "r_chat", kind="chat", started=_T0)
        _open(repo, "r_other_owner", owner="u_other", trigger_ref="s1", started=_T0)
        got = repo.list_schedule_runs_in_window("ag_1", "u_owner", start=_T0, end=_T0 + timedelta(days=1))
        assert [r["id"] for r in got] == ["r_in", "r_live"]
        everything = repo.list_schedule_runs_in_window("ag_1", "u_owner")
        assert [r["id"] for r in everything] == ["r_in", "r_live", "r_late"]
        newest_two = repo.list_schedule_runs_in_window("ag_1", "u_owner", limit=2)
        assert [r["id"] for r in newest_two] == ["r_live", "r_late"]

    def test_next_success_id_is_the_run_that_cleared_a_failure(self, repo):
        _open(repo, "r_fail", trigger_ref="s1", started=_T0)
        repo.close_run("r_fail", "failed", finished_at=_T0 + timedelta(minutes=1))
        _open(repo, "r_ok", trigger_ref="s1", started=_T0 + timedelta(hours=1))
        repo.close_run("r_ok", "succeeded", finished_at=_T0 + timedelta(hours=1, minutes=1))
        assert repo.next_success_id("s1", _T0) == "r_ok"
        assert repo.next_success_id("s1", _T0 + timedelta(hours=2)) is None


def test_list_recent_for_owner_keeps_the_owners_agent_work_in_the_window(repo):
    _open(repo, "r_old", started=_T0 - timedelta(days=1))
    repo.close_run("r_old", "succeeded", finished_at=_T0 - timedelta(days=1, minutes=-5))
    _open(repo, "r_late_finish", started=_T0 - timedelta(hours=1))
    repo.close_run("r_late_finish", "failed", finished_at=_T0 + timedelta(minutes=10))
    _open(repo, "r_today", started=_T0 + timedelta(hours=1))
    _open(repo, "r_chat", kind="chat", started=_T0 + timedelta(hours=2))
    _open(repo, "r_other", owner="u_other", started=_T0 + timedelta(hours=3))
    _open(repo, "r_long", started=_T0 - timedelta(hours=3))
    repo.close_run("r_long", "succeeded", finished_at=_T0 + timedelta(hours=2))

    ids = [r["id"] for r in repo.list_recent_for_owner("u_owner", since=_T0)]

    assert ids == ["r_long", "r_today", "r_late_finish"]
    assert [r["id"] for r in repo.list_recent_for_owner("u_owner", since=_T0, limit=1)] == ["r_long"]


def test_latest_run_ends_reads_each_conversations_newest_run(repo):
    now = datetime.now(UTC)
    _open(repo, "older", session_id="s1", started=now - timedelta(hours=1))
    _open(repo, "newer", session_id="s1", started=now)
    _open(repo, "other", session_id="s2", started=now)
    repo.close_run("older", "failed", error_code="boom")
    repo.close_run("newer", "succeeded")

    ends = repo.latest_run_ends(["s1", "s2", "absent"])

    assert set(ends) == {"s1", "s2"}
    assert (ends["s1"]["status"], ends["s1"]["error_code"]) == ("succeeded", None)
    assert repo.latest_run_ends([]) == {}
