from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.workflows import activation as act
from src.workflows import service as workflows
from src.workflows.canonical import parse_definition_text
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg
from tests.db_pg.test_workflows_engine_pg import (  # noqa: F401
    OTHER,
    OWNER,
    _artifacts_env,
    _claim_authority_is_not_under_test,
)

pytestmark = pytest.mark.pg_only

FORM_FLOW = """
workflow: intake
goal: "Triage a request"
trigger:
  form:
    fields:
      title: string
      "level?": [low, high]
      "count?": integer
    by: [$bindings.checker]
budget: {usd: 1}
bindings:
  checker: {person: wf-other@example.com}
  triager: {person: wf-owner@example.com}
do:
  - first:
      human: $bindings.triager
      task: "Triage this request"
"""
THIRD = "wf-third"
ANSWER = {"title": "Laptop", "level": "high"}


@pytest.fixture
def svc(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.artifacts.service import service
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, OTHER):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    return service()


@pytest.fixture
def switch(monkeypatch):
    from app import switches

    state = {"on": True}
    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: state["on"] if name == "agent_workflows" else real(name, *a, **k),
    )
    return state


def _token(user_id: str) -> dict:
    from app.auth.jwt import create_access_token

    return _auth(create_access_token(user_id, f"{user_id}@example.com"))


def _world(svc, text: str = FORM_FLOW) -> tuple[str, dict]:
    from src.repositories import users_repo

    if users_repo().get_by_id(THIRD) is None:
        users_repo().create(id=THIRD, email=f"{THIRD}@example.com", name=THIRD)
    saved = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=parse_definition_text(text), artifacts_service=svc
    )
    aid = saved["artifact_id"]
    activation = act.activate(user_id=OWNER, artifact_id=aid, version_number=1, acknowledged=[], prober=None)
    return aid, activation


def _submit(client, aid: str, who: str, activation_id: str, key: str, answers: dict | None = None):
    return client.post(
        f"/api/workflows/{aid}/form-runs",
        json={"activation_id": activation_id, "input": ANSWER if answers is None else answers, "idempotency_key": key},
        headers=_token(who),
    )


def _finish_all(aid: str) -> None:
    from src.repositories import workflow_runs_repo

    with workflow_runs_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE workflow_runs SET state = 'succeeded', finished_at = CURRENT_TIMESTAMP WHERE artifact_id = :a"
            ),
            {"a": aid},
        )


def test_a_named_person_submits_the_form_and_sees_only_a_receipt(svc, seeded_app_both, switch):
    from src.repositories import workflow_engine_repo

    client = seeded_app_both["client"]
    aid, activation = _world(svc)
    assert activation["pins"]["form"]["submitter_user_ids"] == [OTHER]

    shown = client.get(f"/api/workflows/{aid}/form", headers=_token(OTHER))
    assert shown.status_code == 200, shown.text
    form = shown.json()
    assert form["activation_id"] == activation["id"] and form["can_submit"] is True
    assert form["fields"]["required"] == ["title"]
    assert client.get(f"/api/workflows/{aid}/form", headers=_token(THIRD)).status_code == 404

    made = _submit(client, aid, OTHER, form["activation_id"], "k1")
    assert made.status_code == 201, made.text
    run_id = made.json()["run_id"]
    run = workflow_engine_repo().get_run(run_id)
    assert (run["trigger_kind"], run["mode"], run["initiator_user_id"]) == ("form", "live", OTHER)
    assert workflow_engine_repo().root_input(run_id) == ANSWER

    assert _submit(client, aid, THIRD, form["activation_id"], "k1").status_code == 404

    assert client.get(f"/api/workflow-runs/{run_id}", headers=_token(OTHER)).status_code in (403, 404)
    assert client.post(f"/api/workflow-runs/{run_id}/cancel", headers=_token(OTHER)).status_code in (403, 404)
    receipts = client.get(f"/api/workflows/{aid}/form-runs", headers=_token(OTHER)).json()["data"]
    assert [r["run_id"] for r in receipts] == [run_id]
    assert set(receipts[0]) == {"run_id", "state", "submitted_at", "started_at", "finished_at"}
    assert client.get(f"/api/workflows/{aid}/form-runs", headers=_token(THIRD)).status_code == 404
    assert [
        r["run_id"] for r in client.get(f"/api/workflows/{aid}/form-runs", headers=_token(OWNER)).json()["data"]
    ] == [run_id]


