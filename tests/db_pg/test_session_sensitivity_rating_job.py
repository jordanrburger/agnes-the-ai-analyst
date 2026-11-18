from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.session_sensitivity.contract import CategoryResult, Rating, error_rating
from src.session_sensitivity.policy import SensitivityConfig

NOW = datetime.now(UTC)
ENDED = NOW - timedelta(hours=2)
RUNNING = NOW - timedelta(minutes=3)


class FakeProvider:
    name = "fake"

    def __init__(self):
        self.calls = []
        self.answer = {}
        self.covered = None
        self.fail = False

    def rate(self, *, content_id, source, events, raw_lines, previous):
        self.calls.append([event.key for event in events])
        if self.fail:
            return error_rating("provider down")
        categories = {
            name: CategoryResult(score=90.0, decision="yes") if name in self.answer else CategoryResult(1.0, "no")
            for name in ("mnpi", "personal", "pii_high")
        }
        position = len(events) - 1 if self.covered is None else self.covered
        return Rating(
            status="ok",
            covered_through_key=events[position].key,
            categories=categories,
            versions={"model": "m"},
        )


@pytest.fixture
def job(pg_engine_at_head, monkeypatch):
    from app import instance_config
    from app.worker import kinds_session_sensitivity
    from src import session_purge
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository
    from src.repositories.session_classification_pg import SessionClassificationPgRepository
    from src.repositories.usage_pg import UsagePgRepository

    state = {"config": SensitivityConfig(), "withdrawn": []}
    provider = FakeProvider()
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: state["config"])
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.client_sessions_repo", lambda: ClientSessionsPgRepository(pg_engine_at_head))
    monkeypatch.setattr("src.repositories.usage_repo", lambda: UsagePgRepository(pg_engine_at_head))
    monkeypatch.setattr(kinds_session_sensitivity, "provider_for", lambda config: provider)
    monkeypatch.setattr(session_purge, "withdraw_held_signals", lambda ids: state["withdrawn"].extend(ids))
    _enabled_since(pg_engine_at_head, NOW - timedelta(days=1))

    class Job:
        engine = pg_engine_at_head

        def __init__(self):
            self.repo = repo
            self.provider = provider
            self.state = state

        def run(self, payload=None, **config):
            state["config"] = replace(SensitivityConfig(), **config)
            return kinds_session_sensitivity.run_session_sensitivity(payload or {})

        def row(self, thread_id):
            return repo.get("analyst", thread_id)

    return Job()


def _enabled_since(engine, at):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into session_sensitivity_state (key, value, updated_at) values ('enabled_since', cast(:v as jsonb), now()) "
                "on conflict (key) do update set value = excluded.value"
            ),
            {"v": f'"{at.isoformat()}"'},
        )


def _append(engine, thread_id, texts, start, *, source="telemetry", first=0):
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository, Owner
    from src.session_telemetry.events import SessionEvent

    events = [
        SessionEvent(
            client="claude_code",
            client_session_id=thread_id,
            event_key=f"k{first + index}",
            kind="prompt" if (first + index) % 2 == 0 else "response",
            occurred_at=start + timedelta(seconds=first + index),
            rank=0,
            seq=first + index,
            content=text,
        )
        for index, text in enumerate(texts)
    ]
    ClientSessionsPgRepository(engine).append(events, source=source, owner=Owner("owner", "token"))


def _attempted(engine, thread_id, *, minutes):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "update session_classification set attempted_at = now() - make_interval(mins => :m) "
                "where thread_id = :t"
            ),
            {"m": minutes, "t": thread_id},
        )


def _received(engine, thread_id, at):
    with engine.begin() as conn:
        conn.execute(
            sa.text("update client_sessions set last_received_at = :at where client_session_id = :t"),
            {"at": at, "t": thread_id},
        )


def _keys(row):
    return [pair[0] for pair in row["checked"]]


