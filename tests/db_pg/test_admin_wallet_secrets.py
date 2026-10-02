from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from eth_account import Account

from app.auth.jwt import create_access_token
from app.secrets_vault import _reset_ephemeral_key_for_tests

BASE = "/api/admin/wallet"
KEY = "0x" + "11" * 32
RPC = "https://rpc.example.test/v1/abc-secret-token"


@pytest.fixture(autouse=True)
def _vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


@pytest.fixture
def api(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    return client, {"Authorization": f"Bearer {token}"}


def _stack_pat(user_id: str, email: str, surface: str = "stack") -> str:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
    )
    return token


def test_put_key_returns_address_never_key(api, caplog):
    client, admin = api
    r = client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    assert r.status_code == 200, r.text
    assert r.json() == {"address": Account.from_key(KEY).address, "network": "base-sepolia"}
    assert KEY[2:] not in r.text
    from src.repositories import system_secrets_repo, wallet_repo

    assert system_secrets_repo().get("wallet/operating_key") == KEY
    assert wallet_repo().get_active_wallet()["address"] == Account.from_key(KEY).address
    assert KEY[2:] not in caplog.text


def test_invalid_key_is_422_without_echo(api):
    client, admin = api
    r = client.put(f"{BASE}/key", headers=admin, json={"private_key": "not-a-key-zzz"})
    assert r.status_code == 422
    assert "not-a-key-zzz" not in r.text


def test_get_secrets_presence_only(api):
    client, admin = api
    empty = client.get(f"{BASE}/secrets", headers=admin).json()
    assert empty == {"key": False, "rpc_url": False, "address": None}
    client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    assert client.put(f"{BASE}/rpc-url", headers=admin, json={"url": RPC}).status_code == 204
    r = client.get(f"{BASE}/secrets", headers=admin)
    assert r.json() == {"key": True, "rpc_url": True, "address": Account.from_key(KEY).address}
    assert KEY[2:] not in r.text
    assert RPC not in r.text


def test_rpc_url_must_be_https(api):
    client, admin = api
    r = client.put(f"{BASE}/rpc-url", headers=admin, json={"url": "http://rpc.example.test"})
    assert r.status_code == 422


def test_non_admin_forbidden(api):
    client, _ = api
    analyst = {"Authorization": f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"}
    assert client.put(f"{BASE}/key", headers=analyst, json={"private_key": KEY}).status_code == 403
    assert client.get(f"{BASE}/secrets", headers=analyst).status_code == 403


def test_admin_pat_forbidden_for_writes(api):
    client, _ = api
    stack = {"Authorization": f"Bearer {_stack_pat('admin1', 'admin@test.com')}"}
    assert client.put(f"{BASE}/key", headers=stack, json={"private_key": KEY}).status_code == 403
    assert client.put(f"{BASE}/rpc-url", headers=stack, json={"url": RPC}).status_code == 403
    assert client.delete(f"{BASE}/key", headers=stack).status_code == 403


def test_full_surface_admin_pat_may_write(api):
    client, _ = api
    full = {"Authorization": f"Bearer {_stack_pat('admin1', 'admin@test.com', 'all')}"}
    assert client.put(f"{BASE}/key", headers=full, json={"private_key": KEY}).status_code == 200


def test_vault_key_missing_is_409(api, monkeypatch):
    client, admin = api
    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    _reset_ephemeral_key_for_tests()
    r = client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    assert r.status_code == 409
    assert "vault_key_not_configured" in r.json()["detail"]
    from src.repositories import wallet_repo

    assert wallet_repo().get_active_wallet() is None


def test_replacing_key_retires_previous_wallet_but_keeps_it_scanned(api, pg_engine):
    client, admin = api
    client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    from src.repositories import wallet_repo

    first = wallet_repo().get_active_wallet()
    mandate = wallet_repo().create_mandate(
        wallet_id=first["id"],
        funding_user_id="u1",
        agent_id="a1",
        session_id=None,
        task="t",
        amount_atomic=5_000_000,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, funding_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic, state)"
                " VALUES ('p1', :w, :m, 'u1', 'a1', 'k', 'GET', 'https://m.example', 'x', 1, 'signed')"
            ),
            {"w": first["id"], "m": mandate["id"]},
        )
    other = "0x" + "22" * 32
    r = client.put(f"{BASE}/key", headers=admin, json={"private_key": other})
    assert r.json()["address"] == Account.from_key(other).address
    active = wallet_repo().get_active_wallet()
    assert active["address"] == Account.from_key(other).address
    with pg_engine.connect() as conn:
        status = conn.execute(sa.text("SELECT status FROM wallets WHERE id = :i"), {"i": first["id"]}).scalar()
    assert status == "retired"
    assert first["id"] in {w["id"] for w in wallet_repo().wallets_to_scan()}


