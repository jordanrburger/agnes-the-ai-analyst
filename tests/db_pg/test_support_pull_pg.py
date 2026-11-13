from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg._issue_helpers import file_report

pytestmark = pytest.mark.pg_only

CUTOVER = datetime.now(UTC) - timedelta(days=7)
T0 = "2026-09-10T12:00:00+00:00"


class _Tracker:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.answers: list[dict] = []

    def __call__(self, payload: dict, *, op: str):
        assert op == "changes"
        self.requests.append(payload)
        return self.answers.pop(0)


@pytest.fixture
def stub_tracker(monkeypatch, state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", CUTOVER.isoformat())
    import app.services.support_sender as sender

    fake = _Tracker()
    monkeypatch.setattr(sender, "_post", fake)
    return fake


@pytest.fixture
def tracker(stub_tracker, seeded_app_both):
    r = seeded_app_both["client"].post(
        "/api/admin/server-config",
        json={"sections": {"features": {"support_pull_inbound": True}, "support": {"inbound": "pull"}}},
        headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
    )
    assert r.status_code == 200, r.text
    return stub_tracker


def test_an_instance_pulls_nothing_until_the_switch_and_the_mode_are_set(stub_tracker):
    assert _run() == {"skipped": "push_mode"}
    assert stub_tracker.requests == []


def _answer(changes: list[dict], cursor: str, *, more: bool = False) -> dict:
    return {
        "ok": True,
        "contract_version": 1,
        "changes": changes,
        "next_cursor": cursor,
        "cursor_at": datetime.now(UTC).isoformat(),
        "more": more,
    }


def _change(issue_id: str, **over) -> dict:
    change = {
        "issue_id": issue_id,
        "issue_key": "EXT-1",
        "status": "awaiting_customer",
        "updated_at": T0,
        "comments": [
            {"id": "c-1", "body": "We are on it", "author_kind": "admin", "created_at": T0},
        ],
    }
    change.update(over)
    return change


def _run() -> dict:
    from app.worker.kinds_support_pull import run_support_pull

    return run_support_pull({})


def _support_comments(issue_id: str) -> int:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT count(*) FROM issue_comments WHERE issue_id = :id AND external_comment_id = 'c-1'"),
            {"id": issue_id},
        ).scalar_one()


def test_with_no_cursor_the_first_poll_sends_since_cutover(tracker, seeded_app_both):
    tracker.answers.append(_answer([], "cur-1"))

    _run()

    assert tracker.requests[0]["since"] == CUTOVER.isoformat()
    assert "cursor" not in tracker.requests[0] and "results" not in tracker.requests[0]
    tracker.answers.append(_answer([], "cur-2"))
    _run()
    assert tracker.requests[1]["cursor"] == "cur-1" and "since" not in tracker.requests[1]


def test_a_crash_between_apply_and_commit_fetches_the_same_answer_again(tracker, seeded_app_both, monkeypatch):
    issue = file_report(seeded_app_both["client"], seeded_app_both["analyst_token"])
    tracker.answers.append(_answer([], "cur-1"))
    _run()

    from src.repositories.support_pull_state_pg import SupportPullStatePgRepository

    real_store = SupportPullStatePgRepository.store_answer

    def _crash(self, **_kw):
        raise RuntimeError("process died before the commit")

    monkeypatch.setattr(SupportPullStatePgRepository, "store_answer", _crash)
    tracker.answers.append(_answer([_change(issue["id"])], "cur-2"))
    with pytest.raises(RuntimeError):
        _run()
    assert _support_comments(issue["id"]) == 1

    monkeypatch.setattr(SupportPullStatePgRepository, "store_answer", real_store)
    tracker.answers.append(_answer([_change(issue["id"])], "cur-2"))
    _run()

    assert [r["cursor"] for r in tracker.requests[1:]] == ["cur-1", "cur-1"]
    assert _support_comments(issue["id"]) == 1
    tracker.answers.append(_answer([], "cur-3"))
    _run()
    assert tracker.requests[-1]["cursor"] == "cur-2"


def test_rejected_change_results_survive_a_restart_until_the_next_answer(tracker, seeded_app_both):
    issue = file_report(seeded_app_both["client"], seeded_app_both["analyst_token"])
    bad = _change(issue["id"], issue_key="EXT-2", status="not-a-status")
    tracker.answers.append(_answer([bad, _change(issue["id"])], "cur-1"))
    _run()

    tracker.answers.append(_answer([], "cur-2"))
    _run()

    results = tracker.requests[1]["results"]
    assert results["issue_keys"] == ["EXT-2", "EXT-1"]
    assert [(r["index"], r["issue_key"], r["error"]) for r in results["rejected_changes"]] == [
        (0, "EXT-2", "invalid_status")
    ]
    assert all(results["issue_keys"][r["index"]] == r["issue_key"] for r in results["rejected_changes"])
    assert results["ignored_changes"] == [] and results["skipped_participants"] == []
    tracker.answers.append(_answer([], "cur-3"))
    _run()
    assert "results" not in tracker.requests[2]


def test_more_polls_again_at_once_and_busy_waits_for_the_interval(tracker, seeded_app_both):
    from src.repositories import support_pull_state_repo

    tracker.answers += [_answer([], "cur-1", more=True), _answer([], "cur-2")]
    assert _run()["polls"] == 2

    import app.services.support_sender as sender

    tracker.answers.append(sender.SendResult(failure="409 busy"))
    summary = _run()
    state = support_pull_state_repo().get()
    assert summary["polls"] == 1 and state["cursor"] == "cur-2" and state["last_error"].startswith("Another pull")


def test_a_slower_overlapping_pull_does_not_overwrite_a_newer_cursor(tracker, seeded_app_both):
    from src.repositories import support_pull_state_repo

    tracker.answers.append(_answer([], "cur-2"))
    _run()

    repo = support_pull_state_repo()
    assert repo.store_answer(previous=None, cursor="cur-1", cursor_at=None, results={"stale": True}) is False
    state = repo.get()
    assert state["cursor"] == "cur-2" and state["results"] is None


@pytest.mark.parametrize("bad_key", [None, " ", "K" * 129])
def test_an_answer_with_a_change_lacking_a_usable_key_is_refused_whole(tracker, seeded_app_both, bad_key):
    from src.repositories import support_pull_state_repo

    issue = file_report(seeded_app_both["client"], seeded_app_both["analyst_token"])
    tracker.answers.append(_answer([], "cur-1"))
    _run()
    tracker.answers.append(_answer([_change(issue["id"]), _change(issue["id"], issue_key=bad_key)], "cur-2"))

    assert _run()["error"] == "invalid_issue_key"

    state = support_pull_state_repo().get()
    assert state["cursor"] == "cur-1" and state["results"] is None and state["last_error"]
    assert _support_comments(issue["id"]) == 0