def test_unrated_session_is_rated_and_checked_part_stored(job):
    _append(job.engine, "s1", ["hello", "world", "again"], ENDED)
    assert job.run()["rated"] == 1
    row = job.row("s1")
    assert (row["status"], row["decision"], row["provider"]) == ("ok", "normal", "fake")
    assert _keys(row) == ["k0", "k1", "k2"]
    assert row["checked_chars"] == len("hello" + "world" + "again")
    assert row["last_event_at"] is not None and row["content_seen_at"] is not None
    assert "actions" in row["versions"]
    assert job.run()["rated"] == 0
    assert len(job.provider.calls) == 1


def test_partial_coverage_never_marks_more_than_covered(job):
    _append(job.engine, "s2", ["a", "b", "c", "d", "e"], ENDED)
    job.provider.covered = 2
    job.run()
    assert _keys(job.row("s2")) == ["k0", "k1", "k2"]


def test_rewritten_event_shrinks_checked_part(job):
    _append(job.engine, "s3", ["one", "two", "three"], RUNNING)
    job.run(seal_chars=1)
    assert _keys(job.row("s3")) == ["k0", "k1", "k2"]
    _append(job.engine, "s3", ["TWO rewritten"], RUNNING, source="file", first=1)
    job.provider.fail = True
    job.run()
    assert len(job.provider.calls) == 2
    assert _keys(job.row("s3")) == ["k0"]


def test_error_keeps_previous_rating_and_counts_attempts(job):
    _append(job.engine, "s4", ["a", "b"], ENDED)
    job.provider.answer = {"mnpi"}
    job.run()
    _append(job.engine, "s4", ["c"], ENDED, first=2)
    job.provider.fail = True
    assert job.run()["errors"] == 1
    assert job.run()["errors"] == 0
    _attempted(job.engine, "s4", minutes=11)
    assert job.run()["errors"] == 1
    row = job.row("s4")
    assert (row["status"], row["attempts"], row["decision"]) == ("error", 2, "restrict")
    assert _keys(row) == ["k0", "k1"]
    assert len(job.provider.calls) == 3


def test_new_sessions_go_before_retries(job, monkeypatch):
    from app.worker import kinds_session_sensitivity

    _append(job.engine, "old", ["a"], ENDED - timedelta(hours=1))
    job.provider.fail = True
    job.run()
    _attempted(job.engine, "old", minutes=60)
    _append(job.engine, "new", ["b"], ENDED)
    job.provider.fail = False
    monkeypatch.setattr(kinds_session_sensitivity, "CANDIDATE_LIMIT", 1)
    job.run()
    assert job.provider.calls[-1] == ["k0"] and job.row("new")["status"] == "ok"
    assert job.row("old")["status"] == "error"


def test_a_failing_session_records_an_error(job, monkeypatch):
    from app.worker import kinds_session_sensitivity

    def broken(thread_id, user_id):
        raise OSError("unreadable")

    _append(job.engine, "s11", ["a"], ENDED)
    monkeypatch.setattr(kinds_session_sensitivity, "session_events", broken)
    assert job.run()["errors"] == 1
    row = job.row("s11")
    assert (row["status"], row["attempts"], row["error"]) == ("error", 1, "rating failed")
    assert job.run()["errors"] == 0


def test_a_second_run_skips_while_one_holds_the_lease(job):
    _append(job.engine, "s12", ["a"], ENDED)
    with job.repo.rating_lease() as acquired:
        assert acquired
        assert job.run()["skipped"] == "already_running"
    assert job.provider.calls == []


def test_running_session_never_loosens(job):
    _append(job.engine, "s5", ["a", "b"], RUNNING)
    job.provider.answer = {"mnpi"}
    job.run(seal_chars=1)
    assert job.row("s5")["decision"] == "restrict"
    assert job.state["withdrawn"] == ["s5"]
    _append(job.engine, "s5", ["c"], RUNNING, first=2)
    job.provider.answer = set()
    job.run(seal_chars=1)
    row = job.row("s5")
    assert row["decision"] == "restrict"
    assert row["categories"]["mnpi"]["decision"] == "no"
    assert row["content_seen_at"] is None


def test_sessions_before_switch_on_are_skipped(job):
    _append(job.engine, "s6", ["old", "talk"], ENDED)
    _enabled_since(job.engine, NOW - timedelta(minutes=30))
    assert job.run()["rated"] == 0
    assert job.row("s6") is None
    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    assert job.run(window)["rated"] == 1


