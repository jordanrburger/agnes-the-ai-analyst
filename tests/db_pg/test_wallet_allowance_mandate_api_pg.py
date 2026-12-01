from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.auth.jwt import create_access_token

API = "/api/v1/wallet"
ADDR = "0x" + "cd" * 20


def _bearer(user_id: str, email: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_id, email)}"}


def _grant(user_id: str, resource_id: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"g-{user_id}", created_by="admin1")
    user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(
        group_id=group["id"], resource_type="wallet", resource_id=resource_id, assigned_by="t"
    )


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
    users_repo().create(id="reader1", email="reader@test.com", name="Reader")
    users_repo().create(id="manager1", email="manager@test.com", name="Manager")
    users_repo().create(id="gone1", email="owner-gone@test.com", name="Owner Gone")
    users_repo().create_service_account(id="svc1", email="owner-svc@test.com", name="Owner Service")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = 'gone1'"))
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid in ("owner1", "other1", "reader1", "manager1"):
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    _grant("reader1", "finance-read")
    _grant("manager1", "default")
    agent = agents_repo().get_or_create_default("owner1")
    wallet = wallet_repo().create_wallet(ADDR, "base-sepolia", "0x036CbD53842c5426634e7929541eC2318f3dCF7e")
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")
    return {
        "client": client,
        "engine": pg_engine,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "owner": _bearer("owner1", "owner@test.com"),
        "other": _bearer("other1", "other@test.com"),
        "reader": _bearer("reader1", "reader@test.com"),
        "manager": _bearer("manager1", "manager@test.com"),
        "agent_id": agent["id"],
        "wallet": wallet,
    }


def _allow(env, user_id="owner1", daily="2", monthly="10", frozen=False, reason=None, headers=None):
    body = {"daily_usd": daily, "monthly_usd": monthly, "frozen": frozen}
    if reason is not None:
        body["frozen_reason"] = reason
    return env["client"].put(f"{API}/allowances/{user_id}", headers=headers or env["manager"], json=body)


def _mandate(env, *, period="monthly", amount="5") -> dict:
    r = env["client"].post(
        f"{API}/mandates",
        headers=env["owner"],
        json={
            "agent_id": env["agent_id"],
            "amount_usd": amount,
            "period": period,
            "task": "buy research data",
            "per_purchase_cap_usd": "1",
            "expires_at": (datetime.now(UTC) + timedelta(days=60)).isoformat(),
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _purchase(env, mandate_id: str, amount: int, state: str, reserved_at: datetime) -> str:
    pid = uuid.uuid4().hex
    with env["engine"].begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, funding_user_id, spent_by_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic, state, reserved_at)"
                " VALUES (:i, :w, :md, 'owner1', 'owner1', :a, :i, 'GET', 'https://m.example/x', 'sha', :amt, :st, :r)"
            ),
            {
                "i": pid,
                "w": env["wallet"]["id"],
                "md": mandate_id,
                "a": env["agent_id"],
                "amt": amount,
                "st": state,
                "r": reserved_at,
            },
        )
    return pid


def _topup(env, amount: int) -> None:
    group = uuid.uuid4().hex
    with env["engine"].begin() as conn:
        for account, value in ((f"wallet:{env['wallet']['id']}", amount), ("funding", -amount)):
            conn.execute(
                sa.text(
                    "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, kind, occurred_at,"
                    " time_basis) VALUES (:i, :g, :acc, :amt, 'topup', :o, 'chain')"
                ),
                {"i": uuid.uuid4().hex, "g": group, "acc": account, "amt": value, "o": datetime.now(UTC)},
            )


def _audit(action: str) -> list[dict]:
    from src.repositories import audit_repo

    return audit_repo().query(action_prefix=action, limit=20)[0]


def _month_start() -> datetime:
    now = datetime.now(UTC)
    return datetime(now.year, now.month, 1, tzinfo=UTC)


def test_allowance_usage_and_refs(env):
    assert _allow(env).status_code == 200
    mandate = _mandate(env)
    _purchase(env, mandate["id"], 300_000, "settled", datetime.now(UTC))
    _purchase(env, mandate["id"], 200_000, "reserved", datetime.now(UTC))
    r = env["client"].get(f"{API}/allowances", headers=env["reader"])
    assert r.status_code == 200, r.text
    [row] = r.json()
    assert row["user"] == {"id": "owner1", "name": "Owner", "email": "owner@test.com", "deleted": False}
    assert row["set_by"]["id"] == "manager1" and row["set_by"]["name"] == "Manager"
    assert row["used_today_usd"] == "0.3" and row["pending_today_usd"] == "0.2"
    assert row["used_month_usd"] == "0.3" and row["pending_month_usd"] == "0.2"
    assert row["period_basis"] == "reservation_date" and row["timezone"] == "UTC"
    assert row["frozen"] is False and row["frozen_by"] is None


