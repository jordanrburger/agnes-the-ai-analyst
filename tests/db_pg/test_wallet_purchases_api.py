from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import sqlalchemy as sa
from eth_account import Account

from app.auth.jwt import create_access_token
from tests.wallet.fake_chain import FakeChain
from tests.wallet.fake_merchant import MERCHANT_ORIGIN, MERCHANT_PAY_TO, FakeMerchant

USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
PAID_TOOLS = ("mcp__agnes-wallet__paid_fetch", "mcp__agnes-wallet__wallet_status")


class NoIntent:
    def __call__(self, *args, **kwargs):
        return None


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
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    user_group_members_repo().add_member("owner1", everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    agents_repo().create(id="ag_buyer", owner_user_id="owner1", name="Buyer", slug="buyer")
    agents_repo().create(id="ag_narrow", owner_user_id="owner1", name="Narrow", slug="narrow", tables_mode="selected")
    account = Account.create()
    wallet = wallet_repo().create_wallet(account.address, "base-sepolia", USDC)
    wallet_repo().upsert_allowance("owner1", 2_000_000, 10_000_000, False, "admin1")
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")
    merchant = FakeMerchant()
    chain = FakeChain()

    def service():
        from src.wallet.service import WalletService
        from src.wallet.signer import OperatingSigner

        return WalletService(
            http_client_factory=merchant.client,
            chain=chain,
            signer=OperatingSigner(account.key.hex()),
            manifest_fetcher=merchant.fetch_manifest,
            intent_check=NoIntent(),
            turn_reader=lambda session_id: None,
        )

    monkeypatch.setattr("app.api.wallet_purchases.wallet_service", service)
    sent: list = []
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: sent.append((user, payload)))
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_email",
        lambda user, subject, text, html_body: True,
    )
    return {
        "client": client,
        "engine": pg_engine,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "merchant": merchant,
        "chain": chain,
        "wallet": wallet,
        "service": service,
    }


def _session(agent_id: str | None = "ag_buyer") -> str:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email="owner@test.com", surface=Surface.API, agent_id=agent_id).id


def _mandate(agent_id: str, session_id: str, amount: str = "1") -> dict:
    from src.repositories import users_repo
    from src.wallet.mandates import MandateSpec, create_mandate_for

    return create_mandate_for(
        users_repo().get_by_id("owner1"),
        MandateSpec(amount_usd=amount, task="buy one dataset"),
        agent_id,
        session_id,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )


def _chat_headers(session_id: str) -> dict:
    token = create_access_token(
        user_id="owner1",
        email="owner@test.com",
        extra_claims={"scope": "chat", "chat_session_id": session_id},
    )
    return {"Authorization": f"Bearer {token}"}


def _sandbox_headers(session_id: str) -> dict:
    from app.api.broker import _mint_identity_jwt

    return {"Authorization": f"Bearer {_mint_identity_jwt(session_id)}"}


def _body(**over) -> dict:
    body = {
        "url": f"{MERCHANT_ORIGIN}/data?n={uuid.uuid4().hex}",
        "method": "GET",
        "headers": {"accept": "application/json"},
        "max_amount_usd": "1",
        "purpose": "buy a dataset",
        "expected_deliverable": "json data",
        "idempotency_key": uuid.uuid4().hex,
    }
    body.update(over)
    return body


def _purchase_rows(env) -> list[dict]:
    with env["engine"].connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sa.text("SELECT * FROM wallet_purchases")).all()]


def _audit(env, action: str) -> list[dict]:
    with env["engine"].connect() as conn:
        rows = conn.execute(sa.text("SELECT * FROM audit_log WHERE action = :a"), {"a": action}).all()
    return [dict(r._mapping) for r in rows]


def test_purchase_route_resolves_spender_and_funding_user(env):
    session_id = _session()
    mandate = _mandate("ag_buyer", session_id)
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body())
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["paid"] is True and out["state"] == "signed" and out["delivered"] is True
    assert out["amount_usd"] == "0.25"
    assert base64.b64decode(out["body_base64"]) == b'{"answer": 42}'
    row = _purchase_rows(env)[0]
    assert row["agent_id"] == "ag_buyer"
    assert row["session_id"] == session_id
    assert row["funding_user_id"] == "owner1"
    assert row["mandate_id"] == mandate["id"]
    audit = _audit(env, "wallet.purchase")
    assert len(audit) == 1
    params = audit[0]["params"] if isinstance(audit[0]["params"], dict) else json.loads(audit[0]["params"])
    assert params["purchase_id"] == row["id"] and params["state"] == "signed"
    assert params["amount_usd"] == "0.25" and params["merchant"] == MERCHANT_ORIGIN
    assert "body" not in json.dumps(params) and "accept" not in json.dumps(params)