def test_changed_actions_redecide_stored_ratings_without_the_provider(job):
    _append(job.engine, "s7", ["a", "b"], ENDED)
    _received(job.engine, "s7", ENDED)
    job.provider.answer = {"personal"}
    job.run()
    row = job.row("s7")
    assert row["decision"] == "erase"
    assert row["erase_due_at"] == row["last_event_at"] + timedelta(minutes=30, days=7)
    result = job.run(actions={"personal": "restrict", "pii_high": "erase", "mnpi": "restrict"})
    row = job.row("s7")
    assert (result["redecided"], row["decision"], row["erase_due_at"]) == (1, "restrict", None)
    assert len(job.provider.calls) == 1
    assert job.run(actions={"personal": "erase", "pii_high": "erase", "mnpi": "restrict"})["redecided"] == 1
    assert job.row("s7")["decision"] == "erase"


def test_session_without_events_is_not_due(job):
    _append(job.engine, "s8", ["<system-reminder>only injected</system-reminder>"], ENDED)
    result = job.run()
    assert (result["rated"], result["errors"]) == (0, 0)
    assert job.provider.calls == []
    row = job.row("s8")
    assert (row["rated_at"], row["decision"], row["content_seen_at"] is not None) == (None, "pending", True)
    assert job.repo.due_candidates(10, since=NOW - timedelta(days=1)) == []


def test_partly_covered_ended_session_is_rated_again_without_new_content(job):
    _append(job.engine, "s9", ["a", "b", "c", "d", "e"], ENDED)
    job.provider.covered = 2
    job.run()
    assert _keys(job.row("s9")) == ["k0", "k1", "k2"]
    job.provider.covered = None
    assert job.run()["rated"] == 1
    assert _keys(job.row("s9")) == ["k0", "k1", "k2", "k3", "k4"]
    assert job.run()["rated"] == 0


def test_held_decision_is_finalized_only_after_the_session_ends(job):
    _append(job.engine, "s10", ["a", "b"], RUNNING)
    job.provider.answer = {"mnpi"}
    job.run(seal_chars=1)
    _append(job.engine, "s10", ["c"], RUNNING, first=2)
    job.provider.answer = set()
    job.run(seal_chars=1)
    job.run()
    assert job.row("s10")["decision"] == "restrict"
    job.run(quiet_minutes=1)
    row = job.row("s10")
    assert (row["decision"], row["content_seen_at"] is not None) == ("normal", True)
    assert len(job.provider.calls) == 2


def _uploaded(engine, thread_id, *, started_at, ended_at):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into usage_session_summary (session_file, session_id, user_id, processor_version, "
                "started_at, ended_at, uploaded_at) values (:f, :t, 'owner', 1, :s, :e, :e)"
            ),
            {"f": f"owner/{thread_id}.jsonl", "t": thread_id, "s": started_at, "e": ended_at},
        )


@pytest.fixture
def uploaded_events(monkeypatch):
    from app.worker import kinds_session_sensitivity
    from src.session_sensitivity.events import SessionEvent

    real = kinds_session_sensitivity.session_events

    def fake(thread_id, user_id):
        if not thread_id.startswith("f"):
            return real(thread_id, user_id)
        return [SessionEvent(f"f:{thread_id}:0", "user", "uploaded text", ENDED, "x")], []

    monkeypatch.setattr(kinds_session_sensitivity, "session_events", fake)


def test_uploaded_session_without_a_start_time_is_rated(job, uploaded_events):
    _uploaded(job.engine, "f1", started_at=None, ended_at=NOW - timedelta(hours=1))
    assert job.run()["rated"] == 1
    assert job.row("f1")["status"] == "ok"


def test_backfill_takes_sessions_that_end_in_the_window(job, uploaded_events):
    _enabled_since(job.engine, NOW - timedelta(minutes=10))
    _uploaded(job.engine, "f2", started_at=ENDED - timedelta(days=3), ended_at=ENDED)
    _append(job.engine, "s13", ["early"], ENDED - timedelta(days=3))
    _append(job.engine, "s13", ["late"], ENDED, first=1)
    _received(job.engine, "s13", ENDED)
    assert job.run()["rated"] == 0
    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    assert job.run(window)["rated"] == 2
    assert {job.row("f2")["status"], job.row("s13")["status"]} == {"ok"}


