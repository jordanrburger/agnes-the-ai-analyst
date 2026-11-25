from __future__ import annotations

import json
import re
import shutil
import subprocess
from types import SimpleNamespace
from html import unescape
from pathlib import Path

import pytest

from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
_TAG = re.compile(rb'<script src="/_static/version-watch\.js"[^>]*>')


def _tag(client, query: str = "") -> bytes:
    found = _TAG.search(client.get(f"/p/{SHARE}{query}").content)
    assert found is not None
    return found.group(0)


def _token(client) -> str:
    found = re.search(rb' data-watch-token="([^"]*)"', _tag(client))
    assert found is not None
    return unescape(found.group(1).decode())


def _head(client, token: str | None):
    headers = {"origin": "null"}
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    return client.get(f"/p/{SHARE}/head", headers=headers)


def test_an_anonymous_reader_of_a_public_link_sees_the_head_move(reader_client, reader_state):
    token = _token(reader_client)

    first = _head(reader_client, token)
    reader_state["artifact"]["head_version"] = 2
    second = _head(reader_client, token)

    assert (first.status_code, first.json()) == (200, {"head_version": 1})
    assert (second.status_code, second.json()) == (200, {"head_version": 2})
    assert second.headers["access-control-allow-origin"] == "null"
    assert reader_client.get("/_static/version-watch.js").status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        {"visibility": "instance"},
        {"share_generation": 1},
        {"password_hash": "set", "password_epoch": 1},
        {"status": "trashed"},
    ],
    ids=["link_closed", "link_rotated", "password_added", "trashed"],
)
def test_a_change_after_the_page_loaded_stops_the_answer(reader_client, reader_state, change):
    token = _token(reader_client)
    reader_state["artifact"].update(change)

    response = _head(reader_client, token)

    assert response.status_code in (403, 404)
    assert "head_version" not in response.text


@pytest.mark.parametrize("space_reader", [True, False])
def test_unlocking_a_screen_link_keeps_screen_mode(monkeypatch, space_reader):
    from app.api.artifacts_reader import _unlock_return_path

    monkeypatch.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: space_reader)

    assert _unlock_return_path(f"/p/{SHARE}?refresh=auto", SHARE) == f"/p/{SHARE}?refresh=auto"
    assert _unlock_return_path(f"/p/{SHARE}?utm_source=tv&refresh=auto", SHARE) == (
        f"/p/{SHARE}?utm_source=tv&refresh=auto"
    )


def test_no_token_or_another_artifacts_token_gets_nothing(reader_client):
    from src.artifacts.secrets import mint_watch_token

    other = mint_watch_token({"id": "pub_other", "share_id": "shareB"}, user_id=None, binding=None)

    assert _head(reader_client, None).status_code == 403
    assert _head(reader_client, other).status_code == 403


def _guest_kind_token(reader_state, *, subject: str = "", kind: str = "g") -> str:
    from datetime import timedelta

    from app.auth.jwt import create_access_token
    from src.artifacts.secrets import WATCH_TOKEN_TYPE

    pub = reader_state["artifact"]
    claims = {
        "art": str(pub["id"]),
        "shr": str(pub["share_id"]),
        "gen": int(pub.get("share_generation") or 0),
        "pep": int(pub.get("password_epoch") or 0),
        "knd": kind,
        "gst": {"gid": "agg_1", "gsid": "s1", "gen": 0, "gep": 0, "sexp": 0, "iexp": 0},
    }
    return create_access_token(subject, "", timedelta(minutes=5), typ=WATCH_TOKEN_TYPE, extra_claims=claims)


@pytest.mark.parametrize(
    "token_args",
    [{}, {"subject": "u_1"}, {"kind": "u"}],
    ids=["guests_off", "guest_kind_with_a_subject", "unknown_kind"],
)
def test_a_guest_kind_token_never_reads_as_a_public_link_or_member_token(reader_client, reader_state, token_args):
    assert _head(reader_client, _token(reader_client)).status_code == 200

    response = _head(reader_client, _guest_kind_token(reader_state, **token_args))

    assert response.status_code == 403
    assert "head_version" not in response.text


_WATCH_HARNESS = r"""
const vm = require('node:vm');
const SOURCE = __SOURCE__;
const SCENARIO = __SCENARIO__;
let now = 1000000;
const timers = [];
const answers = [];
let reloads = 0;
const listeners = {};
const attrs = {'data-share': 'sh1', 'data-watch-token': 't', 'data-version': '1', 'data-watch-token-ttl': '60', 'data-guest': '1'};
const node = () => ({hidden: false, disabled: false, textContent: '', handlers: {}, setAttribute() {}, appendChild() {},
  addEventListener(name, fn) { this.handlers[name] = fn; }});
const body = node();
let pill = null;
const document = {
  currentScript: {getAttribute: n => (n in attrs ? attrs[n] : null)},
  visibilityState: 'visible',
  head: node(), body, documentElement: node(),
  createElement: tag => { const made = node(); if (tag === 'button') { pill = made; } return made; },
  addEventListener: (name, fn) => { listeners[name] = fn; },
};
const window = {setTimeout: (fn, wait) => { timers.push(fn); return timers.length; }, location: {reload: () => { reloads += 1; }}};
const fetch = async () => answers.shift();
const DateNow = {now: () => now};
vm.runInNewContext(SOURCE, {window, document, navigator: {}, fetch, Date: DateNow, Number, Math, encodeURIComponent});
const settle = () => new Promise(r => setImmediate(r));
const run = async name => { const at = timers.findIndex(fn => fn.name === name); const fn = timers.splice(at, 1)[0]; fn(); await settle(); };
const ok = head => ({ok: true, status: 200, json: async () => ({head_version: head})});

const scenarios = {
  async refused_after_the_pill_showed() {
    answers.push(ok(2), {ok: false, status: 403});
    await run('check');
    const shown = {hidden: pill.hidden, text: pill.textContent};
    await run('check');
    pill.handlers.click();
    return {shown, hidden: pill.hidden, disabled: pill.disabled, reloads, polls: timers.filter(fn => fn.name === 'check').length};
  },
  async token_expired_after_the_pill_showed() {
    answers.push(ok(2));
    await run('check');
    now += 61000;
    pill.handlers.click();
    return {hidden: pill.hidden, disabled: pill.disabled, reloads};
  },
  async the_expiry_timer_hides_the_pill() {
    answers.push(ok(2));
    await run('check');
    now += 61000;
    await run('refused');
    return {hidden: pill.hidden, reloads};
  },
};
scenarios[SCENARIO]().then(r => console.log(JSON.stringify(r)), e => { console.error(e); process.exit(1); });
"""


def _watch_js(scenario: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute version-watch.js")
    source = Path(__file__).parents[1] / "app/web/static/artifacts/version-watch.js"
    script = _WATCH_HARNESS.replace("__SOURCE__", json.dumps(source.read_text())).replace(
        "__SCENARIO__", json.dumps(scenario)
    )
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1], object_hook=lambda fields: SimpleNamespace(**fields))


def test_a_guest_pill_is_removed_once_the_watch_is_refused():
    result = _watch_js("refused_after_the_pill_showed")

    assert result.shown.hidden is False and result.shown.text
    assert (result.hidden, result.disabled, result.reloads, result.polls) == (True, True, 0, 0)


@pytest.mark.parametrize("scenario", ["token_expired_after_the_pill_showed", "the_expiry_timer_hides_the_pill"])
def test_a_guest_pill_is_removed_once_the_watch_token_expires(scenario):
    result = _watch_js(scenario)

    assert (result.hidden, result.reloads) == (True, 0)
