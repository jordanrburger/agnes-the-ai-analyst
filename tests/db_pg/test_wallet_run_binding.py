from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.auth.jwt import create_access_token

ADDR = "0x" + "ab" * 20
MANDATE = {"amount_usd": "3", "task": "buy one dataset"}


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
        wallet_repo,
    )

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    users_repo().create(id="other1", email="other@test.com", name="Other")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid in ("owner1", "other1"):
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    agents_repo().create(id="ag_wallet", owner_user_id="owner1", name="Buyer", slug="buyer")
    wallet_repo().create_wallet(ADDR, "base-sepolia", "0x036CbD53842c5426634e7929541eC2318f3dCF7e")
    wallet_repo().upsert_allowance("owner1", 2_000_000, 10_000_000, False, "admin1")
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")
    return {
        "client": client,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "owner": {"Authorization": f"Bearer {create_access_token('owner1', 'owner@test.com')}"},
        "agent_id": "ag_wallet",
    }


def _pat(user_id, email, *, surface="all", typ="pat", agent_id=None):
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    extra = {"agent_id": agent_id} if agent_id else None
    token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ=typ, extra_claims=extra)
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        **({"agent_id": agent_id} if agent_id else {"surface": surface}),
    )
    return {"Authorization": f"Bearer {token}"}


def _patch_sync_run(monkeypatch, calls):
    from app.api import agent_runtime

    async def fake_run_one_shot(manager, **kw):
        calls.append(kw)
        return {"chat_id": "chat-x", "answer": "ok", "timed_out": False}

    monkeypatch.setattr(agent_runtime, "run_one_shot", fake_run_one_shot)
    monkeypatch.setattr(agent_runtime, "get_current_chat_manager", lambda: object())


def _post(env, headers, **body):
    return env["client"].post("/api/v1/agents/buyer/responses", headers=headers, json={"input": "go", **body})


class FakeManager:
    def __init__(self, agent_id: str, funding_user_id: str):
        self.agent_id = agent_id
        self.funding_user_id = funding_user_id
        self.sent: list[str] = []
        self.mandate_at_send: list[dict | None] = []
        self.killed: list[str] = []
        self.sessions: list[str] = []

    async def create_session(self, *, user_email, surface, agent_id=None, profile=None, origin=None):
        from src.repositories import chat_session_repo

        session = chat_session_repo().create_session(user_email=user_email, surface=surface, agent_id=agent_id)
        self.sessions.append(session.id)
        return session

    async def attach(self, chat_id, sink, is_primary=True):
        self.sink = sink

    async def send_user_message(self, chat_id, prompt, sender_email=None):
        from src.repositories import wallet_repo

        self.sent.append(prompt)
        self.mandate_at_send.append(
            wallet_repo().find_active_mandate(self.agent_id, chat_id, self.funding_user_id, datetime.now(UTC))
        )
        await self.sink.send_json({"type": "assistant_message", "content": "bought"})
        await self.sink.send_json({"type": "done"})

    async def detach_sink(self, chat_id, sink):
        return None

    async def kill(self, chat_id, *, reason, revoke_preview_tokens=True):
        self.killed.append(chat_id)

    def list_live(self):
        return []


@pytest.fixture
def worker_loop(monkeypatch):
    from app.chat import agent_usage
    from app.worker import kinds

    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    monkeypatch.setattr(agent_usage, "usage_for_session", lambda a, c: {})
    monkeypatch.setattr(kinds, "_flush_usage_accumulator", lambda: None)
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    t.join(timeout=5)


def _use_manager(monkeypatch, loop, manager):
    from app.chat import manager as chat_manager

    monkeypatch.setattr(chat_manager, "get_current_chat_manager", lambda: manager)
    monkeypatch.setattr(chat_manager, "get_current_chat_loop", lambda: loop)