def test_a_backfill_run_is_deferred_while_one_holds_the_lease(job):
    from app.worker.registry import Deferred

    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    with job.repo.rating_lease() as acquired:
        assert acquired
        deferred = job.run(window)
        assert job.run()["skipped"] == "already_running"
    assert isinstance(deferred, Deferred)
    assert deferred.run_after > NOW + timedelta(minutes=4)


def _rated(job, thread_id, user_id, *, chunks=1, seen=None):
    job.repo.save_rating(
        "analyst",
        thread_id,
        user_id=user_id,
        provider="builtin",
        status="ok",
        error=None,
        categories={"mnpi": {"score": 81.5, "decision": "yes"}},
        extras={"reason": "EXTRATEXT"},
        versions={"model": "m"},
        checked=[],
        checked_chars=0,
        decision="restrict",
        last_event_at=ENDED,
        chunks=[{"idx": i, "sha256": f"h{i}", "chars": 10, "details": {"why": "CHUNKTEXT"}} for i in range(chunks)],
        content_seen_at=seen,
    )


def _route_on(monkeypatch, module, job):
    monkeypatch.setattr(module, "session_classification_repo", lambda: job.repo)
    monkeypatch.setattr(module, "get_session_sensitivity_config", lambda: SensitivityConfig())


def test_owner_sees_own_scores_only(job, monkeypatch):
    from app.api import me_session_ratings

    _route_on(monkeypatch, me_session_ratings, job)
    _rated(job, "t-own", "owner")
    _rated(job, "t-other", "other")
    page = me_session_ratings.own_ratings(limit=50, offset=0, user={"id": "owner"})
    assert page.total == 1
    assert [row.thread_id for row in page.rows] == ["t-own"]
    assert page.rows[0].categories["mnpi"].score == 81.5
    dumped = page.model_dump_json()
    assert "EXTRATEXT" not in dumped and "CHUNKTEXT" not in dumped


def test_backfill_estimate_counts_sessions_in_range(job, monkeypatch, uploaded_events):
    from app.api import admin_session_sensitivity as route

    _route_on(monkeypatch, route, job)
    monkeypatch.setattr(route, "actor_reaches_restricted", lambda actor, conn=None: True)
    _uploaded(job.engine, "f3", started_at=ENDED - timedelta(days=2), ended_at=ENDED)
    _uploaded(job.engine, "f4", started_at=None, ended_at=ENDED)
    _uploaded(job.engine, "f5", started_at=None, ended_at=ENDED - timedelta(days=5))
    _uploaded(job.engine, "f6", started_at=None, ended_at=ENDED)
    _rated(job, "f6", "owner", chunks=3, seen=NOW + timedelta(days=1))
    _append(job.engine, "s20", ["in window"], ENDED)
    window = route.BackfillWindow.model_validate(
        {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    )
    estimate = route.backfill_estimate(window, user={"id": "a"})
    assert estimate.sessions == 3
    assert estimate.chunks_estimate == 9
    assert estimate.provider == "builtin"
    assert estimate.estimated_usd is not None and estimate.estimated_usd > 0


def test_a_backfill_requeues_itself_until_its_window_is_rated(job, uploaded_events, monkeypatch):
    from app.worker import kinds_session_sensitivity
    from app.worker.registry import Deferred

    monkeypatch.setattr(kinds_session_sensitivity, "CANDIDATE_LIMIT", 1)
    _enabled_since(job.engine, NOW - timedelta(minutes=10))
    for thread_id in ("f7", "f8"):
        _uploaded(job.engine, thread_id, started_at=None, ended_at=ENDED)
    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    passes = [job.run(window) for _ in range(3)]
    assert [isinstance(result, Deferred) for result in passes] == [True, True, False]
    assert passes[0].payload == window
    assert passes[2]["rated"] == 0
    assert {job.row("f7")["status"], job.row("f8")["status"]} == {"ok"}
