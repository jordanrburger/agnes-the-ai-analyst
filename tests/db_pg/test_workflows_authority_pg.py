from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from src.workflows import activation as act
from src.workflows import consents as cons
from src.workflows import errors as E
from src.workflows import handover, operators
from src.workflows import readiness as readiness_mod
from src.workflows import service as workflows
from src.workflows.authority import Operation, authorize_operation
from src.workflows.canonical import parse_definition_text
from src.workflows.locks import ROOT_RUN_LOCK_CLASS, WORKFLOW_LOCK_CLASS, lock_workflow
from src.workflows.readiness import ProbeResult, readiness
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg
from tests.db_pg.test_workflows_pg import _wait_until_blocked, _wait_until_waiting_on

pytestmark = pytest.mark.pg_only

OWNER, LENDER, DEPUTY, STRANGER = "wfa-owner", "wfa-lender", "wfa-deputy", "wfa-stranger"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "workflows" / "linear_watch.yaml"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setattr(readiness_mod, "_sandbox_config", lambda: SimpleNamespace(provider="docker", docker_images={}))
    monkeypatch.setattr(readiness_mod, "_step_network_state", lambda: "ok")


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


def _seed_world() -> None:
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import agents_repo, mcp_sources_repo, user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, LENDER, DEPUTY, STRANGER):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    agents_repo().create(id="wfa-agent", owner_user_id=OWNER, name="Reviewer", slug="linear-reviewer", status="ready")
    for source_id, name in (("src-linear", "Linear"), ("src-slack", "Slack")):
        mcp_sources_repo().upsert(id=source_id, name=name, transport="http", url=f"https://{source_id}.example.com/mcp")
    from src.repositories import workflows_repo

    with workflows_repo().engine.begin() as conn:
        for tool_id, source_id, tool_name in (
            ("t-slack", "src-slack", "slack_send_message"),
            ("t-comment", "src-linear", "save_comment"),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO tool_registry (tool_id, source_id, original_name, exposed_name, mode, mutating) "
                    "VALUES (:t, :s, :n, :n, 'passthrough', TRUE)"
                ),
                {"t": tool_id, "s": source_id, "n": tool_name},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO tool_grants (tool_id, group_id, allow_mutating) "
                    "SELECT :t, id, TRUE FROM user_groups WHERE name = :n"
                ),
                {"t": tool_id, "n": SYSTEM_EVERYONE_GROUP},
            )


@pytest.fixture
def world(state_backend, pg_engine, switch):
    _skip_unless_pg(state_backend)
    from src.artifacts.service import service

    _seed_world()
    return SimpleNamespace(svc=service(), engine=pg_engine)


class Prober:
    def __init__(self, hook=None, delay: float = 0.0, yields: bool = False):
        self.calls: list[tuple[str, str]] = []
        self.running = 0
        self.peak = 0
        self.hook = hook
        self.delay = delay
        self.yields = yields

    async def __call__(self, source, user_id):
        self.calls.append((source["name"], user_id))
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            if self.hook:
                self.hook()
            if self.yields:
                await asyncio.sleep(0)
            return ProbeResult("ok")
        finally:
            self.running -= 1


def _definition(*, consent: bool = False, usd: float | None = 5, sandbox: bool = False) -> dict:
    raw = parse_definition_text(FIXTURE.read_text(encoding="utf-8"))
    raw["bindings"]["lead"] = {"person": f"{OWNER}@example.com"}
    if usd is not None:
        raw["budget"] = {"usd": usd}
    if not sandbox:
        raw["do"][1]["assess"].pop("sandbox")
    if consent:
        raw["bindings"]["lender"] = {"person": f"{LENDER}@example.com"}
        raw["consents"] = [
            {
                "person": "$bindings.lender",
                "connection": "slack",
                "operations": ["slack.post_message"],
                "outputs": {"channel": ["$bindings.channel"]},
            }
        ]
    return raw


def _save(world, **kwargs) -> str:
    saved = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=_definition(**kwargs), artifacts_service=world.svc
    )
    return saved["artifact_id"]


def _acks(artifact_id: str, prober) -> list[str]:
    report = readiness(artifact_id, 1, prober=prober)
    return [p["pair_id"] for p in report.disclosure["acknowledgements_required"]]


def _activate(artifact_id: str, prober=None) -> dict:
    prober = prober or Prober()
    return act.activate(
        user_id=OWNER,
        artifact_id=artifact_id,
        version_number=1,
        acknowledged=_acks(artifact_id, prober),
        prober=prober,
    )


def _grant(artifact_id: str, **kwargs) -> dict:
    args = {
        "person_user_id": LENDER,
        "artifact_id": artifact_id,
        "connection": "slack",
        "operations": ["slack.post_message"],
        "resources": None,
        "outputs": None,
        "expires_at": None,
        "succession_allowed": False,
    }
    args.update(kwargs)
    return cons.grant_consent(**args)


def _run(activation: dict) -> dict:
    from src.repositories import workflow_runs_repo

    runs = workflow_runs_repo()
    run, _ = runs.create_root_run(
        activation_id=activation["id"], initiator_user_id=OWNER, trigger_kind="manual", trigger_key=None
    )
    assert runs.transition(run["id"], ("queued",), "running")
    return runs.get(run["id"])


def _sql(world, statement: str, **params) -> None:
    with world.engine.begin() as conn:
        conn.execute(sa.text(statement), params)


SLACK_OP = {
    "contract": "slack.post_message",
    "step": "notify",
    "resources": ("#support-alerts",),
    "outputs": {"channel": ("#support-alerts",)},
}


def test_readiness_is_green_only_after_the_disclosure_is_acknowledged(world):
    aid = _save(world)
    prober = Prober()
    first = readiness(aid, 1, prober=prober)
    assert not first.ready
    assert {c.code for c in first.checks if c.status == "red"} == {"disclosure_unacknowledged"}
    pair = first.disclosure["acknowledgements_required"][0]["pair_id"]

    second = readiness(aid, 1, acknowledged=[pair], prober=prober)
    assert second.ready and second.digest and second.probed_connections == 2
    assert sorted(name for name, _ in prober.calls[2:]) == ["Linear", "Slack"]
    assert {user for _, user in prober.calls} == {OWNER}
    assert set(second.pins["contracts"]) == {"agent.start", "linear.read_comments", "slack.post_message"}
    assert second.execution_snapshot["agents"]["read"]["slug"] == "linear-reviewer"
    assert second.duration_ms >= 0


def test_readiness_names_each_seeded_fault(world):
    prober = Prober()

    def red(artifact_id: str) -> set[str]:
        report = readiness(artifact_id, 1, acknowledged=_acks(artifact_id, prober), prober=prober)
        return {c.code for c in report.checks if c.status == "red"}

    assert red(_save(world, usd=None)) == {"budget_cap_missing"}
    empty = {"workflow": "new", "goal": "g", "trigger": "manual", "budget": {"usd": 1}, "do": []}
    draft = workflows.create_workflow(actor={"id": OWNER}, title="New", raw=empty, artifacts_service=world.svc)
    assert red(draft["artifact_id"]) == {"no_steps"}
    with_consent = _save(world, consent=True)
    assert red(with_consent) == {"consent_missing"}

    _sql(world, "UPDATE agents SET status = 'draft' WHERE id = 'wfa-agent'")
    assert red(_save(world)) == {"agent_not_ready"}
    _sql(world, "UPDATE agents SET status = 'ready' WHERE id = 'wfa-agent'")

    _sql(world, "UPDATE mcp_sources SET enabled = FALSE WHERE id = 'src-slack'")
    assert red(_save(world)) == {"connection_disabled"}
    _sql(world, "UPDATE mcp_sources SET enabled = TRUE WHERE id = 'src-slack'")

    _sql(world, "UPDATE users SET active = FALSE WHERE id = :u", u=OWNER)
    assert "owner_inactive" in red(_save(world))


def test_step_profiles_that_cannot_be_enforced_are_rejected(monkeypatch):
    definition = {
        "bindings": {},
        "do": [
            {
                "s": {
                    "agent": "x",
                    "sandbox": {"network": "none"},
                    "profile": {"egress_allow": ["a.example.com"], "sandbox_template": "big"},
                }
            }
        ],
    }
    monkeypatch.setattr(
        readiness_mod,
        "_sandbox_config",
        lambda: SimpleNamespace(provider="docker", docker_images={}, docker_egress_mode="open"),
    )
    run = readiness_mod._Run("a", datetime.now(UTC))
    readiness_mod._sandbox_checks(run, definition)
    assert {c.code for c in run.checks if c.status == "red"} == {"template_unmapped"}
    by_code = {c.code: c for c in run.checks if c.status == "red"}
    template = by_code["template_unmapped"]
    plain = template.public(admin=False)
    assert "'big'" not in plain["fix_text"] and plain["fix_link"] == "/workflows/a?designer=1"
    shown = template.public(admin=True)
    assert "'big'" in shown["fix_text"] and shown["fix_link"] == "/admin/server-config"

    monkeypatch.setattr(readiness_mod, "_step_network_state", lambda: "unsupported")
    unconfined = readiness_mod._Run("a", datetime.now(UTC))
    readiness_mod._sandbox_checks(unconfined, definition)
    reds = {c.code: c for c in unconfined.checks if c.status == "red"}
    assert set(reds) == {"template_unmapped", "step_network_unavailable"}
    assert reds["step_network_unavailable"].public(admin=True)["fix_actor"] == "operator"

    monkeypatch.setattr(readiness_mod, "_sandbox_config", lambda: SimpleNamespace(provider="local", docker_images={}))
    local = readiness_mod._Run("a", datetime.now(UTC))
    readiness_mod._sandbox_checks(local, definition)
    reds = {c.code: c for c in local.checks if c.status == "red"}
    assert set(reds) == {"template_unmapped", "provider_cannot_confine"}
    assert reds["provider_cannot_confine"].path == "do.s.agent"
    assert reds["provider_cannot_confine"].public(admin=True)["fix_actor"] == "operator"


def test_probes_are_bounded_and_an_unknown_answer_blocks_activation(world, monkeypatch):
    aid = _save(world)
    slow = Prober(delay=0.0, yields=True)
    monkeypatch.setattr(readiness_mod, "PROBE_CONCURRENCY", 1)
    readiness(aid, 1, prober=slow)
    assert slow.peak == 1 and len(slow.calls) == 2

    from src.repositories import mcp_source_status_repo

    mcp_source_status_repo().record_observation("src-linear", None, datetime.now(UTC), "reachable")
    fresh = Prober()
    readiness(aid, 1, prober=fresh)
    assert [name for name, _ in fresh.calls] == ["Slack"]

    async def hangs(source, user_id):
        await asyncio.Event().wait()

    monkeypatch.setattr(readiness_mod, "PROBE_TIMEOUT_S", 0.1)
    report = readiness(aid, 1, acknowledged=_acks(aid, fresh), prober=hangs)
    assert not report.ready and "connection_unknown" in {c.code for c in report.checks if c.status == "unknown"}
    with pytest.raises(act.NotReady):
        act.activate(user_id=OWNER, artifact_id=aid, version_number=1, acknowledged=_acks(aid, fresh), prober=hangs)


def test_activation_pins_what_ran_the_check_and_belongs_to_the_owner(world):
    aid = _save(world)
    with pytest.raises(act.NotReady) as blocked:
        act.activate(user_id=OWNER, artifact_id=aid, version_number=1, prober=Prober())
    assert not blocked.value.report.ready
    with pytest.raises(E.NotEligible):
        act.activate(user_id=LENDER, artifact_id=aid, version_number=1, prober=Prober())

    activation = _activate(aid)
    assert activation["state"] == "active" and activation["pins"]["agents"] == {"linear-reviewer": "wfa-agent"}
    assert activation["acknowledgements"][0]["acknowledged_by"] == OWNER
    assert "assess" in activation["execution_snapshot"]["agents"]
    assert act.deactivate(user_id=OWNER, artifact_id=aid)["deactivated"]
    with pytest.raises(E.NotEligible):
        act.deactivate(user_id=STRANGER, artifact_id=aid)


