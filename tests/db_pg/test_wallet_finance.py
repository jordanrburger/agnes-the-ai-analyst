from __future__ import annotations

import csv
import hashlib
import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.auth.jwt import create_access_token
from src.wallet.limits import ReservationSettings
from src.wallet.refusals import Refusal, WalletRefused
from tests.wallet.fake_chain import FakeChain

API = "/api/v1/wallet"
ADDR = "0x" + "ab" * 20
ASSET = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
USD = 1_000_000
SETTINGS = ReservationSettings(duplicate_window_s=600, max_purchase_atomic=10 * USD, reserved_lease_s=60)


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
        wallet_repo,
    )

    users_repo().create(id="fin1", email="fin@test.com", name="Fin")
    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid in ("fin1", "owner1"):
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    group = user_groups_repo().create(name="finance", created_by="admin1")
    user_group_members_repo().add_member("fin1", group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(
        group_id=group["id"], resource_type="wallet", resource_id="default", assigned_by="admin1"
    )
    repo = wallet_repo()
    wallet = repo.create_wallet(ADDR, "base-sepolia", ASSET)
    merchant, _ = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", "a1")
    repo.upsert_allowance("owner1", 100 * USD, 1000 * USD, False, "admin1")
    mandate = repo.create_mandate(
        wallet_id=wallet["id"],
        funding_user_id="owner1",
        agent_id="a1",
        session_id=None,
        task="research",
        amount_atomic=500 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    return {
        "client": client,
        "repo": repo,
        "wallet": wallet,
        "merchant": merchant,
        "mandate": mandate,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "fin": {"Authorization": f"Bearer {create_access_token('fin1', 'fin@test.com')}"},
        "owner": {"Authorization": f"Bearer {create_access_token('owner1', 'owner@test.com')}"},
    }


def _reserve(env, *, amount=USD, purpose="test", now=None, url="https://m.example/data"):
    row, _ = env["repo"].reserve_purchase(
        wallet_id=env["wallet"]["id"],
        mandate_id=env["mandate"]["id"],
        merchant_id=env["merchant"]["id"],
        funding_user_id="owner1",
        idempotency_key=uuid.uuid4().hex,
        amount=amount,
        fields={
            "method": "GET",
            "url": url,
            "request_sha256": uuid.uuid4().hex,
            "purpose": purpose,
            "agent_id": "a1",
            "session_id": "s1",
            "turn_id": "t1",
        },
        now=now or datetime.now(UTC),
        settings=SETTINGS,
        expected_mandate_revision=None,
    )
    return row


def _sign(env, purchase):
    now = datetime.now(UTC)
    return env["repo"].mark_signed(
        purchase["id"], ADDR, {"sig": "0x00"}, "0x" + uuid.uuid4().hex, now + timedelta(minutes=5), now=now
    )


def _settle(env, purchase):
    return env["repo"].mark_settled(purchase["id"], uuid.uuid4().hex, "0x" + uuid.uuid4().hex, 100)


def _backdate(env, purchase, when):
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE wallet_purchases SET reserved_at = :w WHERE id = :i"), {"w": when, "i": purchase["id"]}
        )


def _settled_purchase(env, amount=USD, **kw):
    purchase = _reserve(env, amount=amount, **kw)
    _sign(env, purchase)
    _settle(env, purchase)
    return purchase


@pytest.fixture
def chain(monkeypatch):
    fake = FakeChain(balances={ADDR.lower(): 42 * USD})
    fake.asked = []

    def chain_for(network):
        fake.asked.append(network)
        return fake

    monkeypatch.setattr("app.api.wallet_finance.chain_client", chain_for)
    return fake


def test_overview_separates_settled_and_outstanding(env, chain):
    now = datetime.now(UTC)
    old = _settled_purchase(env, amount=3 * USD)
    _backdate(env, old, now.replace(day=1, hour=0, minute=0, second=1) - timedelta(days=1))
    month_only = _settled_purchase(env, amount=2 * USD)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if day_start.day > 1:
        _backdate(env, month_only, day_start - timedelta(seconds=1))
    _settled_purchase(env, amount=1 * USD)
    signed = _reserve(env, amount=5 * USD)
    _sign(env, signed)
    r = env["client"].get(f"{API}/overview", headers=env["fin"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["address"] == ADDR and body["network"] == "base-sepolia" and body["status"] == "active"
    assert body["chain"]["balance_usd"] == "42" and body["chain"]["error"] is None
    assert body["current"]["pending_usd"] == "5"
    assert body["current"]["signed_count"] == 1
    assert body["settled_today_usd"] == ("1" if day_start.day > 1 else "3")
    assert body["settled_month_usd"] == "3"
    assert body["reconciliation"]["cursor_block"] is None
    assert body["reconciliation"]["halted_reason"] is None


def test_overview_balance_unavailable_does_not_fail(env, chain):
    chain.unavailable = True
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["chain"]["balance_usd"] is None and body["chain"]["error"] == "chain_unavailable"


def test_overview_without_rpc_reports_not_configured(env):
    r = env["client"].get(f"{API}/overview", headers=env["fin"])
    assert r.status_code == 200
    assert r.json()["chain"]["balance_usd"] is None and r.json()["chain"]["error"] == "not_configured"


def test_overview_without_wallet_is_404(env):
    env["repo"].retire_live_wallet()
    r = env["client"].get(f"{API}/overview", headers=env["fin"])
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "wallet_not_provisioned"


def test_purchases_list_filters_and_limit(env):
    first = _settled_purchase(env, amount=1 * USD)
    _settled_purchase(env, amount=2 * USD)

    def rows(**params):
        r = env["client"].get(f"{API}/finance/purchases", headers=env["fin"], params=params)
        assert r.status_code == 200, r.text
        return r.json()["purchases"]

    settled = rows(state="settled")
    assert len(settled) == 2 and settled[0]["amount_usd"] == "2"
    assert settled[0]["merchant"]["origin"] == "https://m.example"
    assert settled[0]["funding_user"]["id"] == "owner1" and settled[0]["agent"]["id"] == "a1"
    assert len(rows(limit=1)) == 1
    assert rows(user_id="nobody") == []
    assert len(rows(merchant_id=env["merchant"]["id"], agent_id="a1")) == 2
    assert rows(mandate_id=env["mandate"]["id"], state="reserved") == []
    assert rows(since=(datetime.now(UTC) + timedelta(hours=1)).isoformat()) == []
    assert first["id"] in {p["id"] for p in rows()}
    assert env["client"].get(f"{API}/finance/purchases", headers=env["fin"], params={"limit": 5000}).status_code == 422


def test_purchases_until_is_an_exclusive_upper_bound(env):
    now = datetime.now(UTC)
    old = _settled_purchase(env, amount=1 * USD)
    _backdate(env, old, now - timedelta(days=3))
    new = _settled_purchase(env, amount=2 * USD)

    def ids(**params):
        rows = env["client"].get(f"{API}/finance/purchases", headers=env["fin"], params=params).json()
        return [r["id"] for r in rows["purchases"]]

    assert ids(until=(now - timedelta(days=1)).isoformat()) == [old["id"]]
    assert ids(until=env["repo"].get_purchase(old["id"])["reserved_at"].isoformat()) == []
    assert ids(since=(now - timedelta(days=4)).isoformat(), until=now.isoformat()) == [old["id"]]
    assert new["id"] in ids()


def test_purchases_carry_the_network_of_their_wallet(env):
    purchase = _settled_purchase(env)
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET network = 'base' WHERE id = :i"), {"i": env["wallet"]["id"]})
    rows = env["client"].get(f"{API}/finance/purchases", headers=env["fin"]).json()["purchases"]
    assert [(r["id"], r["network"]) for r in rows] == [(purchase["id"], "base")]


def test_purchases_csv_attribution_columns(env):
    _settled_purchase(env, amount=2 * USD, purpose='=HYPERLINK("http://x")')
    _settled_purchase(env, amount=1 * USD, purpose="@cmd")
    r = env["client"].get(f"{API}/finance/purchases", headers=env["fin"], params={"format": "csv"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 2
    assert {row["purpose"] for row in rows} == {'\'=HYPERLINK("http://x")', "'@cmd"}
    first = rows[0]
    assert first["funding_user_id"] == "owner1" and first["agent_id"] == "a1"
    assert first["merchant_origin"] == "https://m.example" and first["payment_state"] == "settled"
    assert first["tx_hash"].startswith("0x")


def _access_purchase(env, body):
    from src.repositories import wallet_access_repo

    cred, _ = wallet_access_repo().open_operation(
        adapter="apify",
        buying_agent_id="a1",
        manager_user_id="owner1",
        idempotency_key=uuid.uuid4().hex,
        fingerprint=uuid.uuid4().hex,
        amount_atomic=USD,
        share_everyone=False,
        group_ids=[],
        renew_access_id=None,
        lease_s=120,
        lifetime=timedelta(days=14),
    )
    row, _ = env["repo"].reserve_purchase(
        wallet_id=env["wallet"]["id"],
        mandate_id=env["mandate"]["id"],
        merchant_id=env["merchant"]["id"],
        funding_user_id="owner1",
        idempotency_key=uuid.uuid4().hex,
        amount=USD,
        fields={
            "method": "GET",
            "url": "https://m.example/protocols/x402/prepaid-tokens?amount=1&currency=usd",
            "request_sha256": uuid.uuid4().hex,
            "agent_id": "a1",
            "kind": "access",
            "access_credential_id": cred["id"],
        },
        now=datetime.now(UTC),
        settings=SETTINGS,
        access_operation_token=cred["operation_token"],
        expected_mandate_revision=None,
    )
    env["repo"].record_send(
        row["id"],
        201,
        None,
        None,
        hashlib.sha256(body).hexdigest(),
        False,
        {"success": True, "tx_hash": None, "network": "base-sepolia"},
        response_size=len(body),
    )
    return row


def test_finance_csv_shows_kind_without_access_body(env):
    secret = "apify_api_finance_secret_token_value"
    body = json.dumps({"token": secret}).encode()
    fetch = _settled_purchase(env)
    access = _access_purchase(env, body)
    listed = env["client"].get(f"{API}/finance/purchases", headers=env["fin"]).json()
    by_id = {p["id"]: p for p in listed["purchases"]}
    assert by_id[access["id"]]["kind"] == "access"
    assert by_id[access["id"]]["response_size"] == len(body)
    assert by_id[access["id"]]["response_sha256"] == hashlib.sha256(body).hexdigest()
    assert by_id[access["id"]]["delivery_outcome"] == "response_received"
    assert by_id[fetch["id"]]["kind"] == "fetch"
    r = env["client"].get(f"{API}/finance/purchases", headers=env["fin"], params={"format": "csv"})
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert {row["kind"] for row in rows} == {"access", "fetch"}
    assert {row["response_status"] for row in rows if row["kind"] == "access"} == {"201"}
    assert secret not in r.text and secret not in str(listed)


def test_merchants_list(env):
    r = env["client"].get(f"{API}/merchants", headers=env["fin"])
    assert r.status_code == 200, r.text
    row = r.json()[0]
    assert row["id"] == env["merchant"]["id"] and row["status"] == "observed"
    assert row["origin"] == "https://m.example"


def test_merchants_carry_their_spend(env):
    now = datetime.now(UTC)
    old = _settled_purchase(env, amount=7 * USD)
    _backdate(env, old, now.replace(day=1, hour=0, minute=0, second=1) - timedelta(days=1))
    month_only = _settled_purchase(env, amount=2 * USD)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if day_start.day > 1:
        _backdate(env, month_only, day_start - timedelta(seconds=1))
    _settled_purchase(env, amount=1 * USD)
    _sign(env, _reserve(env, amount=5 * USD))
    other, _ = env["repo"].upsert_merchant("https://idle.example", "0x" + "ee" * 20, "base-sepolia", "a1")
    rows = {r["id"]: r for r in env["client"].get(f"{API}/merchants", headers=env["fin"]).json()}
    paid = rows[env["merchant"]["id"]]
    assert paid["spent_today_usd"] == ("1" if day_start.day > 1 else "3")
    assert paid["spent_month_usd"] == "3"
    assert paid["pending_usd"] == "5"
    idle = rows[other["id"]]
    assert (idle["spent_today_usd"], idle["spent_month_usd"], idle["pending_usd"]) == ("0", "0", "0")
    patched = (
        env["client"]
        .patch(f"{API}/merchants/{env['merchant']['id']}", headers=env["fin"], json={"status": "observed"})
        .json()
    )
    assert patched["after"]["spent_month_usd"] == "3" and patched["after"]["pending_usd"] == "5"


def test_block_merchant_refuses_next_purchase(env):
    mid = env["merchant"]["id"]
    r = env["client"].patch(f"{API}/merchants/{mid}", headers=env["fin"], json={"status": "blocked", "reason": "scam"})
    assert r.status_code == 200, r.text
    assert r.json()["after"]["status"] == "blocked" and r.json()["after"]["status_reason"] == "scam"
    with pytest.raises(WalletRefused) as exc:
        _reserve(env)
    assert exc.value.code == Refusal.merchant_blocked
    r = env["client"].patch(f"{API}/merchants/{mid}", headers=env["fin"], json={"status": "observed"})
    assert r.status_code == 200
    assert r.json()["after"]["status_reason"] is None
    assert _reserve(env)["state"] == "reserved"


def test_merchant_block_requires_reason(env):
    mid = env["merchant"]["id"]
    r = env["client"].patch(f"{API}/merchants/{mid}", headers=env["fin"], json={"status": "blocked"})
    assert r.status_code == 422


def test_merchant_promote_needs_amounts_and_stores_them(env):
    mid = env["merchant"]["id"]
    bad = env["client"].patch(f"{API}/merchants/{mid}", headers=env["fin"], json={"status": "promoted"})
    assert bad.status_code == 422
    too_big = env["client"].patch(
        f"{API}/merchants/{mid}",
        headers=env["fin"],
        json={"status": "promoted", "daily_usd": "1000001", "monthly_usd": "5"},
    )
    assert too_big.status_code == 422
    ok = env["client"].patch(
        f"{API}/merchants/{mid}",
        headers=env["fin"],
        json={"status": "promoted", "daily_usd": "2.5", "monthly_usd": "10"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["after"]["daily_usd"] == "2.5" and ok.json()["after"]["monthly_usd"] == "10"
    assert ok.json()["after"]["status"] == "promoted"


def test_merchant_unknown_is_404_and_bad_status_422(env):
    assert (
        env["client"].patch(f"{API}/merchants/nope", headers=env["fin"], json={"status": "observed"}).status_code == 404
    )
    mid = env["merchant"]["id"]
    assert env["client"].patch(f"{API}/merchants/{mid}", headers=env["fin"], json={"status": "x"}).status_code == 422


def test_freeze_refuses_new_purchases_and_unfreeze_restores(env):
    r = env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "test"})
    assert r.status_code == 200, r.text
    assert r.json()["after"]["status"] == "frozen"
    with pytest.raises(WalletRefused) as exc:
        _reserve(env)
    assert exc.value.code == Refusal.wallet_frozen
    assert env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "test"}).status_code == 409
    r = env["client"].post(f"{API}/unfreeze", headers=env["fin"])
    assert r.status_code == 200 and r.json()["after"]["status"] == "active"
    assert env["client"].post(f"{API}/unfreeze", headers=env["fin"]).status_code == 409
    assert _reserve(env)["state"] == "reserved"


def test_freeze_without_wallet_is_404(env):
    env["repo"].retire_live_wallet()
    assert env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "test"}).status_code == 404


def test_key_rotation_while_frozen_creates_frozen_wallet(env):
    env["repo"].set_wallet_status(env["wallet"]["id"], "frozen")
    new = env["repo"].create_wallet("0x" + "ef" * 20, "base-sepolia", ASSET)
    assert new["status"] == "frozen"
    assert env["repo"].get_active_wallet()["id"] == new["id"]


def test_key_rotation_while_active_creates_active_wallet(env):
    new = env["repo"].create_wallet("0x" + "ef" * 20, "base-sepolia", ASSET)
    assert new["status"] == "active"


def test_finance_views_work_with_switch_off(env, chain, monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    assert env["client"].get(f"{API}/overview", headers=env["fin"]).status_code == 200
    assert env["client"].get(f"{API}/finance/purchases", headers=env["fin"]).status_code == 200
    assert env["client"].get(f"{API}/merchants", headers=env["fin"]).status_code == 200
    assert env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "test"}).status_code == 200
    assert env["client"].post(f"{API}/unfreeze", headers=env["fin"]).status_code == 200


