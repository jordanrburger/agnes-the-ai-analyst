from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.worker.kinds_workflow_event_deliveries import run_workflow_event_deliveries
from src.repositories.workflow_event_webhooks_pg import (
    EVENT_FINISHED,
    EVENT_STARTED,
    EVENT_WAITING,
    enqueue_run_event_in,
)
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user, _skip_unless_pg
from tests.db_pg.test_workflows_engine_pg import (  # noqa: F401
    OTHER,
    OWNER,
    _artifacts_env,
    _claim_authority_is_not_under_test,
    _root,
    _save,
)

pytestmark = pytest.mark.pg_only

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "workflows" / "linear_watch.yaml"
HOOK_URL = "https://hooks.example.com/in"
PAYLOAD_KEYS = {
    "event_id",
    "sequence",
    "type",
    "occurred_at",
    "workflow_artifact_id",
    "version",
    "run_id",
    "state",
    "trigger_kind",
    "mode",
    "started_at",
    "finished_at",
    "counts",
}

TWO_STEPS = """
workflow: events-demo
goal: "Quarterly people-steps for the ACME account"
trigger: {manual: true}
bindings:
  checker: {person: wf-other}
do:
  - first:
      human: $bindings.checker
      task: "Is the ACME plan fine?"
  - second:
      human: $bindings.checker
      task: "Second ACME question"
"""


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


@pytest.fixture(autouse=True)
def _vault_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


def _arm(artifact_id: str, url: str = HOOK_URL, secret: str = "whsec", owner: str = OWNER) -> dict:
    from app.secrets_vault import encrypt_secret

    return _hooks().set_url(artifact_id, url, encrypt_secret(secret), owner)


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


def _hooks():
    from src.repositories import workflow_event_webhooks_repo

    return workflow_event_webhooks_repo()


def _engine():
    from src.repositories import workflow_engine_repo

    return workflow_engine_repo()


def _world(svc, *, hooked: bool = True) -> tuple[str, str]:
    saved, activation = _save(svc, TWO_STEPS)
    root = _root(activation)
    if hooked:
        _arm(saved["artifact_id"])
    return saved["artifact_id"], root


def _events(root: str) -> list[dict]:
    with _hooks().engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT * FROM workflow_event_outbox WHERE root_run_id = :r ORDER BY sequence"), {"r": root}
        ).mappings()
        return [dict(r) for r in rows]


def _make_due() -> None:
    with _hooks().engine.begin() as conn:
        conn.execute(sa.text("UPDATE workflow_event_outbox SET next_attempt_at = CURRENT_TIMESTAMP - interval '1 s'"))


def _approval(root: str, key: str) -> dict:
    from src.repositories import workflow_approvals_repo, workflow_dispatch_repo, workflow_runs_repo

    run = workflow_runs_repo().get(root)
    invocation, _ = workflow_dispatch_repo().plan_invocation(
        root_run_id=root,
        run_id=root,
        invocation_key=key,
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
        root_run_id=root,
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
    return approval


def test_an_event_exists_exactly_when_the_state_change_committed(svc, switch):
    _, root = _world(svc)
    engine = _engine()
    with pytest.raises(RuntimeError), engine.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_runs SET state = 'running', started_at = CURRENT_TIMESTAMP WHERE id = :r"),
            {"r": root},
        )
        assert enqueue_run_event_in(conn, root, EVENT_STARTED) is not None
        raise RuntimeError("crash before commit")
    assert _events(root) == []
    assert engine.get_run(root)["state"] == "queued"

    assert engine.set_run_state(root, root, ("queued",), "running")
    assert not engine.set_run_state(root, root, ("queued",), "running")
    assert [e["type"] for e in _events(root)] == [EVENT_STARTED]

    assert engine.set_run_state(root, root, ("running",), "succeeded")
    assert [(e["type"], e["sequence"]) for e in _events(root)] == [(EVENT_STARTED, 1), (EVENT_FINISHED, 2)]


def test_a_cancelled_root_run_queues_one_finished_event(svc, switch):
    _, root = _world(svc)
    assert _engine().finalize_cancel(root, fence=None) == [root]
    events = _events(root)
    assert [(e["type"], e["payload"]["state"]) for e in events] == [(EVENT_FINISHED, "cancelled")]


