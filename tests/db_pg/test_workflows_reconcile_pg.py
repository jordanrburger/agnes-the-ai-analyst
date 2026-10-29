from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.auth.jwt import create_access_token
from src.workflows import operators
from src.workflows.engine.deterministic import Scripted
from src.workflows.engine.executors import SendResult
from src.workflows.locks import lock_root
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg
from tests.db_pg.test_workflows_engine_pg import BASIC, READ_OUT, _root, _save, _tick
from tests.db_pg.test_workflows_pg import OWNER, _run_blocked

pytestmark = pytest.mark.pg_only

LENDER, DEPUTY, STRANGER = "wfr-lender", "wfr-deputy", "wfr-stranger"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture(autouse=True)
def _claim_authority_is_not_under_test(monkeypatch):
    monkeypatch.setattr("src.workflows.authority.claim_precheck", lambda inv: None)
    monkeypatch.setattr("src.workflows.authority.claim_check", lambda conn, inv: None)


@pytest.fixture
def kicks(monkeypatch):
    kicked: list[str] = []
    monkeypatch.setattr("src.workflows.engine.jobs.kick_run", kicked.append)
    return kicked


@pytest.fixture
def svc(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.artifacts.service import service
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, LENDER, DEPUTY, STRANGER):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    return service()


def _unknown(svc):
    from src.repositories import workflow_engine_repo

    saved, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = Scripted(
        outputs={"read": READ_OUT, "assess": {"problem": True}},
        sends={"notify": [SendResult("unknown", output={"n": 3}, error="timeout")]},
    )
    assert _tick(root, scripted).state == "outcome_unknown"
    invocations = {i["contract_name"]: i for i in workflow_engine_repo().invocations_for_root(root)}
    return saved["artifact_id"], root, invocations["slack.post_message"], invocations["linear.read_comments"], scripted


def _reconcile(invocation: dict, user: str, outcome: str = "accepted", note: str | None = None):
    from src.workflows import reconcile

    return reconcile.reconcile_invocation(
        user_id=user, run_id=invocation["run_id"], invocation_id=invocation["id"], outcome=outcome, note=note
    )


def _lend(invocation: dict, artifact_id: str) -> None:
    from src.repositories import workflows_repo

    with workflows_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO workflow_consents (id, artifact_id, person_user_id, connection_ref, scope) "
                "VALUES ('wfc-lend', :a, :p, 'slack', '{}'::jsonb)"
            ),
            {"a": artifact_id, "p": LENDER},
        )
        conn.execute(
            sa.text(
                "UPDATE workflow_invocations SET consent_id = 'wfc-lend', credential_subject_user_id = :p WHERE id = :i"
            ),
            {"p": LENDER, "i": invocation["id"]},
        )


def _name_deputy(artifact_id: str) -> None:
    operators.set_deputy(
        owner_user_id=OWNER,
        artifact_id=artifact_id,
        deputy_user_id=DEPUTY,
        ends_at=datetime.now(UTC) + timedelta(days=3),
    )


def _end_deputy_grant() -> None:
    from src.repositories import workflows_repo

    with workflows_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE workflow_deputies SET ends_at = CURRENT_TIMESTAMP - interval '1 minute'"))


def _receipts(invocation_id: str) -> list[dict]:
    from src.repositories import workflows_repo

    with workflows_repo().engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.text("SELECT * FROM workflow_receipts WHERE invocation_id = :i ORDER BY recorded_at, id"),
                {"i": invocation_id},
            ).mappings()
        ]


def _states(invocation_id: str) -> tuple[str, list[str]]:
    from src.repositories import workflow_dispatch_repo

    return workflow_dispatch_repo().get_invocation(invocation_id)["state"], [
        r["state"] for r in _receipts(invocation_id)
    ]


def _history(invocation_id: str) -> list[dict]:
    from src.repositories import workflow_dispatch_repo

    return workflow_dispatch_repo().receipt_history(_receipts(invocation_id)[0]["id"])