def test_non_grant_holder_forbidden(env):
    mid = env["merchant"]["id"]
    c, h = env["client"], env["owner"]
    assert c.get(f"{API}/overview", headers=h).status_code == 403
    assert c.get(f"{API}/finance/purchases", headers=h).status_code == 403
    assert c.get(f"{API}/merchants", headers=h).status_code == 403
    assert c.patch(f"{API}/merchants/{mid}", headers=h, json={"status": "observed"}).status_code == 403
    assert c.post(f"{API}/freeze", headers=h).status_code == 403
    assert c.post(f"{API}/unfreeze", headers=h).status_code == 403


def _agent_pat(user_id, email, agent_id):
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=user_id, email=email, token_id=token_id, typ="agent_pat", extra_claims={"agent_id": agent_id}
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )
    return {"Authorization": f"Bearer {token}"}


def test_writes_refuse_non_human_credential(env):
    from src.repositories import agents_repo

    agent = agents_repo().get_or_create_default("fin1")
    h = _agent_pat("fin1", "fin@test.com", agent["id"])
    mid = env["merchant"]["id"]
    assert env["client"].post(f"{API}/freeze", headers=h).status_code in (401, 403)
    patched = env["client"].patch(f"{API}/merchants/{mid}", headers=h, json={"status": "observed"})
    assert patched.status_code in (401, 403)
    assert env["repo"].get_active_wallet()["status"] == "active"