def test_quote_returns_terms_without_paying_or_purchase_audit(env):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body(quote_only=True))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["quoted"] is True
    assert out["amount_usd"] == "0.25"
    assert out["pay_to"] == MERCHANT_PAY_TO.lower()
    assert out["network"] == "eip155:84532" and out["asset"] == USDC.lower()
    assert out["merchant"]["origin"] == MERCHANT_ORIGIN and out["resource"]
    assert env["merchant"].paid == []
    assert _purchase_rows(env) == []
    assert _audit(env, "wallet.purchase") == []
    quotes = _audit(env, "wallet.quote")
    assert len(quotes) == 1
    params = quotes[0]["params"] if isinstance(quotes[0]["params"], dict) else json.loads(quotes[0]["params"])
    assert params["amount_usd"] == "0.25" and params["merchant"] == MERCHANT_ORIGIN


@pytest.mark.parametrize("cap", [{"max_amount_usd": "0"}, {"max_amount_usd": ""}, {}])
def test_quote_needs_no_positive_maximum(env, cap):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    body = {k: v for k, v in _body(quote_only=True).items() if k != "max_amount_usd"}
    body.update(cap)
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=body)
    assert r.status_code == 200, r.text
    assert r.json()["quoted"] is True and r.json()["amount_usd"] == "0.25"


@pytest.mark.parametrize("cap", [{"max_amount_usd": "0"}, {}])
def test_paid_call_without_a_positive_maximum_is_invalid(env, cap):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    body = {k: v for k, v in _body().items() if k != "max_amount_usd"}
    body.update(cap)
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=body)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid_request"
    assert env["merchant"].paid == []


def test_agent_principal_spends_its_own_mandate(env):
    session_id = _session("ag_narrow")
    _mandate("ag_narrow", session_id)
    headers = _sandbox_headers(session_id)
    r = env["client"].post("/api/v1/wallet/purchases", headers=headers, json=_body())
    assert r.status_code == 200, r.text
    assert _purchase_rows(env)[0]["agent_id"] == "ag_narrow"
    status = env["client"].get("/api/v1/wallet/status", headers=headers)
    assert status.status_code == 200, status.text
    assert status.json()["remaining_usd"] == "0.75"
    assert status.json()["recent"][0]["state"] == "signed"


def test_plain_session_principal_is_403(env):
    no_agent = _session(agent_id=None)
    for headers in (env["admin"], _chat_headers(no_agent)):
        r = env["client"].post("/api/v1/wallet/purchases", headers=headers, json=_body())
        assert r.status_code == 403, r.text
        assert env["client"].get("/api/v1/wallet/status", headers=headers).status_code == 403
    assert _purchase_rows(env) == []


def test_refusal_is_402_with_code(env):
    session_id = _session()
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body())
    assert r.status_code == 402
    assert r.json()["error"] == "no_active_mandate"
    assert "No budget for your runs. Create your own in Spending or ask the agent owner to share." in str(r.json())
    _mandate("ag_buyer", session_id)
    r = env["client"].post(
        "/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body(max_amount_usd="0.1")
    )
    assert r.status_code == 402
    assert r.json() == {"error": "over_max_amount", "detail": "the merchant asks 0.25 USD"}
    audit = _audit(env, "wallet.purchase")
    params = audit[-1]["params"] if isinstance(audit[-1]["params"], dict) else json.loads(audit[-1]["params"])
    assert params["refusal"] == "over_max_amount"


def test_switch_off_refuses_with_wallet_disabled(env, monkeypatch):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body())
    assert r.status_code == 402
    assert r.json()["error"] == "wallet_disabled"
    assert env["client"].get("/api/v1/wallet/status", headers=_chat_headers(session_id)).status_code == 200