def test_the_owner_settles_an_unknown_send_as_accepted_and_the_run_carries_on(svc, kicks):
    _, root, notify, _, scripted = _unknown(svc)
    result = _reconcile(notify, OWNER, "accepted", "seen in Slack")
    assert (result["state"], result["receipt_state"], result["already_decided"]) == (
        "succeeded",
        "reconciled_accepted",
        False,
    )
    assert _states(notify["id"]) == ("succeeded", ["reconciled_accepted"])
    last = _history(notify["id"])[-1]
    assert (last["to_state"], last["actor_user_id"], last["note"]) == ("reconciled_accepted", OWNER, "seen in Slack")
    assert kicks == [root]
    assert _tick(root, scripted).state == "succeeded"


def test_a_send_whose_receipt_was_lost_after_the_commit_restores_the_committed_result_once_confirmed(svc, kicks):
    from dataclasses import dataclass

    from src.workflows.engine.deterministic import Scripted as Base
    from tests.db_pg.test_workflows_engine_pg import _steps

    @dataclass
    class Committed(Base):
        def committed_output(self, ctx, plan, invocation_id):
            return {"version": 7} if ctx.step_name == "notify" else None

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = Committed(
        outputs={"read": READ_OUT, "assess": {"problem": True}},
        sends={"notify": [SendResult("unknown", error="the worker was lost after the commit")]},
    )
    assert _tick(root, scripted).state == "outcome_unknown"
    from src.repositories import workflow_engine_repo

    notify = next(
        i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "slack.post_message"
    )
    _reconcile(notify, OWNER, "accepted", "published, receipt lost")
    assert _tick(root, scripted).state == "succeeded"
    outputs = [s["output"] for s in _steps(root).values() if s["step_path"].endswith("notify")]
    assert outputs and outputs[0]["version"] == 7
    assert [c for c in scripted.calls if c[0] == "send" and c[1] == "notify"] == [("send", "notify", 1)]


def test_a_committed_result_is_restored_even_when_the_target_was_deleted_before_the_confirmation(svc, kicks):
    from dataclasses import dataclass

    from src.repositories import workflow_engine_repo
    from src.workflows.engine.deterministic import Scripted as Base
    from tests.db_pg.test_workflows_engine_pg import _steps

    @dataclass
    class Gone(Base):
        def committed_output(self, ctx, plan, invocation_id):
            return {"version": 7} if ctx.step_name == "notify" else None

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = Gone(
        outputs={"read": READ_OUT, "assess": {"problem": True}},
        sends={"notify": [SendResult("unknown", error="the worker was lost after the commit")]},
    )
    assert _tick(root, scripted).state == "outcome_unknown"
    notify = next(
        i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "slack.post_message"
    )
    scripted.denied["notify"] = "artifact_missing"
    _reconcile(notify, OWNER, "accepted", "published, receipt lost")
    assert _tick(root, scripted).state == "succeeded"
    outputs = [s["output"] for s in _steps(root).values() if s["step_path"].endswith("notify")]
    assert outputs[0]["version"] == 7
    assert [c for c in scripted.calls if c[0] == "send" and c[1] == "notify"] == [("send", "notify", 1)]


def test_a_failed_wake_after_the_commit_does_not_undo_or_fail_the_answer(svc, monkeypatch):
    _, root, notify, _, scripted = _unknown(svc)

    def broken(_root: str) -> None:
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr("src.workflows.engine.jobs.kick_run", broken)
    result = _reconcile(notify, OWNER, "accepted")
    assert result["already_decided"] is False
    assert _states(notify["id"]) == ("succeeded", ["reconciled_accepted"])
    assert _tick(root, scripted).state == "succeeded"


def test_not_sent_fails_the_invocation_exactly_as_the_engine_reconcile_does(svc):
    _, _, notify, _, _ = _unknown(svc)
    result = _reconcile(notify, OWNER, "not_sent")
    assert (result["state"], result["receipt_state"]) == ("failed", "reconciled_not_sent")
    assert _states(notify["id"]) == ("failed", ["reconciled_not_sent"])


def test_a_stranger_is_refused_and_nothing_changes(svc, kicks):
    from src.workflows import reconcile

    _, _, notify, _, _ = _unknown(svc)
    with pytest.raises(reconcile.ReconcileRefused) as refused:
        _reconcile(notify, STRANGER)
    assert refused.value.status in (403, 404)
    assert _states(notify["id"]) == ("outcome_unknown", ["unknown"])
    assert kicks == []


