from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from html.parser import HTMLParser

from tests.artifacts import reader_fixtures as _fx

HOST = _fx.HOST
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"


class _Scripts(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[dict[str, str | None]] = []
        self.text_seen = False
        self.before_text: list[dict[str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            found = dict(attrs)
            self.scripts.append(found)
            if not self.text_seen:
                self.before_text.append(found)

    def handle_data(self, data):
        if data.strip():
            self.text_seen = True


def _scheme_pins(body: str) -> tuple[list[str | None], list[str | None]]:
    parser = _Scripts()
    parser.feed(body)
    pins = [s.get("data-scheme") for s in parser.scripts if s.get("src") == "/_static/preview-scheme.js"]
    early = [s.get("data-scheme") for s in parser.before_text if s.get("src") == "/_static/preview-scheme.js"]
    return pins, early


@pytest.mark.parametrize(
    ("query", "scheme"),
    [
        ("inert=1&scheme=light", "light"),
        ("inert=1&scheme=dark", "dark"),
        ("scheme=dark", "dark"),
        ("inert=0&scheme=light", "light"),
    ],
)
def test_an_embed_is_pinned_to_the_requested_scheme(reader_client, query, scheme):
    response = reader_client.get(f"/p/{SHARE}/v/1/embed?{query}")
    assert response.status_code == 200
    pins, early = _scheme_pins(response.text)
    assert pins == [scheme]
    assert early == [scheme]


@pytest.mark.parametrize(
    "query",
    ["inert=1", "inert=1&scheme=sepia", "scheme=", "inert=1&scheme=Dark"],
)
def test_the_scheme_pin_needs_a_known_scheme(reader_client, query):
    response = reader_client.get(f"/p/{SHARE}/v/1/embed?{query}")
    assert response.status_code == 200
    assert _scheme_pins(response.text)[0] == []


def test_the_reading_page_never_carries_the_scheme_pin(reader_client):
    response = reader_client.get(f"/p/{SHARE}/v/1?inert=1&scheme=light")
    assert _scheme_pins(response.text)[0] == []


def test_the_scheme_script_is_served_from_the_reader_host(reader_client):
    response = reader_client.get("/_static/preview-scheme.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/javascript")


_SHIM = r"""
function list(text) { return { mediaText: text }; }
const sheets = [
  { media: list(''), cssRules: [
    { media: list('(prefers-color-scheme: dark)') },
    { media: list('screen and (prefers-color-scheme: light)') },
    { cssRules: [ { media: list('(prefers-color-scheme:dark) and (min-width: 600px)') } ] },
    { selectorText: 'body' },
  ] },
  { media: list('(prefers-color-scheme: dark)'), get cssRules() { throw new Error('cross-origin'); } },
];
const listeners = {};
const inserted = [];
function Sheet() {}
Sheet.prototype.insertRule = function (rule) { inserted.push(rule); return 0; };
const asked = [];
global.window = {
  CSSStyleSheet: Sheet,
  addEventListener(k, f) { listeners[k] = f; },
  matchMedia(q) { asked.push(q); return { matches: q === '(min-width: 0px)', media: q }; },
  getComputedStyle() { return { colorScheme: DECLARED }; },
};
global.document = {
  currentScript: { getAttribute(k) { return k === 'data-scheme' ? SCHEME : null; } },
  documentElement: { style: {} },
  styleSheets: sheets,
  querySelector() { return null; },
  addEventListener(k, f) { listeners[k] = f; },
};
"""


def _run(client, scheme: str, declared: str = "light dark") -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    program = (
        f"const SCHEME = {json.dumps(scheme)};\nconst DECLARED = {json.dumps(declared)};\n"
        + _SHIM
        + client.get("/_static/preview-scheme.js").text
        + "\nlisteners.load && listeners.load();\n"
        + "const dark = window.matchMedia('(prefers-color-scheme: dark)').matches;\n"
        + "new Sheet().insertRule('@media (prefers-color-scheme: dark) { body { color: white } }');\n"
        + "console.log(JSON.stringify({ dark, inserted, scheme: document.documentElement.style.colorScheme || null, media: ["
        + "sheets[0].cssRules[0].media.mediaText, sheets[0].cssRules[1].media.mediaText,"
        + "sheets[0].cssRules[2].cssRules[0].media.mediaText, sheets[1].media.mediaText] }));"
    )
    out = subprocess.run([node, "-e", program], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


def test_a_light_pin_turns_dark_rules_off_and_light_rules_on(reader_client):
    got = _run(reader_client, "light")
    assert got["scheme"] == "light"
    assert got["dark"] is False
    assert got["inserted"] == ["@media (max-width: 0px) and (min-width: 1px) { body { color: white } }"]
    assert got["media"] == [
        "(max-width: 0px) and (min-width: 1px)",
        "screen and (min-width: 0px)",
        "(max-width: 0px) and (min-width: 1px) and (min-width: 600px)",
        "(max-width: 0px) and (min-width: 1px)",
    ]


def test_a_dark_pin_turns_dark_rules_on_and_light_rules_off(reader_client):
    got = _run(reader_client, "dark")
    assert got["scheme"] == "dark"
    assert got["dark"] is True
    assert got["media"] == [
        "(min-width: 0px)",
        "screen and (max-width: 0px) and (min-width: 1px)",
        "(min-width: 0px) and (min-width: 600px)",
        "(min-width: 0px)",
    ]


def test_a_page_that_only_knows_light_keeps_its_own_colours(reader_client):
    got = _run(reader_client, "dark", declared="normal")
    assert got["scheme"] is None
    assert got["media"][0] == "(min-width: 0px)"


def test_an_unknown_scheme_changes_nothing(reader_client):
    got = _run(reader_client, "sepia")
    assert got["scheme"] is None
    assert got["media"][0] == "(prefers-color-scheme: dark)"