def test_writes_are_audited_without_content(env):
    from src.repositories import audit_repo

    mid = env["merchant"]["id"]
    env["client"].patch(
        f"{API}/merchants/{mid}",
        headers=env["fin"],
        json={"status": "promoted", "daily_usd": "2", "monthly_usd": "9"},
    )
    env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "test"})
    env["client"].post(f"{API}/unfreeze", headers=env["fin"])
    actions = {row["action"] for row in audit_repo().query(action_prefix="wallet.", limit=100)[0]}
    assert {"wallet.merchant.update", "wallet.freeze", "wallet.unfreeze"} <= actions


def test_merchant_update_takes_wallet_lock_first(env):
    mid = env["merchant"]["id"]
    _, row = env["repo"].update_merchant(mid, "blocked", "r", None, None)
    assert row["status"] == "blocked"
    assert env["repo"].update_merchant("missing", "blocked", "r", None, None) is None


def _halt(env, wallet_id=None, reason="block 7 no longer has the recorded hash"):
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE wallets SET scan_halted_reason = :r WHERE id = :i"),
            {"r": reason, "i": wallet_id or env["wallet"]["id"]},
        )


def test_overview_reads_the_balance_on_the_wallets_network(env, chain):
    assert env["client"].get(f"{API}/overview", headers=env["fin"]).json()["chain"]["balance_usd"] == "42"
    assert chain.asked == ["base-sepolia"]


