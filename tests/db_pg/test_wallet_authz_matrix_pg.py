from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.auth.jwt import create_access_token
from src.wallet.limits import ReservationSettings
from tests.wallet.fake_chain import FakeChain

API = "/api/v1/wallet"
ADDR = "0x" + "ab" * 20
ASSET = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
USD = 1_000_000

PRINCIPALS = (
    "admin",
    "manager",
    "reader",
    "investigator",
    "plain",
    "agent_pat",
    "restricted_agent",
    "chat",
)
DENIED = frozenset({401, 403})
FINANCE_READERS = frozenset({"admin", "manager", "reader", "investigator", "restricted_agent", "chat"})
HUMAN_MANAGERS = frozenset({"admin", "manager"})
NOTICE_MANAGERS = frozenset({"admin", "manager", "investigator"})
HUMANS = frozenset({"admin", "manager", "reader", "investigator", "plain"})


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _grant(user_id: str, resource_id: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"g-{user_id}", created_by="admin1")
    user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(
        group_id=group["id"], resource_type="wallet", resource_id=resource_id, assigned_by="t"
    )


def _agent_pat(user_id: str, email: str, agent_id: str) -> dict:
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
    return _bearer(token)


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from app.auth.access import mint_agent_session_jwt, mint_session_jwt
    from app.chat.types import Surface
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agents_repo,
        chat_session_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
        wallet_repo,
    )
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    users_repo().create(id="manager1", email="manager@test.com", name="Manager")
    users_repo().create(id="reader1", email="reader@test.com", name="Reader")
    users_repo().create(id="plain1", email="plain@test.com", name="Plain")
    users_repo().create(id="investigator1", email="investigator@test.com", name="Investigator")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid in ("manager1", "reader1", "plain1", "investigator1"):
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    _grant("manager1", "default")
    _grant("reader1", "finance-read")
    _grant("investigator1", "finance-investigate")
    agents_repo().create(
        id="ag_mgr",
        owner_user_id="manager1",
        name="Manager agent",
        slug="manager-agent",
        tables_mode="selected",
    )
    agent_session = chat_session_repo().create_session(
        user_email="manager@test.com", surface=Surface.WEB, agent_id="ag_mgr"
    )
    chat_session = chat_session_repo().create_session(user_email="manager@test.com", surface=Surface.WEB)
    repo = wallet_repo()
    wallet = repo.create_wallet(ADDR, "base-sepolia", ASSET)
    merchant, _ = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", "ag_mgr")
    repo.upsert_allowance("manager1", 100 * USD, 1000 * USD, False, "admin1")
    mandate = repo.create_mandate(
        wallet_id=wallet["id"],
        funding_user_id="manager1",
        agent_id="ag_mgr",
        session_id=None,
        task="research",
        amount_atomic=500 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    purchase, _ = repo.reserve_purchase(
        wallet_id=wallet["id"],
        mandate_id=mandate["id"],
        merchant_id=merchant["id"],
        funding_user_id="manager1",
        idempotency_key=uuid.uuid4().hex,
        amount=USD,
        fields={
            "method": "GET",
            "url": "https://m.example/data",
            "request_sha256": uuid.uuid4().hex,
            "purpose": "matrix",
            "agent_id": "ag_mgr",
            "session_id": "s1",
            "turn_id": "t1",
        },
        now=datetime.now(UTC),
        settings=ReservationSettings(duplicate_window_s=600, max_purchase_atomic=10 * USD, reserved_lease_s=60),
        expected_mandate_revision=None,
    )
    repo.enqueue_notice("matrix", "wallet.low_balance", {"grant": "wallet"}, {"balance_atomic": USD})
    with pg_engine.begin() as conn:
        notice_id = conn.execute(sa.text("SELECT id FROM wallet_notices WHERE dedupe_key = 'matrix'")).scalar_one()
    chain = FakeChain(balances={ADDR.lower(): 42 * USD})
    monkeypatch.setattr("app.api.wallet_finance.chain_client", lambda network: chain)
    headers = {
        "admin": _bearer(admin_token),
        "manager": _bearer(create_access_token("manager1", "manager@test.com")),
        "reader": _bearer(create_access_token("reader1", "reader@test.com")),
        "investigator": _bearer(create_access_token("investigator1", "investigator@test.com")),
        "plain": _bearer(create_access_token("plain1", "plain@test.com")),
        "agent_pat": _agent_pat("manager1", "manager@test.com", "ag_mgr"),
        "restricted_agent": _bearer(mint_agent_session_jwt(agent_session.id)),
        "chat": _bearer(mint_session_jwt("manager@test.com", chat_session.id)),
    }
    return {
        "client": client,
        "engine": pg_engine,
        "headers": headers,
        "ids": {
            "purchase": purchase["id"],
            "mandate": mandate["id"],
            "merchant": merchant["id"],
            "notice": notice_id,
        },
    }


READS = {
    "overview": ("GET", "/overview", {}),
    "purchases": ("GET", "/finance/purchases", {}),
    "purchases_csv": ("GET", "/finance/purchases", {"params": {"format": "csv"}}),
    "purchase_detail": ("GET", "/finance/purchases/{purchase}", {}),
    "reconciliation": ("GET", "/finance/reconciliation", {}),
    "ledger": ("GET", "/finance/ledger", {}),
    "ledger_csv": ("GET", "/finance/ledger", {"params": {"format": "csv"}}),
    "exposure": ("GET", "/finance/exposure", {"params": {"scope": "wallet"}}),
    "finance_mandates": ("GET", "/finance/mandates", {}),
    "funding_users": ("GET", "/finance/funding-users", {"params": {"q": "manager"}}),
    "allowances": ("GET", "/allowances", {}),
    "merchants": ("GET", "/merchants", {}),
    "notices": ("GET", "/notices", {}),
    "notice_detail": ("GET", "/notices/{notice}", {}),
    "trend": ("GET", "/finance/trend", {}),
    "trend_chain": ("GET", "/finance/trend", {"params": {"basis": "chain"}}),
    "top": ("GET", "/finance/top", {"params": {"dimension": "merchant"}}),
    "agents": ("GET", "/finance/agents", {}),
    "mandate_detail": ("GET", "/finance/mandates/{mandate}", {}),
}

CONTROLS = {
    "people": ("GET", "/people", {"params": {"q": "plain"}}, HUMAN_MANAGERS),
    "freeze": ("POST", "/freeze", {"json": {"reason": "matrix"}}, HUMAN_MANAGERS),
    "unfreeze": ("POST", "/unfreeze", {"json": {"reason": "matrix"}}, HUMAN_MANAGERS),
    "resume_scan": ("POST", "/resume-scan", {"json": {"reason": "matrix"}}, HUMAN_MANAGERS),
    "allowance_put": (
        "PUT",
        "/allowances/plain1",
        {"json": {"daily_usd": "1", "monthly_usd": "5", "frozen": False}},
        HUMAN_MANAGERS,
    ),
    "allowance_freeze": (
        "PUT",
        "/allowances/manager1/freeze",
        {"json": {"frozen": True, "reason": "matrix"}},
        HUMAN_MANAGERS,
    ),
    "merchant_patch": (
        "PATCH",
        "/merchants/{merchant}",
        {"json": {"status": "blocked", "reason": "matrix"}},
        HUMAN_MANAGERS,
    ),
    "finance_revocation": (
        "PUT",
        "/finance/mandates/{mandate}/revocation",
        {"json": {"reason": "matrix"}},
        HUMAN_MANAGERS,
    ),
    "notice_acknowledgement": ("PUT", "/notices/{notice}/acknowledgement", {}, NOTICE_MANAGERS),
    "notice_resolution": ("PUT", "/notices/{notice}/resolution", {"json": {"note": "matrix"}}, NOTICE_MANAGERS),
    "notice_settings_read": ("GET", "/notice-settings", {}, HUMANS),
    "notice_settings_put": ("PUT", "/notice-settings", {"json": {"email_mode": "urgent"}}, HUMANS),
    "owner_revocation": (
        "DELETE",
        "/mandates/{mandate}",
        {"params": {"reason": "matrix"}},
        frozenset({"manager"}),
    ),
}


def _call(env, method: str, path: str, kwargs: dict, principal: str):
    url = API + path.format(**env["ids"])
    return env["client"].request(method, url, headers=env["headers"][principal], **kwargs)


@pytest.mark.parametrize("route", sorted(READS))
def test_read_and_export_matrix(env, route):
    method, path, kwargs = READS[route]
    outcome = {p: _call(env, method, path, kwargs, p).status_code for p in PRINCIPALS}
    expected = {p: (200 if p in FINANCE_READERS else "denied") for p in PRINCIPALS}
    actual = {p: ("denied" if code in DENIED else code) for p, code in outcome.items()}
    assert actual == expected


PREPARE = {
    "unfreeze": "UPDATE wallets SET status = 'frozen'",
    "resume_scan": "UPDATE wallets SET scan_halted_reason = 'matrix'",
}


@pytest.mark.parametrize("route", sorted(CONTROLS))
def test_mutation_matrix(env, route):
    method, path, kwargs, allowed = CONTROLS[route]
    if route in PREPARE:
        with env["engine"].begin() as conn:
            conn.execute(sa.text(PREPARE[route]))
    ordered = [p for p in PRINCIPALS if p not in allowed] + [p for p in PRINCIPALS if p in allowed]
    outcome = {p: _call(env, method, path, kwargs, p) for p in ordered}
    for principal in ordered:
        response = outcome[principal]
        if principal in allowed:
            assert response.status_code not in DENIED, (principal, response.text)
            assert response.status_code < 500, (principal, response.text)
        else:
            assert response.status_code in DENIED, (principal, response.status_code, response.text)
    first_allowed = next(p for p in ordered if p in allowed)
    assert outcome[first_allowed].status_code in (200, 204), outcome[first_allowed].text


def test_access_usage_reads_for_finance_readers(env):
    from src.repositories import wallet_access_repo

    cred, _ = wallet_access_repo().open_operation(
        adapter="apify",
        buying_agent_id="ag_other",
        funding_user_id="plain1",
        idempotency_key=uuid.uuid4().hex,
        fingerprint="f",
        amount_atomic=USD,
        share_everyone=False,
        group_ids=[],
        renew_access_id=None,
        lease_s=120,
        lifetime=timedelta(days=14),
    )
    path = f"/access/{cred['access_id']}/usage"
    outcome = {p: _call(env, "GET", path, {}, p).status_code for p in PRINCIPALS if p != "plain"}
    finance = {p for p in outcome if p in HUMAN_MANAGERS | {"reader", "investigator"}}
    assert {p: code for p, code in outcome.items() if p in finance} == dict.fromkeys(finance, 200)
    assert all(code in DENIED | {404} for p, code in outcome.items() if p not in finance)
    assert _call(env, "GET", "/access/nope/usage", {}, "reader").status_code == 404


def test_can_control_matches_what_controls_accept(env):
    flags = {p: _call(env, "GET", "/overview", {}, p).json()["can_control"] for p in FINANCE_READERS}
    assert flags == {p: p in HUMAN_MANAGERS for p in FINANCE_READERS}


def test_can_manage_notices_matches_what_the_notice_routes_accept(env):
    flags = {p: _call(env, "GET", "/overview", {}, p).json()["can_manage_notices"] for p in FINANCE_READERS}
    assert flags == {p: p in NOTICE_MANAGERS and p not in {"restricted_agent", "chat"} for p in FINANCE_READERS}
    listed = {p: _call(env, "GET", "/notices", {}, p).json()["can_manage_notices"] for p in FINANCE_READERS}
    assert listed == flags


def test_investigator_has_no_spending_controls(env):
    assert _call(env, "GET", "/overview", {}, "investigator").json()["can_control"] is False
    for route in ("freeze", "allowance_put", "merchant_patch", "finance_revocation", "resume_scan"):
        method, path, kwargs, _allowed = CONTROLS[route]
        assert _call(env, method, path, kwargs, "investigator").status_code in DENIED, route


def test_investigator_and_reader_become_notice_recipients(env):
    from src.wallet.notices import _grant_holders, notice_eligibility

    holders = _grant_holders()
    assert {"manager1", "reader1", "investigator1"} <= set(holders)
    assert "plain1" not in holders
    assert notice_eligibility("reader1") == "wallet_notices"
    assert notice_eligibility("plain1") == "addressed_only"
