from __future__ import annotations

from tests._identity_watch_js import run


def test_the_same_account_is_no_change():
    out = run("out.r = window.AgnesIdentityWatch.changedIdentity('admin1', { account_id: 'admin1', email: 'a@x' });")
    assert out["r"] is None


def test_a_different_account_is_a_change():
    out = run("out.r = window.AgnesIdentityWatch.changedIdentity('admin1', { account_id: 'u2', email: 'u2@x' });")
    assert out["r"] == {"accountId": "u2", "email": "u2@x"}


def test_an_unknown_identity_is_not_reported_as_a_change():
    out = run(
        "const w = window.AgnesIdentityWatch;"
        "out.r = [w.changedIdentity('admin1', null), w.changedIdentity('admin1', {}), w.changedIdentity('', { account_id: 'u2' })];"
    )
    assert out["r"] == [None, None, None]


def test_checks_are_spaced_out():
    out = run(
        "const w = window.AgnesIdentityWatch;"
        "out.r = [w.dueForCheck(null, 0), w.dueForCheck(1000, 5000), w.dueForCheck(1000, 16000)];"
    )
    assert out["r"] == [True, False, True]


def test_returning_to_the_tab_shows_the_banner_when_the_account_changed():
    out = run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "listeners.visibilitychange.forEach((f) => f()); await tick(); await tick();"
        "out.hidden = banner.hidden; out.who = banner.who.textContent; out.calls = calls;"
    )
    assert out == {"hidden": False, "who": "u2@x", "calls": ["/api/me"]}


def test_returning_to_the_tab_keeps_the_banner_hidden_for_the_same_account():
    out = run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'admin1', email: 'a@x' } };"
        "listeners.visibilitychange.forEach((f) => f()); await tick(); await tick();"
        "listeners.focus.forEach((f) => f()); await tick(); await tick();"
        "out.hidden = banner.hidden; out.calls = calls.length;"
    )
    assert out == {"hidden": True, "calls": 1}


def test_a_page_without_a_signed_in_account_never_asks():
    out = run("hasBanner = false; out.r = await window.AgnesIdentityWatch.check(true); out.calls = calls.length;")
    assert out == {"r": None, "calls": 0}


def test_a_download_that_works_saves_the_file_and_shows_no_error():
    out = run(
        "const href = '/profile/sessions/a.jsonl';"
        "replies[href] = { status: 200 };"
        "await downloadSession({ getAttribute: () => href });"
        "out.hidden = errorEl.hidden; out.saved = created.map((a) => [a.download, a.clicked]);",
        with_page=True,
    )
    assert out == {"hidden": True, "saved": [["a.jsonl", True]]}


def test_a_download_refused_after_view_as_started_elsewhere_says_so():
    out = run(
        "const href = '/profile/sessions/a.jsonl';"
        "replies[href] = { status: 404 };"
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "await downloadSession({ getAttribute: () => href });"
        "out.hidden = errorEl.hidden; out.text = errorEl.textContent; out.banner = banner.hidden; out.saved = created.length;",
        with_page=True,
    )
    assert out["hidden"] is False
    assert "You are now acting as u2@x" in out["text"]
    assert "exit view-as" in out["text"]
    assert out["banner"] is False
    assert out["saved"] == 0


def test_a_missing_session_says_it_is_gone():
    out = run(
        "const href = '/profile/sessions/a.jsonl';"
        "replies[href] = { status: 404 };"
        "replies['/api/me'] = { status: 200, body: { account_id: 'admin1' } };"
        "await downloadSession({ getAttribute: () => href });"
        "out.text = errorEl.textContent;",
        with_page=True,
    )
    assert out["text"].startswith("This session is no longer on the server")


def test_a_login_redirect_is_not_saved_as_the_session():
    out = run(
        "const href = '/profile/sessions/a.jsonl';"
        "replies[href] = { status: 200, redirected: true };"
        "replies['/api/me'] = { status: 401 };"
        "await downloadSession({ getAttribute: () => href });"
        "out.text = errorEl.textContent; out.saved = created.length;",
        with_page=True,
    )
    assert out == {"text": "Your sign-in has expired. Reload the page to sign in again.", "saved": 0}


def test_the_bar_goes_away_when_the_original_account_is_back():
    out = run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "out.first = await window.AgnesIdentityWatch.check(true);"
        "replies['/api/me'] = { status: 200, body: { account_id: 'admin1', email: 'a@x' } };"
        "out.second = await window.AgnesIdentityWatch.check(true);"
        "out.hidden = banner.hidden; out.calls = calls.length;"
    )
    assert out == {"first": {"accountId": "u2", "email": "u2@x"}, "second": None, "hidden": True, "calls": 2}


def test_a_failed_identity_read_keeps_what_was_last_known():
    out = run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "await window.AgnesIdentityWatch.check(true);"
        "replies['/api/me'] = { status: 503 };"
        "out.r = await window.AgnesIdentityWatch.check(true); out.hidden = banner.hidden;"
    )
    assert out == {"r": {"accountId": "u2", "email": "u2@x"}, "hidden": False}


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