def test_a_consent_revoked_while_the_check_runs_makes_the_activation_lose(world):
    aid = _save(world, consent=True)
    consent = _grant(aid)
    prober = Prober()
    acks = _acks(aid, prober)
    flipped = Prober(hook=lambda: cons.revoke_consent(user_id=LENDER, artifact_id=aid, consent_id=consent["id"]))
    with pytest.raises(E.EpochMismatch):
        act.activate(user_id=OWNER, artifact_id=aid, version_number=1, acknowledged=acks, prober=flipped)
    from src.repositories import workflow_activations_repo

    assert workflow_activations_repo().get_active(aid) is None
    _grant(aid)
    assert _activate(aid)["state"] == "active"


def test_switching_workflows_off_during_the_check_stops_the_activation(world, switch):
    aid = _save(world)
    acks = _acks(aid, Prober())
    with pytest.raises(act.FeatureOff):
        act.activate(
            user_id=OWNER,
            artifact_id=aid,
            version_number=1,
            acknowledged=acks,
            prober=Prober(hook=lambda: switch.update(on=False)),
        )
    from src.repositories import workflow_activations_repo

    assert workflow_activations_repo().get_active(aid) is None


def test_authorize_walks_every_gate_and_denies_after_each_change(world, switch):
    aid = _save(world)
    run = _run(_activate(aid))
    read = Operation(run["id"], "linear.read_comments", step="read", resources=("Support Desk",))
    agent = Operation(run["id"], "agent.start", step="read", agent_slug="linear-reviewer")
    write = Operation(run["id"], **SLACK_OP)

    for op in (read, agent, write):
        decision = authorize_operation(op)
        assert decision.allowed, decision.denials
        assert decision.credential_subject_user_id == OWNER and decision.consent_id is None

    assert authorize_operation(Operation(run["id"], "slack.post_message", step="notify", resources=("#x",))).code == (
        "destination_not_bound"
    )
    assert "destination_missing" in {
        d.code for d in authorize_operation(Operation(run["id"], "slack.post_message")).denials
    }

    _sql(world, "UPDATE agents SET system_prompt = 'changed' WHERE id = 'wfa-agent'")
    assert authorize_operation(agent).code == "agent_changed"
    _sql(world, "UPDATE agents SET system_prompt = NULL WHERE id = 'wfa-agent'")

    _sql(world, "UPDATE mcp_sources SET enabled = FALSE WHERE id = 'src-slack'")
    assert authorize_operation(write).code == "connection_disabled"
    _sql(world, "UPDATE mcp_sources SET enabled = TRUE WHERE id = 'src-slack'")

    switch["on"] = False
    assert authorize_operation(write).code == "feature_disabled"
    switch["on"] = True

    operators.pause(user_id=OWNER, artifact_id=aid)
    assert authorize_operation(write).code == "workflow_paused"
    operators.resume(user_id=OWNER, artifact_id=aid)
    assert authorize_operation(write).allowed

    act.deactivate(user_id=OWNER, artifact_id=aid)
    assert authorize_operation(write).code == "activation_inactive"


def test_authorize_runs_under_the_consenters_credential_and_scope(world):
    aid = _save(world, consent=True)
    consent = _grant(aid)
    assert consent["scope"]["outputs"] == {"channel": ["#support-alerts"]} and consent["reactivation_required"] is False
    run = _run(_activate(aid))
    write = Operation(run["id"], **SLACK_OP)

    decision = authorize_operation(write)
    assert decision.allowed and decision.credential_subject_user_id == LENDER and decision.consent_id == consent["id"]
    assert authorize_operation(
        Operation(run["id"], "linear.read_comments", step="read", resources=("Support Desk",))
    ).allowed

    other = Operation(run["id"], **{**SLACK_OP, "outputs": {"channel": ("#elsewhere",)}})
    assert authorize_operation(other).code == "consent_scope"
    assert authorize_operation(Operation(run["id"], **{**SLACK_OP, "outputs": None})).code == "consent_scope"

    _sql(world, "UPDATE mcp_sources SET enabled = FALSE WHERE id = 'src-slack'")
    denied = authorize_operation(write)
    assert denied.code == "connection_disabled" and denied.credential_subject_user_id == LENDER
    _sql(world, "UPDATE mcp_sources SET enabled = TRUE WHERE id = 'src-slack'")

    _sql(world, "UPDATE workflow_consents SET expires_at = :t", t=datetime.now(UTC) - timedelta(minutes=1))
    assert authorize_operation(write).code == "consent_not_live"


def test_authorize_fails_closed_when_a_check_raises(world, monkeypatch):
    aid = _save(world)
    run = _run(_activate(aid))
    write = Operation(run["id"], **SLACK_OP)
    assert authorize_operation(write).allowed

    def boom(*args, **kwargs):
        raise RuntimeError("lookup exploded")

    monkeypatch.setattr("src.workflows.rights.source_rights", boom)
    decision = authorize_operation(write)
    assert not decision.allowed and decision.code == "authority_check_failed"


def test_a_consent_revoked_after_authorization_still_stops_the_claim(world):
    from src.repositories import workflow_dispatch_repo

    aid = _save(world, consent=True)
    consent = _grant(aid)
    run = _run(_activate(aid))
    decision = authorize_operation(Operation(run["id"], **SLACK_OP))
    assert decision.allowed
    invocation, _ = workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key="route.notify#0",
        contract_name="slack.post_message",
        effect="write",
        retry="once",
        payload_hash="h",
        destination_digest="d",
        credential_subject_user_id=decision.credential_subject_user_id,
        consent_id=decision.consent_id,
    )
    cons.revoke_consent(user_id=LENDER, artifact_id=aid, consent_id=consent["id"])
    with pytest.raises(E.WorkflowError):
        workflow_dispatch_repo().claim_attempt(invocation["id"], worker="w1")
    assert authorize_operation(Operation(run["id"], **SLACK_OP)).allowed is False
    with pytest.raises(E.WorkflowPaused, match="withdrew a consent"):
        _run({"id": run["activation_id"]})


def test_consent_rules_and_a_retry_after_a_lost_response(world):
    from src.repositories import workflows_repo

    aid = _save(world, consent=True)
    with pytest.raises(cons.ConsentNotRequested):
        _grant(aid, person_user_id=STRANGER)
    with pytest.raises(cons.ConsentInvalid):
        _grant(aid, operations=["slack.delete_channel"])
    with pytest.raises(cons.ConsentInvalid):
        _grant(aid, outputs={"channel": ["#wider", "#support-alerts"]})
    _sql(world, "UPDATE mcp_sources SET enabled = FALSE WHERE id = 'src-slack'")
    with pytest.raises(cons.ConsentConnectionUnavailable):
        _grant(aid)
    _sql(world, "UPDATE mcp_sources SET enabled = TRUE WHERE id = 'src-slack'")

    epoch = workflows_repo().get(aid)["authority_epoch"]
    first = _grant(aid, resources=["#support-alerts"])
    with pytest.raises(E.ConsentExists):
        _grant(aid)
    assert workflows_repo().get(aid)["authority_epoch"] == epoch + 1

    with pytest.raises(E.NotEligible):
        cons.revoke_consent(user_id=STRANGER, artifact_id=aid, consent_id=first["id"])
    assert cons.revoke_consent(user_id=LENDER, artifact_id="someone-elses", consent_id=first["id"]) is None
    assert any(row["live"] for row in cons.list_consents(aid))
    assert cons.revoke_consent(user_id=OWNER, artifact_id=aid, consent_id=first["id"])["revoked_by"] == OWNER
    assert not any(row["live"] for row in cons.list_consents(aid))
    assert workflows_repo().get(aid)["authority_epoch"] == epoch + 2


def test_deputy_operations_are_recorded_notified_and_bounded(world, monkeypatch):
    from src.repositories import users_repo, workflow_authority_repo, workflows_repo
    from src.workflows import notify

    aid = _save(world)
    users_repo().update(DEPUTY, name="Dana Deputy")
    sent: list[tuple[str, dict]] = []
    real_deliver = notify.deliver
    monkeypatch.setattr(
        "src.workflows.notify.deliver",
        lambda user, payload: sent.append((user, payload)) or real_deliver(user, payload),
    )
    soon = datetime.now(UTC) + timedelta(days=3)
    for bad in (None, datetime.now(UTC) - timedelta(days=1), datetime.now(UTC) + timedelta(days=400)):
        with pytest.raises(operators.InvalidDeputy):
            operators.set_deputy(owner_user_id=OWNER, artifact_id=aid, deputy_user_id=DEPUTY, ends_at=bad)
    with pytest.raises(operators.InvalidDeputy):
        operators.set_deputy(owner_user_id=OWNER, artifact_id=aid, deputy_user_id=OWNER, ends_at=soon)
    with pytest.raises(E.NotEligible):
        operators.set_deputy(owner_user_id=STRANGER, artifact_id=aid, deputy_user_id=DEPUTY, ends_at=soon)
    operators.set_deputy(owner_user_id=OWNER, artifact_id=aid, deputy_user_id=DEPUTY, ends_at=soon)

    with pytest.raises(E.NotEligible):
        operators.pause(user_id=STRANGER, artifact_id=aid)
    assert operators.pause(user_id=DEPUTY, artifact_id=aid)["by"] == "deputy"
    events = workflow_authority_repo().deputy_events(aid)
    assert [(e["deputy_user_id"], e["action"]) for e in events] == [(DEPUTY, "pause")]
    assert events[0]["owner_notified_at"] is not None
    assert sent[-1][0] == OWNER
    assert (sent[-1][1]["title"], sent[-1][1]["body"]) == (
        "A deputy acted on linear-watch",
        "Dana Deputy paused the workflow.",
    )
    assert operators.resume(user_id=DEPUTY, artifact_id=aid)["changed"]

    with pytest.raises(E.NotEligible):
        act.activate(user_id=DEPUTY, artifact_id=aid, version_number=1, prober=Prober())
    with pytest.raises(E.NotEligible):
        operators.resolve_operator(DEPUTY, aid, "activate")

    workflows_repo().pause(aid, "ownership_transfer")
    with pytest.raises(E.NotEligible):
        operators.resume(user_id=DEPUTY, artifact_id=aid)
    assert operators.resume(user_id=OWNER, artifact_id=aid)["changed"]

    _sql(world, "UPDATE workflow_deputies SET ends_at = :t", t=datetime.now(UTC) - timedelta(minutes=1))
    with pytest.raises(E.NotEligible):
        operators.pause(user_id=DEPUTY, artifact_id=aid)


def test_a_deputy_removed_while_their_pause_waits_cannot_pause(world):
    from src.repositories import workflow_authority_repo, workflows_repo

    aid = _save(world)
    operators.set_deputy(
        owner_user_id=OWNER, artifact_id=aid, deputy_user_id=DEPUTY, ends_at=datetime.now(UTC) + timedelta(days=1)
    )
    outcome: list[BaseException] = []

    def pause():
        try:
            operators.pause(user_id=DEPUTY, artifact_id=aid)
        except BaseException as exc:  # noqa: BLE001
            outcome.append(exc)

    worker = threading.Thread(target=pause)
    with world.engine.begin() as holder:
        lock_workflow(holder, aid)
        worker.start()
        _wait_until_waiting_on(world.engine, WORKFLOW_LOCK_CLASS, aid)
        holder.execute(sa.text("DELETE FROM workflow_deputies WHERE artifact_id = :a"), {"a": aid})
    worker.join(15)
    assert len(outcome) == 1 and isinstance(outcome[0], E.NotEligible)
    assert workflows_repo().get(aid)["paused_at"] is None
    assert workflow_authority_repo().deputy_events(aid) == []


