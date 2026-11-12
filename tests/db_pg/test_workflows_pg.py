from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from src.artifacts.errors import ArtifactError, InvalidState
from src.repositories.workflow_approvals_pg import consume_in
from src.workflows import errors as E
from src.workflows import service as workflows
from src.workflows.canonical import parse_definition_text
from src.workflows.contracts import fingerprints_for
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg

pytestmark = pytest.mark.pg_only

OWNER = "wf-owner"
OTHER = "wf-other"
THIRD = "wf-third"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "workflows" / "linear_watch.yaml"
OWNER_ACTOR = {"id": OWNER, "level": "manage"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def svc(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.artifacts.service import service
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, OTHER, THIRD):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    return service()


def _definition(goal: str | None = None) -> dict:
    raw = parse_definition_text(FIXTURE.read_text(encoding="utf-8"))
    raw["trigger"] = {"manual": True}
    if goal:
        raw["goal"] = goal
    return raw


def _save(svc) -> dict:
    return workflows.create_workflow(actor={"id": OWNER}, title=None, raw=_definition(), artifacts_service=svc)


def _activate(
    saved: dict, *, version: int = 1, expect_current: str | None = None, digest: str | None = None, by: str = OWNER
) -> dict:
    from src.repositories import workflow_activations_repo, workflows_repo

    epoch = workflows_repo().get(saved["artifact_id"])["authority_epoch"]
    return workflow_activations_repo().activate(
        artifact_id=saved["artifact_id"],
        version_number=version,
        expected_digest=digest or workflows_repo().get_version(saved["artifact_id"], version)["digest"],
        activated_by=by,
        expected_epoch=epoch,
        expect_current=expect_current,
        pins={"contracts": fingerprints_for({"artifact.update"})},
        execution_snapshot={},
        acknowledgements=[],
    )


def _running_run(activation: dict, **kwargs) -> dict:
    from src.repositories import workflow_runs_repo

    runs = workflow_runs_repo()
    run, _ = runs.create_root_run(
        activation_id=activation["id"],
        initiator_user_id=kwargs.pop("initiator_user_id", OWNER),
        trigger_kind=kwargs.pop("trigger_kind", "manual"),
        trigger_key=kwargs.pop("trigger_key", None),
        **kwargs,
    )
    assert runs.transition(run["id"], ("queued",), "running")
    return runs.get(run["id"])


def _plan(run: dict, key: str = "do[3].notify#0", *, payload: str = "h1", retry: str = "once", approvals: int = 0):
    from src.repositories import workflow_dispatch_repo

    return workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key=key,
        contract_name="artifact.update",
        effect="write",
        retry=retry,
        payload_hash=payload,
        destination_digest="d1",
        approvals_required=approvals,
        evidence_digest="e" if approvals else None,
        policy_digest="p" if approvals else None,
    )


def test_a_saved_workflow_stores_its_definition_with_the_artifact_version(svc):
    from src.repositories import workflows_repo

    saved = _save(svc)
    row = workflows_repo().get_version(saved["artifact_id"], 1)
    assert row["digest"] == saved["digest"] and row["definition"]["workflow"] == "linear-watch"
    shown = workflows.show_workflow(svc._require(saved["artifact_id"]), None)
    assert shown["owner_user_id"] == OWNER and shown["version"]["contract_drift"] == []
    assert "linear-watch" in shown["version"]["yaml"] and shown["active_version"] is None

    invalid = _definition()
    invalid["do"][0]["read"]["tools"] = ["slack.post_message"]
    with pytest.raises(workflows.DefinitionInvalid):
        workflows.add_version(
            actor=OWNER_ACTOR,
            artifact_id=saved["artifact_id"],
            raw=invalid,
            base_version=1,
            note=None,
            artifacts_service=svc,
        )
    assert [v["version_number"] for v in workflows_repo().list_versions(saved["artifact_id"])] == [1]


