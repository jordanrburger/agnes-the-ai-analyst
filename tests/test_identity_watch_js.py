from __future__ import annotations

from tests._identity_watch_js import run


def test_returning_to_the_tab_shows_the_banner_when_the_account_changed():
    out = run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "listeners.visibilitychange.forEach((f) => f()); await tick(); await tick();"
        "out.hidden = banner.hidden; out.who = banner.who.textContent; out.calls = calls;"
    )
    assert out == {"hidden": False, "who": "u2@x", "calls": ["/api/me"]}


def test_a_page_without_a_signed_in_account_never_asks():
    out = run("hasBanner = false; out.r = await window.AgnesIdentityWatch.check(true); out.calls = calls.length;")
    assert out == {"r": None, "calls": 0}


def test_the_bar_goes_away_when_the_original_account_is_back():
    out = run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "out.first = await window.AgnesIdentityWatch.check(true);"
        "replies['/api/me'] = { status: 200, body: { account_id: 'admin1', email: 'a@x' } };"
        "out.second = await window.AgnesIdentityWatch.check(true);"
        "out.hidden = banner.hidden; out.calls = calls.length;"
    )
    assert out == {"first": {"accountId": "u2", "email": "u2@x"}, "second": None, "hidden": True, "calls": 2}


def test_an_older_identity_answer_does_not_overwrite_a_newer_one():
    out = run(
        "let release;"
        "const slow = new Promise((r) => { release = r; });"
        "const realFetch = global.fetch;"
        "let n = 0;"
        "global.fetch = (url) => {"
        "  n += 1;"
        "  if (n === 1) return slow.then(() => ({ ok: true, status: 200, json: () => Promise.resolve({ account_id: 'admin1' }) }));"
        "  return realFetch(url);"
        "};"
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "const first = window.AgnesIdentityWatch.check(true);"
        "out.second = await window.AgnesIdentityWatch.check(true);"
        "release(); out.first = await first; out.hidden = banner.hidden;"
    )
    assert out["hidden"] is False
    assert out["second"] == {"accountId": "u2", "email": "u2@x"}
    assert out["first"] == {"accountId": "u2", "email": "u2@x"}