def test_an_active_deputy_may_settle_it_and_the_deputy_action_is_recorded(svc):
    from src.repositories import workflow_authority_repo

    artifact_id, _, notify, _, _ = _unknown(svc)
    _name_deputy(artifact_id)
    assert _reconcile(notify, DEPUTY, "not_sent")["receipt_state"] == "reconciled_not_sent"
    events = [
        e for e in workflow_authority_repo().deputy_events(artifact_id) if e["action"] == "resolve_outcome_unknown"
    ]
    assert [(e["deputy_user_id"], e["run_id"]) for e in events] == [(DEPUTY, notify["run_id"])]


def test_a_deputy_whose_grant_ended_is_refused(svc):
    from src.workflows import reconcile

    artifact_id, _, notify, _, _ = _unknown(svc)
    _name_deputy(artifact_id)
    _end_deputy_grant()
    with pytest.raises(reconcile.ReconcileRefused):
        _reconcile(notify, DEPUTY)
    assert _states(notify["id"]) == ("outcome_unknown", ["unknown"])


def test_a_deputy_grant_that_ends_while_the_request_is_in_flight_settles_nothing(svc, monkeypatch):
    from src.workflows import reconcile

    artifact_id, _, notify, _, _ = _unknown(svc)
    _name_deputy(artifact_id)
    real = operators.resolve_operator

    def resolve_then_end(*args, **kwargs):
        found = real(*args, **kwargs)
        _end_deputy_grant()
        return found

    monkeypatch.setattr(operators, "resolve_operator", resolve_then_end)
    with pytest.raises(reconcile.ReconcileRefused):
        _reconcile(notify, DEPUTY)
    assert _states(notify["id"]) == ("outcome_unknown", ["unknown"])


def test_the_person_who_lent_the_connection_may_settle_a_write_made_with_it(svc):
    artifact_id, _, notify, _, _ = _unknown(svc)
    _lend(notify, artifact_id)
    assert _reconcile(notify, LENDER, "accepted")["receipt_state"] == "reconciled_accepted"


def test_a_lender_cannot_settle_a_send_made_without_their_consent(svc):
    from src.workflows import reconcile

    _, _, notify, _, _ = _unknown(svc)
    with pytest.raises(reconcile.ReconcileRefused):
        _reconcile(notify, LENDER)
    assert _states(notify["id"]) == ("outcome_unknown", ["unknown"])


def test_an_invocation_that_is_not_unknown_is_refused(svc):
    from src.workflows import reconcile

    _, _, _, read, _ = _unknown(svc)
    with pytest.raises(reconcile.ReconcileRefused) as on_read:
        _reconcile(read, OWNER, "accepted")
    assert (on_read.value.status, on_read.value.code) == (409, "not_unknown")
    assert _states(read["id"])[0] == "succeeded"


def test_the_invocation_has_to_belong_to_the_run_in_the_path(svc):
    from src.workflows import reconcile

    _, _, notify, _, _ = _unknown(svc)
    with pytest.raises(reconcile.ReconcileRefused) as wrong_run:
        reconcile.reconcile_invocation(
            user_id=OWNER, run_id="no-such-run", invocation_id=notify["id"], outcome="accepted", note=None
        )
    assert wrong_run.value.status == 404
    with pytest.raises(reconcile.ReconcileRefused) as missing:
        reconcile.reconcile_invocation(
            user_id=OWNER, run_id=notify["run_id"], invocation_id="nope", outcome="accepted", note=None
        )
    assert missing.value.status == 404
    assert _states(notify["id"]) == ("outcome_unknown", ["unknown"])


def test_a_repeated_decision_after_a_lost_reply_answers_the_same_and_a_different_one_conflicts(svc):
    from src.workflows import reconcile

    _, _, notify, _, _ = _unknown(svc)
    first = _reconcile(notify, OWNER, "accepted")
    again = _reconcile(notify, OWNER, "accepted")
    assert (first["already_decided"], again["already_decided"]) == (False, True)
    assert (again["state"], again["receipt_state"]) == ("succeeded", "reconciled_accepted")
    with pytest.raises(reconcile.ReconcileRefused) as conflict:
        _reconcile(notify, OWNER, "not_sent")
    assert (conflict.value.status, conflict.value.code) == (409, "already_decided_differently")
    assert _states(notify["id"]) == ("succeeded", ["reconciled_accepted"])


