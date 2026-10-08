from __future__ import annotations

import json
import shutil
import subprocess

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


def test_connection_picker_offers_usable_purchased_access(page, monkeypatch):
    _switch(monkeypatch, False)
    resp = page()
    assert resp.status_code == 200
    assert "fetch('/api/v1/wallet/access?limit=200&offset=' + offset" in resp.text
    assert "'Purchased access: ' + a.adapter + ' (expires '" in resp.text
    assert "a.status === 'active'" in resp.text
    assert "id: a.mcp_source_id" in resp.text
    assert "(a.mutating_tools || []).indexOf(n) >= 0" in resp.text
    assert "Spends prepaid credit" in resp.text
    assert "use up the access’s prepaid credit" in resp.text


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


_PICKER_HARNESS = """
const pages = %s;
const urls = [];
global.fetch = (url) => {
  urls.push(url);
  const offset = Number(new URL(url, 'http://x').searchParams.get('offset'));
  const page = pages[String(offset)] || pages.loop;
  return Promise.resolve({ ok: true, json: () => Promise.resolve(page) });
};
%s
loadPurchasedAccess().then((out) => console.log(JSON.stringify({ urls, ids: out.map((c) => c.id) })));
"""


def _active(i):
    return {"mcp_source_id": f"s{i}", "adapter": "apify", "status": "active", "expires_at": None, "tools": []}


def _run_picker(page, monkeypatch, pages):
    _switch(monkeypatch, False)
    text = page().text
    start = text.index("function loadPurchasedAccess()")
    end = text.index("function loadMarketplace()")
    script = _PICKER_HARNESS % (json.dumps(pages), text[start:end])
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_connection_picker_reads_every_page_of_purchased_access(page, monkeypatch):
    pages = {
        "0": {"accesses": [_active(1), {**_active(9), "status": "expired"}], "next_offset": 200},
        "200": {"accesses": [_active(2)], "next_offset": 400},
        "400": {"accesses": [_active(3)], "next_offset": None},
    }
    out = _run_picker(page, monkeypatch, pages)
    assert out["ids"] == ["s1", "s2", "s3"]
    assert out["urls"] == [f"/api/v1/wallet/access?limit=200&offset={n}" for n in (0, 200, 400)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_connection_picker_paging_is_bounded(page, monkeypatch):
    out = _run_picker(
        page, monkeypatch, {"loop": {"accesses": [], "next_offset": 1}, "0": {"accesses": [], "next_offset": 1}}
    )
    assert len(out["urls"]) == 25


def test_shared_agent_spending_is_rendered_without_the_owner_only_sections(page, monkeypatch):
    _switch(monkeypatch, True)
    html = page().text
    assert "sharedSpendingHtml" in html
    assert "cardOf(a).ownership.kind === 'shared'" in html
