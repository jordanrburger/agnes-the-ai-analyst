from __future__ import annotations

import pytest


@pytest.fixture
def page(seeded_app):
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}

    def get():
        return client.get("/agents", headers=headers)

    return get


def _switch(monkeypatch, on):
    monkeypatch.setattr("app.switches.switch_value", lambda name: on if name == "wallet" else False)


def test_spending_data_absent_when_switch_off(page, monkeypatch):
    _switch(monkeypatch, False)
    resp = page()
    assert resp.status_code == 200
    assert 'id="ag-wallet-data"' not in resp.text


def test_spending_data_present_when_switch_on(page, monkeypatch):
    _switch(monkeypatch, True)
    resp = page()
    assert resp.status_code == 200
    assert 'id="ag-wallet-data"' in resp.text
    assert "js/agents_spending.js" in resp.text


def test_wallet_spending_context_reports_missing_allowance(monkeypatch):
    from app.web import router

    class Usage:
        settled = 0
        outstanding = 0

    class Repo:
        def get_allowance(self, user_id):
            return None

        def usage_for(self, **kw):
            return Usage()

    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    monkeypatch.setattr("src.repositories.wallet_repo", lambda: Repo())
    assert router._wallet_spending("u1") == {"allowance": None, "available": True}


def test_wallet_spending_context_computes_spend(monkeypatch):
    from app.web import router

    class Usage:
        settled = 250000
        outstanding = 50000

    class Repo:
        def get_allowance(self, user_id):
            return {"daily_atomic": 5_000_000, "monthly_atomic": 20_000_000, "frozen": False}

        def usage_for(self, **kw):
            return Usage()

    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    monkeypatch.setattr("src.repositories.wallet_repo", lambda: Repo())
    ctx = router._wallet_spending("u1")
    assert ctx["allowance"]["daily_usd"] == "5"
    assert ctx["allowance"]["spent_today_usd"] == "0.3"
    assert ctx["allowance"]["frozen"] is False


def test_wallet_spending_context_none_when_off(monkeypatch):
    from app.web import router

    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    assert router._wallet_spending("u1") is None