def test_one_waiting_event_per_wait_however_often_the_run_state_flips(svc, switch):
    aid, root = _world(svc)
    engine = _engine()
    engine.set_run_state(root, root, ("queued",), "running")
    first = _approval(root, "route.notify#0")
    _approval(root, "route.notify#0")
    for _ in range(2):
        engine.set_run_state(root, root, ("running",), "waiting_for_approval")
        engine.set_run_state(root, root, ("waiting_for_approval",), "running")
    waiting = [e for e in _events(root) if e["type"] == EVENT_WAITING]
    assert len(waiting) == 1 and waiting[0]["payload"]["counts"]["waiting"] == 1
    assert first["state"] == "pending"

    _approval(root, "route.notify#1")
    waiting = [e for e in _events(root) if e["type"] == EVENT_WAITING]
    assert [e["payload"]["counts"]["waiting"] for e in waiting] == [1, 2]
    assert [e["sequence"] for e in _events(root)] == [1, 2, 3]

    assert _hooks().remove(aid, OWNER)
    _arm(aid)
    _approval(root, "route.notify#2")
    assert [e["sequence"] for e in _events(root)] == [4]


def test_the_payload_is_ids_states_and_counts_and_never_text(svc, switch):
    aid, root = _world(svc)
    engine = _engine()
    engine.set_run_state(root, root, ("queued",), "running")
    engine.set_run_state(root, root, ("running",), "failed", error="Disk full for the ACME customer")
    started, finished = _events(root)
    for event in (started, finished):
        payload = event["payload"]
        assert set(payload) == PAYLOAD_KEYS
        assert set(payload["counts"]) == {"steps_finished", "waiting"}
        assert payload["event_id"] == event["event_id"] and payload["sequence"] == event["sequence"]
        dumped = json.dumps(payload)
        for text in ("ACME", "people-steps", "Disk full"):
            assert text not in dumped
    assert finished["payload"]["state"] == "failed"
    assert finished["payload"]["workflow_artifact_id"] == aid and finished["payload"]["version"] == 1
    assert (finished["payload"]["trigger_kind"], finished["payload"]["mode"]) == ("manual", "live")


def test_no_event_is_queued_and_none_is_sent_while_the_switch_is_off(svc, switch):
    _, root = _world(svc)
    engine = _engine()
    switch["on"] = False
    engine.set_run_state(root, root, ("queued",), "running")
    assert _events(root) == []

    switch["on"] = True
    engine.set_run_state(root, root, ("running",), "succeeded")
    assert len(_events(root)) == 1
    sent: list[str] = []
    switch["on"] = False
    result = run_workflow_event_deliveries({}, post=lambda url, secret, payload: sent.append(url) or 200)
    assert result["status"] == "disabled" and sent == []
    assert _events(root)[0]["state"] == "queued"

    with _hooks().engine.begin() as conn:
        conn.execute(sa.text("UPDATE workflow_event_outbox SET created_at = CURRENT_TIMESTAMP - interval '8 days'"))
    assert run_workflow_event_deliveries({}, post=lambda *a: 200)["discarded"] == 1
    assert _events(root)[0]["state"] == "dropped"

    switch["on"] = True
    with _hooks().engine.begin() as conn:
        conn.execute(sa.text("UPDATE workflow_runs SET mode = 'test' WHERE id = :r"), {"r": root})
        conn.execute(sa.text("DELETE FROM workflow_event_outbox WHERE root_run_id = :r"), {"r": root})
    engine.set_run_state(root, root, ("succeeded",), "failed")
    assert _events(root) == []