def _enqueued_payload(env, monkeypatch):
    from app.api import agent_runtime

    captured: list[dict] = []
    real = agent_runtime.jobs_repo

    class Capture:
        def enqueue(self, kind, payload, **kw):
            captured.append(payload)
            return real().enqueue(kind, payload, **kw)

        def __getattr__(self, name):
            return getattr(real(), name)

    monkeypatch.setattr(agent_runtime, "jobs_repo", lambda: Capture())
    r = _post(env, env["owner"], background=True, mandate=MANDATE)
    assert r.status_code == 202, r.text
    return captured[0]


def test_responses_mandate_requires_human_session(env, monkeypatch):
    calls: list[dict] = []
    _patch_sync_run(monkeypatch, calls)
    agent_pat = _pat("owner1", "owner@test.com", typ="agent_pat", agent_id=env["agent_id"])
    stack_pat = _pat("owner1", "owner@test.com", surface="stack")

    assert _post(env, agent_pat, mandate=MANDATE).status_code == 403
    assert _post(env, stack_pat, mandate=MANDATE).status_code == 403
    assert calls == []

    assert _post(env, agent_pat).status_code == 200
    assert _post(env, stack_pat).status_code == 200
    assert "mandate" not in calls[0] and "mandate" not in calls[1]

    r = _post(env, env["owner"], mandate=MANDATE)
    assert r.status_code == 200, r.text
    assert calls[-1]["mandate"].amount_usd == "3"
    full_pat = _pat("owner1", "owner@test.com", surface="all")
    assert _post(env, full_pat, mandate=MANDATE).status_code == 200


def test_responses_mandate_needs_wallet_switch(env, monkeypatch):
    calls: list[dict] = []
    _patch_sync_run(monkeypatch, calls)
    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    r = _post(env, env["owner"], mandate=MANDATE)
    assert r.status_code == 404
    assert r.json()["detail"]["kind"] == "wallet_disabled"
    assert calls == []
    assert _post(env, env["owner"]).status_code == 200