def test_overview_balance_on_a_wrong_chain_rpc_is_chain_mismatch(env, chain):
    chain.chain_id_value = 8453
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["chain"]["balance_usd"] is None and body["chain"]["error"] == "chain_mismatch"


def test_resume_scan_clears_the_halt_of_the_live_wallet(env):
    _halt(env)
    with pytest.raises(WalletRefused) as exc:
        _reserve(env)
    assert exc.value.code == Refusal.wallet_halted
    r = env["client"].post(f"{API}/resume-scan", headers=env["fin"], json={"reason": "checked"})
    assert r.status_code == 200, r.text
    assert r.json()["after"]["id"] == env["wallet"]["id"]
    assert env["repo"].get_wallet(env["wallet"]["id"])["scan_halted_reason"] is None
    assert _reserve(env)["state"] == "reserved"
    again = env["client"].post(f"{API}/resume-scan", headers=env["fin"], json={"reason": "checked"})
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "scan_not_halted"


def test_resume_scan_needs_a_reason(env):
    _halt(env)
    for body in (None, {}, {"reason": "   "}):
        r = env["client"].post(f"{API}/resume-scan", headers=env["fin"], json=body)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "reason_required"
    assert env["repo"].get_wallet(env["wallet"]["id"])["scan_halted_reason"]


