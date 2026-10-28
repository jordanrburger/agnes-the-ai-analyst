from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.models.issue_triage import TRIAGE_JOB_KIND
from tests.db_pg._issue_helpers import auth, file_report, repo

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)

RUBRIC = "/api/admin/issue-triage/rubric"
TRACKER = {"id": "support", "name": "Support", "description": "Agnes itself is broken.", "kind": "support_tracker"}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    import app.services.support_sender as sender
    from app import switches

    def _no_wire(*_a, **_kw):
        raise AssertionError("a test reached the real HTTP layer")

    filed: list[str] = []

    def _file(row):
        filed.append(row["id"])
        return sender.SendResult(external_id=f"SUP-{len(filed)}")

    monkeypatch.setattr(sender, "_post", _no_wire)
    monkeypatch.setattr(sender, "post_file", _file)
    real = switches.switch_value
    flags = {"issue_triage": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    return {**seeded_app_both, "flags": flags, "filed": filed}


def _put_rubric(env, **body) -> object:
    return env["client"].put(RUBRIC, json=body, headers=auth(env["admin_token"]))


def _rubric_on(env, *responders) -> None:
    r = _put_rubric(env, responders=list(responders), enabled=True)
    assert r.status_code == 200, r.text


def _triage(issue_id: str) -> dict | None:
    from src.repositories import issue_triage_repo

    return issue_triage_repo().get(issue_id)


def _triage_jobs(issue_id: str) -> list[str]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return list(
            conn.execute(
                sa.text("SELECT status FROM jobs WHERE idempotency_key = :k"), {"k": f"{TRIAGE_JOB_KIND}:{issue_id}"}
            ).scalars()
        )


def _run_triage(issue_id: str) -> dict:
    from app.worker.kinds_issue_triage import run

    return run({"issue_id": issue_id})


def test_a_new_report_waits_for_triage_and_goes_to_the_coordinators(env):
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])

    assert _triage(row["id"])["state"] == "waiting"
    assert _triage_jobs(row["id"]) == ["queued"]
    from app.services.support_sender import deliver_report

    assert deliver_report(row["id"]) is False
    cutover = datetime.now(UTC) - timedelta(days=7)
    assert row["id"] not in {r["id"] for r in repo().list_pending_reports(cutover_at=cutover)}

    assert _run_triage(row["id"]) == {"state": "decided", "responder_id": "default"}
    assert _run_triage(row["id"]) == {"skipped": "not_waiting"}
    triage = _triage(row["id"])
    assert (triage["responder_id"], triage["responder_kind"]) == ("default", "group")
    from src.repositories import issue_triage_repo

    moves = issue_triage_repo().list_moves(row["id"])
    assert [(m["move"], m["from_responder_id"], m["to_responder_id"]) for m in moves] == [("triage", None, "default")]
    assert deliver_report(row["id"]) is False
    assert env["filed"] == []


def test_a_report_triage_gives_the_support_tracker_is_sent(env, monkeypatch):
    import app.worker.kinds_issue_triage as kind
    from src.issue_triage import Decision

    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    monkeypatch.setattr(kind, "classify", lambda report, rubric: Decision("support", 0.9, "fits"))

    assert _run_triage(row["id"]) == {"state": "decided", "responder_id": "support"}
    assert env["filed"] == [row["id"]]
    assert repo().get(row["id"])["external_key"] == "SUP-1"


def test_a_failed_decision_goes_to_the_coordinators(env, monkeypatch):
    import app.worker.kinds_issue_triage as kind

    def _boom(report, rubric):
        raise RuntimeError("model unavailable")

    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    monkeypatch.setattr(kind, "classify", _boom)

    assert _run_triage(row["id"]) == {"state": "failed", "responder_id": "default"}
    assert env["filed"] == []


def _create(title: str) -> dict:
    return repo().create(
        title=title,
        body=None,
        kind="bug",
        created_by="analyst1",
        created_by_email="analyst@test.com",
        source_surface="web",
        page_url=None,
        context=None,
    )


def test_the_rubric_date_decides_for_a_report_with_no_triage(env):
    before = _create("before")
    _rubric_on(env, TRACKER)
    env["flags"]["issue_triage"] = False
    after = _create("after")
    env["flags"]["issue_triage"] = True
    from app.services.support_sender import deliver_report

    assert deliver_report(before["id"]) is True
    assert deliver_report(after["id"]) is False
    assert env["filed"] == [before["id"]]
    assert _triage(before["id"]) is None
    assert _triage(after["id"])["state"] == "waiting"
    assert _triage_jobs(after["id"]) == ["queued"]


def test_a_withheld_report_skips_triage(env, super_admin_on):
    super_admin_on(["admin@test.com"])
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["admin_token"], page_url="https://agnes.example.com/admin/sessions/s1")

    triage = _triage(row["id"])
    assert (triage["state"], triage["responder_id"]) == ("skipped", "default")
    assert _triage_jobs(row["id"]) == []
    assert repo().get(row["id"])["external_error"] is None
    assert env["filed"] == []


def test_the_rubric_refuses_coordinators_nobody_staffs(env):
    from src.repositories import user_groups_repo

    empty = user_groups_repo().create(name="coordinators-empty", description="t", created_by="test")
    refused = _put_rubric(env, responders=[TRACKER], coordinators_group_id=empty["id"], enabled=True)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"] == "coordinators_empty"
    unknown = _put_rubric(
        env,
        responders=[{"id": "data", "name": "Data", "description": "d", "kind": "group", "group_id": "nope"}],
    )
    assert unknown.status_code == 400, unknown.text
    env["flags"]["issue_triage"] = False
    assert env["client"].get(RUBRIC, headers=auth(env["admin_token"])).status_code == 404


def test_switching_triage_off_releases_a_waiting_report(env):
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    env["flags"]["issue_triage"] = False

    assert _run_triage(row["id"]) == {"released": "triage_off"}
    assert _triage(row["id"]) is None
    assert env["filed"] == [row["id"]]


def test_a_report_whose_triage_job_was_lost_is_queued_again(env):
    from src.db_pg import get_engine
    from src.repositories import issue_triage_repo

    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE jobs SET status = 'failed' WHERE idempotency_key = :k"),
            {"k": f"{TRIAGE_JOB_KIND}:{row['id']}"},
        )
        conn.execute(
            sa.text("UPDATE issue_triage SET set_at = set_at - interval '1 hour' WHERE issue_id = :id"),
            {"id": row["id"]},
        )

    assert issue_triage_repo().requeue_stale_waiting(older_than_seconds=600) == 1
    assert issue_triage_repo().requeue_stale_waiting(older_than_seconds=600) == 0
    assert sorted(_triage_jobs(row["id"])) == ["failed", "queued"]