def test_freeze_person_requires_reason(env):
    assert _allow(env).status_code == 200
    r = _allow(env, frozen=True)
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "reason_required"
    assert _allow(env, frozen=True, reason="   ").json()["detail"]["code"] == "reason_required"
    r = _allow(env, frozen=True, reason="lost laptop")
    assert r.status_code == 200, r.text
    assert _allow(env, daily="1", frozen=True).status_code == 200


def test_allowance_set_returns_before_after_exposure_and_audits(env):
    first = _allow(env)
    assert first.status_code == 200, first.text
    assert first.json()["before"] is None
    mandate = _mandate(env)
    _purchase(env, mandate["id"], 250_000, "reserved", datetime.now(UTC))
    r = _allow(env, daily="1", frozen=True, reason="suspicious spend")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["before"]["daily_usd"] == "2" and body["before"]["frozen"] is False
    assert body["after"]["daily_usd"] == "1" and body["after"]["frozen"] is True
    assert body["after"]["frozen_reason"] == "suspicious spend"
    assert body["after"]["frozen_by"]["id"] == "manager1"
    assert body["after"]["user"]["email"] == "owner@test.com"
    assert body["exposure"]["scope"] == "user" and body["exposure"]["id"] == "owner1"
    assert body["exposure"]["reserved_usd"] == "0.25" and body["exposure"]["count"] == 1
    assert body["exposure_before"]["scope"] == "user" and body["exposure_before"]["id"] == "owner1"
    assert body["exposure_before"]["reserved_usd"] == "0.25" and body["exposure_before"]["count"] == 1
    assert body["exposure_before"]["as_of"] <= body["exposure"]["as_of"]
    assert body["after_is_current"] is True
    rows = _audit("wallet.allowance.set")
    latest = next(row for row in rows if "suspicious spend" in str(row))
    assert latest["resource"] == "user:owner1"


def test_mandate_list_adds_usage_keys_only_when_asked(env):
    _allow(env)
    _mandate(env)
    r = env["client"].get(f"{API}/mandates", headers=env["owner"])
    assert r.status_code == 200, r.text
    [row] = r.json()
    assert not {"settled_usd", "pending_usd", "remaining_usd"} & row.keys()
    r = env["client"].get(f"{API}/mandates", headers=env["owner"], params={"usage": "true"})
    assert r.status_code == 200, r.text
    [row] = r.json()
    assert {"settled_usd", "pending_usd", "remaining_usd"} <= row.keys()


def test_finance_mandates_monthly_window(env):
    _allow(env)
    mandate = _mandate(env)
    _purchase(env, mandate["id"], 400_000, "settled", _month_start() - timedelta(days=2))
    _purchase(env, mandate["id"], 100_000, "reserved", _month_start() - timedelta(hours=1))
    _purchase(env, mandate["id"], 300_000, "settled", datetime.now(UTC))
    _purchase(env, mandate["id"], 200_000, "signed", datetime.now(UTC))
    r = env["client"].get(f"{API}/finance/mandates", headers=env["reader"])
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["last_page"] is True and page["next_cursor"] is None
    [m] = page["mandates"]
    assert m["usage_window"]["kind"] == "monthly"
    assert m["usage_window"]["start"].startswith(_month_start().strftime("%Y-%m-01"))
    assert m["usage_window"]["end"] is not None
    assert m["settled_usd"] == "0.3" and m["pending_usd"] == "0.3"
    assert m["mandate_remaining_usd"] == "4.4"
    assert m["funding_user"]["name"] == "Owner" and m["agent"]["id"] == env["agent_id"]
    assert m["status"] == "active"
    from src.repositories import wallet_repo

    wallet_repo().create_mandate(
        wallet_id=env["wallet"]["id"],
        funding_user_id="owner1",
        agent_id=env["agent_id"],
        session_id="other-session",
        task="other",
        amount_atomic=1_000_000,
        expires_at=datetime.now(UTC) + timedelta(days=5),
    )
    assert len(env["client"].get(f"{API}/finance/mandates", headers=env["reader"]).json()["mandates"]) == 2
    only = env["client"].get(f"{API}/finance/mandates", headers=env["reader"], params={"mandate_id": mandate["id"]})
    assert [row["id"] for row in only.json()["mandates"]] == [mandate["id"]]