def test_a_failed_delivery_is_retried_then_delivered_and_a_new_address_drops_the_queue(svc, switch):
    aid, root = _world(svc)
    _engine().set_run_state(root, root, ("queued",), "running")
    answers = iter([503, 200])
    seen: list[tuple[str, str]] = []

    def post(url: str, secret: str, payload: dict) -> int:
        seen.append((url, secret))
        return next(answers)

    assert run_workflow_event_deliveries({}, post=post)["retry"] == 1
    assert run_workflow_event_deliveries({}, post=post)["delivered"] == 0
    _make_due()
    assert run_workflow_event_deliveries({}, post=post)["delivered"] == 1
    event = _events(root)[0]
    assert event["state"] == "delivered" and event["attempts"] == 2 and seen == [(HOOK_URL, "whsec")] * 2
    hook = _hooks().get(aid)
    assert hook["consecutive_failures"] == 0 and hook["last_success_at"] is not None

    _engine().set_run_state(root, root, ("running",), "succeeded")
    _arm(aid, "https://other.example.com/in", "new")
    assert [e["state"] for e in _events(root)] == ["delivered", "dropped"]
    assert run_workflow_event_deliveries({}, post=post)["delivered"] == 0


def test_eight_failures_give_up_on_the_event_and_switch_the_address_off(svc, switch, monkeypatch):
    monkeypatch.setenv("AGNES_WEBHOOK_MAX_FAILURES", "8")
    aid, root = _world(svc)
    _engine().set_run_state(root, root, ("queued",), "running")

    def refuse(url: str, secret: str, payload: dict) -> int:
        raise ConnectionError("down")

    for _ in range(8):
        _make_due()
        run_workflow_event_deliveries({}, post=refuse)
    event = _events(root)[0]
    assert (event["state"], event["attempts"], event["last_error"]) == ("dead", 8, "request_failed")
    hook = _hooks().get(aid)
    assert hook["enabled"] is False and hook["disabled_at"] is not None and hook["consecutive_failures"] == 8
    assert _hooks().health(aid)["dead"] == 1

    _engine().set_run_state(root, root, ("running",), "succeeded")
    assert len(_events(root)) == 1

    assert _hooks().reenable(aid, OWNER)
    assert _hooks().get(aid)["enabled"] is True


def test_a_private_address_is_refused_when_saved_and_again_when_delivering(svc, switch):
    aid, root = _world(svc, hooked=False)
    _arm(aid, "https://127.0.0.1/hook")
    _engine().set_run_state(root, root, ("queued",), "running")
    result = run_workflow_event_deliveries({})
    assert result["delivered"] == 0 and result["retry"] == 1
    assert _events(root)[0]["last_error"] == "url_refused"