def test_same_key_again_keeps_the_wallet(api):
    client, admin = api
    client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    from src.repositories import wallet_repo

    first = wallet_repo().get_active_wallet()
    client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    assert wallet_repo().get_active_wallet()["id"] == first["id"]


def test_delete_key_retires_wallet_and_clears_vault(api):
    client, admin = api
    client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    assert client.delete(f"{BASE}/key", headers=admin).status_code == 204
    from src.repositories import system_secrets_repo, wallet_repo

    assert wallet_repo().get_active_wallet() is None
    assert system_secrets_repo().get("wallet/operating_key") is None
    assert client.get(f"{BASE}/secrets", headers=admin).json()["key"] is False


def test_writes_audit_with_empty_params(api):
    client, admin = api
    client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    client.put(f"{BASE}/rpc-url", headers=admin, json={"url": RPC})
    client.get(f"{BASE}/secrets", headers=admin)
    client.delete(f"{BASE}/key", headers=admin)
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(limit=200)
    rows = [r for r in entries if str(r.get("action", "")).startswith("wallet.")]
    assert {r["action"] for r in rows} >= {
        "wallet.key.set",
        "wallet.rpc.set",
        "wallet.secrets.read",
        "wallet.key.delete",
    }
    blob = str(rows)
    assert KEY[2:] not in blob
    assert RPC not in blob


def test_duckdb_backend_answers_typed_501(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    r = client.put(f"{BASE}/key", headers={"Authorization": f"Bearer {token}"}, json={"private_key": KEY})
    assert r.status_code == 501
    assert r.json()["error"] == "requires_postgres_backend"


def _network_setting(monkeypatch, value):
    from app.api import admin_wallet_secrets

    def fake(*keys, default=None):
        return value if keys == ("wallet", "network") else default

    monkeypatch.setattr(admin_wallet_secrets, "get_value", fake)


def test_put_key_creates_the_wallet_on_the_configured_network(api, monkeypatch):
    client, admin = api
    _network_setting(monkeypatch, "base")
    r = client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    assert r.status_code == 200, r.text
    assert r.json()["network"] == "base"
    from src.repositories import wallet_repo

    active = wallet_repo().get_active_wallet()
    assert (active["network"], active["chain_id"]) == ("base", 8453)
    assert active["asset"] == "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"


def test_changing_the_network_leaves_the_live_wallet_until_the_next_key_set(api, monkeypatch):
    client, admin = api
    assert client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY}).status_code == 200
    from src.repositories import wallet_repo

    first = wallet_repo().get_active_wallet()
    _network_setting(monkeypatch, "base")
    assert wallet_repo().get_active_wallet()["id"] == first["id"]
    r = client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    assert r.json() == {"address": Account.from_key(KEY).address, "network": "base"}
    second = wallet_repo().get_active_wallet()
    assert second["id"] != first["id"]
    assert second["network"] == "base"


def test_put_key_refuses_an_unknown_configured_network(api, monkeypatch):
    client, admin = api
    _network_setting(monkeypatch, "ethereum")
    r = client.put(f"{BASE}/key", headers=admin, json={"private_key": KEY})
    assert r.status_code == 409
    assert r.json()["detail"].startswith("unsupported_wallet_network")
    from src.repositories import system_secrets_repo, wallet_repo

    assert wallet_repo().get_active_wallet() is None
    assert system_secrets_repo().get("wallet/operating_key") is None