def test_finance_mandates_lifetime_and_paging(env):
    _allow(env, daily="100", monthly="100")
    from src.repositories import wallet_repo

    ids = [
        wallet_repo().create_mandate(
            wallet_id=env["wallet"]["id"],
            funding_user_id="owner1",
            agent_id=env["agent_id"],
            session_id=f"session-{n}",
            task=f"task {n}",
            amount_atomic=1_000_000,
            expires_at=datetime.now(UTC) + timedelta(days=5),
        )["id"]
        for n in range(3)
    ]
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = env["client"].get(f"{API}/finance/mandates", headers=env["reader"], params=params).json()
        seen += [m["id"] for m in page["mandates"]]
        assert all(m["usage_window"] == {"kind": "lifetime", "start": None, "end": None} for m in page["mandates"])
        if page["last_page"]:
            break
        cursor = page["next_cursor"]
    assert sorted(seen) == sorted(ids)
    r = env["client"].get(
        f"{API}/finance/mandates", headers=env["reader"], params={"cursor": cursor or "x", "status": "revoked"}
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "invalid_cursor"


def test_effective_limits_include_merchant_and_wallet_availability(env):
    _allow(env)
    mandate = _mandate(env)
    _purchase(env, mandate["id"], 500_000, "settled", datetime.now(UTC))
    limits = (
        env["client"].get(f"{API}/finance/mandates", headers=env["reader"]).json()["mandates"][0]["effective_limits"]
    )
    assert limits["allowance_remaining_today_usd"] == "1.5"
    assert limits["allowance_remaining_month_usd"] == "9.5"
    assert limits["allowance_frozen"] is False
    assert limits["per_purchase_cap_usd"] == "1"
    assert limits["wallet_max_purchase_usd"] == "5"
    assert limits["merchant_limits_apply"] is True
    assert limits["wallet_available_usd"] is None
    assert limits["wallet_status"] == "active"
    _topup(env, 7_000_000)
    _purchase(env, mandate["id"], 1_000_000, "reserved", datetime.now(UTC))
    limits = (
        env["client"].get(f"{API}/finance/mandates", headers=env["reader"]).json()["mandates"][0]["effective_limits"]
    )
    assert limits["wallet_available_usd"] == "6"


def test_finance_revoke_reason_before_after_exposure(env):
    _allow(env)
    mandate = _mandate(env)
    _purchase(env, mandate["id"], 150_000, "signed", datetime.now(UTC))
    url = f"{API}/finance/mandates/{mandate['id']}/revocation"
    missing = env["client"].put(url, headers=env["manager"], json={"reason": " "})
    assert missing.status_code == 422 and missing.json()["detail"]["code"] == "reason_required"
    r = env["client"].put(url, headers=env["manager"], json={"reason": "agent misbehaved"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["before"]["status"] == "active" and body["before"]["revoked_by"] is None
    assert body["after"]["status"] == "revoked" and body["after"]["revoke_reason"] == "agent misbehaved"
    assert body["after"]["revoked_by"]["id"] == "manager1"
    assert body["exposure"] == {**body["exposure"], "scope": "mandate", "id": mandate["id"], "signed_usd": "0.15"}
    before = body["exposure_before"]
    assert before == {**before, "scope": "mandate", "id": mandate["id"], "signed_usd": "0.15"}
    assert before["as_of"] <= body["exposure"]["as_of"]
    assert body["after_is_current"] is True
    rows = _audit("wallet.mandate.revoke")
    assert any("agent misbehaved" in str(row) and row["resource"] == f"mandate:{mandate['id']}" for row in rows)
    listed = env["client"].get(f"{API}/finance/mandates", headers=env["reader"], params={"status": "revoked"})
    [m] = listed.json()["mandates"]
    assert m["revoked_by"]["name"] == "Manager" and m["revoke_reason"] == "agent misbehaved"
    assert m["mandate_remaining_usd"] is None


def test_owner_delete_revoke_audits_before_after(env):
    _allow(env)
    mandate = _mandate(env)
    r = env["client"].delete(f"{API}/mandates/{mandate['id']}", headers=env["owner"], params={"reason": "done"})
    assert r.status_code == 204
    row = next(row for row in _audit("wallet.mandate.revoke") if row["resource"] == f"mandate:{mandate['id']}")
    text = str(row)
    assert "'before'" in text and "'after'" in text and "done" in text
    again = env["client"].delete(f"{API}/mandates/{mandate['id']}", headers=env["owner"])
    assert again.status_code == 204


def test_revoke_inactive_409(env):
    _allow(env)
    mandate = _mandate(env)
    url = f"{API}/finance/mandates/{mandate['id']}/revocation"
    assert env["client"].put(url, headers=env["manager"], json={"reason": "a"}).status_code == 200
    r = env["client"].put(url, headers=env["manager"], json={"reason": "b"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "mandate_not_active"
    r = env["client"].put(f"{API}/finance/mandates/nope/revocation", headers=env["manager"], json={"reason": "b"})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "mandate_not_found"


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
    return {"Authorization": f"Bearer {token}"}


def test_reader_can_list_cannot_revoke(env):
    _allow(env)
    mandate = _mandate(env)
    c = env["client"]
    for path in ("/allowances", "/finance/mandates", "/finance/funding-users?q=ow"):
        assert c.get(f"{API}{path}", headers=env["reader"]).status_code == 200, path
        assert c.get(f"{API}{path}", headers=env["other"]).status_code == 403, path
    url = f"{API}/finance/mandates/{mandate['id']}/revocation"
    assert c.put(url, headers=env["reader"], json={"reason": "x"}).status_code == 403
    assert _allow(env, headers=env["reader"]).status_code == 403
    assert c.get(f"{API}/people?q=ow", headers=env["reader"]).status_code == 403
    agent = _agent_pat("manager1", "manager@test.com", env["agent_id"])
    assert c.put(url, headers=agent, json={"reason": "x"}).status_code in (401, 403)
    assert c.put(url, headers=env["admin"], json={"reason": "x"}).status_code == 200


def test_people_search_manager_only_includes_self(env):
    r = env["client"].get(f"{API}/people", headers=env["manager"], params={"q": "manager"})
    assert r.status_code == 200, r.text
    assert r.json() == [{"id": "manager1", "name": "Manager", "email": "manager@test.com", "deleted": False}]


def test_funding_user_search_for_reader(env):
    _allow(env)
    r = env["client"].get(f"{API}/finance/funding-users", headers=env["reader"], params={"q": "owner"})
    assert r.status_code == 200, r.text
    assert [p["id"] for p in r.json()] == ["owner1"]
    assert r.json()[0]["deleted"] is False


def test_people_search_short_query_empty(env):
    c = env["client"]
    assert c.get(f"{API}/people", headers=env["manager"], params={"q": "o"}).json() == []
    assert c.get(f"{API}/finance/funding-users", headers=env["reader"], params={"q": " "}).json() == []
    assert c.get(f"{API}/people", headers=env["manager"], params={"q": "ow", "limit": 11}).status_code == 422


def test_people_search_excludes_inactive_and_service(env):
    r = env["client"].get(f"{API}/people", headers=env["manager"], params={"q": "owner", "limit": 10})
    assert [p["id"] for p in r.json()] == ["owner1"]


def test_duckdb_backend_answers_typed_501(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    headers = {"Authorization": f"Bearer {token}"}
    for path in ("/finance/mandates", "/people?q=ad", "/finance/funding-users?q=ad"):
        r = client.get(f"{API}{path}", headers=headers)
        assert r.status_code == 501, path
        assert r.json()["error"] == "requires_postgres_backend"


def _params(action: str) -> list[dict]:
    import json

    return [
        json.loads(r["params"]) if isinstance(r["params"], str) else r["params"]
        for r in _audit(action)
        if r["action"] == action
    ]


def _expired_mandate(env) -> str:
    from src.repositories import wallet_repo

    return wallet_repo().create_mandate(
        wallet_id=env["wallet"]["id"],
        funding_user_id="owner1",
        agent_id=env["agent_id"],
        session_id="session-expired",
        task="old task",
        amount_atomic=1_000_000,
        expires_at=datetime.now(UTC) - timedelta(hours=1),
    )["id"]


def test_revoke_expired_409_with_true_state(env):
    _allow(env)
    mandate_id = _expired_mandate(env)
    r = env["client"].put(
        f"{API}/finance/mandates/{mandate_id}/revocation", headers=env["manager"], json={"reason": "cleanup"}
    )
    assert r.status_code == 409
    assert r.json()["detail"] == {**r.json()["detail"], "code": "mandate_not_active", "status": "expired"}
    from src.repositories import wallet_repo

    assert wallet_repo().get_mandate(mandate_id)["status"] == "active"
    revoked = _mandate(env)
    url = f"{API}/finance/mandates/{revoked['id']}/revocation"
    assert env["client"].put(url, headers=env["manager"], json={"reason": "a"}).status_code == 200
    again = env["client"].put(url, headers=env["manager"], json={"reason": "b"})
    assert again.status_code == 409 and again.json()["detail"]["status"] == "revoked"


def test_expired_mandate_listed_without_remaining(env):
    _allow(env)
    mandate_id = _expired_mandate(env)
    page = env["client"].get(f"{API}/finance/mandates", headers=env["reader"], params={"status": "expired"}).json()
    [m] = page["mandates"]
    assert m["id"] == mandate_id and m["status"] == "expired" and m["mandate_remaining_usd"] is None


def test_manager_cannot_revoke_others_mandate_through_owner_delete(env):
    _allow(env)
    mandate = _mandate(env)
    c = env["client"]
    for headers in (env["manager"], env["admin"]):
        r = c.delete(f"{API}/mandates/{mandate['id']}", headers=headers, params={"reason": "x"})
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "finance_revocation_required"
    from src.repositories import wallet_repo

    assert wallet_repo().get_mandate(mandate["id"])["status"] == "active"


def test_freeze_reason_checked_under_the_lock(env):
    from src.repositories import wallet_repo
    from src.repositories.wallet_pg import FreezeReasonRequired

    repo = wallet_repo()
    repo.upsert_allowance("owner1", 1, 1, False, "manager1")
    with pytest.raises(FreezeReasonRequired):
        repo.upsert_allowance("owner1", 1, 1, True, "manager1", require_freeze_reason=True)
    assert repo.get_allowance("owner1")["frozen"] is False
    repo.upsert_allowance("owner1", 1, 1, True, "manager1", frozen_reason="first", require_freeze_reason=True)
    _, after = repo.upsert_allowance("owner1", 2, 2, True, "manager1", require_freeze_reason=True)
    assert after["frozen_reason"] == "first"


def test_allowance_deleted_user_flag_from_user_row(env):
    _allow(env, user_id="other1")
    with env["engine"].begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'other1'"))
    [row] = env["client"].get(f"{API}/allowances", headers=env["reader"]).json()
    assert row["user"]["id"] == "other1" and row["user"]["deleted"] is True


def test_person_freeze_audit_records_reason_and_states(env):
    _allow(env)
    assert _allow(env, frozen=True, reason="card lost").status_code == 200
    params = next(p for p in _params("wallet.allowance.set") if p["reason"] == "card lost")
    assert params["before"]["frozen"] is False and params["after"]["frozen"] is True
    assert params["after"]["frozen_reason"] == "card lost"


def test_agent_and_chat_credentials_refused_on_controls_and_searches(env):
    from src.repositories import agents_repo

    _allow(env)
    c = env["client"]
    agent = _agent_pat("manager1", "manager@test.com", agents_repo().get_or_create_default("manager1")["id"])
    chat = {
        "Authorization": "Bearer "
        + create_access_token(
            "manager1", "manager@test.com", extra_claims={"scope": "chat", "chat_session_id": "sess-1"}
        )
    }
    for headers in (agent, chat):
        assert _allow(env, headers=headers).status_code in (401, 403)
        assert c.get(f"{API}/people", headers=headers, params={"q": "ow"}).status_code in (401, 403)
    assert c.get(f"{API}/finance/funding-users", headers=agent, params={"q": "ow"}).status_code in (401, 403)


def test_funding_user_search_does_not_leak_the_directory(env):
    _allow(env)
    r = env["client"].get(f"{API}/finance/funding-users", headers=env["reader"], params={"q": "test.com"})
    assert [p["id"] for p in r.json()] == ["owner1"]


def test_invalid_ceiling_setting_is_typed(env, monkeypatch):
    import app.api.wallet_mandates as module

    real = module.get_value

    def fake(section, key, default=None):
        if (section, key) == ("wallet", "max_purchase_usd"):
            return "five dollars"
        return real(section, key, default=default)

    monkeypatch.setattr(module, "get_value", fake)
    _allow(env)
    _mandate(env)
    r = env["client"].get(f"{API}/finance/mandates", headers=env["reader"])
    assert r.status_code == 422
    assert r.json()["detail"] == {"code": "invalid_wallet_setting", "setting": "max_purchase_usd"}