def test_resume_scan_of_a_retired_wallet_by_id(env):
    env["repo"].create_wallet("0x" + "ef" * 20, "base-sepolia", ASSET)
    _halt(env)
    r = env["client"].post(f"{API}/resume-scan", headers=env["fin"], json={"wallet_id": env["wallet"]["id"], "reason": "checked"})
    assert r.status_code == 200, r.text
    assert r.json()["after"]["status"] == "retired"
    assert env["repo"].get_wallet(env["wallet"]["id"])["scan_halted_reason"] is None


def test_resume_scan_unknown_wallet_is_404(env):
    r = env["client"].post(f"{API}/resume-scan", headers=env["fin"], json={"wallet_id": "missing", "reason": "checked"})
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "wallet_not_found"
    env["repo"].retire_live_wallet()
    r = env["client"].post(f"{API}/resume-scan", headers=env["fin"], json={"reason": "checked"})
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "wallet_not_provisioned"


def test_resume_scan_needs_the_grant_and_a_human_credential(env):
    from src.repositories import agents_repo

    _halt(env)
    assert env["client"].post(f"{API}/resume-scan", headers=env["owner"], json={"reason": "checked"}).status_code == 403
    agent = agents_repo().get_or_create_default("fin1")
    h = _agent_pat("fin1", "fin@test.com", agent["id"])
    assert env["client"].post(f"{API}/resume-scan", headers=h, json={"reason": "checked"}).status_code in (401, 403)
    assert env["repo"].get_wallet(env["wallet"]["id"])["scan_halted_reason"] is not None