def test_two_different_decisions_at_once_settle_it_exactly_once(svc, pg_engine):
    from src.workflows import reconcile

    artifact_id, root, notify, _, _ = _unknown(svc)
    _name_deputy(artifact_id)
    outcomes: list[str] = []

    def decide(user: str, outcome: str):
        def run():
            try:
                outcomes.append("repeat" if _reconcile(notify, user, outcome)["already_decided"] else "settled")
            except reconcile.ReconcileRefused as exc:
                outcomes.append(exc.code)

        return run

    errors = _run_blocked(
        pg_engine, lambda holder: lock_root(holder, root), [decide(OWNER, "accepted"), decide(DEPUTY, "not_sent")]
    )
    assert errors == []
    assert sorted(outcomes) == ["already_decided_differently", "settled"]
    assert [e["to_state"] for e in _history(notify["id"])][0:1] == ["unknown"]
    assert len(_history(notify["id"])) == 2


def test_two_identical_decisions_at_once_write_one_event(svc, pg_engine):
    _, root, notify, _, _ = _unknown(svc)
    results: list[dict] = []
    errors = _run_blocked(
        pg_engine,
        lambda holder: lock_root(holder, root),
        [lambda: results.append(_reconcile(notify, OWNER, "accepted")) for _ in range(2)],
    )
    assert errors == []
    assert sorted(r["already_decided"] for r in results) == [False, True]
    assert [e["to_state"] for e in _history(notify["id"])] == ["unknown", "reconciled_accepted"]


@pytest.fixture
def api(seeded_app_both, svc):
    tokens = {uid: _auth(create_access_token(uid, f"{uid}@example.com")) for uid in (OWNER, LENDER, DEPUTY, STRANGER)}
    return seeded_app_both["client"], tokens


def _path(notify: dict) -> str:
    return f"/api/workflow-runs/{notify['run_id']}/invocations/{notify['id']}/reconcile"


def test_the_route_settles_for_the_owner_and_refuses_the_rest(svc, api):
    client, tokens = api
    _, _, notify, _, _ = _unknown(svc)
    assert client.post(_path(notify), json={"outcome": "accepted"}, headers=tokens[STRANGER]).status_code in (403, 404)
    assert client.post(_path(notify), json={"outcome": "maybe"}, headers=tokens[OWNER]).status_code == 422
    done = client.post(_path(notify), json={"outcome": "accepted", "note": "seen"}, headers=tokens[OWNER])
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["invocation_id"], body["state"], body["receipt_state"], body["already_decided"]) == (
        notify["id"],
        "succeeded",
        "reconciled_accepted",
        False,
    )
    repeat = client.post(_path(notify), json={"outcome": "accepted"}, headers=tokens[OWNER])
    assert repeat.status_code == 200 and repeat.json()["already_decided"] is True
    conflict = client.post(_path(notify), json={"outcome": "not_sent"}, headers=tokens[OWNER])
    assert (conflict.status_code, conflict.json()["detail"]["error"]) == (409, "already_decided_differently")


def test_the_route_refuses_a_sandbox_token_and_stays_open_when_the_switch_is_off(svc, api, monkeypatch):
    from app import switches

    client, tokens = api
    _, _, notify, _, _ = _unknown(svc)
    sandbox = _auth(create_access_token(OWNER, f"{OWNER}@example.com", extra_claims={"scope": "chat"}))
    assert client.post(_path(notify), json={"outcome": "accepted"}, headers=sandbox).status_code in (401, 403)
    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name, *a, **k: False if name == "agent_workflows" else real(name, *a, **k)
    )
    off = client.post(_path(notify), json={"outcome": "not_sent"}, headers=tokens[OWNER])
    assert off.status_code == 200, off.text


def test_the_inspected_run_tells_the_viewer_whether_they_may_settle_each_invocation(svc, api):
    client, tokens = api
    _, _, notify, read, _ = _unknown(svc)
    seen = client.get(f"/api/workflow-runs/{notify['run_id']}", headers=tokens[OWNER]).json()
    flags = {i["id"]: i["can_reconcile"] for i in seen["invocations"]}
    assert flags == {notify["id"]: True, read["id"]: False}
    _reconcile(notify, OWNER)
    after = client.get(f"/api/workflow-runs/{notify['run_id']}", headers=tokens[OWNER]).json()
    assert {i["id"]: i["can_reconcile"] for i in after["invocations"]} == {notify["id"]: False, read["id"]: False}