def test_handover_pauses_voids_approvals_lapses_consents_and_clears_deputies(world):
    from datetime import timedelta as td

    from src.repositories import workflow_approvals_repo, workflow_dispatch_repo, workflows_repo

    aid = _save(world, consent=True)
    consent = _grant(aid)
    operators.set_deputy(
        owner_user_id=OWNER, artifact_id=aid, deputy_user_id=DEPUTY, ends_at=datetime.now(UTC) + td(days=2)
    )
    run = _run(_activate(aid))
    invocation, _ = workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key="route.notify#0",
        contract_name="slack.post_message",
        effect="write",
        retry="once",
        payload_hash="h",
        destination_digest="d",
        credential_subject_user_id=OWNER,
        approvals_required=1,
        evidence_digest="e",
        policy_digest="p",
    )
    approval, _ = workflow_approvals_repo().request(
        root_run_id=run["root_run_id"],
        invocation_id=invocation["id"],
        policy="person",
        stage=1,
        payload_hash="h",
        evidence_digest="e",
        policy_digest="p",
        authority_epoch=run["authority_epoch"],
        assignee_user_id=None,
        owner_routed=True,
        approver_agent_id=None,
        expires_at=datetime.now(UTC) + td(hours=1),
    )
    before = workflows_repo().get(aid)["authority_epoch"]

    with pytest.raises(E.NotEligible):
        handover.hand_over(user_id=STRANGER, artifact_id=aid, new_owner_user_id=LENDER)
    with pytest.raises(E.NotEligible):
        handover.hand_over(user_id=STRANGER, artifact_id=aid, new_owner_user_id=STRANGER)
    result = handover.hand_over(user_id=OWNER, artifact_id=aid, new_owner_user_id=DEPUTY)
    assert (result["approvals_voided"], result["consents_lapsed"], result["deputies_removed"]) == (1, 1, 1)

    workflow = workflows_repo().get(aid)
    assert workflow["owner_user_id"] == DEPUTY and workflow["paused_reason"] == "ownership_transfer"
    assert workflow["authority_epoch"] == before + 1
    assert workflow_approvals_repo().get(approval["id"])["state"] == "cancelled"
    assert not any(row["live"] for row in cons.list_consents(aid))
    assert cons.list_consents(aid)[0]["id"] == consent["id"]
    assert authorize_operation(Operation(run["id"], **SLACK_OP)).allowed is False
    with pytest.raises(E.NotEligible):
        handover.hand_over(user_id=OWNER, artifact_id=aid, new_owner_user_id=LENDER)
    with pytest.raises(E.NotEligible):
        act.activate(user_id=OWNER, artifact_id=aid, version_number=1, prober=Prober())
    assert operators.resume(user_id=DEPUTY, artifact_id=aid)["changed"]


def test_a_consent_that_allows_succession_survives_a_handover(world):
    aid = _save(world, consent=True)
    kept = _grant(aid, succession_allowed=True)
    handover.hand_over(user_id=OWNER, artifact_id=aid, new_owner_user_id=DEPUTY)
    assert [row["id"] for row in cons.list_consents(aid) if row["live"]] == [kept["id"]]


@pytest.fixture
def api(seeded_app_both, state_backend):
    _skip_unless_pg(state_backend)
    from app.auth.jwt import create_access_token

    _seed_world()
    tokens = {uid: _auth(create_access_token(uid, f"{uid}@example.com")) for uid in (OWNER, LENDER, DEPUTY, STRANGER)}
    return SimpleNamespace(client=seeded_app_both["client"], tokens=tokens)


def test_every_authority_route_answers_404_while_the_switch_is_off(api, switch):
    switch["on"] = False
    for method, path, body in (
        ("get", "/api/workflows/x/readiness", None),
        ("post", "/api/workflows/x/activation", {}),
        ("post", "/api/workflows/x/resume", {}),
        ("get", "/api/workflows/x/consents", None),
        ("post", "/api/workflows/x/consents", {"connection": "c", "operations": ["o"]}),
        ("post", "/api/workflows/x/consent-asks", {}),
        ("get", "/api/workflows/x/deputies", None),
        ("put", "/api/workflows/x/deputies/u", {"ends_at": "2030-01-01T00:00:00Z"}),
        ("delete", "/api/workflows/x/deputies/u", None),
        ("post", "/api/workflows/x/handover", {"new_owner_user_id": "u"}),
    ):
        kwargs = {"json": body} if body is not None else {}
        r = getattr(api.client, method)(path, headers=api.tokens[OWNER], **kwargs)
        assert (r.status_code, r.json()["detail"]["error"]) == (404, "feature_disabled"), path


def test_the_owner_activates_over_http_and_everyone_else_is_refused(api, switch, monkeypatch):
    monkeypatch.setattr(readiness_mod, "default_prober", Prober())
    c, owner = api.client, api.tokens[OWNER]
    made = c.post("/api/workflows", json={"definition": _definition()}, headers=owner)
    assert made.status_code == 201, made.text
    path = f"/api/workflows/{made.json()['artifact_id']}"

    report = c.get(f"{path}/readiness", headers=owner).json()
    assert report["ready"] is False
    pair = report["disclosure"]["acknowledgements_required"][0]["pair_id"]
    blocked = c.post(f"{path}/activation", json={}, headers=owner)
    assert (blocked.status_code, blocked.json()["detail"]["error"]) == (422, "not_ready")

    assert c.post(f"{path}/activation", json={}, headers=api.tokens[STRANGER]).status_code == 404
    done = c.post(f"{path}/activation", json={"acknowledged": [pair]}, headers=owner)
    assert done.status_code == 200 and done.json()["state"] == "active", done.text

    until = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    named = c.put(f"{path}/deputies/{DEPUTY}@example.com", json={"ends_at": until}, headers=owner)
    assert (named.status_code, named.json()["deputy_user_id"]) == (200, DEPUTY), named.text
    unknown = c.put(f"{path}/deputies/nobody@example.com", json={"ends_at": until}, headers=owner)
    assert (unknown.status_code, unknown.json()["detail"]["error"]) == (422, "invalid_deputy")
    assert c.put(f"{path}/deputies/{DEPUTY}", json={"ends_at": until}, headers=api.tokens[DEPUTY]).status_code in (
        403,
        404,
    )
    paused = c.post(f"{path}/pause", headers=api.tokens[DEPUTY])
    assert paused.status_code == 200 and paused.json()["by"] == "deputy"
    assert c.post(f"{path}/activation", json={}, headers=api.tokens[DEPUTY]).status_code in (403, 404)
    seen = c.get(f"{path}/deputies", headers=owner).json()
    assert [e["action"] for e in seen["events"]] == ["pause"]
    assert c.delete(f"{path}/deputies/{DEPUTY}", headers=owner).status_code == 204
    assert c.post(f"{path}/resume", headers=api.tokens[DEPUTY]).status_code in (403, 404)
    assert c.post(f"{path}/resume", headers=owner).json()["changed"] is True


def test_reading_readiness_asks_nobody_and_only_the_owner_asks_lenders_once_per_epoch(api, switch, monkeypatch):
    from src.repositories import notifications_inbox_repo

    monkeypatch.setattr(readiness_mod, "default_prober", Prober())
    c, owner = api.client, api.tokens[OWNER]
    made = c.post("/api/workflows", json={"definition": _definition(consent=True)}, headers=owner)
    assert made.status_code == 201, made.text
    path = f"/api/workflows/{made.json()['artifact_id']}"
    until = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    assert c.put(f"{path}/deputies/{DEPUTY}", json={"ends_at": until}, headers=owner).status_code == 200

    def asks() -> list:
        return [n for n in notifications_inbox_repo().list_for_user(LENDER) if n["kind"] == cons.ASK_KIND]

    for reader in (owner, api.tokens[DEPUTY]):
        report = c.get(f"{path}/readiness", headers=reader).json()
        assert "consent_missing" in {check["code"] for check in report["checks"]}
    assert asks() == []

    assert c.post(f"{path}/consent-asks", json={}, headers=api.tokens[DEPUTY]).status_code in (403, 404)
    assert c.post(f"{path}/consent-asks", json={}, headers=api.tokens[STRANGER]).status_code == 404
    assert asks() == []
    first = c.post(f"{path}/consent-asks", json={}, headers=owner)
    assert (first.status_code, first.json()["asked"]) == (200, 1), first.text
    assert c.post(f"{path}/consent-asks", json={"version": 1}, headers=owner).status_code == 200
    assert len(asks()) == 1


def test_a_deputy_sees_runs_but_cannot_cancel_them_and_a_deputy_pause_names_the_deputy(api, switch, monkeypatch):
    monkeypatch.setattr(readiness_mod, "default_prober", Prober())
    c, owner, deputy = api.client, api.tokens[OWNER], api.tokens[DEPUTY]
    aid = c.post("/api/workflows", json={"definition": _definition()}, headers=owner).json()["artifact_id"]
    path = f"/api/workflows/{aid}"
    pair = c.get(f"{path}/readiness", headers=owner).json()["disclosure"]["acknowledgements_required"][0]["pair_id"]
    activation = c.post(f"{path}/activation", json={"acknowledged": [pair]}, headers=owner).json()
    run_id = _run(activation)["id"]
    assert c.get(f"{path}/runs", headers=deputy).status_code == 404
    until = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    assert c.put(f"{path}/deputies/{DEPUTY}", json={"ends_at": until}, headers=owner).status_code == 200

    listed = c.get(f"{path}/runs", headers=deputy)
    assert listed.status_code == 200 and [r["id"] for r in listed.json()["data"]] == [run_id]
    assert c.get(f"{path}/runs/summary", headers=deputy).status_code == 200
    deputy_row = next(r for r in c.get("/api/workflows", headers=deputy).json()["data"] if r["artifact_id"] == aid)
    assert (deputy_row["preview"], deputy_row["steps"], deputy_row["step_count"]) == (None, [], 0)
    owner_row = next(r for r in c.get("/api/workflows", headers=owner).json()["data"] if r["artifact_id"] == aid)
    assert owner_row["preview"]["do"] and owner_row["steps"]
    detail = c.get(f"/api/workflow-runs/{run_id}", headers=deputy)
    assert detail.status_code == 200 and detail.json()["console"]["definition"] is None
    assert c.get(f"/api/workflow-runs/{run_id}", headers=owner).json()["console"]["definition"]
    refused = c.post(f"/api/workflow-runs/{run_id}/cancel", headers=deputy)
    assert (refused.status_code, refused.json()["detail"]["error"]) == (403, "insufficient_level")
    assert c.get(f"{path}/runs", headers=api.tokens[STRANGER]).status_code == 404

    assert c.post(f"{path}/pause", headers=deputy).status_code == 200
    assert c.get(path, headers=owner).json()["paused"]["deputy_name"] == DEPUTY
    assert c.post(f"{path}/resume", headers=owner).status_code == 200
    assert c.post(f"{path}/pause", headers=owner).status_code == 200
    assert c.get(path, headers=owner).json()["paused"]["deputy_name"] is None