def test_bad_input_and_upstream_failures_are_typed(env, monkeypatch):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    headers = _chat_headers(session_id)
    c = env["client"]
    r = c.post("/api/v1/wallet/purchases", headers=headers, json=_body(url="http://merchant.test/data"))
    assert r.status_code == 422 and r.json()["error"] == "invalid_request"
    r = c.post("/api/v1/wallet/purchases", headers=headers, json=_body(max_amount_usd="abc"))
    assert r.status_code == 422 and r.json()["error"] == "invalid_request"
    r = c.post("/api/v1/wallet/purchases", headers=headers, json=_body(body_base64="!!not base64!!"))
    assert r.status_code == 422 and r.json()["error"] == "invalid_request"

    def unreachable(timeout):
        def boom(request):
            raise httpx.ConnectError("refused")

        return httpx.AsyncClient(transport=httpx.MockTransport(boom))

    monkeypatch.setattr(env["merchant"], "client", unreachable)
    r = c.post("/api/v1/wallet/purchases", headers=headers, json=_body())
    assert r.status_code == 502 and r.json()["error"] == "merchant_unreachable"


@pytest.mark.parametrize(
    "error", [RuntimeError("boom at https://rpc.secret/key"), ValueError("unsupported wallet network: x")]
)
def test_unexpected_service_failure_is_503_without_detail(env, monkeypatch, error):
    session_id = _session()
    _mandate("ag_buyer", session_id)

    class Broken:
        async def purchase(self, spender, req):
            raise error

    monkeypatch.setattr("app.api.wallet_purchases.wallet_service", Broken)
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body())
    assert r.status_code == 503
    assert r.json() == {"error": "purchase_failed"}


def test_invalid_method_and_url_are_422_before_the_service(env, monkeypatch):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    calls: list = []

    class Spy:
        async def purchase(self, spender, req):
            calls.append(req)
            raise AssertionError("service must not run")

    monkeypatch.setattr("app.api.wallet_purchases.wallet_service", Spy)
    headers = _chat_headers(session_id)
    for over in ({"method": "G E T"}, {"url": "https://user:pw@merchant.test/x"}, {"max_amount_usd": "0.0000001"}):
        r = env["client"].post("/api/v1/wallet/purchases", headers=headers, json=_body(**over))
        assert r.status_code == 422 and r.json()["error"] == "invalid_request", over
    assert calls == []


def test_chain_unavailable_is_503_without_detail(env):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    env["chain"].unavailable = True
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body())
    assert r.status_code == 503
    assert r.json() == {"error": "chain_unavailable"}


def test_same_key_after_chain_unavailable_is_402_purchase_released_naming_it(env):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    env["chain"].unavailable = True
    body = _body()
    first = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=body)
    assert first.status_code == 503
    assert first.json() == {"error": "chain_unavailable"}
    env["chain"].unavailable = False
    again = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=body)
    assert again.status_code == 402
    assert again.json() == {
        "error": "purchase_released",
        "detail": "this purchase was released before payment (chain_unavailable); retry with a new idempotency key",
    }
    assert env["merchant"].paid == []


def test_undelivered_purchase_is_signed_but_not_delivered(env):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    env["merchant"].paid_script.extend(["error500", "error500", "error500"])
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body())
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["paid"] is True and out["state"] == "signed"
    assert out["status"] == 500 and out["delivered"] is False