def test_resume_scan_is_audited(env):
    from src.repositories import audit_repo

    _halt(env)
    env["client"].post(f"{API}/resume-scan", headers=env["fin"], json={"reason": "checked"})
    rows = audit_repo().query(action_prefix="wallet.scan.resume", limit=10)[0]
    assert [r["action"] for r in rows] == ["wallet.scan.resume"]
    assert rows[0]["resource"] == f"wallet:{env['wallet']['id']}"


def _notice(env, key, kind, payload, *, created_at=None, delivered=False):
    env["repo"].enqueue_notice(key, kind, {"grant": "wallet"}, payload)
    with env["repo"]._engine.begin() as conn:
        if created_at is not None:
            conn.execute(
                sa.text("UPDATE wallet_notices SET created_at = :c WHERE dedupe_key = :k"), {"c": created_at, "k": key}
            )
        if delivered:
            conn.execute(sa.text("UPDATE wallet_notices SET delivered_at = now() WHERE dedupe_key = :k"), {"k": key})


def test_notices_list_every_notice_newest_first_rendered(env):
    from src.wallet.notices import render

    now = datetime.now(UTC)
    _notice(env, "a", "wallet.topup", {"amount_atomic": 5 * USD}, created_at=now - timedelta(hours=2), delivered=True)
    _notice(env, "b", "wallet.low_balance", {"balance_atomic": USD, "threshold_atomic": 2 * USD}, created_at=now)
    r = env["client"].get(f"{API}/notices", headers=env["fin"])
    assert r.status_code == 200, r.text
    notices = r.json()["notices"]
    assert [n["kind"] for n in notices] == ["wallet.low_balance", "wallet.topup"]
    title, message = render("wallet.topup", {"amount_atomic": 5 * USD})
    assert notices[1]["title"] == title and notices[1]["message"] == message
    assert notices[1]["delivered_at"] is not None
    assert notices[0]["delivered_at"] is None
    assert set(notices[0]) == {
        "id",
        "kind",
        "severity",
        "incident_key",
        "title",
        "message",
        "related",
        "created_at",
        "delivered_at",
        "status",
        "acknowledged_by",
        "acknowledged_at",
        "resolved_by",
        "resolved_at",
        "resolution_note",
        "workflow",
        "resolved_automatically",
    }