def test_activation_note_baseline_precondition_and_return_to_an_earlier_version(api, switch, monkeypatch):
    monkeypatch.setattr(readiness_mod, "default_prober", Prober())
    c, owner = api.client, api.tokens[OWNER]
    aid = c.post("/api/workflows", json={"definition": _definition()}, headers=owner).json()["artifact_id"]
    path = f"/api/workflows/{aid}"

    def ready(version: int) -> dict:
        return c.get(f"{path}/readiness", params={"version": version}, headers=owner).json()

    def go(version: int, **extra):
        pairs = [p["pair_id"] for p in ready(version)["disclosure"]["acknowledgements_required"]]
        return c.post(f"{path}/activation", json={"version": version, "acknowledged": pairs, **extra}, headers=owner)

    first = ready(1)
    assert first["current_activation_id"] is None
    assert first["changes"]["against_version"] is None and first["changes"]["other"] == []
    assert {s["change"] for s in first["changes"]["steps"]} == {"added"}

    stale = go(1, expected_active_activation_id="wfa_not_active")
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "active_changed")
    assert c.get(path, headers=owner).json()["active_version"] is None

    one = go(1, expected_active_activation_id=None, note="  first release  ")
    assert one.status_code == 200 and one.json()["note"] == "first release", one.text
    assert go(1, note="   ").json()["note"] is None

    changed = _definition(usd=6)
    assert c.post(f"{path}/versions", json={"definition": changed, "base_version": 1}, headers=owner).status_code == 201
    diff = ready(2)["changes"]
    assert diff["against_version"] == 1 and diff["steps"] == [] and diff["other"] == ["budget"]
    assert ready(1)["changes"]["steps"] == [] and ready(1)["changes"]["other"] == []

    assert go(1, expected_active_activation_id=None).status_code == 409
    two = go(2)
    assert two.status_code == 200, two.text
    active_two = two.json()["id"]

    assert go(1, expected_active_activation_id=None).status_code == 409
    assert go(1, expected_active_activation_id="wfa_other").status_code == 409
    assert c.get(path, headers=owner).json()["active_version"] == 2

    for bad in ("😀" * 501, "bell\x07"):
        refused = go(1, expected_active_activation_id=active_two, note=bad)
        assert refused.status_code == 422, bad
    assert c.get(path, headers=owner).json()["active_version"] == 2

    back = go(1, expected_active_activation_id=active_two, note="😀" * 500 + "\n")
    assert back.status_code == 200 and back.json()["note"] == "😀" * 500
    shown = c.get(path, headers=owner).json()
    assert shown["active_version"] == 1
    by_version = {v["version_number"]: v["last_activation"] for v in shown["versions"]}
    assert by_version[1]["note"] == "😀" * 500 and by_version[1]["state"] == "active"
    assert by_version[2]["activation_id"] == active_two and by_version[2]["state"] == "superseded"

    pairs = [p["pair_id"] for p in ready(2)["disclosure"]["acknowledgements_required"]]
    competed: list[str] = []

    def compete() -> None:
        if not competed:
            competed.append("once")
            act.activate(user_id=OWNER, artifact_id=aid, version_number=2, acknowledged=pairs, prober=Prober())

    monkeypatch.setattr(readiness_mod, "default_prober", Prober(hook=compete))
    lost = c.post(
        f"{path}/activation",
        json={"version": 2, "acknowledged": pairs, "expected_active_activation_id": back.json()["id"]},
        headers=owner,
    )
    assert competed and (lost.status_code, lost.json()["detail"]["error"]) == (409, "active_changed")


def _pending_approval(run: dict) -> dict:
    from src.repositories import workflow_approvals_repo, workflow_dispatch_repo

    invocation, _ = workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key="route.notify#0",
        contract_name="slack.post_message",
        effect="write",
        retry="once",
        payload_hash="h",
        destination_digest="d",
        approvals_required=1,
        evidence_digest="e",
        policy_digest="p",
    )
    approval, _ = workflow_approvals_repo().request(
        root_run_id=run["root_run_id"],
        invocation_id=invocation["id"],
        policy="person",
        stage=1,
        payload_hash="h",
        evidence_digest="e",
        policy_digest="p",
        authority_epoch=run["authority_epoch"],
        assignee_user_id=None,
        owner_routed=True,
        approver_agent_id=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    return {"invocation": invocation, "approval": approval}


def test_a_chat_scope_credential_cannot_activate_or_consent(api, switch):
    from app.auth.jwt import create_access_token

    c = api.client
    made = c.post("/api/workflows", json={"definition": _definition()}, headers=api.tokens[OWNER])
    path = f"/api/workflows/{made.json()['artifact_id']}"
    sandbox = _auth(create_access_token(OWNER, f"{OWNER}@example.com", extra_claims={"scope": "chat"}))
    for method, suffix, body in (
        ("post", "/activation", {}),
        ("post", "/consents", {"connection": "slack", "operations": ["slack.post_message"]}),
        ("post", "/handover", {"new_owner_user_id": LENDER}),
        ("put", f"/deputies/{DEPUTY}", {"ends_at": "2030-01-01T00:00:00Z"}),
        ("post", "/pause", {}),
    ):
        response = getattr(c, method)(path + suffix, json=body, headers=sandbox)
        assert response.status_code == 403, suffix


def test_a_restricted_agent_principal_reads_nothing_and_probes_nothing(world):
    from fastapi import HTTPException

    from app.api import workflows_authority as api_module
    from app.auth.session_principal import AgentPrincipal

    aid = _save(world, consent=True)
    principal = AgentPrincipal(
        session_id="s", agent_id="wfa-agent", owner_user_id=OWNER, owner_email="x@example.com", intersection={}
    )
    for operation in ("view",):
        with pytest.raises(HTTPException) as refused:
            api_module._operator(principal, aid, operation)
        assert refused.value.status_code == 404
    assert (
        api_module._is_person_credential(SimpleNamespace(state=SimpleNamespace(token_payload=None)), principal) is False
    )


def test_a_caller_cannot_pick_another_operation_or_a_tool_the_step_did_not_declare(world):
    aid = _save(world, consent=True)
    _grant(aid)
    run = _run(_activate(aid))
    picked = Operation(run["id"], **{**SLACK_OP, "operation": "not.requested"})
    decision = authorize_operation(picked)
    assert not decision.allowed and decision.code == "operation_mismatch"
    assert (
        authorize_operation(Operation(run["id"], **{**SLACK_OP, "connection": "linear"})).code == "connection_mismatch"
    )

    smuggled = Operation(
        run["id"],
        "slack.post_message",
        step="read",
        resources=("#support-alerts",),
        outputs={"channel": ("#support-alerts",)},
    )
    assert "step_contract_mismatch" in {d.code for d in authorize_operation(smuggled).denials}
    assert "step_contract_mismatch" in {
        d.code for d in authorize_operation(Operation(run["id"], "slack.post_message")).denials
    }


def test_a_consent_that_lapses_after_authorization_stops_the_claim_itself(world):
    from src.repositories import workflow_dispatch_repo

    aid = _save(world, consent=True)
    _grant(aid)
    run = _run(_activate(aid))
    decision = authorize_operation(Operation(run["id"], **SLACK_OP))
    assert decision.allowed
    invocation, _ = workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key="route.notify#0",
        contract_name="slack.post_message",
        effect="write",
        retry="once",
        payload_hash="h",
        destination_digest="d",
        credential_subject_user_id=decision.credential_subject_user_id,
        consent_id=decision.consent_id,
    )
    _sql(world, "UPDATE workflow_consents SET expires_at = :t", t=datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(E.AuthorityRevoked):
        workflow_dispatch_repo().claim_attempt(invocation["id"], worker="w1")
    assert workflow_dispatch_repo().get_invocation(invocation["id"])["state"] == "planned"

    _sql(world, "UPDATE workflow_consents SET expires_at = NULL")
    _sql(world, "UPDATE mcp_sources SET enabled = FALSE WHERE id = 'src-slack'")
    with pytest.raises(E.AuthorityRevoked):
        workflow_dispatch_repo().claim_attempt(invocation["id"], worker="w1")
    _sql(world, "UPDATE mcp_sources SET enabled = TRUE WHERE id = 'src-slack'")
    assert workflow_dispatch_repo().claim_attempt(invocation["id"], worker="w1")


def _plan_slack(run, key, **kwargs):
    from src.repositories import workflow_dispatch_repo

    return workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key=key,
        contract_name=kwargs.pop("contract_name", "slack.post_message"),
        effect="write",
        retry="once",
        payload_hash="h",
        destination_digest="d",
        **kwargs,
    )[0]


def test_a_claim_only_accepts_the_subject_the_activation_allows_and_current_group_access(world):
    from src.repositories import (
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        workflow_dispatch_repo,
    )

    aid = _save(world)
    run = _run(_activate(aid))
    dispatch = workflow_dispatch_repo()

    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(_plan_slack(run, "a")["id"], worker="w1")
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(_plan_slack(run, "b", credential_subject_user_id=STRANGER)["id"], worker="w1")

    group = user_groups_repo().create("slackers")
    user_group_members_repo().add_member(STRANGER, group["id"], source="system_seed")
    resource_grants_repo().create(group["id"], "mcp_source", "src-slack")
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(_plan_slack(run, "c", credential_subject_user_id=OWNER)["id"], worker="w1")
    user_group_members_repo().add_member(OWNER, group["id"], source="system_seed")
    assert dispatch.claim_attempt(_plan_slack(run, "d", credential_subject_user_id=OWNER)["id"], worker="w1")


def test_the_claim_checks_the_pinned_connection_not_a_namesake(world):
    from src.repositories import mcp_sources_repo, workflow_dispatch_repo

    aid = _save(world)
    run = _run(_activate(aid))
    op = Operation(run["id"], **SLACK_OP)
    assert authorize_operation(op).allowed
    _sql(world, "UPDATE mcp_sources SET name = 'Old Slack', enabled = FALSE WHERE id = 'src-slack'")
    mcp_sources_repo().upsert(id="src-other", name="Slack", transport="http", url="https://other.example.com/mcp")
    assert authorize_operation(op).code == "connection_disabled"
    with pytest.raises(E.AuthorityRevoked):
        workflow_dispatch_repo().claim_attempt(
            _plan_slack(run, "a", credential_subject_user_id=OWNER)["id"], worker="w1"
        )


def test_a_claim_on_a_per_person_connection_takes_the_persons_own_token(world, monkeypatch):
    from cryptography.fernet import Fernet

    from src.repositories import per_user_secrets_repo, workflow_dispatch_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    aid = _save(world)
    run = _run(_activate(aid))
    _sql(world, "UPDATE mcp_sources SET scope = 'per_user' WHERE id = 'src-slack'")
    with pytest.raises(E.AuthorityRevoked, match="connected"):
        workflow_dispatch_repo().claim_attempt(
            _plan_slack(run, "a", credential_subject_user_id=OWNER)["id"], worker="w1"
        )
    per_user_secrets_repo().upsert("src-slack", OWNER, "own-token")
    assert workflow_dispatch_repo().claim_attempt(
        _plan_slack(run, "b", credential_subject_user_id=OWNER)["id"], worker="w1"
    )


def _publisher(target: str) -> dict:
    return {
        "workflow": "publisher",
        "goal": "Keep one document current",
        "trigger": {"manual": True},
        "budget": {"usd": 5},
        "bindings": {"doc": {"artifact": target}},
        "do": [
            {"think": {"agent": "linear-reviewer", "task": "Summarise", "output_schema": {"text": "string"}}},
            {
                "publish": {
                    "call": "artifact.update",
                    "input": {"artifact": "$bindings.doc", "markdown": "$think.output.text"},
                    "approval": "none",
                }
            },
        ],
    }


def test_service_contracts_are_rechecked_at_the_claim(world):
    from src.repositories import workflow_dispatch_repo

    target = _save(world)
    aid = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=_publisher(target), artifacts_service=world.svc
    )["artifact_id"]
    run = _run(_activate(aid))
    dispatch = workflow_dispatch_repo()
    assert dispatch.claim_attempt(_plan_slack(run, "ok", contract_name="artifact.update")["id"], worker="w1")

    _sql(world, "UPDATE artifacts SET owner_user_id = :o WHERE id = :a", o=STRANGER, a=target)
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(_plan_slack(run, "denied", contract_name="artifact.update")["id"], worker="w1")

    _sql(world, "UPDATE agents SET system_prompt = 'edited' WHERE id = 'wfa-agent'")
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(_plan_slack(run, "agent", contract_name="agent.start")["id"], worker="w1")