def test_headless_run_can_purchase(env, monkeypatch, tmp_path):
    from app.api import agent_runtime
    from app.chat import runner
    from src.repositories import wallet_repo
    from src.wallet.reconcile import reconcile_once

    app = env["client"].app
    chain = env["chain"]
    reconcile_once(datetime.now(UTC), lambda network: chain)
    hook = tmp_path / "pre_tool_use.py"
    hook.write_text("import json\nprint(json.dumps({'permissionDecision': 'allow'}))\n")

    class SandboxClient(httpx.AsyncClient):
        session_id = ""

        def __init__(self, *args, **kwargs):
            if "transport" not in kwargs:
                kwargs["transport"] = httpx.ASGITransport(app=app)
                kwargs["headers"] = _sandbox_headers(SandboxClient.session_id)
            super().__init__(*args, **kwargs)

    class Manager:
        def __init__(self):
            self.frames: list[dict] = []
            self.tool_results: list[dict] = []

        async def create_session(self, *, user_email, surface, agent_id=None, profile=None, origin=None):
            from src.repositories import chat_session_repo

            return chat_session_repo().create_session(user_email=user_email, surface=surface, agent_id=agent_id)

        async def attach(self, chat_id, sink, is_primary=True):
            self.sink = sink

        async def send_user_message(self, chat_id, prompt, sender_email=None, turn_id=None):
            gate = runner.ApprovalGate(self.frames.append, hook)
            for name in PAID_TOOLS:
                assert await gate.check({"tool_name": name, "tool_input": {}}, "t1", {}) == {}
            SandboxClient.session_id = chat_id
            monkeypatch.setattr(httpx, "AsyncClient", SandboxClient)
            monkeypatch.setenv("AGNES_SERVER", "http://testserver")
            result = await runner._paid_fetch(
                {
                    "url": f"{MERCHANT_ORIGIN}/data",
                    "method": "GET",
                    "max_amount_usd": "1",
                    "purpose": "buy a dataset",
                    "expected_deliverable": "json data",
                }
            )
            self.tool_results.append(result)
            await self.sink.send_json({"type": "assistant_message", "content": "bought"})
            await self.sink.send_json({"type": "done"})

        async def detach_sink(self, chat_id, sink):
            return None

        async def kill(self, chat_id, *, reason, revoke_preview_tokens=True):
            return None

        def list_live(self):
            return []

    manager = Manager()
    monkeypatch.setattr(agent_runtime, "get_current_chat_manager", lambda: manager)
    owner = {"Authorization": f"Bearer {create_access_token('owner1', 'owner@test.com')}"}
    r = env["client"].post(
        "/api/v1/agents/buyer/responses",
        headers=owner,
        json={"input": "buy it", "mandate": {"amount_usd": "1", "task": "buy one dataset"}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["answer"] == "bought"
    assert manager.frames == []
    result = manager.tool_results[0]
    assert result["delivered"] is True and result["state"] == "signed"
    assert result["body"] == '{"answer": 42}'
    assert result["idempotency_key"]

    purchase = wallet_repo().get_purchase(result["purchase_id"])
    assert purchase["state"] == "signed"
    tx = "0x" + "77" * 32
    chain.emit("authorization_used", 5, tx, 0, nonce=purchase["nonce"])
    chain.emit("transfer_out", 5, tx, 1, counterparty=MERCHANT_PAY_TO, amount=purchase["amount_atomic"])
    reconcile_once(datetime.now(UTC), lambda network: chain)
    assert wallet_repo().get_purchase(purchase["id"])["state"] == "settled"


def test_status_route_reports_mandate(env):
    session_id = _session()
    _mandate("ag_buyer", session_id, amount="2")
    r = env["client"].get("/api/v1/wallet/status", headers=_chat_headers(session_id))
    assert r.status_code == 200, r.text
    assert r.json()["remaining_usd"] == "2" and r.json()["task"] == "buy one dataset"
    assert r.json()["authorization_ceiling_seconds"] == 900
    assert r.json()["authorization_ceiling_error"] is None


def test_status_reports_the_payment_window_without_a_mandate(env, monkeypatch):
    from src.wallet import settings as wallet_settings

    session_id = _session()
    r = env["client"].get("/api/v1/wallet/status", headers=_chat_headers(session_id))
    assert r.status_code == 200, r.text
    assert r.json()["mandate_id"] is None
    assert r.json()["authorization_ceiling_seconds"] == 900
    monkeypatch.setattr(wallet_settings, "get_value", lambda *keys, default=None: "abc")
    broken = env["client"].get("/api/v1/wallet/status", headers=_chat_headers(session_id)).json()
    assert broken["authorization_ceiling_seconds"] is None
    assert "wallet.authorization_validity_seconds" in broken["authorization_ceiling_error"]


def _params(row: dict) -> dict:
    return row["params"] if isinstance(row["params"], dict) else json.loads(row["params"])


def test_unpaid_quote_is_audited_as_a_quote(env):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    r = env["client"].post(
        "/api/v1/wallet/purchases",
        headers=_chat_headers(session_id),
        json=_body(url=f"{MERCHANT_ORIGIN}/free", quote_only=True),
    )
    assert r.status_code == 200, r.text
    assert r.json()["paid"] is False
    assert _audit(env, "wallet.purchase") == []
    quotes = _audit(env, "wallet.quote")
    assert len(quotes) == 1
    assert _params(quotes[0])["status"] == 200


@pytest.mark.parametrize("quote_only", [False, True])
@pytest.mark.parametrize(
    "error,status,code",
    [("merchant", 502, "merchant_unreachable"), ("chain", 503, "chain_unavailable")],
)
def test_unreachable_outcomes_are_audited_with_their_code(env, monkeypatch, quote_only, error, status, code):
    from src.wallet.chain import ChainUnavailable
    from src.wallet.service import MerchantUnreachable

    class Failing:
        async def purchase(self, spender, request):
            raise MerchantUnreachable("ConnectError") if error == "merchant" else ChainUnavailable("rpc down")

    monkeypatch.setattr("app.api.wallet_purchases.wallet_service", lambda: Failing())
    session_id = _session()
    r = env["client"].post(
        "/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body(quote_only=quote_only)
    )
    assert r.status_code == status, r.text
    action = "wallet.quote" if quote_only else "wallet.purchase"
    other = "wallet.purchase" if quote_only else "wallet.quote"
    rows = _audit(env, action)
    assert len(rows) == 1
    assert _params(rows[0])["refusal"] == code
    assert _audit(env, other) == []


@pytest.mark.parametrize(("halt", "code"), [("frozen", "wallet_frozen"), ("switch_off", "wallet_disabled")])
def test_halted_wallet_replays_a_signed_purchase_without_resending(env, monkeypatch, halt, code):
    from src.repositories import wallet_repo

    session_id = _session()
    _mandate("ag_buyer", session_id)
    env["merchant"].paid_script.extend(["timeout", "timeout", "timeout"])
    body = _body()
    first = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=body)
    assert first.status_code == 200, first.text
    assert first.json()["state"] == "signed" and first.json()["refusal"] is None
    seen = len(env["merchant"].requests)
    if halt == "frozen":
        wallet_repo().set_wallet_status(env["wallet"]["id"], "frozen")
    else:
        monkeypatch.setattr("app.switches.switch_value", lambda name: False)

    again = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=body)

    assert again.status_code == 200, again.text
    out = again.json()
    assert out["state"] == "signed"
    assert out["response_available"] is False
    assert out["refusal"] == code
    assert len(env["merchant"].requests) == seen


