from __future__ import annotations

import asyncio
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
from src.workflows.locks import WORKFLOW_LOCK_CLASS, lock_workflow
from src.workflows.readiness import ProbeResult, readiness
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg
from tests.db_pg.test_workflows_pg import _wait_until_waiting_on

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


@pytest.fixture
def world(state_backend, pg_engine, switch):
    _skip_unless_pg(state_backend)
    from src.artifacts.service import service

    _seed_world()
    return SimpleNamespace(svc=service(), engine=pg_engine)


class Prober:
    def __init__(self, hook=None, delay: float = 0.0):
        self.calls: list[tuple[str, str]] = []
        self.running = 0
        self.peak = 0
        self.hook = hook
        self.delay = delay

    async def __call__(self, source, user_id):
        self.calls.append((source["name"], user_id))
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            if self.hook:
                self.hook()
            if self.delay:
                await asyncio.sleep(self.delay)
            return ProbeResult("ok")
        finally:
            self.running -= 1


def _definition(*, consent: bool = False, usd: float | None = 5, sandbox: bool = False) -> dict:
    raw = parse_definition_text(FIXTURE.read_text(encoding="utf-8"))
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
        readiness_mod, "_sandbox_config", lambda: SimpleNamespace(docker_images={}, docker_egress_mode="open")
    )
    run = readiness_mod._Run("a", datetime.now(UTC))
    readiness_mod._sandbox_checks(run, definition)
    assert {c.code for c in run.checks if c.status == "red"} == {
        "egress_not_enforced",
        "template_unmapped",
        "network_not_enforced",
    }


def test_probes_are_bounded_and_an_unknown_answer_blocks_activation(world, monkeypatch):
    aid = _save(world)
    slow = Prober(delay=0.05)
    monkeypatch.setattr(readiness_mod, "PROBE_CONCURRENCY", 1)
    readiness(aid, 1, prober=slow)
    assert slow.peak == 1 and len(slow.calls) == 2

    from src.repositories import mcp_source_status_repo

    mcp_source_status_repo().record_observation("src-linear", None, datetime.now(UTC), "reachable")
    fresh = Prober()
    readiness(aid, 1, prober=fresh)
    assert [name for name, _ in fresh.calls] == ["Slack"]

    async def hangs(source, user_id):
        await asyncio.sleep(30)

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
    assert authorize_operation(Operation(run["id"], "slack.post_message")).code == "destination_missing"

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

    monkeypatch.setattr("src.workflows.rights.connection_rights", boom)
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


def test_deputy_operations_are_recorded_notified_and_bounded(world):
    from src.repositories import workflow_authority_repo, workflows_repo

    aid = _save(world)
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
        ("post", "/api/workflows/x/activate", {}),
        ("post", "/api/workflows/x/deactivate", {}),
        ("post", "/api/workflows/x/pause", {}),
        ("post", "/api/workflows/x/resume", {}),
        ("get", "/api/workflows/x/consents", None),
        ("post", "/api/workflows/x/consents", {"connection": "c", "operations": ["o"]}),
        ("delete", "/api/workflows/x/consents/y", None),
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
    blocked = c.post(f"{path}/activate", json={}, headers=owner)
    assert (blocked.status_code, blocked.json()["detail"]["error"]) == (422, "not_ready")

    assert c.post(f"{path}/activate", json={}, headers=api.tokens[STRANGER]).status_code == 404
    done = c.post(f"{path}/activate", json={"acknowledged": [pair]}, headers=owner)
    assert done.status_code == 200 and done.json()["state"] == "active", done.text

    until = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    assert c.put(f"{path}/deputies/{DEPUTY}", json={"ends_at": until}, headers=owner).status_code == 200
    assert c.put(f"{path}/deputies/{DEPUTY}", json={"ends_at": until}, headers=api.tokens[DEPUTY]).status_code in (
        403,
        404,
    )
    paused = c.post(f"{path}/pause", headers=api.tokens[DEPUTY])
    assert paused.status_code == 200 and paused.json()["by"] == "deputy"
    assert c.post(f"{path}/activate", json={}, headers=api.tokens[DEPUTY]).status_code in (403, 404)
    seen = c.get(f"{path}/deputies", headers=owner).json()
    assert [e["action"] for e in seen["events"]] == ["pause"]
    assert c.delete(f"{path}/deputies/{DEPUTY}", headers=owner).json() == {"removed": True}
    assert c.post(f"{path}/resume", headers=api.tokens[DEPUTY]).status_code in (403, 404)
    assert c.post(f"{path}/resume", headers=owner).json()["changed"] is True