def test_an_ended_manage_grant_no_longer_lets_a_workflow_update_the_artifact(world):
    from src.repositories import artifact_access_ends_repo, artifacts_repo, workflow_dispatch_repo

    target = _save(world)
    aid = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=_publisher(target), artifacts_service=world.svc
    )["artifact_id"]
    run = _run(_activate(aid))
    dispatch = workflow_dispatch_repo()
    _sql(world, "UPDATE artifacts SET owner_user_id = :o WHERE id = :a", o=STRANGER, a=target)
    with world.engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, target, {OWNER: "manage"}, actor_id=STRANGER)
    assert dispatch.claim_attempt(_plan_slack(run, "granted", contract_name="artifact.update")["id"], worker="w1")

    artifact_access_ends_repo().set(target, "user", OWNER, datetime.now(UTC) - timedelta(minutes=5))
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(_plan_slack(run, "ended", contract_name="artifact.update")["id"], worker="w1")


def test_a_grant_on_an_ownerless_workflow_is_refused_and_connection_names_are_normalized(world):
    from src.repositories import workflow_authority_repo, workflows_repo

    raw = _definition(consent=True)
    raw["consents"][0]["connection"] = " Slack "
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    granted = _grant(aid, connection="SLACK ")
    assert granted["connection_ref"] == "slack"
    assert readiness(aid, 1, acknowledged=_acks(aid, Prober()), prober=Prober()).ready
    run = _run(_activate(aid))
    assert authorize_operation(Operation(run["id"], **SLACK_OP)).credential_subject_user_id == LENDER

    _sql(world, "UPDATE workflows SET owner_user_id = NULL WHERE artifact_id = :a", a=aid)
    with pytest.raises(E.WorkflowError):
        cons.grant_consent(
            person_user_id=LENDER,
            artifact_id=aid,
            connection="slack",
            operations=["slack.post_message"],
            resources=None,
            outputs=None,
            expires_at=None,
            succession_allowed=False,
        )
    assert workflows_repo().get(aid)["owner_user_id"] is None
    with pytest.raises(E.NotEligible):
        workflow_authority_repo().grant_consent(
            artifact_id=aid,
            person_user_id=STRANGER,
            connection_ref="slack",
            scope={"operations": ["x"]},
            expires_at=None,
            succession_allowed=False,
            expected_owner=None,
        )


def test_a_deputy_request_that_waits_behind_a_handover_does_not_recreate_the_grant(world, monkeypatch):
    from src.repositories import workflow_authority_repo

    aid = _save(world)
    real = operators.rights.user_is_active

    def hook(user_id):
        if user_id == DEPUTY:
            handover.hand_over(user_id=OWNER, artifact_id=aid, new_owner_user_id=STRANGER)
        return real(user_id)

    monkeypatch.setattr(operators.rights, "user_is_active", hook)
    with pytest.raises(E.NotEligible):
        operators.set_deputy(
            owner_user_id=OWNER, artifact_id=aid, deputy_user_id=DEPUTY, ends_at=datetime.now(UTC) + timedelta(days=5)
        )
    assert workflow_authority_repo().active_deputies(aid, datetime.now(UTC)) == []
    with pytest.raises(E.NotEligible):
        operators.pause(user_id=OWNER, artifact_id=aid)
    with pytest.raises(E.NotEligible):
        act.deactivate(user_id=OWNER, artifact_id=aid)


def test_a_deputy_whose_grant_ends_while_their_pause_waits_cannot_pause(world):
    from src.repositories import workflows_repo

    aid = _save(world)
    operators.set_deputy(
        owner_user_id=OWNER, artifact_id=aid, deputy_user_id=DEPUTY, ends_at=datetime.now(UTC) + timedelta(days=1)
    )
    outcome: list[BaseException] = []

    def pause():
        try:
            operators.pause(user_id=DEPUTY, artifact_id=aid)
        except BaseException as exc:  # noqa: BLE001
            outcome.append(exc)

    worker = threading.Thread(target=pause)
    with world.engine.begin() as holder:
        lock_workflow(holder, aid)
        worker.start()
        _wait_until_waiting_on(world.engine, WORKFLOW_LOCK_CLASS, aid)
        holder.execute(sa.text("UPDATE workflow_deputies SET ends_at = clock_timestamp() - interval '1 second'"))
    worker.join(15)
    assert len(outcome) == 1 and isinstance(outcome[0], E.NotEligible)
    assert workflows_repo().get(aid)["paused_at"] is None


def test_a_handover_and_a_claim_that_meet_on_a_root_lock_both_finish(world):
    from src.repositories import workflow_dispatch_repo, workflows_repo

    aid = _save(world)
    run = _run(_activate(aid))
    pending = _pending_approval(run)
    outcome: dict[str, BaseException | str] = {}

    def claim():
        try:
            workflow_dispatch_repo().claim_attempt(pending["invocation"]["id"], worker="w1")
            outcome["claim"] = "claimed"
        except E.WorkflowError as exc:
            outcome["claim"] = exc.code
        except BaseException as exc:  # noqa: BLE001
            outcome["claim"] = exc

    def hand():
        try:
            handover.hand_over(user_id=OWNER, artifact_id=aid, new_owner_user_id=DEPUTY)
            outcome["handover"] = "done"
        except BaseException as exc:  # noqa: BLE001
            outcome["handover"] = exc

    claimer, handler = threading.Thread(target=claim), threading.Thread(target=hand)
    with world.engine.begin() as holder:
        holder.execute(sa.text("SELECT 1 FROM workflows WHERE artifact_id = :a FOR UPDATE"), {"a": aid}).all()
        claimer.start()
        _wait_until_blocked(world.engine, 1)
        handler.start()
        _wait_until_waiting_on(world.engine, ROOT_RUN_LOCK_CLASS, run["root_run_id"])
    claimer.join(20)
    handler.join(20)
    assert not claimer.is_alive() and not handler.is_alive()
    assert outcome["handover"] == "done"
    assert isinstance(outcome["claim"], str)
    assert workflows_repo().get(aid)["owner_user_id"] == DEPUTY


def test_an_acknowledgement_does_not_survive_a_changed_destination(world):
    aid = _save(world)
    first = readiness(aid, 1, prober=Prober()).disclosure["acknowledgements_required"][0]
    assert "#support-alerts" in first["text"] and "Support Desk" in first["text"]

    changed = _definition()
    changed["bindings"]["channel"] = {"slack_channel": "#everyone"}
    workflows.add_version(
        actor={"id": OWNER}, artifact_id=aid, raw=changed, base_version=1, note=None, artifacts_service=world.svc
    )
    second = readiness(aid, 2, acknowledged=[first["pair_id"]], prober=Prober())
    assert second.disclosure["acknowledgements_required"][0]["pair_id"] != first["pair_id"]
    assert not second.ready and "disclosure_unacknowledged" in {c.code for c in second.checks}
    with pytest.raises(act.NotReady):
        act.activate(user_id=OWNER, artifact_id=aid, version_number=2, acknowledged=[first["pair_id"]], prober=Prober())


def test_a_consent_that_covers_no_destination_is_not_ready(world):
    aid = _save(world, consent=True)
    _grant(aid, resources=[])
    codes = {
        c.code
        for c in readiness(aid, 1, acknowledged=_acks(aid, Prober()), prober=Prober()).checks
        if c.status == "red"
    }
    assert codes == {"consent_resources"}


def test_a_lender_backed_connection_does_not_need_the_owners_own(world, monkeypatch):
    from src.workflows import rights

    aid = _save(world, consent=True)
    _grant(aid)
    real = rights.connection_rights

    def without_owner_slack(user_id, connection):
        if user_id == OWNER and connection.lower() == "slack":
            return rights.RightsResult(False, "connection_not_granted", "the owner has no Slack")
        return real(user_id, connection)

    monkeypatch.setattr(rights, "connection_rights", without_owner_slack)
    report = readiness(aid, 1, acknowledged=_acks(aid, Prober()), prober=Prober())
    assert report.ready, [c.public() for c in report.checks if c.status != "ok"]


def test_a_lender_owned_source_bound_by_id_is_borrowed_not_demanded_of_the_owner(world, monkeypatch):
    from src.workflows import rights

    raw = _definition(consent=True)
    raw["bindings"]["slack"] = {"connection": "src-slack"}
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    _grant(aid)
    real = rights.connection_rights

    def without_owner_slack(user_id, connection):
        if user_id == OWNER and connection in ("src-slack", "slack"):
            return rights.RightsResult(False, "connection_not_granted", "the owner has no Slack")
        return real(user_id, connection)

    monkeypatch.setattr(rights, "connection_rights", without_owner_slack)
    report = readiness(aid, 1, acknowledged=_acks(aid, Prober()), prober=Prober())
    assert report.ready, [c.public() for c in report.checks if c.status != "ok"]


def test_a_second_provider_bound_to_a_lent_source_still_needs_the_owners_own_access(world, monkeypatch):
    from src.workflows import rights

    raw = _definition(consent=True)
    raw["bindings"]["slack"] = {"connection": "src-slack"}
    raw["bindings"]["linear"] = {"connection": "src-slack"}
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    _grant(aid)
    real = rights.connection_rights

    def without_owner_slack(user_id, connection):
        if user_id == OWNER and connection in ("src-slack", "slack"):
            return rights.RightsResult(False, "connection_not_granted", "the owner has no Slack")
        return real(user_id, connection)

    monkeypatch.setattr(rights, "connection_rights", without_owner_slack)
    report = readiness(aid, 1, acknowledged=_acks(aid, Prober()), prober=Prober())
    assert not report.ready
    assert any(c.status == "red" and c.subject == "linear" for c in report.checks), [
        c.public() for c in report.checks if c.status != "ok"
    ]


def test_the_owner_is_only_marked_notified_when_delivery_worked(world, monkeypatch):
    from src.repositories import workflow_authority_repo

    aid = _save(world)
    operators.set_deputy(
        owner_user_id=OWNER, artifact_id=aid, deputy_user_id=DEPUTY, ends_at=datetime.now(UTC) + timedelta(days=1)
    )
    monkeypatch.setattr("src.workflows.notify.deliver", lambda user, payload: False)
    operators.pause(user_id=DEPUTY, artifact_id=aid)
    assert workflow_authority_repo().deputy_events(aid)[0]["owner_notified_at"] is None


def test_the_handover_answer_reports_the_pause_that_actually_holds(world):
    aid = _save(world)
    operators.pause(user_id=OWNER, artifact_id=aid)
    assert (
        handover.hand_over(user_id=OWNER, artifact_id=aid, new_owner_user_id=DEPUTY)["paused_reason"] == "owner_request"
    )


def test_restrict_only_actions_still_work_with_the_switch_off(api, switch):
    c, owner = api.client, api.tokens[OWNER]
    aid = c.post("/api/workflows", json={"definition": _definition()}, headers=owner).json()["artifact_id"]
    switch["on"] = False
    path = f"/api/workflows/{aid}"
    assert c.post(f"{path}/pause", headers=owner).status_code == 200
    assert c.delete(f"{path}/activation", headers=owner).status_code == 204
    assert c.delete(f"{path}/consents/none", headers=owner).status_code == 404
    assert c.delete(f"{path}/consents/none", headers=owner).json()["detail"]["error"] == "consent_not_found"
    assert c.post(f"{path}/resume", headers=owner).json()["detail"]["error"] == "feature_disabled"