def test_a_lender_who_is_only_a_reader_sees_just_the_action_they_may_settle_and_settles_it(svc, api):
    client, tokens = api
    artifact_id, root, notify, read, _ = _unknown(svc)
    _lend(notify, artifact_id)
    from src.repositories import workflows_repo

    with workflows_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE workflow_runs SET mode = 'test', replayed_from_run_id = id, "
                'replay_context = CAST(\'{"trigger_kind": "webhook"}\' AS jsonb) WHERE id = :id'
            ),
            {"id": root},
        )
    seen = client.get(f"/api/workflow-runs/{root}", headers=tokens[LENDER])
    assert seen.status_code == 200, seen.text
    body = seen.json()
    assert body["reduced"] is True
    assert body["run"]["replayed_from_run_id"] is None and body["run"]["replay_context"] is None
    assert body["steps"] == [] and body["runs"] == [] and body["paths"] == {}
    assert not body.get("console")
    assert "initiator_name" not in str(body)
    assert [i["id"] for i in body["invocations"]] == [notify["id"]]
    shown = body["invocations"][0]
    assert shown["can_reconcile"] is True and shown["contract_name"] == "slack.post_message"
    assert shown["payload_hash"] and shown["destination_digest"]
    assert read["id"] not in str(body)
    assert client.get(f"/api/workflow-runs/{root}", headers=tokens[STRANGER]).status_code in (403, 404)
    done = client.post(_path(notify), json={"outcome": "accepted"}, headers=tokens[LENDER])
    assert done.status_code == 200, done.text


def test_an_action_of_a_nested_run_is_settled_through_either_run_id(svc):
    from src.repositories import workflow_dispatch_repo, workflow_runs_repo, workflows_repo

    _, root, notify, _, _ = _unknown(svc)
    parent = workflow_runs_repo().get(root)
    child, _ = workflow_runs_repo().create_child_run(
        parent_run_id=root, parent_invocation_key="c1", activation_id=parent["activation_id"]
    )
    with workflows_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_invocations SET run_id = :c WHERE id = :i"), {"c": child["id"], "i": notify["id"]}
        )
    nested = workflow_dispatch_repo().get_invocation(notify["id"])
    assert nested["run_id"] == child["id"]
    via_parent = _reconcile({**nested, "run_id": root}, OWNER, "accepted")
    assert via_parent["run_id"] == child["id"] and via_parent["already_decided"] is False
    again = _reconcile(nested, OWNER, "accepted")
    assert again["already_decided"] is True
    assert _states(notify["id"]) == ("succeeded", ["reconciled_accepted"])


KEYED = """
workflow: keyed-demo
goal: "g"
trigger: {{manual: true}}
bindings:
  doc: {{artifact: "{doc}"}}
do:
  - write: {{call: artifact.update, input: {{artifact: $bindings.doc, markdown: "hello"}}, approval: none}}
"""


def test_a_person_saying_not_sent_ends_a_keyed_action_for_good(svc):
    from src.repositories import workflow_engine_repo

    doc, _ = _save(svc, BASIC, activate=False)
    _, activation = _save(svc, KEYED.format(doc=doc["artifact_id"]))
    root = _root(activation)
    scripted = Scripted(sends={"write": [SendResult("unknown", output={"v": 1}, error="timeout")]})
    assert _tick(root, scripted).state == "outcome_unknown"
    write = next(
        i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "artifact.update"
    )
    assert _reconcile(write, OWNER, "not_sent")["receipt_state"] == "reconciled_not_sent"
    assert _tick(root, scripted).state == "failed"
    steps = {s["step_path"]: s for s in workflow_engine_repo().steps_for_root(root)}
    assert "a person marked it as not sent" in str(steps["write"]["decision"])
    assert len(_receipts(write["id"])) == 1
    assert _reconcile(write, OWNER, "not_sent")["already_decided"] is True