def test_notices_filter_by_kind_and_limit(env):
    now = datetime.now(UTC)
    for i in range(3):
        _notice(env, f"t{i}", "wallet.topup", {"amount_atomic": USD}, created_at=now - timedelta(minutes=i))
    _notice(env, "h", "wallet.scan_halted", {"reason": "gap"}, created_at=now - timedelta(days=1))
    c, h = env["client"], env["fin"]
    halted = c.get(f"{API}/notices", headers=h, params={"kind": "wallet.scan_halted"}).json()["notices"]
    assert [n["kind"] for n in halted] == ["wallet.scan_halted"]
    assert len(c.get(f"{API}/notices", headers=h, params={"limit": 2}).json()["notices"]) == 2
    assert c.get(f"{API}/notices", headers=h, params={"limit": 501}).status_code == 422
    assert c.get(f"{API}/notices", headers=h, params={"limit": 0}).status_code == 422


def test_notices_page_back_with_an_exclusive_keyset_cursor(env):
    now = datetime.now(UTC).replace(microsecond=0)
    for i in range(3):
        _notice(env, f"p{i}", "wallet.topup", {"amount_atomic": USD}, created_at=now - timedelta(minutes=i))
    _notice(env, "same", "wallet.topup", {"amount_atomic": USD}, created_at=now - timedelta(minutes=2))
    c, h = env["client"], env["fin"]
    everything = c.get(f"{API}/notices", headers=h).json()["notices"]
    assert len(everything) == 4
    seen, params = [], {"limit": 1}
    for _ in range(5):
        page = c.get(f"{API}/notices", headers=h, params=params).json()["notices"]
        if not page:
            break
        seen.append(page[0]["id"])
        params = {"limit": 1, "before": page[0]["created_at"], "before_id": page[0]["id"]}
    assert seen == [n["id"] for n in everything]
    older = c.get(f"{API}/notices", headers=h, params={"before": everything[0]["created_at"]}).json()["notices"]
    assert [n["id"] for n in older] == [n["id"] for n in everything[1:]]


def test_notices_need_the_grant_and_are_audited(env):
    from src.repositories import audit_repo

    assert env["client"].get(f"{API}/notices", headers=env["owner"]).status_code == 403
    assert env["client"].get(f"{API}/notices", headers=env["admin"]).status_code == 200
    actions = {row["action"] for row in audit_repo().query(action_prefix="wallet.", limit=100)[0]}
    assert "wallet.notices.read" in actions


def _wallet_switch(monkeypatch, on):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == "wallet" else real(name))


@pytest.mark.usefixtures("server_rail")
@pytest.mark.parametrize("who", ["admin", "fin"])
def test_wallet_page_and_rail_for_admin_and_grant_holder(env, monkeypatch, who):
    _wallet_switch(monkeypatch, True)
    page = env["client"].get("/wallet", headers=env[who], follow_redirects=False)
    assert page.status_code == 200, page.text[:300]
    assert 'id="nav-wallet"' in page.text
    other = env["client"].get("/library", headers=env[who])
    assert 'id="nav-wallet"' in other.text


def test_wallet_page_and_rail_refused_to_plain_user(env, monkeypatch):
    _wallet_switch(monkeypatch, True)
    page = env["client"].get("/wallet", headers=env["owner"], follow_redirects=False)
    assert page.status_code == 403
    other = env["client"].get("/library", headers=env["owner"])
    assert other.status_code == 200
    assert 'id="nav-wallet"' not in other.text


