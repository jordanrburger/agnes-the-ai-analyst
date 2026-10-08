from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WATCH = ROOT / "app" / "web" / "static" / "js" / "identity_watch.js"
ACTIVITY = ROOT / "app" / "web" / "templates" / "me_activity.html"

_HARNESS = r"""
global.window = global;
const listeners = {};
const banner = {
  hidden: true,
  attrs: { 'data-account-id': 'admin1' },
  who: { textContent: '' },
  getAttribute(k) { return this.attrs[k]; },
  querySelector(sel) { return sel === '[data-identity-watch-who]' ? this.who : null; },
};
let hasBanner = true;
const errorEl = { hidden: true, textContent: '' };
const created = [];
global.document = {
  visibilityState: 'visible',
  body: { appendChild() {} },
  querySelector(sel) {
    if (sel === '.identity-watch') return hasBanner ? banner : null;
    if (sel === '#panel-sessions [data-download-error]') return errorEl;
    return null;
  },
  createElement() {
    const a = { clicked: false, click() { this.clicked = true; }, remove() {} };
    created.push(a);
    return a;
  },
  addEventListener(n, f) { (listeners[n] ||= []).push(f); },
};
window.addEventListener = (n, f) => { (listeners[n] ||= []).push(f); };
global.URL = { createObjectURL: () => 'blob:x', revokeObjectURL() {} };
const calls = [];
const replies = {};
global.fetch = (url) => {
  calls.push(url);
  const r = replies[url] || { status: 500 };
  return Promise.resolve({
    ok: r.status >= 200 && r.status < 300,
    status: r.status,
    redirected: !!r.redirected,
    json: () => Promise.resolve(r.body || null),
    blob: () => Promise.resolve('blob'),
  });
};
const tick = () => new Promise((r) => setTimeout(r, 0));
const out = {};
"""


def _between(text: str, start: str, end: str) -> str:
    a = text.index(start)
    return text[a : text.index(end, a)]


def _run(body: str, *, with_page: bool = False) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    page = ""
    if with_page:
        page = _between(
            ACTIVITY.read_text(),
            "    function sessionDownloadError(status, change) {",
            "    document.querySelector('#panel-sessions [data-rows]')",
        )
    script = (
        _HARNESS
        + WATCH.read_text()
        + "\n"
        + page
        + "\n(async () => {\n"
        + body
        + "\nconsole.log(JSON.stringify(out));\n})();"
    )
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_the_same_account_is_no_change():
    out = _run("out.r = window.AgnesIdentityWatch.changedIdentity('admin1', { account_id: 'admin1', email: 'a@x' });")
    assert out["r"] is None


def test_a_different_account_is_a_change():
    out = _run("out.r = window.AgnesIdentityWatch.changedIdentity('admin1', { account_id: 'u2', email: 'u2@x' });")
    assert out["r"] == {"accountId": "u2", "email": "u2@x"}


def test_an_unknown_identity_is_not_reported_as_a_change():
    out = _run(
        "const w = window.AgnesIdentityWatch;"
        "out.r = [w.changedIdentity('admin1', null), w.changedIdentity('admin1', {}), w.changedIdentity('', { account_id: 'u2' })];"
    )
    assert out["r"] == [None, None, None]


def test_checks_are_spaced_out():
    out = _run(
        "const w = window.AgnesIdentityWatch;"
        "out.r = [w.dueForCheck(null, 0), w.dueForCheck(1000, 5000), w.dueForCheck(1000, 16000)];"
    )
    assert out["r"] == [True, False, True]


def test_returning_to_the_tab_shows_the_banner_when_the_account_changed():
    out = _run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "listeners.visibilitychange.forEach((f) => f()); await tick(); await tick();"
        "out.hidden = banner.hidden; out.who = banner.who.textContent; out.calls = calls;"
    )
    assert out == {"hidden": False, "who": "u2@x", "calls": ["/api/me"]}


def test_returning_to_the_tab_keeps_the_banner_hidden_for_the_same_account():
    out = _run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'admin1', email: 'a@x' } };"
        "listeners.visibilitychange.forEach((f) => f()); await tick(); await tick();"
        "listeners.focus.forEach((f) => f()); await tick(); await tick();"
        "out.hidden = banner.hidden; out.calls = calls.length;"
    )
    assert out == {"hidden": True, "calls": 1}


def test_a_page_without_a_signed_in_account_never_asks():
    out = _run("hasBanner = false; out.r = await window.AgnesIdentityWatch.check(true); out.calls = calls.length;")
    assert out == {"r": None, "calls": 0}


def test_a_download_that_works_saves_the_file_and_shows_no_error():
    out = _run(
        "const href = '/profile/sessions/a.jsonl';"
        "replies[href] = { status: 200 };"
        "await downloadSession({ getAttribute: () => href });"
        "out.hidden = errorEl.hidden; out.saved = created.map((a) => [a.download, a.clicked]);",
        with_page=True,
    )
    assert out == {"hidden": True, "saved": [["a.jsonl", True]]}


def test_a_download_refused_after_view_as_started_elsewhere_says_so():
    out = _run(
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
    out = _run(
        "const href = '/profile/sessions/a.jsonl';"
        "replies[href] = { status: 404 };"
        "replies['/api/me'] = { status: 200, body: { account_id: 'admin1' } };"
        "await downloadSession({ getAttribute: () => href });"
        "out.text = errorEl.textContent;",
        with_page=True,
    )
    assert out["text"].startswith("This session is no longer on the server")


def test_a_login_redirect_is_not_saved_as_the_session():
    out = _run(
        "const href = '/profile/sessions/a.jsonl';"
        "replies[href] = { status: 200, redirected: true };"
        "replies['/api/me'] = { status: 401 };"
        "await downloadSession({ getAttribute: () => href });"
        "out.text = errorEl.textContent; out.saved = created.length;",
        with_page=True,
    )
    assert out == {"text": "Your sign-in has expired. Reload the page to sign in again.", "saved": 0}


def test_the_bar_goes_away_when_the_original_account_is_back():
    out = _run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "out.first = await window.AgnesIdentityWatch.check(true);"
        "replies['/api/me'] = { status: 200, body: { account_id: 'admin1', email: 'a@x' } };"
        "out.second = await window.AgnesIdentityWatch.check(true);"
        "out.hidden = banner.hidden; out.calls = calls.length;"
    )
    assert out == {"first": {"accountId": "u2", "email": "u2@x"}, "second": None, "hidden": True, "calls": 2}


def test_a_failed_identity_read_keeps_what_was_last_known():
    out = _run(
        "replies['/api/me'] = { status: 200, body: { account_id: 'u2', email: 'u2@x' } };"
        "await window.AgnesIdentityWatch.check(true);"
        "replies['/api/me'] = { status: 503 };"
        "out.r = await window.AgnesIdentityWatch.check(true); out.hidden = banner.hidden;"
    )
    assert out == {"r": {"accountId": "u2", "email": "u2@x"}, "hidden": False}


def test_an_older_identity_answer_does_not_overwrite_a_newer_one():
    out = _run(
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