def test_a_retry_is_never_refused_by_a_cap_and_a_reused_key_with_other_input_is_a_conflict(
    svc, seeded_app_both, switch
):
    client = seeded_app_both["client"]
    aid, activation = _world(svc)
    first = _submit(client, aid, OTHER, activation["id"], "k1")
    assert first.status_code == 201
    for key in ("k2", "k3"):
        assert _submit(client, aid, OTHER, activation["id"], key).status_code == 201

    capped = _submit(client, aid, OTHER, activation["id"], "k4")
    assert (capped.status_code, capped.json()["detail"]["error"]) == (429, "too_many_open_runs")
    assert capped.headers["retry-after"]

    again = _submit(client, aid, OTHER, activation["id"], "k1")
    assert (again.status_code, again.json()["run_id"], again.json()["created"]) == (200, first.json()["run_id"], False)

    other_answers = _submit(client, aid, OTHER, activation["id"], "k1", {"title": "Phone"})
    assert (other_answers.status_code, other_answers.json()["detail"]["error"]) == (409, "idempotency_conflict")


def test_the_hourly_rate_limit_stops_a_person_who_keeps_finishing_runs(svc, seeded_app_both, switch):
    client = seeded_app_both["client"]
    aid, activation = _world(svc)
    for index in range(20):
        assert _submit(client, aid, OTHER, activation["id"], f"k{index}").status_code == 201
        _finish_all(aid)
    refused = _submit(client, aid, OTHER, activation["id"], "k-over")
    assert (refused.status_code, refused.json()["detail"]["error"]) == (429, "form_rate_limited")


def test_a_form_from_an_older_activation_is_refused_and_so_is_a_changed_input(svc, seeded_app_both, switch):
    client = seeded_app_both["client"]
    aid, activation = _world(svc)
    newer = act.activate(user_id=OWNER, artifact_id=aid, version_number=1, acknowledged=[], prober=None)
    stale = _submit(client, aid, OTHER, activation["id"], "k1")
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "form_changed")
    assert _submit(client, aid, OTHER, newer["id"], "k1").status_code == 201

    bad = _submit(client, aid, OTHER, newer["id"], "k2", {"title": "", "level": "urgent", "extra": 1})
    assert (bad.status_code, bad.json()["detail"]["error"]) == (422, "invalid_input")
    assert _submit(client, aid, OTHER, newer["id"], "k3", {"title": "x", "count": True}).status_code == 422


def test_the_owner_cannot_bypass_the_form_and_test_runs_carry_the_same_input(svc, seeded_app_both, switch):
    client = seeded_app_both["client"]
    aid, _activation = _world(svc)
    owner = _token(OWNER)
    run_now = client.post(f"/api/workflows/{aid}/runs", json={}, headers=owner)
    assert (run_now.status_code, run_now.json()["detail"]["error"]) == (409, "form_required")

    missing = client.post(f"/api/workflows/{aid}/test-runs", json={}, headers=owner)
    assert (missing.status_code, missing.json()["detail"]["error"]) == (422, "input_required")
    started = client.post(f"/api/workflows/{aid}/test-runs", json={"input": ANSWER}, headers=owner)
    assert started.status_code == 201, started.text
    seeded = client.post(
        f"/api/workflows/{aid}/test-runs",
        json={"from_step": "first", "seed_run_id": started.json()["id"], "input": ANSWER},
        headers=owner,
    )
    assert (seeded.status_code, seeded.json()["detail"]["error"]) == (422, "invalid_request")


def test_the_form_routes_answer_404_while_the_switch_is_off(svc, seeded_app_both, switch):
    client = seeded_app_both["client"]
    aid, activation = _world(svc)
    switch["on"] = False
    for method, path, body in (
        ("get", f"/api/workflows/{aid}/form", None),
        ("get", f"/api/workflows/{aid}/form-runs", None),
        (
            "post",
            f"/api/workflows/{aid}/form-runs",
            {"activation_id": activation["id"], "input": ANSWER, "idempotency_key": "k1"},
        ),
    ):
        r = getattr(client, method)(path, headers=_token(OTHER), **({"json": body} if body is not None else {}))
        assert (r.status_code, r.json()["detail"]["error"]) == (404, "feature_disabled"), path


