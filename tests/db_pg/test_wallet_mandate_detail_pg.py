from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.db_pg.test_wallet_allowance_mandate_api_pg import (
    API,
    _allow,
    _mandate,
    _month_start,
    _purchase,
    _topup,
    env,
)

__all__ = ["env"]


def test_mandate_detail_with_window(env):
    _allow(env)
    _topup(env, 3_000_000)
    mandate = _mandate(env)
    _purchase(env, mandate["id"], 400_000, "settled", _month_start() - timedelta(days=2))
    _purchase(env, mandate["id"], 300_000, "settled", datetime.now(UTC))
    _purchase(env, mandate["id"], 200_000, "signed", datetime.now(UTC))
    r = env["client"].get(f"{API}/finance/mandates/{mandate['id']}", headers=env["reader"])
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["id"] == mandate["id"]
    assert m["funding_user"] == {"id": "owner1", "name": "Owner", "email": "owner@test.com", "deleted": False}
    assert m["agent"]["id"] == env["agent_id"] and m["agent"]["deleted"] is False
    assert m["task"] == "buy research data"
    assert m["usage_window"]["kind"] == "monthly"
    assert m["usage_window"]["start"].startswith(_month_start().strftime("%Y-%m-01"))
    assert m["usage_window"]["end"] is not None
    assert m["settled_usd"] == "0.3" and m["pending_usd"] == "0.2"
    assert m["mandate_remaining_usd"] == "4.5"
    limits = m["effective_limits"]
    assert limits["merchant_limits_apply"] is True
    assert limits["per_purchase_cap_usd"] == "1"
    assert limits["allowance_remaining_today_usd"] == "1.5"
    assert limits["allowance_frozen"] is False
    assert limits["wallet_available_usd"] is not None
    assert limits["wallet_status"] == "active"
    assert m["status"] == "active" and m["revoked_by"] is None and m["revoked_at"] is None
    assert m["created_at"] and m["expires_at"]
    purchases = env["client"].get(
        f"{API}/finance/purchases", headers=env["reader"], params={"mandate_id": mandate["id"], "limit": 2}
    )
    assert purchases.status_code == 200, purchases.text
    assert len(purchases.json()["purchases"]) == 2 and purchases.json()["next_cursor"]


def test_mandate_detail_lifetime_and_revocation(env):
    _allow(env)
    mandate = _mandate(env, period="none")
    _purchase(env, mandate["id"], 400_000, "settled", _month_start() - timedelta(days=40))
    revoked = env["client"].put(
        f"{API}/finance/mandates/{mandate['id']}/revocation", headers=env["manager"], json={"reason": "over budget"}
    )
    assert revoked.status_code == 200, revoked.text
    m = env["client"].get(f"{API}/finance/mandates/{mandate['id']}", headers=env["manager"]).json()
    assert m["usage_window"] == {"kind": "lifetime", "start": None, "end": None}
    assert m["settled_usd"] == "0.4"
    assert m["status"] == "revoked" and m["mandate_remaining_usd"] is None
    assert m["revoked_by"]["id"] == "manager1" and m["revoked_by"]["name"] == "Manager"
    assert m["revoked_at"] is not None and m["revoke_reason"] == "over budget"


def _ceiling(monkeypatch, value):
    from src.wallet import settings as wallet_settings

    def fake(*keys, default=None):
        return value if keys == ("wallet", "authorization_validity_seconds") else default

    monkeypatch.setattr(wallet_settings, "get_value", fake)


def test_mandate_views_carry_the_900_second_payment_window(env):
    _allow(env)
    mandate = _mandate(env)
    assert mandate["authorization_ceiling_seconds"] == 900
    assert mandate["authorization_ceiling_error"] is None
    detail = env["client"].get(f"{API}/finance/mandates/{mandate['id']}", headers=env["reader"]).json()
    assert detail["authorization_ceiling_seconds"] == 900
    page = env["client"].get(f"{API}/finance/mandates", headers=env["reader"]).json()
    assert [m["authorization_ceiling_seconds"] for m in page["mandates"]] == [900]
    own = env["client"].get(f"{API}/mandates", headers=env["owner"]).json()
    assert [m["authorization_ceiling_seconds"] for m in own] == [900]


def test_mandate_views_show_an_explicit_override_not_the_default(env, monkeypatch):
    _allow(env)
    mandate = _mandate(env)
    _ceiling(monkeypatch, 120)
    detail = env["client"].get(f"{API}/finance/mandates/{mandate['id']}", headers=env["reader"]).json()
    assert detail["authorization_ceiling_seconds"] == 120
    own = env["client"].get(f"{API}/mandates", headers=env["owner"]).json()
    assert own[0]["authorization_ceiling_seconds"] == 120


def test_mandate_views_name_an_invalid_window_instead_of_a_number(env, monkeypatch):
    _allow(env)
    mandate = _mandate(env)
    _ceiling(monkeypatch, 0)
    for body in (
        env["client"].get(f"{API}/finance/mandates/{mandate['id']}", headers=env["reader"]).json(),
        env["client"].get(f"{API}/mandates", headers=env["owner"]).json()[0],
    ):
        assert body["authorization_ceiling_seconds"] is None
        assert "wallet.authorization_validity_seconds" in body["authorization_ceiling_error"]


def test_mandate_detail_404(env):
    r = env["client"].get(f"{API}/finance/mandates/no-such-mandate", headers=env["reader"])
    assert r.status_code == 404
    assert r.json()["detail"] == {"code": "mandate_not_found"}


def test_non_reader_403(env):
    _allow(env)
    mandate = _mandate(env)
    known = env["client"].get(f"{API}/finance/mandates/{mandate['id']}", headers=env["other"])
    unknown = env["client"].get(f"{API}/finance/mandates/no-such-mandate", headers=env["other"])
    assert known.status_code == 403
    assert unknown.status_code == 403
    assert known.json() == unknown.json()
    owner = env["client"].get(f"{API}/finance/mandates/{mandate['id']}", headers=env["owner"])
    assert owner.status_code == 403