def test_the_lender_gets_a_minimal_notice_with_the_reduced_view_link_and_nobody_else_does(svc, pg_engine):
    from datetime import UTC, datetime

    from src.workflows import watcher

    artifact_id, root, notify, _, _ = _unknown(svc)
    _lend(notify, artifact_id)
    item = {
        "title": "Engine demo",
        "outcome": "outcome_unknown",
        "run_id": root,
        "artifact_id": artifact_id,
        "generation": 1,
        "paused_reason": None,
        "error": "secret step detail",
        "run_state": "outcome_unknown",
    }
    assert watcher._deliver(OWNER, "b1", [item], {}, [], datetime.now(UTC)) == 2

    def inbox(user):
        with pg_engine.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    sa.text("SELECT * FROM notifications WHERE user_id = :u AND kind = 'workflow_watch'"), {"u": user}
                ).mappings()
            ]

    mine = inbox(LENDER)
    assert len(mine) == 1
    assert mine[0]["url"] == f"/workflow-runs/{root}/settle"
    assert "secret step detail" not in mine[0]["body"]
    assert inbox(STRANGER) == [] and inbox(DEPUTY) == []
    again = watcher._deliver(OWNER, "b1", [item], {}, [], datetime.now(UTC))
    assert again == 2 and len(inbox(LENDER)) == 1


def test_a_lender_who_is_a_deputy_elsewhere_in_the_batch_still_gets_the_notice_for_their_own_send(svc, pg_engine):
    from datetime import UTC, datetime

    from src.workflows import watcher

    artifact_id, root, notify, _, _ = _unknown(svc)
    _lend(notify, artifact_id)
    other_artifact, _ = _save(svc, BASIC)
    operators.set_deputy(
        owner_user_id=OWNER,
        artifact_id=other_artifact["artifact_id"],
        deputy_user_id=LENDER,
        ends_at=datetime.now(UTC) + timedelta(days=3),
    )
    base = {"paused_reason": None, "error": "x", "generation": 1, "title": "Engine demo"}
    items = [
        {
            **base,
            "outcome": "failed",
            "run_id": "other-run",
            "artifact_id": other_artifact["artifact_id"],
            "run_state": "failed",
        },
        {
            **base,
            "outcome": "outcome_unknown",
            "run_id": root,
            "artifact_id": artifact_id,
            "run_state": "outcome_unknown",
        },
    ]
    watcher._deliver(OWNER, "b2", items, {}, [], datetime.now(UTC))
    with pg_engine.connect() as conn:
        titles = sorted(
            conn.execute(
                sa.text("SELECT title FROM notifications WHERE user_id = :u AND kind = 'workflow_watch'"),
                {"u": LENDER},
            ).scalars()
        )
    assert titles == ["A workflow needs a look", "An action needs your answer"]


def test_a_lender_reopening_a_settled_run_is_told_nothing_is_left_to_answer(svc, api):
    client, tokens = api
    artifact_id, root, notify, _, _ = _unknown(svc)
    _lend(notify, artifact_id)
    assert client.post(_path(notify), json={"outcome": "accepted"}, headers=tokens[LENDER]).status_code == 200
    again = client.get(f"/api/workflow-runs/{root}", headers=tokens[LENDER])
    assert (again.status_code, again.json()["detail"]["error"]) == (403, "nothing_to_settle")
    stranger = client.get(f"/api/workflow-runs/{root}", headers=tokens[STRANGER])
    assert stranger.json()["detail"]["error"] != "nothing_to_settle"


def test_settling_in_a_cancelled_run_records_the_decision_and_leaves_the_run_cancelled(svc, kicks):
    from src.repositories import workflow_dispatch_repo, workflow_runs_repo

    _, root, notify, _, scripted = _unknown(svc)
    workflow_runs_repo().request_cancel(root)
    _tick(root, scripted)
    assert workflow_runs_repo().get(root)["state"] == "cancelled"
    attempts_before = len(workflow_dispatch_repo().list_attempts(notify["id"]))
    kicks.clear()
    result = _reconcile(notify, OWNER, "accepted")
    assert result["receipt_state"] == "reconciled_accepted"
    assert kicks == []
    assert workflow_runs_repo().get(root)["state"] == "cancelled"
    assert len(workflow_dispatch_repo().list_attempts(notify["id"])) == attempts_before
    assert _tick(root, scripted).state == "cancelled"


def test_the_settle_page_has_no_switch_guard_so_a_notice_link_works_with_workflows_off():
    from app.web.spa import load_spa_routes

    route = next(r for r in load_spa_routes() if r.path == "/workflow-runs/{run_id}/settle")
    assert route.guard is None and route.entity == "workflow_run"