def test_new_merchant_notice_names_the_origin_payee_and_first_agent(env, monkeypatch):
    from src.repositories import wallet_repo
    from src.wallet.notices import deliver_pending, render_notice

    session_id = _session()
    _mandate("ag_buyer", session_id)
    r = env["client"].post("/api/v1/wallet/purchases", headers=_chat_headers(session_id), json=_body())
    assert r.status_code == 200, r.text
    sent: list = []
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: sent.append(payload))

    deliver_pending(wallet_repo())

    new = [p for p in sent if p["kind"] == "merchant.new"]
    assert new
    assert MERCHANT_ORIGIN in new[0]["title"]
    assert new[0]["message"].startswith("New Merchant paid")
    assert "Buyer" in new[0]["message"]
    notice = next(n for n in wallet_repo().list_notices() if n["kind"] == "merchant.new")
    _, full = render_notice(notice["kind"], notice["payload"])
    assert MERCHANT_ORIGIN in full
    assert MERCHANT_PAY_TO.lower() in full.lower()


def _kai_mcp_headers(session_id: str) -> dict:
    from app.api.kai import _mint_mcp_access_token

    return {"Authorization": f"Bearer {_mint_mcp_access_token(session_id)}"}


@pytest.mark.parametrize("agent_id", ["ag_buyer", "ag_narrow"])
def test_kai_mcp_credential_spends_the_session_agents_mandate(env, agent_id):
    session_id = _session(agent_id)
    _mandate(agent_id, session_id)
    headers = _kai_mcp_headers(session_id)
    r = env["client"].post("/api/v1/wallet/purchases", headers=headers, json=_body())
    assert r.status_code == 200, r.text
    row = _purchase_rows(env)[0]
    assert row["agent_id"] == agent_id
    assert row["session_id"] == session_id
    assert row["funding_user_id"] == "owner1"
    status = env["client"].get("/api/v1/wallet/status", headers=headers)
    assert status.status_code == 200, status.text
    assert status.json()["remaining_usd"] == "0.75"


def test_mcp_connector_token_without_a_chat_session_is_403(env):
    session_id = _session()
    _mandate("ag_buyer", session_id)
    token = create_access_token(user_id="owner1", email="owner@test.com", extra_claims={"scope": "mcp-oauth"})
    r = env["client"].post("/api/v1/wallet/purchases", headers={"Authorization": f"Bearer {token}"}, json=_body())
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "wallet_requires_agent"
    assert _purchase_rows(env) == []