def test_a_grant_that_waits_behind_a_handover_is_refused(world):
    from src.repositories import workflow_authority_repo

    aid = _save(world, consent=True)
    outcome: list[BaseException] = []

    def grant():
        try:
            _grant(aid)
        except BaseException as exc:  # noqa: BLE001
            outcome.append(exc)

    worker = threading.Thread(target=grant)
    with world.engine.begin() as holder:
        lock_workflow(holder, aid)
        worker.start()
        _wait_until_waiting_on(world.engine, WORKFLOW_LOCK_CLASS, aid)
        holder.execute(
            sa.text("UPDATE workflows SET owner_user_id = :o WHERE artifact_id = :a"), {"o": DEPUTY, "a": aid}
        )
    worker.join(15)
    assert len(outcome) == 1 and isinstance(outcome[0], E.NotEligible)
    assert not any(row["live"] for row in workflow_authority_repo().list_consents(aid, datetime.now(UTC)))


def test_readiness_filters_destinations_by_operation_and_checks_every_borrowed_operation(world, monkeypatch):
    from src.workflows import rights

    raw = _definition(consent=True)
    raw["bindings"]["conn"] = {"connection": "slack"}
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    _grant(aid)
    real = rights.connection_rights
    monkeypatch.setattr(
        rights,
        "connection_rights",
        lambda user, name: (
            rights.RightsResult(False, "connection_not_granted", "no")
            if (user == OWNER and name.lower() == "slack")
            else real(user, name)
        ),
    )
    report = readiness(aid, 1, acknowledged=_acks(aid, Prober()), prober=Prober())
    assert report.ready, [c.public() for c in report.checks if c.status != "ok"]


def test_a_lent_connection_needs_a_consent_for_every_operation_that_uses_it(world):
    raw = _definition(consent=True)
    raw["do"].insert(1, {"issues": {"call": "linear.read_issues", "input": {"project": "$bindings.project"}}})
    raw["consents"].append(
        {"person": "$bindings.lender", "connection": "linear", "operations": ["linear.read_comments"]}
    )
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    _grant(aid)
    _grant(aid, connection="linear", operations=["linear.read_comments"])
    report = readiness(aid, 1, acknowledged=_acks(aid, Prober()), prober=Prober())
    uncovered = [c for c in report.checks if c.code == "consent_operation_uncovered"]
    assert [c.subject for c in uncovered] == ["linear.read_issues"]


def test_an_agent_steps_read_contract_on_a_lent_connection_uses_the_owners_own_access(world):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    raw = _definition(consent=True)
    raw["consents"].append(
        {"person": "$bindings.lender", "connection": "linear", "operations": ["linear.read_comments"]}
    )
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    _grant(aid)
    _grant(aid, connection="linear", operations=["linear.read_comments"])
    group = user_groups_repo().create("linear-users")
    user_group_members_repo().add_member(LENDER, group["id"], source="system_seed")
    resource_grants_repo().create(group["id"], "mcp_source", "src-linear")
    prober = Prober()
    report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
    assert [(c.code, c.path) for c in report.checks if c.status != "ok"] == [
        ("connection_not_granted", "do.read.tools")
    ]

    user_group_members_repo().add_member(OWNER, group["id"], source="system_seed")
    report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
    assert report.ready, [c.public() for c in report.checks if c.status != "ok"]


def test_an_agent_bound_by_its_id_activates_and_runs_but_only_for_its_owner(world):
    from src.repositories import agents_repo, workflow_dispatch_repo
    from src.workflows import rights

    raw = _definition()
    raw["bindings"]["reviewer"] = {"agent": "wfa-agent"}
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    assert "agent_missing" not in {c.code for c in readiness(aid, 1, prober=Prober()).checks if c.status != "ok"}
    run = _run(_activate(aid))
    decision = authorize_operation(Operation(run["id"], "agent.start", step="read", agent_slug="wfa-agent"))
    assert decision.allowed, decision.denials
    assert workflow_dispatch_repo().claim_attempt(
        _plan_slack(run, "agent", contract_name="agent.start")["id"], worker="w1"
    )

    agents_repo().create(id="wfa-stranger-agent", owner_user_id=STRANGER, name="S", slug="theirs", status="ready")
    raw["bindings"]["reviewer"] = {"agent": "wfa-stranger-agent"}
    other = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    assert "agent_missing" in {c.code for c in readiness(other, 1, prober=Prober()).checks if c.status != "ok"}
    assert rights.agent_rights(OWNER, "wfa-stranger-agent")[0].code == "agent_missing"
    agents_repo().create(id="wfa-gone-agent", owner_user_id=OWNER, name="G", slug="gone", status="ready")
    agents_repo().soft_delete("wfa-gone-agent")
    assert rights.agent_rights(OWNER, "wfa-gone-agent")[0].code == "agent_missing"


def test_the_claim_rechecks_the_agent_owner_and_the_owner_account_in_its_transaction(world):
    from src.repositories import workflow_dispatch_repo

    aid = _save(world, consent=True)
    consent = _grant(aid)
    run = _run(_activate(aid))
    dispatch = workflow_dispatch_repo()

    _sql(world, "UPDATE agents SET owner_user_id = :o WHERE id = 'wfa-agent'", o=STRANGER)
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(_plan_slack(run, "agent", contract_name="agent.start")["id"], worker="w1")
    _sql(world, "UPDATE agents SET owner_user_id = :o WHERE id = 'wfa-agent'", o=OWNER)

    _sql(world, "UPDATE users SET active = FALSE WHERE id = :u", u=OWNER)
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(
            _plan_slack(run, "lent", credential_subject_user_id=LENDER, consent_id=consent["id"])["id"], worker="w1"
        )
    _sql(world, "UPDATE users SET active = TRUE WHERE id = :u", u=OWNER)
    assert dispatch.claim_attempt(
        _plan_slack(run, "lent2", credential_subject_user_id=LENDER, consent_id=consent["id"])["id"], worker="w1"
    )


def test_a_trashed_artifact_denies_the_claim_even_with_a_manage_grant(world):
    from src.repositories import user_group_members_repo, user_groups_repo, workflow_dispatch_repo

    target = _save(world)
    aid = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=_publisher(target), artifacts_service=world.svc
    )["artifact_id"]
    run = _run(_activate(aid))
    dispatch = workflow_dispatch_repo()
    _sql(world, "UPDATE artifacts SET owner_user_id = :o WHERE id = :a", o=STRANGER, a=target)
    group = user_groups_repo().create("editors")
    user_group_members_repo().add_member(OWNER, group["id"], source="system_seed")

    for index, grant in enumerate(
        (
            "INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:a, :u, 'manage')",
            "INSERT INTO artifact_grants (artifact_id, group_id, level) VALUES (:a, :g, 'manage')",
        )
    ):
        _sql(world, "DELETE FROM artifact_user_grants")
        _sql(world, "DELETE FROM artifact_grants")
        _sql(world, "UPDATE artifacts SET status = 'final' WHERE id = :a", a=target)
        _sql(world, grant, a=target, u=OWNER, g=group["id"])
        assert dispatch.claim_attempt(
            _plan_slack(run, f"live{index}", contract_name="artifact.update")["id"], worker="w1"
        )
        _sql(world, "UPDATE artifacts SET status = 'trashed' WHERE id = :a", a=target)
        with pytest.raises(E.AuthorityRevoked):
            dispatch.claim_attempt(
                _plan_slack(run, f"trashed{index}", contract_name="artifact.update")["id"], worker="w1"
            )


def test_a_consent_that_expires_during_the_check_stops_the_activation(world):
    aid = _save(world, consent=True)
    _grant(aid)
    acks = _acks(aid, Prober())
    expiring = Prober(
        hook=lambda: _sql(
            world, "UPDATE workflow_consents SET expires_at = :t", t=datetime.now(UTC) - timedelta(seconds=1)
        )
    )
    with pytest.raises(E.ActivationConflict):
        act.activate(user_id=OWNER, artifact_id=aid, version_number=1, acknowledged=acks, prober=expiring)


def test_a_narrow_consent_must_cover_the_fixed_destination_even_when_the_definition_lists_no_outputs(world):
    raw = _definition(consent=True)
    del raw["consents"][0]["outputs"]
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    _grant(aid, outputs={"channel": ["#alerts"]})
    codes = {
        c.code
        for c in readiness(aid, 1, acknowledged=_acks(aid, Prober()), prober=Prober()).checks
        if c.status == "red"
    }
    assert codes == {"consent_outputs"}


def test_readiness_with_json_exits_nonzero_when_not_ready(monkeypatch):
    import click
    import typer

    from cli.commands import workflow_authority as cli

    body = {
        "ready": False,
        "version_number": 1,
        "digest": "d",
        "duration_ms": 1,
        "checks": [],
        "disclosure": {"acknowledgements_required": [], "blocked": []},
    }
    monkeypatch.setattr(cli, "api_get", lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: body))
    with pytest.raises((typer.Exit, click.exceptions.Exit)) as stopped:
        cli.workflow_readiness(artifact_id="x", version=None, no_probe=True, acknowledge=[], as_json=True)
    assert stopped.value.exit_code == 1


def test_a_deputy_who_cannot_open_the_workflow_sees_only_the_verdict(api, switch, monkeypatch):
    monkeypatch.setattr(readiness_mod, "default_prober", Prober())
    c, owner, deputy = api.client, api.tokens[OWNER], api.tokens[DEPUTY]
    aid = c.post("/api/workflows", json={"definition": _definition()}, headers=owner).json()["artifact_id"]
    until = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    assert c.put(f"/api/workflows/{aid}/deputies/{DEPUTY}", json={"ends_at": until}, headers=owner).status_code == 200
    seen = c.get(f"/api/workflows/{aid}/readiness", headers=deputy)
    assert seen.status_code == 200
    body = seen.json()
    assert body["digest"] is None and body["disclosure"] == {
        "acknowledgements_required": [],
        "blocked": [],
        "acknowledgements": [],
    }
    assert all(check["message"] == "" and check["path"] == "" for check in body["checks"])
    assert all(
        check["fix_text"] is None and check["fix_link"] is None and check["fix_actor"] is None and check["steps"] == []
        for check in body["checks"]
    )
    assert c.get(f"/api/workflows/{aid}/consents", headers=deputy).status_code == 404
    assert c.get(f"/api/workflows/{aid}/readiness", headers=owner).json()["digest"]


def test_a_write_needs_the_mutating_tool_grant_in_readiness_authorize_and_claim(world):
    from src.repositories import workflow_dispatch_repo

    _sql(world, "UPDATE tool_grants SET allow_mutating = FALSE WHERE tool_id = 't-slack'")
    aid = _save(world)
    prober = Prober()
    report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
    assert "mutating_tool_not_granted" in {c.code for c in report.checks if c.status == "red"}

    _sql(world, "UPDATE tool_grants SET allow_mutating = TRUE WHERE tool_id = 't-slack'")
    run = _run(_activate(aid))
    op = Operation(run["id"], **SLACK_OP)
    assert authorize_operation(op).allowed
    invocation = _plan_slack(run, "post", credential_subject_user_id=OWNER)
    _sql(world, "UPDATE tool_grants SET allow_mutating = FALSE WHERE tool_id = 't-slack'")
    assert authorize_operation(op).code == "mutating_tool_not_granted"
    with pytest.raises(E.AuthorityRevoked):
        workflow_dispatch_repo().claim_attempt(invocation["id"], worker="w1")
    _sql(world, "UPDATE tool_grants SET allow_mutating = TRUE WHERE tool_id = 't-slack'")
    assert workflow_dispatch_repo().claim_attempt(invocation["id"], worker="w1")

    _sql(world, "DELETE FROM tool_grants WHERE tool_id = 't-slack'")
    _sql(world, "DELETE FROM tool_registry WHERE tool_id = 't-slack'")
    assert authorize_operation(op).code == "mutating_tool_not_granted"