def test_two_saves_against_the_same_version_let_exactly_one_through(svc):
    saved = _save(svc)
    outcomes: list[str] = []

    def save(goal: str) -> None:
        try:
            workflows.add_version(
                actor=OWNER_ACTOR,
                artifact_id=saved["artifact_id"],
                raw=_definition(goal),
                base_version=1,
                note=None,
                artifacts_service=svc,
            )
            outcomes.append("saved")
        except ArtifactError as exc:
            outcomes.append(exc.code)

    threads = [threading.Thread(target=save, args=(f"goal {i}",)) for i in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(outcomes) == ["base_not_head", "saved"]


def test_two_activations_racing_leave_one_active_activation(svc):
    from src.repositories import workflow_activations_repo

    saved = _save(svc)
    workflows.add_version(
        actor=OWNER_ACTOR,
        artifact_id=saved["artifact_id"],
        raw=_definition("second"),
        base_version=1,
        note=None,
        artifacts_service=svc,
    )
    first = _activate(saved, version=1)
    results: list[str] = []

    def activate() -> None:
        try:
            _activate(saved, version=2, expect_current=first["id"])
            results.append("won")
        except E.ActivationConflict:
            results.append("conflict")

    threads = [threading.Thread(target=activate) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["conflict", "conflict", "conflict", "won"]
    states = sorted(a["state"] for a in workflow_activations_repo().list_for_artifact(saved["artifact_id"]))
    assert states == ["active", "superseded"]
    assert workflow_activations_repo().get_active(saved["artifact_id"])["version_number"] == 2


def test_an_activation_pins_its_version_and_blocks_purge(svc, pg_engine):
    saved = _save(svc)
    workflows.add_version(
        actor=OWNER_ACTOR,
        artifact_id=saved["artifact_id"],
        raw=_definition("second"),
        base_version=1,
        note=None,
        artifacts_service=svc,
    )
    _activate(saved, version=1)
    with pytest.raises(InvalidState, match="pinned"):
        svc.delete_live_version(actor=OWNER_ACTOR, artifact_id=saved["artifact_id"], number=1)
    with pytest.raises(IntegrityError), pg_engine.begin() as conn:
        conn.execute(
            sa.text("DELETE FROM artifact_versions WHERE artifact_id = :id AND number = 1"),
            {"id": saved["artifact_id"]},
        )
    svc.trash(actor=OWNER_ACTOR, artifact_id=saved["artifact_id"])
    with pytest.raises(InvalidState, match="activated"):
        svc.purge(actor=OWNER_ACTOR, artifact_id=saved["artifact_id"])


def test_trash_pauses_and_a_transfer_bumps_the_epoch_in_the_same_transaction(svc, pg_engine):
    from src.repositories import workflows_repo

    saved = _save(svc)
    other = _save(svc)
    svc.trash(actor=OWNER_ACTOR, artifact_id=saved["artifact_id"])
    assert workflows_repo().get(saved["artifact_id"])["paused_reason"] == "trashed"
    listed = {row["artifact_id"] for row in workflows.list_workflows(OWNER_ACTOR)}
    assert other["artifact_id"] in listed and saved["artifact_id"] not in listed

    with pg_engine.begin() as conn:
        workflows_repo().handover_in(conn, other["artifact_id"], OTHER)
    moved = workflows_repo().get(other["artifact_id"])
    assert (moved["owner_user_id"], moved["authority_epoch"], moved["paused_reason"]) == (
        OTHER,
        1,
        "ownership_transfer",
    )


@pytest.mark.parametrize(
    ("breaker", "error"),
    [
        ("cancel", E.RunCancelled),
        ("pause", E.WorkflowPaused),
        ("epoch", E.ActivationInactive),
        ("test_run", E.DryRunWrite),
    ],
)
def test_a_dispatch_claim_refuses_when_authority_changed_before_it(svc, breaker, error):
    from src.repositories import (
        workflow_authority_repo,
        workflow_dispatch_repo,
        workflow_runs_repo,
        workflows_repo,
    )

    saved = _save(svc)
    activation = _activate(saved)
    run = _running_run(activation, mode="test" if breaker == "test_run" else "live")
    invocation, _ = _plan(run)
    if breaker == "cancel":
        assert workflow_runs_repo().request_cancel(run["id"]) == 1
    elif breaker == "pause":
        assert workflows_repo().pause(saved["artifact_id"], "owner_request")
    elif breaker == "epoch":
        workflow_authority_repo().grant_consent(
            artifact_id=saved["artifact_id"],
            person_user_id=OTHER,
            connection_ref="calendar",
            scope={},
            expires_at=None,
            succession_allowed=False,
            expected_owner=OWNER,
        )
    with pytest.raises(error):
        workflow_dispatch_repo().claim_attempt(invocation["id"], worker="w1")
    assert workflow_dispatch_repo().list_attempts(invocation["id"]) == []


def test_an_invocation_has_one_identity_and_a_changed_payload_is_a_conflict(svc):
    saved = _save(svc)
    run = _running_run(_activate(saved))
    first, created = _plan(run)
    again, created_again = _plan(run)
    assert (created, created_again, first["id"] == again["id"]) == (True, False, True)
    with pytest.raises(E.PayloadConflict):
        _plan(run, payload="another")
    _other, created_other = _plan(run, key="do[3].notify#1")
    assert created_other is True


def test_an_unkeyed_write_gets_one_attempt_and_an_unknown_outcome_waits_for_reconciliation(svc):
    from src.repositories import workflow_dispatch_repo

    dispatch = workflow_dispatch_repo()
    saved = _save(svc)
    run = _running_run(_activate(saved))
    invocation, _ = _plan(run)

    attempt = dispatch.claim_attempt(invocation["id"], worker="w1")
    with pytest.raises(E.AlreadyInFlight):
        dispatch.claim_attempt(invocation["id"], worker="w2")
    assert dispatch.mark_sent(attempt["id"])
    receipt = dispatch.record_result(attempt["id"], "unknown", error="reply lost")
    assert dispatch.record_result(attempt["id"], "accepted")["id"] == receipt["id"]
    assert dispatch.get_invocation(invocation["id"])["state"] == "outcome_unknown"
    with pytest.raises(E.OutcomeUnknown):
        dispatch.claim_attempt(invocation["id"], worker="w3")

    settled = dispatch.reconcile(receipt["id"], "reconciled_not_sent", actor_user_id=OWNER, note="checked in Slack")
    assert settled["state"] == "reconciled_not_sent"
    assert [e["to_state"] for e in dispatch.receipt_history(receipt["id"])] == ["unknown", "reconciled_not_sent"]
    assert dispatch.reconcile(receipt["id"], "reconciled_accepted", actor_user_id=OWNER, note=None) is None
    with pytest.raises(E.AttemptsExhausted):
        dispatch.claim_attempt(invocation["id"], worker="w4")


def test_an_approval_is_decided_by_its_assignee_and_consumed_once(svc, pg_engine):
    from src.repositories import workflow_approvals_repo, workflow_dispatch_repo

    approvals, dispatch = workflow_approvals_repo(), workflow_dispatch_repo()
    saved = _save(svc)
    run = _running_run(_activate(saved))
    invocation, _ = _plan(run, approvals=1)
    with pytest.raises(E.ApprovalNotValid):
        dispatch.claim_attempt(invocation["id"], worker="w1")

    approval, created = approvals.request(
        root_run_id=run["root_run_id"],
        invocation_id=invocation["id"],
        policy="person",
        stage=1,
        payload_hash="h1",
        evidence_digest="e",
        policy_digest="p",
        authority_epoch=run["authority_epoch"],
        assignee_user_id=OTHER,
        owner_routed=False,
        approver_agent_id=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    assert created
    now = datetime.now(UTC)
    with pytest.raises(E.NotEligible):
        approvals.decide(approval["id"], approve=True, decided_by_user_id=THIRD, via="person", now=now)
    with pytest.raises(E.NotEligible):
        approvals.decide(approval["id"], approve=True, decided_by_user_id=None, via="agent", now=now)
    approvals.decide(approval["id"], approve=True, decided_by_user_id=OTHER, via="person", now=now)
    with pytest.raises(E.ApprovalClosed):
        approvals.decide(approval["id"], approve=True, decided_by_user_id=OTHER, via="person", now=now)

    attempt = dispatch.claim_attempt(invocation["id"], worker="w1", approval_ids=(approval["id"],))
    assert attempt["approval_id"] == approval["id"]
    with pg_engine.begin() as conn:
        again = consume_in(
            conn,
            approval_id=approval["id"],
            invocation_id=invocation["id"],
            payload_hash="h1",
            evidence_digest="e",
            policy_digest="p",
            authority_epoch=run["authority_epoch"],
            attempt_id=None,
        )
    assert again is False
    assert approvals.get(approval["id"])["state"] == "consumed"


def test_an_owner_routed_approval_is_decided_by_the_owner_or_an_active_deputy(svc):
    from src.repositories import workflow_approvals_repo, workflow_authority_repo

    approvals, authority = workflow_approvals_repo(), workflow_authority_repo()
    saved = _save(svc)
    run = _running_run(_activate(saved))
    now = datetime.now(UTC)

    def request(key: str) -> dict:
        invocation, _ = _plan(run, key, approvals=1)
        return approvals.request(
            root_run_id=run["root_run_id"],
            invocation_id=invocation["id"],
            policy="person",
            stage=1,
            payload_hash="h1",
            evidence_digest="e",
            policy_digest="p",
            authority_epoch=run["authority_epoch"],
            assignee_user_id=None,
            owner_routed=True,
            approver_agent_id=None,
            expires_at=now + timedelta(hours=1),
        )[0]

    first = request("a")
    with pytest.raises(E.NotEligible):
        approvals.decide(first["id"], approve=True, decided_by_user_id=OTHER, via="person", now=now)
    authority.set_deputy(saved["artifact_id"], OTHER, OWNER, now - timedelta(minutes=1))
    with pytest.raises(E.NotEligible):
        approvals.decide(first["id"], approve=True, decided_by_user_id=OTHER, via="person", now=now)
    authority.set_deputy(saved["artifact_id"], OTHER, OWNER, now + timedelta(days=3))
    assert [a["id"] for a in approvals.pending_for_user(OTHER, now)] == [first["id"]]
    assert [a["id"] for a in approvals.pending_for_user(OTHER, now, artifact_id=saved["artifact_id"])] == [first["id"]]
    assert approvals.pending_for_user(OTHER, now, artifact_id="another-workflow") == []
    decided = approvals.decide(first["id"], approve=True, decided_by_user_id=OTHER, via="person", now=now)
    assert decided["decided_by_user_id"] == OTHER and decided["assignee_user_id"] is None
    second = request("b")
    assert (
        approvals.decide(second["id"], approve=False, decided_by_user_id=OWNER, via="person", now=now)["state"]
        == "denied"
    )


def test_budget_reservations_hold_the_root_cap_and_keep_uncertain_charges(svc):
    from src.repositories import workflow_budget_repo

    budget = workflow_budget_repo()
    saved = _save(svc)
    run = _running_run(_activate(saved), budget_cap_usd=Decimal("1.00"))
    root = run["root_run_id"]

    def reserve(amount: str):
        return budget.reserve(
            root_run_id=root, run_id=run["id"], invocation_id=None, kind="model_call", bound_usd=Decimal(amount)
        )

    first = reserve("0.60")
    assert first and reserve("0.60") is None
    assert budget.mark_unknown(first) and reserve("0.50") is None
    assert budget.settle(first, Decimal("0.30"))
    assert budget.committed(root) == Decimal("0.30")

    won: list[str | None] = []
    threads = [threading.Thread(target=lambda: won.append(reserve("0.30"))) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len([r for r in won if r]) == 2
    assert budget.committed(root) <= Decimal("1.00")


def test_a_business_event_notifies_once_across_runs_until_its_revision_changes(svc):
    from src.repositories import workflow_events_repo

    events = workflow_events_repo()
    saved = _save(svc)
    key = {"artifact_id": saved["artifact_id"], "source": "linear", "event_key": "comment-1"}
    assert events.observe(**key, revision="1", run_id=None) == "new"
    assert events.claim_notification(**key, revision="1") is True
    assert events.observe(**key, revision="1", run_id=None) == "unchanged"
    assert events.claim_notification(**key, revision="1") is False
    assert events.observe(**key, revision="2", run_id=None) == "revised"
    assert events.claim_notification(**key, revision="2") is True

    scope = {"artifact_id": saved["artifact_id"], "source": "linear", "scope": "project"}
    assert events.advance_cursor(**scope, value="2026-10-02", run_id=None)
    assert events.advance_cursor(**scope, value="2026-10-01", run_id=None) == {}
    assert events.get_cursor(**scope) == "2026-10-02"


def test_nested_runs_are_deduplicated_per_parent_invocation_and_stop_at_depth_three(svc):
    from src.repositories import workflow_runs_repo

    runs = workflow_runs_repo()
    saved = _save(svc)
    activation = _activate(saved)
    parent = _running_run(activation, trigger_kind="schedule", trigger_key="slot-1")
    same, created = runs.create_root_run(
        activation_id=activation["id"], initiator_user_id=None, trigger_kind="schedule", trigger_key="slot-1"
    )
    assert (created, same["id"]) == (False, parent["id"])

    current = parent
    for depth in (1, 2, 3):
        child, made = runs.create_child_run(
            parent_run_id=current["id"], parent_invocation_key=f"k{depth}", activation_id=activation["id"]
        )
        again, made_again = runs.create_child_run(
            parent_run_id=current["id"], parent_invocation_key=f"k{depth}", activation_id=activation["id"]
        )
        assert (child["depth"], made, made_again, again["id"]) == (depth, True, False, child["id"])
        assert child["root_run_id"] == parent["id"]
        current = child
    with pytest.raises(E.NestingTooDeep):
        runs.create_child_run(parent_run_id=current["id"], parent_invocation_key="k4", activation_id=activation["id"])


def test_a_step_retries_as_attempts_a_deputy_event_notifies_the_owner_and_a_run_can_be_seeded(svc):
    from unittest.mock import patch

    from src.repositories import workflow_authority_repo, workflow_runs_repo
    from src.workflows.deputy import record_deputy_operation

    runs = workflow_runs_repo()
    saved = _save(svc)
    activation = _activate(saved)
    source = _running_run(activation)
    step = runs.ensure_step_run(source["id"], "do[0].read", max_attempts=2)
    assert [runs.begin_step_attempt(step["id"]) for _ in range(3)] == [1, 2, None]
    assert runs.complete_step(step["id"], "succeeded", None, {"comments": []}, "d")

    seeded, _ = workflows.start_seeded_test_run(
        user={"id": OWNER}, activation_id=activation["id"], seed_run_id=source["id"], trigger_key="debug-1"
    )
    assert seeded["seeded_from_run_id"] == source["id"]
    assert workflows.read_seed_outputs(user={"id": OWNER}, run_id=seeded["id"]) == {
        step["invocation_key"]: {"comments": []}
    }
    with pytest.raises(E.SeedNotAllowed):
        workflows.read_seed_outputs(user={"id": THIRD}, run_id=seeded["id"])
    assert workflows.read_seed_outputs(user={"id": OWNER}, run_id=source["id"]) == {}

    with patch("src.workflows.notify.deliver", return_value=True) as publish:
        event = record_deputy_operation(artifact_id=saved["artifact_id"], deputy_user_id=OTHER, action="pause")
    assert publish.call_args.args[0] == OWNER
    assert workflow_authority_repo().deputy_events(saved["artifact_id"])[0]["id"] == event


def test_a_seeded_run_is_a_test_run_of_the_same_workflow_started_through_a_service_checked_grant(svc):
    from src.repositories import workflow_runs_repo
    from src.workflows.grants import SeedGrant

    runs = workflow_runs_repo()
    saved, other = _save(svc), _save(svc)
    activation, other_activation = _activate(saved), _activate(other)
    source = _running_run(activation)

    with pytest.raises(E.SeedNotAllowed):
        runs.create_seeded_test_run(
            grant="OWNER", activation_id=activation["id"], seed_run_id=source["id"], trigger_key="a"
        )
    owner_grant = SeedGrant.from_principal({"id": OWNER}, saved["artifact_id"])
    with pytest.raises(E.SeedNotAllowed):
        runs.create_seeded_test_run(
            grant=owner_grant, activation_id=other_activation["id"], seed_run_id=source["id"], trigger_key="b"
        )
    with pytest.raises(E.SeedNotAllowed):
        SeedGrant.from_principal({"id": THIRD}, saved["artifact_id"])

    started, _ = workflows.start_seeded_test_run(
        user={"id": OWNER}, activation_id=activation["id"], seed_run_id=source["id"], trigger_key="g"
    )
    assert (started["mode"], started["seeded_from_run_id"]) == ("test", source["id"])
    with pytest.raises(E.SeedNotAllowed):
        workflows.start_seeded_test_run(
            user={"id": THIRD}, activation_id=activation["id"], seed_run_id=source["id"], trigger_key="h"
        )


def test_a_replay_copies_the_input_and_event_context_and_only_the_owner_of_this_workflow_may_start_one(
    svc, pg_engine, monkeypatch
):
    from src.repositories import workflow_engine_repo, workflow_runs_repo
    from src.workflows.engine import runs as engine_runs
    from src.workflows.grants import ReplayGrant

    runs = workflow_runs_repo()
    saved, other = _save(svc), _save(svc)
    activation, other_activation = _activate(saved), _activate(other)
    source = _running_run(activation, trigger_kind="webhook")
    queued, _ = runs.create_root_run(
        activation_id=activation["id"], initiator_user_id=OWNER, trigger_kind="manual", trigger_key=None
    )
    foreign = _running_run(other_activation)
    child, _ = runs.create_child_run(
        parent_run_id=source["id"], parent_invocation_key="inv-1", activation_id=activation["id"]
    )
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO workflow_run_inputs (run_id, input) VALUES (:id, CAST(:v AS jsonb))"),
            {"id": source["id"], "v": '{"ticket": "T-1"}'},
        )

    def replay(run_id: str, key: str, expected: str | None = None):
        return workflows.start_replay_test_run(
            user={"id": OWNER},
            activation_id=activation["id"],
            source_run_id=run_id,
            trigger_key=key,
            budget_cap_usd=None,
            expected_activation_id=expected,
        )

    first, created = replay(source["id"], "replay:s:k", activation["id"])
    assert created and (first["mode"], first["trigger_kind"]) == ("test", "replay")
    assert first["replayed_from_run_id"] == source["id"]
    assert first["replay_context"]["trigger_kind"] == "webhook"
    assert first["replay_context"]["reconstructed"] is False
    assert workflow_engine_repo().root_input(first["id"]) == {"ticket": "T-1"}
    again, created_again = replay(source["id"], "replay:s:k", activation["id"])
    assert (again["id"], created_again) == (first["id"], False)

    nested, _ = replay(first["id"], "replay:r:k")
    assert nested["replay_context"] == first["replay_context"]
    assert workflow_engine_repo().root_input(nested["id"]) == {"ticket": "T-1"}
    never_started, _ = replay(queued["id"], "replay:q:k")
    assert never_started["replay_context"]["reconstructed"] is True

    seeded, _ = workflows.start_seeded_test_run(
        user={"id": OWNER}, activation_id=activation["id"], seed_run_id=first["id"], trigger_key="from:x:1"
    )
    assert seeded["replay_context"] == first["replay_context"]
    assert workflow_engine_repo().root_input(seeded["id"]) == {"ticket": "T-1"}

    with pytest.raises(E.ReplayRefused) as stranger:
        runs.create_replay_run(
            grant=ReplayGrant(OTHER, saved["artifact_id"], source["id"]),
            activation_id=activation["id"],
            trigger_key="replay:s:x",
            budget_cap_usd=None,
        )
    assert stranger.value.code == "not_owner"
    with pytest.raises(E.ReplayRefused) as wrong_workflow:
        runs.create_replay_run(
            grant=ReplayGrant(OWNER, other["artifact_id"], source["id"]),
            activation_id=activation["id"],
            trigger_key="replay:s:y",
            budget_cap_usd=None,
        )
    assert wrong_workflow.value.code == "replay_not_allowed"
    with pytest.raises(E.ReplayRefused):
        runs.create_replay_run(
            grant="OWNER", activation_id=activation["id"], trigger_key="replay:s:z", budget_cap_usd=None
        )

    def start(**kwargs):
        return engine_runs.start_test_run(
            user={"id": OWNER}, caller_user_id=kwargs.pop("caller", OWNER), artifact_id=saved["artifact_id"], **kwargs
        )

    refusals = [
        ({"replay_run_id": source["id"], "expected_activation_id": "stale"}, "version_changed", 409),
        ({"replay_run_id": foreign["id"]}, "replay_not_allowed", 403),
        ({"replay_run_id": "wfr_missing"}, "run_not_found", 404),
        ({"replay_run_id": source["id"], "from_step": "a", "seed_run_id": source["id"]}, "invalid_request", 422),
        ({"replay_run_id": child["id"]}, "replay_not_allowed", 403),
        ({"expected_activation_id": activation["id"]}, "invalid_request", 422),
        ({"replay_run_id": source["id"], "caller": OTHER}, "not_owner", 403),
    ]
    for kwargs, code, status in refusals:
        with pytest.raises(engine_runs.RunRefused) as refused:
            start(**kwargs)
        assert (refused.value.code, refused.value.status) == (code, status)

    workflows.add_version(
        actor=OWNER_ACTOR,
        artifact_id=saved["artifact_id"],
        raw=_definition("second"),
        base_version=1,
        note=None,
        artifacts_service=svc,
    )
    _activate(saved, version=2, expect_current=activation["id"])
    real_active = engine_runs._active
    monkeypatch.setattr(engine_runs, "_active", lambda artifact_id: activation)
    with pytest.raises(engine_runs.RunRefused) as raced:
        start(replay_run_id=source["id"], expected_activation_id=activation["id"])
    assert (raced.value.code, raced.value.status) == ("version_changed", 409)
    with pytest.raises(engine_runs.RunRefused) as unguarded:
        start(replay_run_id=source["id"])
    assert unguarded.value.code == "activation_inactive"

    monkeypatch.setattr(engine_runs, "_active", real_active)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_activations SET authority_epoch = authority_epoch + 7 WHERE id = :id"),
            {"id": engine_runs._active(saved["artifact_id"])["id"]},
        )
    with pytest.raises(engine_runs.RunRefused) as stale_authority:
        start(replay_run_id=source["id"], expected_activation_id=engine_runs._active(saved["artifact_id"])["id"])
    assert stale_authority.value.code == "activation_inactive"


def test_cancelling_a_run_marks_an_in_flight_call_unknown_and_a_late_result_cannot_undo_it(svc):
    from src.repositories import workflow_dispatch_repo, workflow_runs_repo

    dispatch, runs = workflow_dispatch_repo(), workflow_runs_repo()
    saved = _save(svc)
    run = _running_run(_activate(saved))
    invocation, _ = _plan(run)
    attempt = dispatch.claim_attempt(invocation["id"], worker="w1")
    assert dispatch.mark_sent(attempt["id"])

    assert runs.request_cancel(run["id"]) == 1
    assert dispatch.get_invocation(invocation["id"])["state"] == "outcome_unknown"
    receipt = dispatch.record_result(attempt["id"], "accepted", provider_ref="late")
    assert receipt["state"] == "unknown"
    assert dispatch.get_invocation(invocation["id"])["state"] == "outcome_unknown"
    assert runs.transition(run["id"], ("running",), "running") is False


@pytest.mark.parametrize("breaker", ["pause", "epoch", "activation_epoch"])
def test_a_child_claim_is_fenced_by_its_parents_authority_and_its_own_activation_epoch(svc, pg_engine, breaker):
    from src.repositories import (
        workflow_authority_repo,
        workflow_dispatch_repo,
        workflow_runs_repo,
        workflows_repo,
    )

    runs = workflow_runs_repo()
    parent_saved, child_saved = _save(svc), _save(svc)
    parent_activation, child_activation = _activate(parent_saved), _activate(child_saved)
    parent = _running_run(parent_activation)
    child, _ = runs.create_child_run(
        parent_run_id=parent["id"], parent_invocation_key="k", activation_id=child_activation["id"]
    )
    assert runs.transition(child["id"], ("queued",), "running")
    invocation, _ = _plan(runs.get(child["id"]))
    if breaker == "pause":
        workflows_repo().pause(parent_saved["artifact_id"], "owner_request")
        expected = E.WorkflowPaused
    elif breaker == "epoch":
        workflow_authority_repo().grant_consent(
            artifact_id=parent_saved["artifact_id"],
            person_user_id=OTHER,
            connection_ref="calendar",
            scope={},
            expires_at=None,
            succession_allowed=False,
            expected_owner=OWNER,
        )
        expected = E.ActivationInactive
    else:
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE workflow_activations SET authority_epoch = 7 WHERE id = :id"),
                {"id": child_activation["id"]},
            )
        expected = E.ActivationInactive
    with pytest.raises(expected):
        workflow_dispatch_repo().claim_attempt(invocation["id"], worker="w1")


def test_an_approval_is_bound_to_the_invocations_content_approvers_and_single_use(svc):
    from src.repositories import workflow_approvals_repo, workflow_dispatch_repo

    approvals, dispatch = workflow_approvals_repo(), workflow_dispatch_repo()
    run = _running_run(_activate(_save(svc)))
    invocation, _ = _plan(run, approvals=1)
    base = {
        "root_run_id": run["root_run_id"],
        "invocation_id": invocation["id"],
        "policy": "person",
        "stage": 1,
        "payload_hash": "h1",
        "evidence_digest": "e",
        "policy_digest": "p",
        "authority_epoch": run["authority_epoch"],
        "assignee_user_id": OTHER,
        "owner_routed": False,
        "approver_agent_id": None,
        "expires_at": datetime.now(UTC) + timedelta(hours=1),
    }
    with pytest.raises(E.PayloadConflict):
        approvals.request(**{**base, "evidence_digest": "other evidence"})
    approval, _ = approvals.request(**base)
    with pytest.raises(E.PayloadConflict):
        approvals.request(**{**base, "assignee_user_id": THIRD})
    approvals.decide(approval["id"], approve=True, decided_by_user_id=OTHER, via="person", now=datetime.now(UTC))
    dispatch.claim_attempt(invocation["id"], worker="w1", approval_ids=(approval["id"],))
    with pytest.raises(E.ApprovalClosed):
        approvals.request(**base)


def test_a_keyed_resend_reuses_the_consumed_approval_without_consuming_it_again(svc):
    from src.repositories import workflow_approvals_repo, workflow_dispatch_repo

    approvals, dispatch = workflow_approvals_repo(), workflow_dispatch_repo()
    run = _running_run(_activate(_save(svc)))
    invocation, _ = _plan(run, retry="keyed", approvals=1)
    approval, _ = approvals.request(
        root_run_id=run["root_run_id"],
        invocation_id=invocation["id"],
        policy="person",
        stage=1,
        payload_hash="h1",
        evidence_digest="e",
        policy_digest="p",
        authority_epoch=run["authority_epoch"],
        assignee_user_id=OTHER,
        owner_routed=False,
        approver_agent_id=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    approvals.decide(approval["id"], approve=True, decided_by_user_id=OTHER, via="person", now=datetime.now(UTC))
    first = dispatch.claim_attempt(invocation["id"], worker="w1", approval_ids=(approval["id"],))
    dispatch.mark_sent(first["id"])
    receipt = dispatch.record_result(first["id"], "unknown")
    dispatch.reconcile(receipt["id"], "reconciled_not_sent", actor_user_id=OWNER, note=None)

    second = dispatch.claim_attempt(invocation["id"], worker="w2")
    assert (second["attempt_no"], second["approval_id"]) == (2, approval["id"])


def test_an_agent_approval_is_decided_only_by_a_run_of_the_named_agent(svc, pg_engine):
    from src.repositories import workflow_approvals_repo

    approvals = workflow_approvals_repo()
    run = _running_run(_activate(_save(svc)))
    invocation, _ = _plan(run, approvals=1)
    with pg_engine.begin() as conn:
        for run_id, agent_id in (("ar-good", "agent-approver"), ("ar-other", "agent-other")):
            conn.execute(
                sa.text(
                    "INSERT INTO agent_runs (id, agent_id, owner_user_id, trigger_kind, prompt, status, started_at) "
                    "VALUES (:id, :agent, :owner, 'manual', 'p', 'succeeded', CURRENT_TIMESTAMP)"
                ),
                {"id": run_id, "agent": agent_id, "owner": OWNER},
            )
    approval, _ = approvals.request(
        root_run_id=run["root_run_id"],
        invocation_id=invocation["id"],
        policy="agent",
        stage=1,
        payload_hash="h1",
        evidence_digest="e",
        policy_digest="p",
        authority_epoch=run["authority_epoch"],
        assignee_user_id=None,
        owner_routed=False,
        approver_agent_id="agent-approver",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    now = datetime.now(UTC)
    for bad in (None, "ar-other", "ar-missing"):
        with pytest.raises(E.NotEligible):
            approvals.decide(
                approval["id"], approve=True, decided_by_user_id=None, via="agent", now=now, agent_run_id=bad
            )
    with pytest.raises(E.NotEligible):
        approvals.decide(
            approval["id"], approve=True, decided_by_user_id=None, via="agent", now=now, agent_run_id="ar-good"
        )
    assert approvals.bind_agent_run(approval["id"], "ar-good")
    assert not approvals.bind_agent_run(approval["id"], "ar-other")
    with pytest.raises(E.NotEligible):
        approvals.decide(
            approval["id"], approve=True, decided_by_user_id=None, via="agent", now=now, agent_run_id="ar-other"
        )
    decided = approvals.decide(
        approval["id"], approve=True, decided_by_user_id=None, via="agent", now=now, agent_run_id="ar-good"
    )
    assert decided["approver_agent_run_id"] == "ar-good"


def test_only_the_owner_activates_a_workflow(svc):
    with pytest.raises(E.NotEligible):
        _activate(_save(svc), by=OTHER)


def test_a_replayed_older_event_revision_never_reopens_notification(svc):
    from src.repositories import workflow_events_repo

    events = workflow_events_repo()
    key = {"artifact_id": _save(svc)["artifact_id"], "source": "linear", "event_key": "comment-9"}
    assert events.observe(**key, revision="1", run_id=None) == "new"
    assert events.claim_notification(**key, revision="1")
    assert events.observe(**key, revision="2", run_id=None) == "revised"
    assert events.claim_notification(**key, revision="2")
    assert events.observe(**key, revision="1", run_id=None) == "unchanged"
    assert events.claim_notification(**key, revision="1") is False


def test_cursors_compare_by_their_declared_kind(svc):
    from src.repositories import workflow_events_repo

    events = workflow_events_repo()
    scope = {"artifact_id": _save(svc)["artifact_id"], "source": "linear", "scope": "p"}
    assert events.advance_cursor(**scope, value="9", run_id=None, kind="number")
    assert events.advance_cursor(**scope, value="10", run_id=None, kind="number")
    assert events.get_cursor(**scope) == "10"
    with pytest.raises(E.WorkflowError):
        events.advance_cursor(**scope, value="2026-01-01T00:00:00Z", run_id=None, kind="timestamp")
    stamps = {"artifact_id": scope["artifact_id"], "source": "linear", "scope": "t"}
    assert events.advance_cursor(**stamps, value="2026-10-01T23:00:00+00:00", run_id=None, kind="timestamp")
    assert events.advance_cursor(**stamps, value="2026-10-02T01:00:00+05:00", run_id=None, kind="timestamp") == {}
    assert events.advance_cursor(**stamps, value="2026-10-01T23:30:00Z", run_id=None, kind="timestamp")


def test_a_second_trash_of_a_trashed_workflow_still_pauses_it(svc):
    from src.repositories import artifacts_repo, workflows_repo

    saved = _save(svc)
    artifacts_repo().update_settings(saved["artifact_id"], status="trashed")
    assert workflows_repo().get(saved["artifact_id"])["paused_at"] is None
    svc.trash(actor=OWNER_ACTOR, artifact_id=saved["artifact_id"])
    assert workflows_repo().get(saved["artifact_id"])["paused_reason"] == "trashed"


def test_a_workflow_created_after_a_transfer_or_trash_starts_with_the_current_owner_and_pause(svc, pg_engine):
    from src.repositories import artifacts_repo, workflows_repo

    plain = svc.create(
        actor={"id": OWNER},
        title="Plain",
        content={"markdown": "# Plain\n"},
        visibility="instance",
        instance_audience="shared",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    artifacts_repo().update_settings(plain["id"], owner_user_id=OTHER, status="trashed")
    with pg_engine.begin() as conn:
        workflows_repo().create_in(conn, plain["id"], OWNER, 1)
    row = workflows_repo().get(plain["id"])
    assert (row["owner_user_id"], row["paused_reason"]) == (OTHER, "trashed")


def test_a_generic_publish_to_a_workflow_artifact_is_refused(svc):
    saved = _save(svc)
    with pytest.raises(InvalidState, match="workflow"):
        svc.submit_version(
            actor=OWNER_ACTOR,
            artifact_id=saved["artifact_id"],
            content={"markdown": "# not a definition"},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
        )


def test_the_list_fills_its_limit_with_workflows_the_caller_can_open(svc):
    mine = workflows.create_workflow(actor={"id": OTHER}, title=None, raw=_definition(), artifacts_service=svc)
    for _ in range(3):
        _save(svc)
    listed = workflows.list_workflows({"id": OTHER}, limit=1)
    assert [row["artifact_id"] for row in listed] == [mine["artifact_id"]]


def test_the_list_pages_newest_first_without_skipping_or_repeating_ties(svc, pg_engine):
    from src.repositories import workflows_repo

    ids = sorted(_save(svc)["artifact_id"] for _ in range(5))
    base = datetime(2026, 10, 1, tzinfo=UTC)
    stamps = {ids[0]: base + timedelta(hours=2), ids[1]: base + timedelta(hours=1)}
    for artifact_id in ids[2:]:
        stamps[artifact_id] = base
    with pg_engine.begin() as conn:
        for artifact_id, stamp in stamps.items():
            conn.execute(
                sa.text("UPDATE workflows SET updated_at = :t WHERE artifact_id = :a"),
                {"t": stamp, "a": artifact_id},
            )
    seen: list[str] = []
    cursor = None
    while batch := workflows_repo().list_workflows_after(2, cursor):
        seen.extend(row["artifact_id"] for row in batch)
        cursor = (batch[-1]["updated_at"], batch[-1]["artifact_id"])
    assert seen == [ids[0], ids[1], *sorted(ids[2:], reverse=True)]
    newest, truncated = workflows.list_visible_workflows(OWNER_ACTOR, 2)
    assert [row["artifact_id"] for row in newest] == [ids[0], ids[1]] and truncated is True


def test_the_version_list_pages_and_an_unknown_version_is_not_found(svc):
    saved = _save(svc)
    for goal in ("two", "three"):
        workflows.add_version(
            actor=OWNER_ACTOR,
            artifact_id=saved["artifact_id"],
            raw=_definition(goal),
            base_version=len(workflows.show_workflow(svc._require(saved["artifact_id"]), None)["versions"]),
            note=None,
            artifacts_service=svc,
        )
    artifact = svc._require(saved["artifact_id"])
    first = workflows.show_workflow(artifact, None, None, 2)
    assert [v["version_number"] for v in first["versions"]] == [3, 2] and first["versions_next_before"] == 2
    second = workflows.show_workflow(artifact, None, 2, 2)
    assert [v["version_number"] for v in second["versions"]] == [1] and second["versions_next_before"] is None
    with pytest.raises(workflows.VersionNotFound):
        workflows.show_workflow(artifact, 99)


def test_validation_does_not_reveal_a_workflow_the_caller_cannot_open(svc):
    private = _save(svc)
    raw = _definition()
    raw["do"].append({"child": {"workflow": private["artifact_id"], "digest": private["digest"]}})
    stranger = workflows.validate(raw, owner_user_id=OTHER, actor={"id": OTHER})
    assert "nested_not_found" in [i.code for i in stranger.errors]
    owner = workflows.validate(raw, owner_user_id=OWNER, actor={"id": OWNER})
    assert owner.valid, [i.public() for i in owner.errors]


def test_cancel_claim_and_result_racing_on_one_run_never_deadlock(svc):
    from src.repositories import workflow_dispatch_repo, workflow_runs_repo

    dispatch, runs = workflow_dispatch_repo(), workflow_runs_repo()
    activation = _activate(_save(svc))
    errors: list[BaseException] = []

    def claim(invocation_id: str) -> None:
        try:
            dispatch.claim_attempt(invocation_id, worker="w")
        except E.WorkflowError:
            pass
        except sa.exc.DBAPIError as exc:
            errors.append(exc)

    def record(attempt_id: str) -> None:
        try:
            dispatch.record_result(attempt_id, "unknown")
        except sa.exc.DBAPIError as exc:
            errors.append(exc)

    def reconcile_later(invocation_id: str) -> None:
        try:
            for attempt in dispatch.list_attempts(invocation_id):
                dispatch.mark_sent(attempt["id"])
        except sa.exc.DBAPIError as exc:
            errors.append(exc)

    def cancel(run_id: str) -> None:
        try:
            runs.request_cancel(run_id)
        except sa.exc.DBAPIError as exc:
            errors.append(exc)

    for index in range(12):
        run = _running_run(activation, trigger_key=f"slot-{index}")
        invocations = [_plan(run, f"k{n}")[0]["id"] for n in range(3)]
        in_flight = dispatch.claim_attempt(invocations[0], worker="w0")
        dispatch.mark_sent(in_flight["id"])
        threads = [threading.Thread(target=claim, args=(i,)) for i in invocations[1:]]
        threads.append(threading.Thread(target=cancel, args=(run["id"],)))
        threads.append(threading.Thread(target=record, args=(in_flight["id"],)))
        threads.append(threading.Thread(target=reconcile_later, args=(invocations[0],)))
        [t.start() for t in threads]
        [t.join() for t in threads]
    assert errors == []


def test_a_failed_trash_leaves_the_workflow_unpaused(svc, monkeypatch):
    from src.repositories import workflows_repo

    saved = _save(svc)

    def boom(*args, **kwargs):
        raise RuntimeError("settings write failed")

    monkeypatch.setattr(svc.repo, "bump_share_generation", boom)
    with pytest.raises(RuntimeError):
        svc.trash(actor=OWNER_ACTOR, artifact_id=saved["artifact_id"])
    assert workflows_repo().get(saved["artifact_id"])["paused_at"] is None
    assert svc._require(saved["artifact_id"])["status"] != "trashed"


def test_two_first_advances_of_one_cursor_with_different_kinds_cannot_both_win(svc):
    from src.repositories import workflow_events_repo

    events = workflow_events_repo()
    scope = {"artifact_id": _save(svc)["artifact_id"], "source": "linear", "scope": "race"}
    outcomes: list[str] = []

    def advance(kind: str, value: str) -> None:
        try:
            events.advance_cursor(**scope, value=value, run_id=None, kind=kind)
            outcomes.append(kind)
        except E.WorkflowError:
            outcomes.append("refused")

    threads = [threading.Thread(target=advance, args=args) for args in (("text", "9"), ("number", "10"))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(outcomes) in (["number", "refused"], ["refused", "text"])


def _wait_until_blocked(pg_engine, expected: int, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    seen = 0
    while time.monotonic() < deadline:
        with pg_engine.connect() as conn:
            seen = conn.execute(
                sa.text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()"
                )
            ).scalar()
        if seen >= expected:
            return
        threading.Event().wait(0.05)
    raise AssertionError(f"only {seen} of {expected} operations are waiting on a lock")


def _run_blocked(pg_engine, hold, operations) -> list[BaseException]:
    errors: list[BaseException] = []

    def wrap(fn):
        def run():
            try:
                fn()
            except E.WorkflowError:
                pass
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        return run

    threads = [threading.Thread(target=wrap(fn)) for fn in operations]
    with pg_engine.begin() as holder:
        hold(holder)
        [t.start() for t in threads]
        _wait_until_blocked(pg_engine, len(operations))
    [t.join(timeout=30) for t in threads]
    assert not any(t.is_alive() for t in threads)
    return errors


def test_every_write_in_a_run_tree_queues_on_the_one_root_lock_and_none_deadlocks(svc, pg_engine):
    from src.repositories import (
        workflow_approvals_repo,
        workflow_budget_repo,
        workflow_dispatch_repo,
        workflow_runs_repo,
    )
    from src.workflows.locks import lock_root

    approvals, budget, dispatch, runs = (
        workflow_approvals_repo(),
        workflow_budget_repo(),
        workflow_dispatch_repo(),
        workflow_runs_repo(),
    )
    activation = _activate(_save(svc))
    root = _running_run(activation, budget_cap_usd=Decimal(5))
    child, _ = runs.create_child_run(
        parent_run_id=root["id"], parent_invocation_key="c1", activation_id=activation["id"]
    )
    waiting_for_approval, _ = _plan(root, "needs-approval", approvals=1)
    claimed, _ = _plan(root, "to-claim")
    sent, _ = _plan(root, "in-flight")
    in_flight = dispatch.claim_attempt(sent["id"], worker="w0")
    step = runs.ensure_step_run(root["id"], "do[0].read")

    def request():
        approvals.request(
            root_run_id=root["root_run_id"],
            invocation_id=waiting_for_approval["id"],
            policy="person",
            stage=1,
            payload_hash="h1",
            evidence_digest="e",
            policy_digest="p",
            authority_epoch=root["authority_epoch"],
            assignee_user_id=OTHER,
            owner_routed=False,
            approver_agent_id=None,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    operations = [
        request,
        lambda: runs.create_child_run(
            parent_run_id=child["id"], parent_invocation_key="g1", activation_id=activation["id"]
        ),
        lambda: runs.request_cancel(root["id"]),
        lambda: _plan(root, "late"),
        lambda: dispatch.claim_attempt(claimed["id"], worker="w1"),
        lambda: dispatch.mark_sent(in_flight["id"]),
        lambda: dispatch.record_result(in_flight["id"], "unknown"),
        lambda: budget.reserve(
            root_run_id=root["root_run_id"],
            run_id=root["id"],
            invocation_id=None,
            kind="model_call",
            bound_usd=Decimal(1),
        ),
        lambda: runs.complete_step(step["id"], "succeeded", None, {"x": 1}, "d"),
        lambda: runs.transition(root["id"], ("running",), "running"),
    ]
    errors = _run_blocked(pg_engine, lambda conn: lock_root(conn, root["root_run_id"]), operations)
    assert errors == []


def test_workflow_level_writes_queue_on_the_workflow_lock_and_the_root_lock_comes_second(svc, pg_engine):
    from src.repositories import workflow_authority_repo, workflow_runs_repo, workflows_repo
    from src.workflows.locks import lock_root, lock_workflow

    authority, runs = workflow_authority_repo(), workflow_runs_repo()
    parent_saved, child_saved = _save(svc), _save(svc)
    parent_activation, child_activation = _activate(parent_saved), _activate(child_saved)
    parent = _running_run(parent_activation)
    consent = authority.grant_consent(
        artifact_id=child_saved["artifact_id"],
        person_user_id=OTHER,
        connection_ref="calendar",
        scope={},
        expires_at=None,
        succession_allowed=False,
        expected_owner=OWNER,
    )

    def grant():
        authority.grant_consent(
            artifact_id=child_saved["artifact_id"],
            person_user_id=THIRD,
            connection_ref="calendar",
            scope={},
            expires_at=None,
            succession_allowed=False,
            expected_owner=OWNER,
        )

    def handover():
        with pg_engine.begin() as conn:
            workflows_repo().handover_in(conn, child_saved["artifact_id"], OTHER)

    operations = [
        lambda: runs.create_child_run(
            parent_run_id=parent["id"], parent_invocation_key="c1", activation_id=child_activation["id"]
        ),
        lambda: authority.revoke_consent(consent["id"], OTHER),
        grant,
        lambda: workflows_repo().pause(child_saved["artifact_id"], "owner_request"),
        handover,
    ]
    errors = _run_blocked(
        pg_engine,
        lambda conn: (lock_root(conn, parent["root_run_id"]), lock_workflow(conn, child_saved["artifact_id"])),
        operations,
    )
    assert errors == []


def test_an_approval_that_expires_while_its_consumer_waits_for_the_row_lock_is_not_consumed(svc, pg_engine):
    from src.repositories import workflow_approvals_repo

    approvals = workflow_approvals_repo()
    run = _running_run(_activate(_save(svc)))
    invocation, _ = _plan(run, approvals=1)
    approval, _ = approvals.request(
        root_run_id=run["root_run_id"],
        invocation_id=invocation["id"],
        policy="person",
        stage=1,
        payload_hash="h1",
        evidence_digest="e",
        policy_digest="p",
        authority_epoch=run["authority_epoch"],
        assignee_user_id=OTHER,
        owner_routed=False,
        approver_agent_id=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    approvals.decide(approval["id"], approve=True, decided_by_user_id=OTHER, via="person", now=datetime.now(UTC))
    outcome: list[bool] = []

    def consume() -> None:
        with pg_engine.begin() as conn:
            outcome.append(
                consume_in(
                    conn,
                    approval_id=approval["id"],
                    invocation_id=invocation["id"],
                    payload_hash="h1",
                    evidence_digest="e",
                    policy_digest="p",
                    authority_epoch=run["authority_epoch"],
                    attempt_id=None,
                )
            )

    worker = threading.Thread(target=consume)
    with pg_engine.begin() as holder:
        holder.execute(sa.text("SELECT id FROM workflow_approvals WHERE id = :id FOR UPDATE"), {"id": approval["id"]})
        worker.start()
        _wait_until_blocked(pg_engine, 1)
        assert outcome == []
        started = holder.execute(
            sa.text(
                "SELECT xact_start FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()"
            )
        ).scalar_one()
        holder.execute(
            sa.text(
                "UPDATE workflow_approvals SET expires_at = :started + (clock_timestamp() - :started) / 2 "
                "WHERE id = :id"
            ),
            {"started": started, "id": approval["id"]},
        )
    worker.join(timeout=30)
    assert outcome == [False]


def _wait_until_waiting_on(pg_engine, class_id: int, key: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with pg_engine.connect() as conn:
            waiting = conn.execute(
                sa.text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                    "AND classid::bigint = :class_id AND objid::bigint = (hashtext(:key)::bigint & 4294967295)"
                ),
                {"class_id": class_id, "key": key},
            ).scalar()
        if waiting:
            return
        threading.Event().wait(0.05)
    raise AssertionError(f"nobody is waiting on advisory lock class {class_id:#x} for {key}")


def test_nested_run_creation_takes_the_workflow_lock_first_and_the_root_lock_second(svc, pg_engine):
    from src.repositories import workflow_runs_repo
    from src.workflows.locks import ROOT_RUN_LOCK_CLASS, WORKFLOW_LOCK_CLASS, lock_root, lock_workflow

    runs = workflow_runs_repo()
    parent_saved, child_saved = _save(svc), _save(svc)
    parent_activation, child_activation = _activate(parent_saved), _activate(child_saved)
    parent = _running_run(parent_activation)
    errors: list[BaseException] = []

    def create() -> None:
        try:
            runs.create_child_run(
                parent_run_id=parent["id"], parent_invocation_key="c1", activation_id=child_activation["id"]
            )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    worker = threading.Thread(target=create)
    with pg_engine.begin() as root_holder:
        lock_root(root_holder, parent["root_run_id"])
        with pg_engine.begin() as workflow_holder:
            lock_workflow(workflow_holder, child_saved["artifact_id"])
            worker.start()
            _wait_until_waiting_on(pg_engine, WORKFLOW_LOCK_CLASS, child_saved["artifact_id"])
        _wait_until_waiting_on(pg_engine, ROOT_RUN_LOCK_CLASS, parent["root_run_id"])
    worker.join(timeout=30)
    assert not worker.is_alive() and errors == []


def test_an_editor_cannot_seed_from_or_read_another_users_run_outputs(svc, pg_engine):
    from src.repositories import artifacts_repo

    saved = _save(svc)
    activation = _activate(saved)
    owner_run = _running_run(activation)
    with pg_engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, saved["artifact_id"], {OTHER: "manage"}, actor_id=OWNER)

    editor = {"id": OTHER}
    with pytest.raises(E.SeedNotAllowed):
        workflows.start_seeded_test_run(
            user=editor, activation_id=activation["id"], seed_run_id=owner_run["id"], trigger_key="x"
        )
    seeded, _ = workflows.start_seeded_test_run(
        user={"id": OWNER}, activation_id=activation["id"], seed_run_id=owner_run["id"], trigger_key="y"
    )
    with pytest.raises(E.SeedNotAllowed):
        workflows.read_seed_outputs(user=editor, run_id=seeded["id"])
    assert workflows.read_seed_outputs(user={"id": OWNER}, run_id=seeded["id"]) == {}


def test_updates_on_a_run_that_no_longer_exists_return_their_empty_result(svc):
    from src.repositories import workflow_runs_repo

    runs = workflow_runs_repo()
    assert runs.transition("wfr_gone", ("running",), "failed") is False
    assert runs.request_cancel("wfr_gone") == 0
    activation = _activate(_save(svc))
    with pytest.raises(E.ActivationInactive):
        runs.create_child_run(parent_run_id="wfr_gone", parent_invocation_key="k", activation_id=activation["id"])


def test_the_run_list_pages_older_runs_by_a_keyset_cursor(svc):
    from src.repositories import workflow_runs_repo

    runs = workflow_runs_repo()
    saved = _save(svc)
    activation = _activate(saved)
    made = [_running_run(activation, trigger_key=f"k{i}") for i in range(5)]
    newest_first = [r["id"] for r in sorted(made, key=lambda r: (r["created_at"], r["id"]), reverse=True)]
    first = runs.list_for_artifact(saved["artifact_id"], 2)
    assert [r["id"] for r in first] == newest_first[:2]
    second = runs.list_for_artifact(saved["artifact_id"], 2, before=first[-1]["id"])
    assert [r["id"] for r in second] == newest_first[2:4]
    last = runs.list_for_artifact(saved["artifact_id"], 2, before=second[-1]["id"])
    assert [r["id"] for r in last] == newest_first[4:]
    assert runs.list_for_artifact(saved["artifact_id"], 2, before="no-such-run") == []


def _add_step(pg_engine, run_id: str, path: str, state: str, decision: dict | None = None) -> None:
    import json

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO workflow_step_runs (id, run_id, step_path, invocation_key, state, decision) "
                "VALUES (:id, :run, :path, :key, :state, CAST(:decision AS jsonb))"
            ),
            {
                "id": f"wfs_{run_id}_{path}",
                "run": run_id,
                "path": path,
                "key": f"{path}#0",
                "state": state,
                "decision": json.dumps(decision) if decision is not None else None,
            },
        )


def _add_reservation(pg_engine, root_id: str, n: int, state: str, reserved: str, actual: str | None = None) -> None:
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO workflow_budget_reservations (id, root_run_id, run_id, kind, reserved_usd, actual_usd, state) "
                "VALUES (:id, :root, :root, 'model_call', :reserved, :actual, :state)"
            ),
            {"id": f"wfb_{root_id}_{n}", "root": root_id, "reserved": reserved, "actual": actual, "state": state},
        )


def test_the_runs_summary_counts_executed_steps_and_cost_once_per_root(svc, pg_engine):
    from src.repositories import workflow_runs_repo
    from src.workflows.engine import console

    runs = workflow_runs_repo()
    saved = _save(svc)
    activation = _activate(saved)
    busy = _running_run(activation, trigger_key="busy")
    idle, _ = runs.create_root_run(
        activation_id=activation["id"], initiator_user_id=OWNER, trigger_kind="manual", trigger_key="idle", mode="test"
    )
    cancelled = _running_run(activation, trigger_key="cancelled")
    assert runs.transition(cancelled["id"], ("running",), "cancelled")
    child, _ = runs.create_child_run(
        parent_run_id=busy["id"], parent_invocation_key="k", activation_id=activation["id"]
    )

    _add_step(pg_engine, busy["id"], "read", "succeeded")
    _add_step(pg_engine, busy["id"], "decide", "failed")
    _add_step(pg_engine, busy["id"], "notify", "running")
    _add_step(pg_engine, busy["id"], "later", "pending")
    _add_step(pg_engine, busy["id"], "dedup", "skipped")
    _add_step(pg_engine, busy["id"], "replayed", "succeeded", {"seeded": True})
    _add_step(pg_engine, busy["id"], "__input", "succeeded")
    _add_step(pg_engine, busy["id"], "loop:iter", "succeeded")
    _add_step(pg_engine, child["id"], "nested", "succeeded")
    _add_reservation(pg_engine, busy["id"], 1, "settled", "1.0", "0.5")
    _add_reservation(pg_engine, busy["id"], 2, "reserved", "0.25")
    _add_reservation(pg_engine, busy["id"], 3, "unknown", "0.125")
    _add_reservation(pg_engine, busy["id"], 4, "released", "9")
    _add_reservation(pg_engine, cancelled["id"], 1, "reserved", "1")

    now = datetime.now(UTC)
    summary = console.runs_summary(
        saved["artifact_id"],
        since=now - timedelta(days=1),
        until=now + timedelta(days=1),
        status_groups=None,
        mode=None,
    )
    assert summary["runs"] == 3
    assert summary["steps_executed"] == 4
    assert summary["total_usd"] == "1.875"
    assert summary["average_usd"] == "0.625"
    assert summary["includes_reserved"] is True and summary["has_runs"] is True
    assert idle["id"]

    only_idle = console.runs_summary(
        saved["artifact_id"],
        since=now - timedelta(days=1),
        until=now + timedelta(days=1),
        status_groups=("finished",),
        mode="test",
    )
    assert (only_idle["runs"], only_idle["steps_executed"], only_idle["total_usd"]) == (0, 0, "0")
    assert only_idle["average_usd"] is None and only_idle["has_runs"] is True

    queued_test = console.runs_summary(
        saved["artifact_id"],
        since=now - timedelta(days=1),
        until=now + timedelta(days=1),
        status_groups=("running",),
        mode=None,
    )
    assert queued_test["runs"] == 2

    elsewhere = console.runs_summary(
        saved["artifact_id"],
        since=now - timedelta(days=10),
        until=now - timedelta(days=5),
        status_groups=None,
        mode=None,
    )
    assert (elsewhere["runs"], elsewhere["total_usd"], elsewhere["average_usd"]) == (0, "0", None)
    assert elsewhere["has_runs"] is True


def test_the_run_list_filters_by_group_and_mode_and_pages_from_a_cursor_whose_status_changed(svc):
    from src.repositories import workflow_runs_repo

    runs = workflow_runs_repo()
    saved = _save(svc)
    activation = _activate(saved)
    made = [_running_run(activation, trigger_key=f"k{i}") for i in range(4)]
    newest_first = [r["id"] for r in sorted(made, key=lambda r: (r["created_at"], r["id"]), reverse=True)]
    assert runs.transition(newest_first[1], ("running",), "waiting_for_approval")
    assert runs.request_cancel(newest_first[1]) > 0
    assert runs.transition(newest_first[2], ("running",), "waiting_for_approval")
    assert runs.transition(newest_first[3], ("running",), "failed")
    artifact = saved["artifact_id"]

    def ids(**kwargs):
        return [r["id"] for r in runs.list_for_artifact(artifact, 50, **kwargs)]

    assert ids(status_groups=("running",)) == newest_first[:2]
    assert ids(status_groups=("needs_you",)) == [newest_first[2]]
    assert ids(status_groups=("failed", "needs_you")) == newest_first[2:]
    assert ids(status_groups=("finished",)) == []
    assert ids(mode="test") == []
    assert ids(mode="live") == newest_first

    assert [
        r["id"] for r in runs.list_for_artifact(artifact, 50, before=newest_first[3], status_groups=("running",))
    ] == []
    page = runs.list_for_artifact(artifact, 50, before=newest_first[0], status_groups=("failed",))
    assert [r["id"] for r in page] == [newest_first[3]]


def test_the_approval_list_filters_on_the_workflow_that_owns_the_action_not_the_root(svc):
    from src.repositories import workflow_approvals_repo, workflow_runs_repo

    runs, approvals = workflow_runs_repo(), workflow_approvals_repo()
    parent_saved, child_saved = _save(svc), _save(svc)
    parent = _running_run(_activate(parent_saved))
    child, _ = runs.create_child_run(
        parent_run_id=parent["id"], parent_invocation_key="k", activation_id=_activate(child_saved)["id"]
    )
    assert runs.transition(child["id"], ("queued",), "running")
    invocation, _ = _plan(runs.get(child["id"]), approvals=1)
    approval, _ = approvals.request(
        root_run_id=parent["id"],
        invocation_id=invocation["id"],
        policy="person",
        stage=1,
        payload_hash="h1",
        evidence_digest="e",
        policy_digest="p",
        authority_epoch=parent["authority_epoch"],
        assignee_user_id=OTHER,
        owner_routed=False,
        approver_agent_id=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    now = datetime.now(UTC)

    def ids(artifact):
        return [a["id"] for a in approvals.pending_for_user(OTHER, now, artifact_id=artifact)]

    assert ids(child_saved["artifact_id"]) == [approval["id"]]
    assert ids(parent_saved["artifact_id"]) == []