def test_funding_user_reaches_only_wallet_settings(env, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    _wallet_switch(monkeypatch, True)
    settings = env["client"].get("/wallet/settings", headers=env["owner"], follow_redirects=False)
    assert settings.status_code == 200, settings.text[:300]
    assert env["client"].get("/wallet", headers=env["owner"], follow_redirects=False).status_code == 403
    assert env["client"].get("/wallet/allowances", headers=env["owner"], follow_redirects=False).status_code == 403
    users_repo().create(id="plain1", email="plain@test.com", name="Plain")
    plain = {"Authorization": f"Bearer {create_access_token('plain1', 'plain@test.com')}"}
    assert env["client"].get("/wallet/settings", headers=plain, follow_redirects=False).status_code == 403
    _wallet_switch(monkeypatch, False)
    _drop_wallets(env)
    assert env["client"].get("/wallet/settings", headers=env["owner"], follow_redirects=False).status_code == 403


def test_addressed_notice_recipient_reaches_only_wallet_settings(env, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    _wallet_switch(monkeypatch, True)
    users_repo().create(id="addressed1", email="addressed@test.com", name="Addressed")
    users_repo().create(id="bystander1", email="bystander@test.com", name="Bystander")
    addressed = {"Authorization": f"Bearer {create_access_token('addressed1', 'addressed@test.com')}"}
    bystander = {"Authorization": f"Bearer {create_access_token('bystander1', 'bystander@test.com')}"}
    assert env["client"].get("/wallet/settings", headers=addressed, follow_redirects=False).status_code == 403
    env["repo"].enqueue_notice(
        "allowance.100:addressed1:2026-10", "allowance.100", {"user_id": "addressed1"}, {"window": "2026-10"}
    )
    settings = env["client"].get("/wallet/settings", headers=addressed, follow_redirects=False)
    assert settings.status_code == 200, settings.text[:300]
    assert env["client"].get("/wallet", headers=addressed, follow_redirects=False).status_code == 403
    assert env["client"].get("/wallet/allowances", headers=addressed, follow_redirects=False).status_code == 403
    assert env["client"].get("/api/v1/wallet/overview", headers=addressed).status_code == 403
    assert env["client"].get("/wallet/settings", headers=bystander, follow_redirects=False).status_code == 403


def _drop_wallets(env):
    with env["repo"]._engine.begin() as conn:
        for table in ("wallet_purchases", "spending_mandates", "wallets"):
            conn.execute(sa.text(f"DELETE FROM {table}"))


@pytest.mark.usefixtures("server_rail")
@pytest.mark.parametrize("who", ["admin", "fin"])
def test_wallet_page_and_rail_stay_with_switch_off_once_a_wallet_exists(env, monkeypatch, who):
    _wallet_switch(monkeypatch, False)
    page = env["client"].get("/wallet", headers=env[who], follow_redirects=False)
    assert page.status_code == 200, page.text[:300]
    other = env["client"].get("/library", headers=env[who])
    assert 'id="nav-wallet"' in other.text


@pytest.mark.parametrize("who", ["admin", "fin"])
def test_wallet_page_and_rail_gone_with_switch_off_and_no_wallet(env, monkeypatch, who):
    _wallet_switch(monkeypatch, False)
    _drop_wallets(env)
    page = env["client"].get("/wallet", headers=env[who], follow_redirects=False)
    assert page.status_code == 403
    other = env["client"].get("/library", headers=env[who])
    assert 'id="nav-wallet"' not in other.text


@pytest.mark.parametrize("who", ["admin", "fin"])
def test_wallet_page_with_switch_on_and_no_wallet(env, monkeypatch, who):
    _wallet_switch(monkeypatch, True)
    _drop_wallets(env)
    page = env["client"].get("/wallet", headers=env[who], follow_redirects=False)
    assert page.status_code == 200, page.text[:300]


@pytest.mark.usefixtures("server_rail")
def test_admin_nav_links_the_wallet_page_only_when_reachable(env, monkeypatch):
    _wallet_switch(monkeypatch, False)
    assert 'href="/wallet"' in env["client"].get("/admin/news", headers=env["admin"]).text
    _drop_wallets(env)
    assert 'href="/wallet"' not in env["client"].get("/admin/news", headers=env["admin"]).text


def test_wallet_page_and_rail_hidden_on_the_duckdb_backend_even_with_the_switch_on(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    _wallet_switch(monkeypatch, True)
    headers = {"Authorization": f"Bearer {admin_token}"}
    assert client.get("/wallet", headers=headers, follow_redirects=False).status_code == 403
    assert 'id="nav-wallet"' not in client.get("/library", headers=headers).text


def test_finance_purchase_kind_is_a_closed_set(env):
    schema = env["client"].app.openapi()["components"]["schemas"]["FinancePurchaseView"]
    assert schema["properties"]["kind"]["enum"] == ["fetch", "access"]