def test_the_mutating_tool_must_be_one_enabled_passthrough_row_found_by_its_original_name(world):
    aid = _save(world)
    prober = Prober()

    def red() -> set[str]:
        report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
        return {c.code for c in report.checks if c.status == "red"}

    assert red() == set()
    _sql(world, "UPDATE tool_registry SET enabled = FALSE WHERE tool_id = 't-slack'")
    assert red() == {"mutating_tool_not_granted"}
    _sql(world, "UPDATE tool_registry SET enabled = TRUE, mode = 'materialize' WHERE tool_id = 't-slack'")
    assert red() == {"mutating_tool_not_granted"}
    _sql(world, "UPDATE tool_registry SET mode = 'passthrough' WHERE tool_id = 't-slack'")
    assert red() == set()

    _sql(
        world,
        "UPDATE tool_registry SET original_name = 'other', exposed_name = 'slack_send_message' WHERE tool_id = 't-slack'",
    )
    assert red() == {"mutating_tool_not_granted"}
    _sql(world, "UPDATE tool_registry SET original_name = 'slack_send_message' WHERE tool_id = 't-slack'")
    _sql(
        world,
        "INSERT INTO tool_registry (tool_id, source_id, original_name, exposed_name, mode, mutating) "
        "VALUES ('t-twin', 'src-slack', 'slack_send_message', 'twin', 'passthrough', TRUE)",
    )
    assert red() == {"mutating_tool_not_granted"}


def test_a_deputy_sees_the_workflow_reduced_and_a_lender_only_their_own_consent(api, switch, monkeypatch):
    monkeypatch.setattr(readiness_mod, "default_prober", Prober())
    c, owner = api.client, api.tokens[OWNER]
    aid = c.post("/api/workflows", json={"definition": _definition(consent=True)}, headers=owner).json()["artifact_id"]
    path = f"/api/workflows/{aid}"
    until = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    assert c.put(f"{path}/deputies/{DEPUTY}", json={"ends_at": until}, headers=owner).status_code == 200

    deputy = api.tokens[DEPUTY]
    assert [row["artifact_id"] for row in c.get("/api/workflows", headers=deputy).json()["data"]] == [aid]
    assert c.get("/api/workflows", headers=api.tokens[STRANGER]).json()["data"] == []
    seen = c.get(path, headers=deputy).json()
    assert seen["deputy_view"] is True and seen["version"] is None and seen["versions"] == []
    assert c.get(f"{path}/readiness", headers=deputy).json()["changes"] is None
    for suffix, body in (("/activation", {"version": 1}), ("/handover", {"new_owner_user_id": DEPUTY})):
        refused = c.post(f"{path}{suffix}", json=body, headers=deputy)
        assert refused.status_code == 403, (suffix, refused.json())
        assert refused.json()["detail"].get("error") != "artifact_not_found", suffix
    assert c.get(path, headers=api.tokens[STRANGER]).status_code == 404
    for method, suffix in (("get", "/readiness"), ("get", "/deputies"), ("post", "/pause")):
        hidden = getattr(c, method)(f"{path}{suffix}", headers=api.tokens[STRANGER])
        unknown = getattr(c, method)(f"/api/workflows/no-such-workflow{suffix}", headers=api.tokens[STRANGER])
        assert (hidden.status_code, hidden.json()) == (unknown.status_code, unknown.json()), suffix
        assert hidden.json()["detail"]["error"] == "artifact_not_found", suffix

    assert c.delete(f"/api/artifacts/{aid}", headers=owner).status_code in (200, 204)
    assert c.get(path, headers=deputy).status_code == 404
    assert c.get("/api/workflows", headers=deputy).json()["data"] == []
    assert c.post(f"/api/artifacts/{aid}/restore", headers=owner).status_code == 200

    c.patch(f"/api/artifacts/{aid}", json={"instance_audience": "everyone"}, headers=owner)
    _grant(aid)
    mine = c.get(f"{path}/consents", headers=api.tokens[LENDER])
    assert mine.status_code == 200 and [row["person_user_id"] for row in mine.json()["data"]] == [LENDER]
    assert c.get(f"{path}/consents", headers=api.tokens[STRANGER]).json()["data"] == []
    assert len(c.get(f"{path}/consents", headers=owner).json()["data"]) == 1


def test_a_changed_authority_epoch_asks_for_a_new_activation(api, switch, monkeypatch):
    monkeypatch.setattr(readiness_mod, "default_prober", Prober())
    c, owner = api.client, api.tokens[OWNER]
    aid = c.post("/api/workflows", json={"definition": _definition()}, headers=owner).json()["artifact_id"]
    path = f"/api/workflows/{aid}"
    pair = c.get(f"{path}/readiness", headers=owner).json()["disclosure"]["acknowledgements_required"][0]["pair_id"]
    assert c.post(f"{path}/activation", json={"acknowledged": [pair]}, headers=owner).status_code == 200
    first = c.get(path, headers=owner).json()
    assert first["needs_reactivation"] is False and first["active_authority_epoch"] == first["authority_epoch"]
    from src.repositories import workflows_repo

    with workflows_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflows SET authority_epoch = authority_epoch + 1 WHERE artifact_id = :a"), {"a": aid}
        )
    assert c.get(path, headers=owner).json()["needs_reactivation"] is True


def _check(report, code: str):
    return next(c for c in report.checks if c.code == code)


def _two_notify_steps(world) -> str:
    raw = _definition()
    notify = raw["do"][3]["route"]["switch"][0]["do"][0]["notify"]
    raw["do"][3]["route"]["switch"][0]["do"].append({"notify_again": dict(notify)})
    saved = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)
    return saved["artifact_id"]


def test_a_recorded_acknowledgement_is_shown_only_for_the_same_version_and_digest(world):
    aid = _save(world)
    prober = Prober()
    _activate(aid, prober)

    again = act.check_readiness(artifact_id=aid, version_number=1, probe=False)
    shown = _check(again, "disclosure_acknowledged")
    assert shown.status == "ok" and "acknowledged by wfa-owner when version 1 was activated" in shown.message
    assert again.disclosure["acknowledgements_required"] and not again.ready
    assert (again.blocking_count, again.to_confirm_count) == (0, 0)
    with pytest.raises(act.NotReady):
        act.activate(user_id=OWNER, artifact_id=aid, version_number=1, acknowledged=[], prober=prober)

    changed = _definition(usd=6)
    workflows.add_version(
        actor={"id": OWNER}, artifact_id=aid, raw=changed, base_version=1, note=None, artifacts_service=world.svc
    )
    second = act.check_readiness(artifact_id=aid, version_number=2, probe=False)
    assert (
        second.disclosure["acknowledgements_required"][0]["pair_id"]
        == again.disclosure["acknowledgements_required"][0]["pair_id"]
    )
    assert "disclosure_unacknowledged" in {c.code for c in second.checks}
    assert "disclosure_acknowledged" not in {c.code for c in second.checks}


def _newer_version(world, aid):
    workflows.add_version(
        actor={"id": OWNER},
        artifact_id=aid,
        raw=_definition(usd=6),
        base_version=1,
        note=None,
        artifacts_service=world.svc,
    )


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("untouched", "active_ok"),
        ("never_activated", "ready_to_activate"),
        ("deactivated", "ready_to_activate"),
        ("newer_version_checked", "ready_to_activate"),
        ("authority_epoch_changed", "ready_to_activate"),
        ("recorded_acknowledgements_incomplete", "ready_to_activate"),
        ("paused", "needs_attention"),
        ("tool_grant_removed", "needs_attention"),
    ],
)
def test_the_readiness_state_summarises_the_checked_version(world, scenario, expected):
    from app.api.workflows_authority import _reduced_readiness

    aid = _save(world)
    prober = Prober()
    version = 1
    if scenario != "never_activated":
        _activate(aid, prober)
    if scenario == "deactivated":
        act.deactivate(user_id=OWNER, artifact_id=aid)
    if scenario == "newer_version_checked":
        _newer_version(world, aid)
        version = 2
    if scenario == "authority_epoch_changed":
        _sql(world, "UPDATE workflows SET authority_epoch = authority_epoch + 1 WHERE artifact_id = :a", a=aid)
    if scenario == "recorded_acknowledgements_incomplete":
        _sql(world, "UPDATE workflow_activations SET acknowledgements = '[]'::jsonb WHERE artifact_id = :a", a=aid)
    if scenario == "paused":
        _sql(
            world,
            "UPDATE workflows SET paused_at = now(), paused_reason = 'owner_request' WHERE artifact_id = :a",
            a=aid,
        )
    if scenario == "tool_grant_removed":
        _sql(world, "UPDATE tool_grants SET allow_mutating = FALSE WHERE tool_id = 't-slack'")

    supplied = _acks(aid, prober)
    reports = []
    for given in ((), supplied):
        report = act.check_readiness(artifact_id=aid, version_number=version, acknowledged=given, probe=False)
        reports.append(report)
        assert report.readiness_state == expected
        public = report.public()
        assert public["readiness_state"] == expected
        assert _reduced_readiness(public)["readiness_state"] == expected
    if scenario == "untouched":
        assert not reports[0].ready
        with pytest.raises(act.NotReady) as refused:
            act.activate(user_id=OWNER, artifact_id=aid, version_number=1, acknowledged=[], prober=prober)
        assert refused.value.report.public()["readiness_state"] == "active_ok"


def test_the_recorded_acknowledgements_come_from_the_activation_the_report_names(world, monkeypatch):
    from src.repositories import workflow_activations_repo

    aid = _save(world)
    _activate(aid)
    repo_type = type(workflow_activations_repo())
    real = repo_type.get_active
    calls: list[int] = []

    def flipping(self, artifact_id):
        row = real(self, artifact_id)
        calls.append(1)
        if len(calls) == 1:
            return {**row, "acknowledgements": []}
        return row

    monkeypatch.setattr(repo_type, "get_active", flipping)
    report = act.check_readiness(artifact_id=aid, version_number=1, probe=False)
    assert report.current_activation_id and "disclosure_unacknowledged" in {c.code for c in report.checks}
    assert "disclosure_acknowledged" not in {c.code for c in report.checks}


def test_links_come_from_fixed_templates_with_encoded_ids():
    from src.workflows import readiness_fix as fixes

    assert fixes.source_link("a/b?c#d") == "/admin/mcp-sources/a%2Fb%3Fc%23d"
    assert fixes.tool_grants_link("t/../x") == "/admin/mcp-tools/t%2F..%2Fx/grants"
    assert fixes.own_connection_link("s 1") == "/connections/s%201"


def test_each_mutating_gap_names_its_remedy_and_only_an_admin_gets_the_link(world):
    aid = _save(world)
    prober = Prober()

    def mutating():
        report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
        return _check(report, "mutating_tool_not_granted")

    _sql(world, "UPDATE tool_grants SET allow_mutating = FALSE WHERE tool_id = 't-slack'")
    check = mutating()
    assert check.public(admin=True)["fix_link"] == "/admin/mcp-tools/t-slack/grants"
    assert "'Notify'" in check.message and "slack.post_message" in check.message and "wfa-owner" in check.message
    plain = check.public(admin=False)
    assert plain["fix_link"] is None and plain["fix_text"] != check.public(admin=True)["fix_text"]
    texts = {"no_mutating_grant": check.public(admin=True)["fix_text"]}
    _sql(world, "UPDATE tool_grants SET allow_mutating = TRUE WHERE tool_id = 't-slack'")

    _sql(world, "UPDATE tool_registry SET enabled = FALSE WHERE tool_id = 't-slack'")
    shown = mutating().public(admin=True)
    assert shown["fix_link"] == "/admin/mcp-sources/src-slack"
    texts["disabled"] = shown["fix_text"]
    _sql(world, "UPDATE tool_registry SET enabled = TRUE, mode = 'materialize' WHERE tool_id = 't-slack'")
    texts["not_passthrough"] = mutating().public(admin=True)["fix_text"]
    _sql(world, "UPDATE tool_registry SET mode = 'passthrough' WHERE tool_id = 't-slack'")
    _sql(
        world,
        "INSERT INTO tool_registry (tool_id, source_id, original_name, exposed_name, mode, mutating) "
        "VALUES ('t-twin', 'src-slack', 'slack_send_message', 'twin', 'passthrough', TRUE)",
    )
    texts["duplicate"] = mutating().public(admin=True)["fix_text"]
    _sql(world, "DELETE FROM tool_registry WHERE tool_id = 't-twin'")
    _sql(world, "DELETE FROM tool_grants WHERE tool_id = 't-slack'")
    _sql(world, "DELETE FROM tool_registry WHERE tool_id = 't-slack'")
    shown = mutating().public(admin=True)
    assert shown["fix_link"] == "/admin/mcp-sources/src-slack"
    texts["not_registered"] = shown["fix_text"]
    assert len(set(texts.values())) == 5