def _create(c, tok) -> str:
    made = c.post("/api/workflows", json={"yaml": FIXTURE.read_text(encoding="utf-8")}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()["artifact_id"]


@pytest.mark.pg_only
def test_the_owner_alone_manages_the_event_address_and_a_private_one_is_refused(
    state_backend, seeded_app_both, switch, monkeypatch
):
    from src.repositories import artifacts_repo

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    editor = _auth(_other_user(state_backend))
    aid = _create(c, owner)
    with artifacts_repo().engine.begin() as conn:
        artifacts_repo().replace_user_grants(
            conn, aid, {"other1": "manage"}, actor_id=artifacts_repo().get(aid)["owner_user_id"]
        )
    path = f"/api/workflows/{aid}/event-webhook"

    refused = c.put(path, json={"url": "https://127.0.0.1/hook"}, headers=owner)
    assert (refused.status_code, refused.json()["detail"]["error"]) == (400, "webhook_url_forbidden")
    assert c.get(path, headers=owner).json()["configured"] is False

    monkeypatch.setattr("app.chat.webhook_delivery.validate_and_resolve", lambda url: "93.184.216.34")
    saved = c.put(path, json={"url": HOOK_URL}, headers=owner)
    assert saved.status_code == 200, saved.text
    secret = saved.json()["secret"]
    shown = c.get(path, headers=owner).json()
    assert shown["configured"] is True and shown["url"] == HOOK_URL and "secret" not in shown

    for method, target, body in (
        ("get", path, None),
        ("put", path, {"url": HOOK_URL}),
        ("post", f"{path}/rotate-secret", None),
        ("post", f"{path}/reenable", None),
        ("delete", path, None),
    ):
        kwargs = {"json": body} if body is not None else {}
        denied = getattr(c, method)(target, headers=editor, **kwargs)
        assert (denied.status_code, denied.json()["detail"]["error"]) == (403, "not_owner"), (method, target)

    rotated = c.post(f"{path}/rotate-secret", headers=owner).json()
    assert rotated["secret"] != secret
    assert c.post(f"{path}/reenable", headers=owner).json()["enabled"] is True
    assert c.delete(path, headers=owner).status_code == 204
    assert c.get(path, headers=owner).json()["configured"] is False


def test_a_claim_is_fenced_by_its_token_and_a_changed_address_cancels_it(svc, switch):
    aid, root = _world(svc)
    _engine().set_run_state(root, root, ("queued",), "running")
    hooks = _hooks()
    stale = hooks.claim_next(60, "token-a")
    assert stale is not None and hooks.claim_next(60, "token-b") is None
    assert not hooks.mark_delivered(stale["id"], "wrong", 200)
    assert _events(root)[0]["state"] == "queued" and _events(root)[0]["attempts"] == 0

    _arm(aid, "https://other.example.com/in")
    assert not hooks.mark_delivered(stale["id"], "token-a", 200)
    assert _events(root)[0]["state"] == "dropped"
    sent: list[str] = []
    run_workflow_event_deliveries({}, post=lambda url, secret, payload: sent.append(url) or 200)
    assert sent == []


def test_a_handover_removes_the_address_and_the_old_owner_can_no_longer_change_it(svc, switch, pg_engine):
    from src.repositories.workflow_event_webhooks_pg import NotWorkflowOwner
    from src.workflows import lifecycle

    aid, root = _world(svc)
    before = _hooks().get(aid)["generation"]
    _engine().set_run_state(root, root, ("queued",), "running")
    with pg_engine.begin() as conn:
        lifecycle.handover_in(conn, aid, OTHER, OWNER)
    assert _hooks().get(aid) is None and _events(root) == []
    with pytest.raises(NotWorkflowOwner):
        _arm(aid)
    _arm(aid, owner=OTHER)
    assert _hooks().get(aid)["generation"] > before


def test_a_rotation_during_an_attempt_still_lets_it_settle_and_a_recreated_address_gets_a_new_generation(svc, switch):
    aid, root = _world(svc)
    _engine().set_run_state(root, root, ("queued",), "running")
    hooks = _hooks()
    from app.secrets_vault import encrypt_secret

    early = hooks.claim_next(120, "early")
    assert hooks.rotate_secret(aid, encrypt_secret("early-rotation"), OWNER)
    assert hooks.begin_attempt(early["id"], "early") is None
    assert _events(root)[0]["attempts"] == 0 and _events(root)[0]["claim_token"] is None
    _make_due()
    first = hooks.get(aid)["generation"]
    event = hooks.claim_next(120, "tok")
    assert event["generation"] == first
    assert hooks.begin_attempt(event["id"], "tok") == 1
    assert hooks.rotate_secret(aid, encrypt_secret("rotated"), OWNER)
    assert hooks.get(aid)["generation"] > first
    assert hooks.mark_delivered(event["id"], "tok", 200, aid, first)
    assert _events(root)[0]["state"] == "delivered"
    assert hooks.get(aid)["consecutive_failures"] == 0

    current = hooks.get(aid)["generation"]
    assert hooks.remove(aid, OWNER)
    assert _arm(aid)["generation"] > current


def test_an_unreadable_secret_leaves_the_event_queued_without_using_an_attempt(svc, switch):
    aid, root = _world(svc)
    _engine().set_run_state(root, root, ("queued",), "running")
    with _hooks().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_event_webhooks SET secret_enc = :junk WHERE workflow_artifact_id = :a"),
            {"junk": b"not a token", "a": aid},
        )
    sent: list[str] = []
    run_workflow_event_deliveries({}, post=lambda url, secret, payload: sent.append(url) or 200)
    event = _events(root)[0]
    assert sent == [] and (event["state"], event["attempts"], event["claim_token"]) == ("queued", 0, None)
    hook = _hooks().get(aid)
    assert hook["consecutive_failures"] == 0 and hook["last_error"] == "secret_unreadable"
