from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.workflows.canonical import parse_definition_text
from tests.db_pg import test_workflow_form_pg as form_case
from tests.db_pg.test_workflow_form_pg import FORM_FLOW, OWNER, _token, _world
from tests.db_pg.test_workflows_engine_pg import (  # noqa: F401
    OTHER,
    _artifacts_env,
    _claim_authority_is_not_under_test,
)

pytestmark = pytest.mark.pg_only

svc = form_case.svc
switch = form_case.switch

FORM_TRIGGER = FORM_FLOW[FORM_FLOW.index("trigger:") : FORM_FLOW.index("budget:")]
SCHEDULED = FORM_FLOW.replace(FORM_TRIGGER, 'trigger: {schedule: "every 3h"}\n')
ZONED = FORM_FLOW.replace(FORM_TRIGGER, 'trigger: {schedule: "cron 0 9 * * *", timezone: "Europe/Prague"}\n')
MANUAL = FORM_FLOW.replace(FORM_TRIGGER, "trigger: {manual: true}\n")


def test_the_list_carries_the_last_live_run_the_next_start_and_how_it_starts(svc, seeded_app_both, switch):
    from src.repositories import workflow_runs_repo
    from src.workflows import service as workflows

    client = seeded_app_both["client"]
    scheduled, _ = _world(svc, SCHEDULED)
    zoned, _ = _world(svc, ZONED)
    manual, manual_activation = _world(svc, MANUAL)
    draft = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=parse_definition_text(MANUAL), artifacts_service=svc
    )["artifact_id"]

    runs = workflow_runs_repo()
    failed, _ = runs.create_root_run(
        activation_id=manual_activation["id"], initiator_user_id=OWNER, trigger_kind="manual", trigger_key=None
    )
    runs.transition(failed["id"], ("queued",), "failed", error="boom")
    runs.create_root_run(
        activation_id=manual_activation["id"],
        initiator_user_id=OWNER,
        trigger_kind="manual",
        trigger_key=None,
        mode="test",
    )

    listed = client.get("/api/workflows", headers=_token(OWNER))
    assert listed.status_code == 200, listed.text
    rows = {row["artifact_id"]: row for row in listed.json()["data"]}

    assert rows[manual]["last_run"]["id"] == failed["id"]
    assert rows[manual]["last_run"]["status"] == "failed"
    assert (rows[manual]["trigger_kind"], rows[manual]["next_run_at"]) == ("manual", None)

    assert rows[scheduled]["last_run"] is None and rows[scheduled]["trigger_kind"] == "schedule"
    assert datetime.fromisoformat(rows[scheduled]["next_run_at"]) > datetime.now(UTC)

    assert (rows[zoned]["trigger_kind"], rows[zoned]["timezone"]) == ("schedule", "Europe/Prague")

    assert (rows[draft]["last_run"], rows[draft]["trigger_kind"], rows[draft]["next_run_at"]) == (None, None, None)

    assert (rows[scheduled]["schedule"], rows[manual]["schedule"]) == ("every 3h", None)
    for row in (rows[scheduled], rows[manual], rows[draft]):
        assert 0 < len(row["steps"]) <= row["step_count"]
        assert all(step["name"] and step["kind"] for step in row["steps"])
        assert (row["viewer_is_deputy"], row["needs_reactivation"]) == (False, False)


def test_a_reader_of_the_list_sees_no_runs(svc, seeded_app_both, switch, monkeypatch):
    from app.artifacts import access
    from src.repositories import workflow_runs_repo

    client = seeded_app_both["client"]
    manual, manual_activation = _world(svc, MANUAL)
    run, _ = workflow_runs_repo().create_root_run(
        activation_id=manual_activation["id"], initiator_user_id=OWNER, trigger_kind="manual", trigger_key=None
    )
    workflow_runs_repo().transition(run["id"], ("queued",), "failed", error="boom")
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "read")

    listed = client.get("/api/workflows", headers=_token(OWNER))
    assert listed.status_code == 200, listed.text
    row = next(r for r in listed.json()["data"] if r["artifact_id"] == manual)
    assert (row["last_run"], row["next_run_at"], row["trigger_kind"]) == (None, None, "manual")


def test_the_list_names_the_open_run_and_scopes_the_last_run_to_the_active_activation(svc, seeded_app_both, switch):
    from src.repositories import workflow_runs_repo
    from src.workflows import service as workflows

    client = seeded_app_both["client"]
    aid, first = _world(svc, MANUAL)
    runs = workflow_runs_repo()
    failed, _ = runs.create_root_run(
        activation_id=first["id"], initiator_user_id=OWNER, trigger_kind="manual", trigger_key=None
    )
    runs.transition(failed["id"], ("queued",), "failed", error="boom")

    def row() -> dict:
        listed = client.get("/api/workflows", headers=_token(OWNER))
        assert listed.status_code == 200, listed.text
        return next(r for r in listed.json()["data"] if r["artifact_id"] == aid)

    before = row()
    assert before["open_live_run"] is None and before["last_run"]["id"] == failed["id"]
    assert before["latest_run_activity_at"] is not None
    assert before["preview"]["do"]

    open_run, _ = runs.create_root_run(
        activation_id=first["id"], initiator_user_id=OWNER, trigger_kind="manual", trigger_key=None
    )
    assert row()["open_live_run"]["id"] == open_run["id"]
    assert row()["open_live_run"]["state"] == "queued"
    runs.transition(open_run["id"], ("queued",), "failed", error="boom")

    workflows.add_version(
        actor={"id": OWNER},
        artifact_id=aid,
        raw=parse_definition_text(MANUAL),
        base_version=1,
        note=None,
        artifacts_service=svc,
    )
    form_case.act.activate(user_id=OWNER, artifact_id=aid, version_number=2, acknowledged=[], prober=None)
    after = row()
    assert after["active_version"] == 2
    assert after["last_run"] is None
    assert after["open_live_run"] is None
    assert after["latest_run_activity_at"] is not None


def test_the_list_names_the_spaces_that_hold_a_workflow_and_skips_ones_the_viewer_cannot_open(
    svc, seeded_app_both, switch, monkeypatch
):
    import sqlalchemy as sa

    from app import switches
    from src.models.artifacts import Artifact
    from src.repositories import artifact_spaces_repo

    chained = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: (
            True if name in {"artifact_knowledge_spaces", "artifact_space_reader"} else chained(name, *a, **k)
        ),
    )
    client = seeded_app_both["client"]
    manual, _ = _world(svc, MANUAL)
    with svc.repo.engine.begin() as conn:
        for aid, owner in (("space-open", OWNER), ("space-hidden", OTHER)):
            conn.execute(
                sa.insert(Artifact).values(id=aid, share_id=f"share-{aid}", title=f"Title {aid}", owner_user_id=owner)
            )
    artifact_spaces_repo().enable("space-open", OWNER)
    artifact_spaces_repo().enable("space-hidden", OTHER)
    added = client.put(f"/api/artifacts/space-open/space-members/{manual}", json={}, headers=_token(OWNER))
    assert added.status_code == 204, added.text
    artifact_spaces_repo().put_member("space-hidden", manual, position=None, created_by=OTHER)

    body = client.get("/api/workflows", headers=_token(OWNER)).json()
    row = next(item for item in body["data"] if item["artifact_id"] == manual)
    assert body["spaces_enabled"] is True
    assert row["spaces"] == [{"id": "space-open", "title": "Title space-open"}]