def test_sync_mandate_is_validated_before_the_run(env, monkeypatch):
    from src.repositories import wallet_repo

    calls: list[dict] = []
    _patch_sync_run(monkeypatch, calls)
    r = _post(env, env["owner"], mandate={"amount_usd": "abc", "task": "x"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_amount"
    wallet_repo().upsert_allowance("owner1", 1, 1, True, "admin1")
    r = _post(env, env["owner"], mandate=MANDATE)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "allowance_frozen"
    r = _post(env, env["owner"], background=True, mandate=MANDATE)
    assert r.status_code == 403
    assert calls == []


def test_sync_run_binds_mandate_before_first_turn(env, monkeypatch):
    from app.api import agent_runtime
    from src.repositories import wallet_repo

    manager = FakeManager(env["agent_id"], "owner1")
    monkeypatch.setattr(agent_runtime, "get_current_chat_manager", lambda: manager)
    r = _post(env, env["owner"], mandate=MANDATE)
    assert r.status_code == 200, r.text
    assert manager.mandate_at_send[0] is not None
    row = manager.mandate_at_send[0]
    assert row["session_id"] == manager.sessions[0]
    assert row["funding_user_id"] == "owner1" and row["amount_atomic"] == 3_000_000
    assert wallet_repo().list_mandates(funding_user_id="owner1")[0]["id"] == row["id"]


def test_background_run_binds_mandate_before_first_turn(env, monkeypatch, worker_loop):
    from app.worker import kinds
    from src.repositories import wallet_repo

    payload = _enqueued_payload(env, monkeypatch)
    assert wallet_repo().list_mandates(funding_user_id="owner1") == []
    manager = FakeManager(env["agent_id"], "owner1")
    _use_manager(monkeypatch, worker_loop, manager)
    out = kinds._run_agent_response(json.loads(json.dumps(payload)))
    assert out["answer"] == "bought"
    bound = manager.mandate_at_send[0]
    assert bound is not None and bound["session_id"] == out["session_id"]
    expected = datetime.now(UTC) + timedelta(seconds=kinds._agent_response_job_timeout_seconds() + 3600)
    assert abs((bound["expires_at"] - expected).total_seconds()) < 60


def test_job_retry_does_not_duplicate_mandate(env, monkeypatch, worker_loop):
    from app.worker import kinds
    from src.repositories import wallet_repo

    payload = json.loads(json.dumps(_enqueued_payload(env, monkeypatch)))
    manager = FakeManager(env["agent_id"], "owner1")
    _use_manager(monkeypatch, worker_loop, manager)
    kinds._run_agent_response(payload)
    kinds._run_agent_response(payload)
    assert len(wallet_repo().list_mandates(funding_user_id="owner1")) == 1
    assert manager.mandate_at_send[1] is None


def test_background_refusal_fails_job_without_sending(env, monkeypatch, worker_loop):
    from app.worker import kinds
    from src.repositories import wallet_repo

    payload = json.loads(json.dumps(_enqueued_payload(env, monkeypatch)))
    wallet_repo().upsert_allowance("owner1", 1, 1, True, "admin1")
    manager = FakeManager(env["agent_id"], "owner1")
    _use_manager(monkeypatch, worker_loop, manager)
    with pytest.raises(RuntimeError) as exc:
        kinds._run_agent_response(payload)
    text = str(exc.value)
    assert text.startswith(kinds.MANDATE_REFUSED_ERROR_PREFIX)
    assert json.loads(text[len(kinds.MANDATE_REFUSED_ERROR_PREFIX) :])["code"] == "allowance_frozen"
    assert manager.sent == []
    assert manager.killed == manager.sessions


def test_shared_agent_spends_callers_mandate_only(env):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, wallet_repo
    from src.wallet.funding import funding_user_id_for_session

    agent_id = env["agent_id"]
    wallet = wallet_repo().get_active_wallet()
    far = datetime.now(UTC) + timedelta(days=7)
    for uid in ("owner1", "other1"):
        wallet_repo().upsert_allowance(uid, 1_000_000, 5_000_000, False, "admin1")
    a = wallet_repo().create_mandate(
        wallet_id=wallet["id"], funding_user_id="owner1", agent_id=agent_id, task="a", amount_atomic=1, expires_at=far
    )
    b = wallet_repo().create_mandate(
        wallet_id=wallet["id"], funding_user_id="other1", agent_id=agent_id, task="b", amount_atomic=2, expires_at=far
    )
    session_a = chat_session_repo().create_session(user_email="owner@test.com", surface=Surface.API, agent_id=agent_id)
    session_b = chat_session_repo().create_session(user_email="Other@Test.com", surface=Surface.API, agent_id=agent_id)
    now = datetime.now(UTC)
    funder_a = funding_user_id_for_session(session_a.id)
    funder_b = funding_user_id_for_session(session_b.id)
    assert (funder_a, funder_b) == ("owner1", "other1")
    assert wallet_repo().find_active_mandate(agent_id, session_a.id, funder_a, now)["id"] == a["id"]
    assert wallet_repo().find_active_mandate(agent_id, session_b.id, funder_b, now)["id"] == b["id"]


def test_funding_user_for_unknown_session_raises(env):
    from src.wallet.funding import UnknownSession, funding_user_id_for_session

    with pytest.raises(UnknownSession):
        funding_user_id_for_session("nope")


@pytest.mark.parametrize("change", ["deactivated", "deleted"])
def test_funding_user_for_an_inactive_or_deleted_user_raises(env, change):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, users_repo
    from src.wallet.funding import UnknownSession, funding_user_for_session

    session = chat_session_repo().create_session(user_email="other@test.com", surface=Surface.WEB)
    assert funding_user_for_session(session.id)["id"] == "other1"
    if change == "deactivated":
        users_repo().update("other1", active=False)
    else:
        users_repo().delete("other1")
    with pytest.raises(UnknownSession):
        funding_user_for_session(session.id)