def test_mcp_token_naming_another_users_session_is_403(env):
    from src.repositories import users_repo

    users_repo().create(id="other1", email="other@test.com", name="Other")
    session_id = _session()
    _mandate("ag_buyer", session_id)
    token = create_access_token(
        user_id="other1",
        email="other@test.com",
        extra_claims={"scope": "mcp-oauth", "chat_session_id": session_id},
    )
    headers = {"Authorization": f"Bearer {token}"}
    r = env["client"].post("/api/v1/wallet/purchases", headers=headers, json=_body())
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "wallet_requires_agent"
    assert env["client"].get("/api/v1/wallet/status", headers=headers).status_code == 403
    assert _purchase_rows(env) == []


def test_mcp_token_on_a_session_without_agent_is_403(env):
    session_id = _session(agent_id=None)
    r = env["client"].post("/api/v1/wallet/purchases", headers=_kai_mcp_headers(session_id), json=_body())
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "wallet_requires_agent"


def test_mcp_token_on_a_co_session_is_refused(env):
    import sqlalchemy as sa

    from src.repositories import chat_session_repo

    session_id = _session()
    _mandate("ag_buyer", session_id)
    headers = _kai_mcp_headers(session_id)
    with chat_session_repo()._engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET is_co_session = TRUE WHERE id = :id"), {"id": session_id})
    r = env["client"].post("/api/v1/wallet/purchases", headers=headers, json=_body())
    assert r.status_code == 401
    assert _purchase_rows(env) == []


def test_human_pat_is_403(env):
    import hashlib

    from src.repositories import access_token_repo

    session_id = _session()
    _mandate("ag_buyer", session_id)
    token_id = str(uuid.uuid4())
    token = create_access_token(user_id="owner1", email="owner@test.com", token_id=token_id, typ="pat", omit_exp=True)
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
    )
    r = env["client"].post("/api/v1/wallet/purchases", headers={"Authorization": f"Bearer {token}"}, json=_body())
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "wallet_requires_agent"


class _ToolHttpx:
    def __init__(self, app):
        self._app = app

    def AsyncClient(self, *args, **kwargs):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self._app), base_url="http://t")

    def __getattr__(self, name):
        return getattr(httpx, name)


@pytest.mark.parametrize("agent_id", ["ag_buyer", "ag_narrow"])
def test_kai_foundation_wallet_tools_buy_under_the_kai_credential(env, monkeypatch, agent_id):
    import asyncio

    import app.api.mcp_http as mcp_mod

    monkeypatch.setattr("app.api.mcp.foundation_tools.httpx", _ToolHttpx(env["client"].app))
    session_id = _session(agent_id)
    _mandate(agent_id, session_id)
    token = _kai_mcp_headers(session_id)["Authorization"].removeprefix("Bearer ")

    def call(name, **kwargs):
        reset = mcp_mod._current_token.set(token)
        try:
            return asyncio.run(getattr(mcp_mod, name)(**kwargs))
        finally:
            mcp_mod._current_token.reset(reset)

    body = _body()
    quote = call(
        "wallet_paid_fetch",
        url=body["url"],
        max_amount_usd="1",
        purpose="buy a dataset",
        expected_deliverable="json data",
        quote_only=True,
    )
    assert quote["quoted"] is True and quote["paid"] is False and quote["amount_usd"] == "0.25"
    bought = call(
        "wallet_paid_fetch",
        url=body["url"],
        max_amount_usd="1",
        purpose="buy a dataset",
        expected_deliverable="json data",
    )
    assert bought["paid"] is True and bought["delivered"] is True
    assert bought["body"] == '{"answer": 42}'
    assert bought["idempotency_key"]
    again = call(
        "wallet_paid_fetch",
        url=body["url"],
        max_amount_usd="1",
        purpose="buy a dataset",
        expected_deliverable="json data",
        idempotency_key=bought["idempotency_key"],
    )
    assert again["purchase_id"] == bought["purchase_id"]
    assert len(_purchase_rows(env)) == 1
    status = call("wallet_status")
    assert status["remaining_usd"] == "0.75"
    refused = call(
        "wallet_paid_fetch",
        url=f"{MERCHANT_ORIGIN}/data?n=x",
        max_amount_usd="0.1",
        purpose="buy a dataset",
        expected_deliverable="json data",
    )
    assert refused["error"] == "over_max_amount" and refused["idempotency_key"]
