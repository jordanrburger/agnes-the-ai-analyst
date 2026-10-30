from __future__ import annotations

import pytest


def _switch(monkeypatch, on):
    monkeypatch.setattr("app.switches.switch_value", lambda name: on if name == "wallet" else False)


def test_the_page_context_carries_the_wallet_spend_only_when_the_wallet_is_on(seeded_app, monkeypatch):
    class Usage:
        settled = 250000
        outstanding = 50000

    class Repo:
        def get_allowance(self, user_id):
            return {"daily_atomic": 5_000_000, "monthly_atomic": 20_000_000, "frozen": False}

        def usage_for(self, **kw):
            return Usage()

    def context():
        resp = seeded_app["client"].get(
            "/api/v1/agent-builder/page-context",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["wallet"]

    monkeypatch.setattr("src.repositories.wallet_repo", lambda: Repo())
    _switch(monkeypatch, False)
    assert context() is None
    _switch(monkeypatch, True)
    wallet = context()
    assert wallet["available"] is True
    assert wallet["allowance"]["daily_usd"] == "5"
    assert wallet["allowance"]["spent_today_usd"] == "0.3"
    assert wallet["allowance"]["frozen"] is False


_WALLET_MUTATIONS = [
    ("post", "/api/v1/agents/some-agent/tokens"),
    ("post", "/api/v1/wallet/mandates"),
    ("delete", "/api/v1/wallet/mandates/some-mandate"),
    ("patch", "/api/v1/wallet/mandates/some-mandate"),
    ("post", "/api/v1/wallet/access"),
    ("put", "/api/v1/wallet/access/some-access/sharing"),
    ("post", "/api/v1/wallet/access/tools/apify_search_actors/call"),
]


@pytest.mark.parametrize("method,path", _WALLET_MUTATIONS)
def test_cookie_session_cross_site_wallet_mutation_is_refused(seeded_app, method, path):
    client = seeded_app["client"]
    client.cookies.set("access_token", seeded_app["analyst_token"])
    try:
        refused = client.request(method, path, headers={"Sec-Fetch-Site": "cross-site"}, json={})
        same_origin = client.request(method, path, headers={"Sec-Fetch-Site": "same-origin"}, json={})
    finally:
        client.cookies.clear()
    assert refused.status_code == 403
    assert same_origin.status_code != 403 or same_origin.json() != refused.json()