ALIASED = FORM_FLOW.replace(
    "  triager: {person: wf-owner@example.com}\n",
    "  triager: {person: wf-owner@example.com}\n"
    "  boss: {person: WF-Other@example.com}\n"
    "  room: {slack_channel: '#ops'}\n",
).replace(
    "do:\n",
    "do:\n"
    "  - send:\n"
    "      call: slack.post_message\n"
    "      input: {channel: $bindings.room, text: hello}\n"
    "      approval: person($bindings.boss)\n",
)


def test_two_bindings_for_one_person_cannot_hide_a_submitter_who_approves(svc):
    from src.workflows.readiness import readiness

    saved = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=parse_definition_text(ALIASED), artifacts_service=svc
    )
    report = readiness(saved["artifact_id"], 1, probe=False)
    assert any(c.code == "form_submitter_approves" and c.status == "red" for c in report.checks)


def test_an_approval_never_goes_to_the_person_who_started_the_run(svc):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from src.workflows.approvals import WorkflowApprovalGate, _Refused
    from src.workflows.engine.executors import ApprovalSpec

    ctx = SimpleNamespace(
        bindings={"boss": {"person": f"{OTHER}@example.com"}}, initiator_user_id=OTHER, owner_user_id=OWNER
    )
    gate = WorkflowApprovalGate.__new__(WorkflowApprovalGate)
    with pytest.raises(_Refused):
        gate._open(ctx, {}, ApprovalSpec("person", "boss"), 0, datetime.now(UTC))


def test_a_pinned_person_with_no_submissions_gets_an_empty_list_and_a_stranger_gets_404(svc, seeded_app_both, switch):
    client = seeded_app_both["client"]
    aid, _ = _world(svc)
    empty = client.get(f"/api/workflows/{aid}/form-runs", headers=_token(OTHER))
    assert (empty.status_code, empty.json()) == (200, {"data": []})
    assert client.get(f"/api/workflows/{aid}/form-runs", headers=_token(THIRD)).status_code == 404


def test_an_undeclared_key_is_refused_and_a_repeat_with_a_huge_number_is_the_same_run(svc, seeded_app_both, switch):
    client = seeded_app_both["client"]
    aid, activation = _world(svc)
    unknown = _submit(client, aid, OTHER, activation["id"], "k1", {"title": "x", "sneaky": ""})
    assert unknown.status_code == 422
    big = {"title": "x", "count": 1e22}
    first = _submit(client, aid, OTHER, activation["id"], "k2", big)
    assert first.status_code == 201, first.text
    again = _submit(client, aid, OTHER, activation["id"], "k2", big)
    assert (again.status_code, again.json()["run_id"]) == (200, first.json()["run_id"])


def test_the_person_who_submitted_cannot_approve_but_may_reject(svc, switch):
    from datetime import UTC, datetime, timedelta

    from src.repositories import workflow_approvals_repo, workflow_dispatch_repo, workflow_runs_repo
    from src.workflows.errors import NotEligible

    _aid, activation = _world(svc)
    run, _ = workflow_runs_repo().create_root_run(
        activation_id=activation["id"],
        initiator_user_id=OTHER,
        trigger_kind="form",
        trigger_key="form:k",
        mode="live",
    )
    invocation = workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key="send",
        contract_name="slack.post_message",
        effect="write",
        retry="once",
        payload_hash="h",
        destination_digest="d",
        approvals_required=1,
        evidence_digest="e",
        policy_digest="p",
    )[0]
    approval, _ = workflow_approvals_repo().request(
        root_run_id=run["id"],
        invocation_id=invocation["id"],
        policy="person",
        stage=1,
        payload_hash="h",
        evidence_digest="e",
        policy_digest="p",
        authority_epoch=activation["authority_epoch"],
        assignee_user_id=OTHER,
        owner_routed=False,
        approver_agent_id=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    repo = workflow_approvals_repo()
    with pytest.raises(NotEligible):
        repo.decide(approval["id"], approve=True, decided_by_user_id=OTHER, via="person", now=datetime.now(UTC))
    rejected = repo.decide(approval["id"], approve=False, decided_by_user_id=OTHER, via="person", now=datetime.now(UTC))
    assert rejected["state"] == "denied"