def test_two_steps_that_share_one_failure_are_both_named(world):
    aid = _two_notify_steps(world)
    _sql(world, "UPDATE tool_grants SET allow_mutating = FALSE WHERE tool_id = 't-slack'")
    report = readiness(aid, 1, prober=Prober())
    steps = _check(report, "mutating_tool_not_granted").public(admin=True)["steps"]
    assert sorted(step["label"] for step in steps) == ["Notify", "Notify again"]


def test_a_missing_account_connection_names_who_must_connect(world):
    aid = _save(world, consent=True)
    _grant(aid)
    _sql(world, "UPDATE mcp_sources SET scope = 'per_user' WHERE id = 'src-slack'")
    lender = _check(readiness(aid, 1, prober=Prober()), "connection_not_connected").public(admin=False, owner=True)
    assert lender["fix_actor"].startswith("person:") and lender["fix_link"] is None
    assert [step["id"] for step in lender["steps"]] == ["notify"]

    own = _save(world)
    report = readiness(own, 1, prober=Prober())
    mine = report.public(viewer_id=OWNER)["checks"]
    owner = next(c for c in mine if c["code"] == "connection_not_connected")
    assert owner["fix_actor"] == "owner" and owner["fix_link"] == "/connections/src-slack"
    deputy = next(c for c in report.public(viewer_id=DEPUTY)["checks"] if c["code"] == "connection_not_connected")
    assert deputy["fix_actor"] == "owner" and deputy["fix_link"] is None
    assert deputy["fix_actor"] == "owner" and "wfa-owner" in deputy["fix_text"]


def test_an_unconfigured_connection_is_not_the_same_as_an_inconclusive_check(world, monkeypatch):
    aid = _save(world)
    _sql(world, "UPDATE mcp_sources SET name = 'Renamed' WHERE id = 'src-linear'")
    missing = _check(readiness(aid, 1, prober=Prober()), "connection_not_configured").public(admin=False)
    assert missing["fix_actor"] == "admin" and missing["fix_link"] is None
    assert missing["steps"] == [{"id": "read", "label": "Read"}]
    _sql(world, "UPDATE mcp_sources SET name = 'Linear' WHERE id = 'src-linear'")

    async def hangs(source, user_id):
        await asyncio.Event().wait()

    monkeypatch.setattr(readiness_mod, "PROBE_TIMEOUT_S", 0.1)
    report = readiness(aid, 1, prober=hangs)
    inconclusive = _check(report, "connection_unknown").public(admin=False)
    assert inconclusive["fix_actor"] == "owner" and inconclusive["fix_link"] is None
    assert report.probe_scope == "live"
    assert readiness(aid, 1, probe=False, prober=Prober()).probe_scope == "local"


def test_connections_judged_from_recent_answers_are_not_called_live(world):
    from src.repositories import mcp_source_status_repo

    aid = _save(world)
    for source_id in ("src-linear", "src-slack"):
        mcp_source_status_repo().record_observation(source_id, None, datetime.now(UTC), "reachable")
    prober = Prober()
    report = readiness(aid, 1, prober=prober)
    assert prober.calls == [] and report.probe_scope == "recent"


def test_an_unacknowledged_disclosure_is_counted_apart_from_blocking_checks(world):
    aid = _save(world, usd=None)
    report = readiness(aid, 1, prober=Prober())
    assert (report.blocking_count, report.to_confirm_count) == (1, 1)
    pending = _check(report, "disclosure_unacknowledged").public(admin=False)
    assert pending["fix_actor"] == "owner" and pending["fix_link"] is None


CRM_SCHEMA = {"type": "object", "properties": {"limit": {"type": "integer"}}}


def _crm_workflow(world, *, lent: bool = False, agent_read: bool = False) -> str:
    from src.repositories import mcp_sources_repo

    mcp_sources_repo().upsert(id="src-crm", name="CRM", transport="http", url="https://src-crm.example.com/mcp")
    _sql(
        world,
        "INSERT INTO tool_registry (tool_id, source_id, original_name, exposed_name, mode, mutating, admin_read_only, "
        "input_schema) VALUES ('t-accounts', 'src-crm', 'list_accounts', 'list_accounts', 'passthrough', FALSE, TRUE, "
        "CAST(:s AS jsonb))",
        s=json.dumps(CRM_SCHEMA),
    )
    raw: dict = {
        "workflow": "crm-watch",
        "goal": "List the accounts",
        "trigger": "manual",
        "bindings": {"crm": {"connection": "CRM"}},
        "budget": {"usd": 1},
        "do": [
            {
                "accounts": {
                    "call": "tool.read",
                    "input": {"connection": "$bindings.crm", "tool": "list_accounts", "arguments": {"limit": 5}},
                }
            }
        ],
    }
    if lent:
        raw["bindings"]["lender"] = {"person": f"{LENDER}@example.com"}
        raw["consents"] = [{"person": "$bindings.lender", "connection": "crm", "operations": ["tool.read"]}]
    if agent_read:
        raw["bindings"]["reviewer"] = {"agent": "linear-reviewer"}
        raw["do"].append(
            {
                "review": {
                    "agent": "$bindings.reviewer",
                    "task": "Name the accounts that look inactive",
                    "tools": ["$bindings.crm.list_accounts"],
                    "output_schema": {"summary": "string"},
                    "budget": {"usd": 0.5},
                }
            }
        )
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    if lent:
        _grant(aid, connection="crm", operations=["tool.read"])
    return aid


def _grant_tool_to(world, group_id: str) -> None:
    _sql(
        world,
        "INSERT INTO tool_grants (tool_id, group_id, allow_mutating) VALUES ('t-accounts', :g, FALSE)",
        g=group_id,
    )


def _everyone_id() -> str:
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_groups_repo

    return user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]


def test_a_tool_changed_after_activation_is_reported_and_activating_again_pins_it(world):
    aid = _crm_workflow(world)
    _grant_tool_to(world, _everyone_id())
    first = _activate(aid)
    _sql(
        world,
        "UPDATE tool_registry SET input_schema = CAST(:s AS jsonb) WHERE tool_id = 't-accounts'",
        s=json.dumps({**CRM_SCHEMA, "required": ["limit"]}),
    )
    prober = Prober()
    report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
    assert report.ready, [c.public() for c in report.checks if c.status != "ok"]
    assert report.readiness_state == "ready_to_activate"
    assert _check(report, "tool_changed_since_activation").public(owner=True)["fix_link"]

    second = _activate(aid)
    assert second["id"] != first["id"]
    assert second["pins"]["tools"] == report.pins["tools"] != first["pins"]["tools"]
    again = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
    assert again.readiness_state == "active_ok"
    assert "tool_changed_since_activation" not in {c.code for c in again.checks}


def test_a_lent_connection_is_checked_against_the_lenders_tool_grant(world):
    from src.repositories import user_group_members_repo, user_groups_repo

    aid = _crm_workflow(world, lent=True)
    group = user_groups_repo().create("crm-readers")
    user_group_members_repo().add_member(LENDER, group["id"], source="system_seed")
    _grant_tool_to(world, group["id"])
    prober = Prober()
    report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
    assert report.ready, [c.public() for c in report.checks if c.status != "ok"]

    _sql(world, "DELETE FROM user_group_members WHERE user_id = :u AND group_id = :g", u=LENDER, g=group["id"])
    report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
    assert _check(report, "tool_not_readable").status == "red"


def test_an_agent_step_reads_a_lent_connection_with_the_owners_own_access(world):
    from src.repositories import (
        agent_action_policy_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    aid = _crm_workflow(world, lent=True, agent_read=True)
    _grant_tool_to(world, _everyone_id())
    agent_action_policy_repo().replace("wfa-agent", {"t-accounts": {}}, set_by=OWNER)
    group = user_groups_repo().create("crm-users")
    user_group_members_repo().add_member(LENDER, group["id"], source="system_seed")
    resource_grants_repo().create(group["id"], "mcp_source", "src-crm")
    prober = Prober()
    report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
    assert [(c.code, c.path) for c in report.checks if c.status != "ok"] == [
        ("connection_not_granted", "do.review.tools")
    ]

    user_group_members_repo().add_member(OWNER, group["id"], source="system_seed")
    report = readiness(aid, 1, acknowledged=_acks(aid, prober), prober=prober)
    assert report.ready, [c.public() for c in report.checks if c.status != "ok"]


def test_an_agent_edit_marks_the_workflows_that_use_it_stopped_until_they_are_activated_again(world):
    from src.repositories import agents_repo
    from src.workflows.agent_use import agent_changes, stopped_artifacts, workflows_using_agent

    aid = _save(world)
    activation = _activate(aid)
    owner = {"id": OWNER}

    listed = workflows_using_agent(owner, "wfa-agent")
    assert [(w["artifact_id"], w["steps"], w["stopped"]) for w in listed["data"]] == [(aid, ["read", "assess"], False)]
    assert listed["hidden_count"] == 0
    assert agent_changes(activation) == []

    _sql(
        world,
        "INSERT INTO workflow_activations (id, artifact_id, version_number, definition_digest, owner_user_id, "
        "activated_by, authority_epoch, state, pins, execution_snapshot, acknowledgements) "
        "SELECT 'wfa-test-copy', artifact_id, version_number, definition_digest, owner_user_id, activated_by, "
        "authority_epoch, 'test', pins, execution_snapshot, acknowledgements FROM workflow_activations "
        "WHERE id = :id",
        id=activation["id"],
    )
    assert len(workflows_using_agent(owner, "wfa-agent")["data"]) == 1

    assert workflows_using_agent({"id": STRANGER}, "wfa-agent") == {"data": [], "hidden_count": 1}

    agents_repo().update("wfa-agent", system_prompt="Answer in haiku.")
    assert workflows_using_agent(owner, "wfa-agent")["data"][0]["stopped"] is True
    assert [c["step"] for c in agent_changes(activation)] == ["read", "assess"]
    assert stopped_artifacts([aid]) == {aid}
    from app.api.agents_admin import agent_visible_to

    assert agent_visible_to("wfa-agent", owner) and not agent_visible_to("wfa-agent", {"id": STRANGER})
    hidden = agent_changes(activation, lambda agent_id: False)
    assert [(c["step"], c["agent_id"], c["agent_name"]) for c in hidden] == [
        ("read", None, None),
        ("assess", None, None),
    ]

    again = _activate(aid)
    assert stopped_artifacts([aid]) == set()
    assert workflows_using_agent(owner, "wfa-agent")["data"][0]["stopped"] is False
    assert agent_changes(again) == []

    act.deactivate(user_id=OWNER, artifact_id=aid)
    assert workflows_using_agent(owner, "wfa-agent")["data"] == []
