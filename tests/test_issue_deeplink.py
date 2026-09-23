"""One report, reachable by URL: ``?report=<ref>`` on /me/issues and
/admin/issues.

Until this landed the drawer opened on click and nothing else, so a
notification could only ever link to the LIST and the reporter had to find
their own report in it. The deep link is deliberately not a second route or a
second panel — it is `openDetail`, the one already there, reached from the
query string.

These drive the SHIPPED module in node over a fake DOM (the harness
tests/test_chat_citation_panel.py established), not the source text: what is
at stake is which URL is fetched, what the drawer and the address bar end up
holding, and what a link to a report the caller cannot see does — none of
which a grep over the file can tell you. The fake DOM carries a real
`closest`, a real `querySelector` and real event bubbling for the handful of
selector shapes this module uses, and THROWS on any other, so a test drives
the shipped `[data-iss-close]` / `#iss-tbody tr` selectors rather than a
forged event that would pass whatever they said.

`history.pushState` throws in the harness, so every run here also asserts the
drawer never becomes a history entry: this page wires no `popstate` handler,
and an entry per open would leave Back doing nothing visible until it had
walked back through every report the reader looked at.
"""

from __future__ import annotations

import functools
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ISSUE_PAGES_JS = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_pages.js").resolve()
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(not NODE, reason="node not available")

#: A DOM small enough to read and large enough to run the real module. Element
#: lookups auto-vivify: the page's markup is a static shell of ~25 ids and this
#: file cares about a handful, so listing the rest would be noise that goes
#: stale the next time the drawer grows a field. (`tests/test_issue_pages.py`
#: is what pins the ids against the rendered templates.)
_HARNESS = r"""
import fs from "node:fs";

class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.className = ""; this.textContent = "";
    this.hidden = false; this.attrs = {}; this.on = {}; this.style = {}; this.value = "";
    this.disabled = false; this.parentNode = null;
  }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  insertBefore(c, ref) {
    c.parentNode = this;
    const i = ref ? this.children.indexOf(ref) : -1;
    if (i < 0) this.children.push(c); else this.children.splice(i, 0, c);
    return c;
  }
  remove() {
    if (!this.parentNode) return;
    const i = this.parentNode.children.indexOf(this);
    if (i >= 0) this.parentNode.children.splice(i, 1);
    this.parentNode = null;
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, fn) { (this.on[t] = this.on[t] || []).push(fn); }
  get dataset() { return { id: this.attrs["data-id"] }; }
  get classList() {
    const self = this;
    const words = () => self.className.split(/\s+/).filter(Boolean);
    return {
      contains: (c) => words().includes(c),
      add: (c) => { if (!words().includes(c)) self.className = [...words(), c].join(" "); },
      remove: (c) => { self.className = words().filter((x) => x !== c).join(" "); },
    };
  }
  get text() {
    return [this.textContent, ...this.children.map((c) => c.text)].filter(Boolean).join(" ");
  }
  closest(sel) { for (let p = this; p; p = p.parentNode) if (matches(p, sel)) return p; return null; }
  querySelector(sel) { return descendants(this).filter((e) => matches(e, sel))[0] || null; }
  querySelectorAll(sel) { return descendants(this).filter((e) => matches(e, sel)); }
}

// One simple selector: a tag name and/or any number of #id, .class and
// [attr] / [attr="v"] tokens. Anything else THROWS — a harness that quietly
// answered "no match" would let a test pass while the module's real selector
// pointed at nothing.
function matches(el, sel) {
  const m = /^([a-zA-Z][\w-]*)?((?:[#.][\w-]+|\[[\w-]+(?:="[^"]*")?\])*)$/.exec(sel.trim());
  if (!m) throw new Error("harness: unsupported selector " + JSON.stringify(sel));
  if (m[1] && el.tagName !== m[1]) return false;
  for (const t of m[2].match(/[#.][\w-]+|\[[\w-]+(?:="[^"]*")?\]/g) || []) {
    if (t[0] === "#") { if (el.getAttribute("id") !== t.slice(1)) return false; }
    else if (t[0] === ".") { if (!el.classList.contains(t.slice(1))) return false; }
    else {
      const a = /^\[([\w-]+)(?:="([^"]*)")?\]$/.exec(t);
      if (a[2] === undefined) { if (el.getAttribute(a[1]) === null) return false; }
      else if (el.getAttribute(a[1]) !== a[2]) return false;
    }
  }
  return true;
}
function descendants(el, out) {
  out = out || [];
  for (const c of el.children) { out.push(c); descendants(c, out); }
  return out;
}

const NODES = {};
const byId = (id) => {
  if (!NODES[id]) { NODES[id] = new El("div"); NODES[id].setAttribute("id", id); }
  return NODES[id];
};
byId("iss-page").setAttribute("data-mode", MODE);
// The one piece of real markup the module reaches through a SELECTOR rather
// than an id: the drawer's close control (backdrop and ×, both `data-iss-close`
// in _issue_detail_drawer.html).
const closeBtn = byId("iss-detail").appendChild(new El("button"));
closeBtn.setAttribute("data-iss-close", "");
// The other one, reached by CLASS: the reply container that carries the
// paste/drop listeners for comment attachments. It has to exist here even
// though no test in this file uses it — the module wires those listeners at
// load, and a harness where `.iss-reply` resolved to nothing would exercise a
// different module than the one that ships.
const replyBox = byId("iss-detail").appendChild(new El("div"));
replyBox.className = "iss-reply";

const body = new El("body");
const docListeners = {};
globalThis.document = {
  body,
  // Settable per test: the live refresh must not poll a tab nobody can see.
  hidden: false,
  getElementById: byId,
  createElement: (t) => new El(t),
  createTextNode: (s) => { const n = new El("#text"); n.textContent = String(s); return n; },
  addEventListener: (t, fn) => { (docListeners[t] = docListeners[t] || []).push(fn); },
  // `#<id> <simple>` only — the two shapes this module uses. Same reason as
  // `matches`: an unsupported selector is an error, never an empty result.
  querySelectorAll: (sel) => {
    const parts = sel.trim().split(/\s+/);
    // A bare simple selector searches every root the harness has built, which
    // is how `.iss-reply` is found. Still never a quiet empty result: an
    // unsupported SHAPE throws, and a supported one that matches nothing is a
    // fact about the harness's markup, which is right here.
    if (parts.length === 1 && parts[0][0] !== "#") {
      const roots = Object.values(NODES);
      return roots.flatMap((n) => [n, ...descendants(n)]).filter((e) => matches(e, parts[0]));
    }
    if (parts.length !== 2 || parts[0][0] !== "#") throw new Error("harness: unsupported selector " + sel);
    return descendants(byId(parts[0].slice(1))).filter((e) => matches(e, parts[1]));
  },
  querySelector: (sel) => document.querySelectorAll(sel)[0] || null,
};
globalThis.window = globalThis;

// A click on `el`, bubbling to its ancestors the way a real one does — which
// is what makes the delegated `e.target.closest("[data-iss-close]")` handler
// on the drawer the thing under test.
const click = (el) => {
  const ev = { target: el, stopPropagation() {}, preventDefault() {} };
  for (let p = el; p; p = p.parentNode) (p.on.click || []).forEach((fn) => fn(ev));
};
const press = (key) => {
  const ev = { key, stopPropagation() {}, preventDefault() {} };
  (docListeners.keydown || []).forEach((fn) => fn(ev));
};

const LOC = { href: START_URL };
globalThis.location = LOC;
let HISTORY_WRITES = 0;
globalThis.history = {
  replaceState: (_s, _t, url) => { HISTORY_WRITES += 1; LOC.href = new URL(url, LOC.href).toString(); },
  pushState: () => { throw new Error("pushState: the drawer is a view, not a history entry"); },
};

const TOASTS = [];
globalThis.appToast = (t) => TOASTS.push(t);

// The live refresh's timers, captured rather than run: a real interval would
// keep this process alive for good, and firing them by hand is what lets a
// test say exactly which tick it is describing.
const INTERVALS = [];
globalThis.setInterval = (fn, ms) => { INTERVALS.push({ fn, ms }); return INTERVALS.length; };
// One timer: the drawer every tick, the list every third.
const tick = (n) => { for (let i = 0; i < (n || 1); i++) INTERVALS.forEach((t) => t.fn()); };

const ASKED = [];
globalThis.fetch = async (url) => {
  ASKED.push(url);
  // A list is answered in order, its last entry repeating: how a test says
  // "the second fetch of this URL sees a comment the first did not".
  const scripted = RESPONSES[url];
  const r = Array.isArray(scripted) ? (scripted.length > 1 ? scripted.shift() : scripted[0]) : scripted;
  if (!r) throw new Error("no scripted response for " + url);
  if (r.throws) throw new Error("network");
  return { status: r.status, json: async () => r.body };
};

const settle = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)); };
// Read through `byId`, never the NODES map: a drawer that never opened has no
// entry at all, and a report that crashed on one would say nothing about the
// run it was describing.
const report = () => ({
  open: byId("iss-detail").hidden === false && byId("iss-detail").getAttribute("aria-hidden") === "false",
  title: byId("iss-detail-title").textContent,
  contentHidden: byId("iss-detail-content").hidden,
  asked: ASKED,
  toasts: TOASTS,
  url: LOC.href,
  writes: HISTORY_WRITES,
  scroll: body.style.overflow,
  rows: byId("iss-tbody").children.map((tr) => tr.attrs["data-id"]),
  comments: byId("iss-comments").children.map((c) => c.getAttribute("data-comment-id")),
  draft: byId("iss-comment-body").value,
  tableHidden: byId("iss-table-wrap").hidden,
});
const boot = () => (0, eval)(fs.readFileSync(JS_PATH, "utf8"));
const emit = (extra) => process.stdout.write(JSON.stringify(Object.assign(report(), extra || {})));
"""

_ROW = {
    "id": "iss_abc123",
    "number": 42,
    "kind": "bug",
    "status": "open",
    "title": "Tables render raw while streaming",
    "body": "I see raw pipes until the answer completes.",
    "source_surface": "web",
    "created_at": "2026-09-10T10:00:00Z",
    "last_activity_at": "2026-09-10T10:00:00Z",
    "comment_count": 0,
    "context_json": {},
    "comments": [],
}
_SECOND = {**_ROW, "id": "iss_second", "number": 43, "title": "Second"}
#: The page loads on `active` — every report that is not resolved — so a
#: report the tracker parked on its reporter does not drop out of the view
#: they opened the link into (see `statusBadge` in issue_pages.js).
_LIST_URL = "/api/issues/mine?status=active&limit=200"
_LIST_OK = {"status": 200, "body": {"data": [_ROW], "count": 1, "truncated": None}}
_DETAIL = {"status": 200, "body": _ROW}
#: The endpoint's own wording for a report the caller cannot see. It quotes the
#: ref back, which is exactly what the client must not relay onto the screen of
#: whoever opened the link.
_MISS = {"status": 404, "body": {"detail": {"error": "issue_not_found", "message": "No issue 'iss_nope' you can see."}}}
_MISS_TOAST = "That report isn't available."


@functools.lru_cache(maxsize=None)
def _run_cached(script: str, url: str, responses_json: str, mode: str) -> str:
    preamble = (
        f"const MODE = {json.dumps(mode)};\n"
        f"const START_URL = {json.dumps(url)};\n"
        f"const JS_PATH = {json.dumps(str(ISSUE_PAGES_JS))};\n"
        f"const RESPONSES = {responses_json};\n"
    )
    out = subprocess.run(
        [NODE, "--input-type=module", "-e", preamble + _HARNESS + script],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


def _run(script: str, *, url: str, responses: dict, mode: str = "mine") -> dict:
    """One node process per distinct scenario.

    The run is pure — same script, same URL, same scripted responses, same
    output — so several tests asserting different things about one scenario
    share a process instead of paying node's start-up each.
    """
    return json.loads(_run_cached(script, url, json.dumps(responses, sort_keys=True), mode))


_BOOT = "boot();\nawait settle();\nemit();\n"
#: boot, then open the Nth listed row the way a reader does.
def _click_row(n: int = 0, then: str = "") -> str:
    return f'boot();\nawait settle();\nclick(NODES["iss-tbody"].children[{n}]);\nawait settle();\n{then}emit();\n'


# ── the link opens the drawer ───────────────────────────────────────────────


def test_a_link_by_id_opens_the_drawer():
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_abc123",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": _DETAIL},
    )
    assert res["open"] is True
    assert res["contentHidden"] is False
    assert res["title"] == "#42 Tables render raw while streaming"
    assert "/api/issues/iss_abc123" in res["asked"]
    assert res["toasts"] == [], "a report that opened is not an error"
    assert res["writes"] == 0, "the address bar already said this; nothing to rewrite"


def test_a_link_by_number_opens_the_same_drawer():
    """`GET /api/issues/{id}` resolves `iss_…` and the number interchangeably
    (issue_reports_pg.py::get), so the link works with whichever one the
    sender had. Nothing in the client tells them apart — the ref goes to the
    endpoint as given, which is exactly why both spellings work."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=42",
        responses={_LIST_URL: _LIST_OK, "/api/issues/42": _DETAIL},
    )
    assert res["open"] is True
    assert res["title"] == "#42 Tables render raw while streaming"
    assert "/api/issues/42" in res["asked"]


def test_a_number_link_settles_on_the_one_canonical_url():
    """Both spellings resolve, but one report should have one shareable URL —
    otherwise the link a reader copies depends on the link they arrived by."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=42",
        responses={_LIST_URL: _LIST_OK, "/api/issues/42": _DETAIL},
    )
    assert res["url"] == "https://x.example.com/me/issues?report=iss_abc123"


def test_the_admin_queue_takes_the_same_link():
    """Both pages are the same module; the operator mirror points at the admin
    queue, so the link has to work there too."""
    res = _run(
        _BOOT,
        url="https://x.example.com/admin/issues?report=42",
        responses={
            "/api/admin/issues?status=active&limit=200": {"status": 200, "body": {"data": [], "count": 0}},
            "/api/issues/42": _DETAIL,
        },
        mode="admin",
    )
    assert res["open"] is True
    assert "/api/issues/42" in res["asked"]


def test_the_link_does_not_wait_on_the_list():
    """Resolved by the DETAIL endpoint, never by scanning the rendered table.
    The list opens filtered to "open" and stops at 200 rows, and the report a
    notification links to is very often the one just resolved — a row-scan
    would miss precisely the case the link exists for. Here the list fails
    outright and the drawer still opens."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_abc123",
        responses={
            _LIST_URL: {"status": 500, "body": {"detail": "boom"}},
            "/api/issues/iss_abc123": _DETAIL,
        },
    )
    assert res["open"] is True
    assert res["title"] == "#42 Tables render raw while streaming"


def test_no_param_means_no_detail_fetch():
    res = _run(_BOOT, url="https://x.example.com/me/issues", responses={_LIST_URL: _LIST_OK})
    assert res["open"] is False
    assert res["asked"] == [_LIST_URL]


def test_an_empty_param_is_not_a_report():
    """`?report=` (and a whitespace-only one) is a link someone truncated, not
    a request for issue "". Fetching it would 404 and toast at a reader who
    asked for nothing."""
    res = _run(_BOOT, url="https://x.example.com/me/issues?report=%20", responses={_LIST_URL: _LIST_OK})
    assert res["open"] is False
    assert res["asked"] == [_LIST_URL]


# ── a link to something the caller cannot see ───────────────────────────────


def _miss(url: str = "https://x.example.com/me/issues?report=iss_nope") -> dict:
    """A 404 — the one status that settles the question."""
    return _run(_BOOT, url=url, responses={_LIST_URL: _LIST_OK, "/api/issues/iss_nope": _MISS})


def test_an_unreachable_report_lands_on_the_list():
    res = _miss()
    assert res["open"] is False, "no drawer parked on an error the reader cannot act on"
    assert res["tableHidden"] is False and res["rows"] == ["iss_abc123"], "the list is what they get instead"
    assert res["scroll"] == "", "and it scrolls — the drawer's body lock is released"


def test_the_miss_never_echoes_the_link_back_at_the_reader():
    """The client's own sentence, not the server's.

    The 404 quotes the ref ("No issue 'iss_nope' you can see.") and the ref now
    comes from a link anyone can send, so relaying it would render a stranger's
    text — unbounded, and phrasable as anything — on whoever opened the link.
    It also carries nothing extra: the 404 reads the same for an id that does
    not exist and one that belongs to someone else (app/api/issues.py::
    _owned_or_admin), which is what stops a link being an existence oracle.
    The constant says everything the reader can act on and claims nothing."""
    res = _miss()
    assert [t["msg"] for t in res["toasts"]] == [_MISS_TOAST]
    assert [t["kind"] for t in res["toasts"]] == ["warn"]
    assert "iss_nope" not in json.dumps(res["toasts"])


def test_a_dead_link_is_dropped_from_the_address_bar():
    """Otherwise a reload re-runs the miss, and the reader gets the same toast
    every time they refresh a page they are only trying to use."""
    assert _miss()["url"] == "https://x.example.com/me/issues"


def test_a_tracker_key_opens_the_report_it_names():
    """The identifier on the row is the identifier the link takes.

    This test used to assert the opposite — that `TEAG-123` was a clean miss —
    which was true and was the wrong behaviour to freeze. Once the list and
    the drawer show the tracker's key as the report's identifier, that is the
    first thing a reader copies, so `issue_reports_pg.py::get` resolves it
    alongside the number and the `iss_` id (which also makes `agnes issue show
    TEAG-123` work; the resolver is shared). The client still just hands the
    ref over untouched — nothing here knows which of the three forms it is."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=TEAG-123",
        responses={_LIST_URL: _LIST_OK, "/api/issues/TEAG-123": {"status": 200, "body": _ROW}},
    )
    assert res["asked"] == [_LIST_URL, "/api/issues/TEAG-123"], "the ref goes to the endpoint as given"
    assert res["open"] is True
    assert res["title"] == "#42 Tables render raw while streaming"
    assert res["url"] == "https://x.example.com/me/issues?report=iss_abc123", (
        "and settles on the one canonical link, like every other spelling"
    )


def test_a_failed_switch_never_leaves_the_previous_report_in_the_url():
    """Open A, then click B and have B fail to load: the URL still said A, so
    reloading the page the reader was looking at silently opened something
    else. The param is CLEARED when the drawer moves to a report the URL does
    not already name — not written, because an unconfirmed id must still not
    be advertised. (Devin Review.)"""
    res = _run(
        'boot();\nawait settle();\nclick(NODES["iss-tbody"].children[0]);\nawait settle();\n'
        'click(NODES["iss-tbody"].children[1]);\nawait settle();\nemit();\n',
        url="https://x.example.com/me/issues",
        responses={
            _LIST_URL: {"status": 200, "body": {"data": [_ROW, _SECOND], "count": 2}},
            "/api/issues/iss_abc123": _DETAIL,
            "/api/issues/iss_second": {"status": 500, "body": {"detail": "boom"}},
        },
    )
    assert res["title"] == "Couldn't load", "the drawer is about B"
    assert res["url"] == "https://x.example.com/me/issues", "so the URL must not still be about A"


def test_reopening_the_same_report_does_not_churn_the_url():
    """The clear above is conditional on the param naming a DIFFERENT report.
    Clicking the row the URL already names must not drop and rewrite it."""
    res = _run(
        'boot();\nawait settle();\nclick(NODES["iss-tbody"].children[0]);\nawait settle();\n'
        'click(NODES["iss-tbody"].children[0]);\nawait settle();\nemit();\n',
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": _DETAIL},
    )
    assert res["url"] == "https://x.example.com/me/issues?report=iss_abc123"
    assert res["writes"] == 1, "written once on the first open, untouched on the second"


def test_a_clicked_miss_and_a_linked_miss_are_the_same_thing():
    """The answer to "the server says no" is one answer, not one per
    provenance. Keyed on how the reader arrived, the same id behaved one way
    clicked and another way reloaded from the address bar — and the clicked
    one left a `?report=` in the address bar advertising a link to a drawer
    that had just failed to load."""
    res = _run(
        _click_row(),
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": _MISS},
    )
    assert res["open"] is False
    assert [t["msg"] for t in res["toasts"]] == [_MISS_TOAST]
    assert res["url"] == "https://x.example.com/me/issues"
    assert res["scroll"] == ""


@pytest.mark.parametrize(
    "status,body",
    [
        (401, {"detail": "Not authenticated"}),
        (500, {"detail": "boom"}),
        (501, {"error": "requires_postgres_backend", "feature": "issue_reports"}),
    ],
)
def test_a_status_that_settles_nothing_keeps_the_drawer_and_the_link(status, body):
    """Only a 404 says the report is not there or not yours.

    A 401 is an expired session, a 500 is transient, a 501 is the backend —
    none of them establish anything about the report, so closing on them threw
    away a link that was still good and left a reload unable to retry it.
    (Devin Review.)"""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_abc123",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": {"status": status, "body": body}},
    )
    assert res["open"] is True, "the drawer stays; there is something to retry"
    assert res["title"] == "Couldn't load"
    assert res["url"].endswith("?report=iss_abc123"), "and the link survives, because it may still be good"
    assert res["toasts"] == []


def test_a_dropped_connection_is_not_reported_as_a_missing_report():
    """A link that could not be fetched is not a link to nothing: no answer
    came back, so nothing has been established and the reader's move is to
    retry. The drawer keeps its own "couldn't load" state and the link stays
    in the address bar, where reloading it is worth something."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_abc123",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": {"throws": True}},
    )
    assert res["open"] is True
    assert res["title"] == "Couldn't load"
    assert res["toasts"] == []
    assert res["url"].endswith("?report=iss_abc123")


# ── the address bar follows the open drawer ─────────────────────────────────


def test_opening_by_click_makes_the_url_copyable():
    """The point of the feature is a link to one report; a reader who found it
    by clicking should be able to copy the address bar and send it, without a
    separate Copy-link affordance to notice."""
    res = _run(
        _click_row(),
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": _DETAIL},
    )
    assert res["open"] is True
    assert res["title"] == "#42 Tables render raw while streaming"
    assert res["url"] == "https://x.example.com/me/issues?report=iss_abc123"


def test_closing_takes_the_param_back_out():
    """Driven through the drawer's real close control, so the shipped
    `[data-iss-close]` delegation is part of what is under test."""
    res = _run(
        _click_row(then="click(closeBtn);\n"),
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": _DETAIL},
    )
    assert res["open"] is False
    assert res["url"] == "https://x.example.com/me/issues", "a reload lands on the list, not on a reopened drawer"


def test_escape_closes_it_the_same_way():
    """Escape is the other close path and does not go through the button, so
    it is the one that could have been left writing a stale link."""
    res = _run(
        _click_row(then='press("Escape");\n'),
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": _DETAIL},
    )
    assert res["open"] is False
    assert res["url"] == "https://x.example.com/me/issues"


def test_other_query_params_survive_a_report_link():
    """`?report=` is one key among whatever else the URL carries; rewriting the
    whole query string would drop the rest. (The list's own status filter is
    not in the URL at all — it stays the reader's control, and making the
    filtered view shareable is a separate change.)"""
    res = _run(
        _click_row(),
        url="https://x.example.com/me/issues?tab=mine",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": _DETAIL},
    )
    assert res["url"] == "https://x.example.com/me/issues?tab=mine&report=iss_abc123"


def test_the_click_path_still_opens_what_was_clicked():
    """No regression: the row's own id is what is fetched and rendered."""
    res = _run(
        _click_row(1),
        url="https://x.example.com/me/issues",
        responses={
            _LIST_URL: {"status": 200, "body": {"data": [_ROW, _SECOND], "count": 2}},
            "/api/issues/iss_second": {"status": 200, "body": _SECOND},
        },
    )
    assert res["title"] == "#43 Second"
    assert res["asked"] == [_LIST_URL, "/api/issues/iss_second"]
    assert res["url"] == "https://x.example.com/me/issues?report=iss_second"


def test_a_comment_from_a_number_link_addresses_the_canonical_id():
    """The drawer re-pins to the canonical id once the server answers, so the
    write goes to one name for the report whichever link opened it, and the
    list is asked again because the row's Updated cell just moved."""
    res = _run(
        'boot();\nawait settle();\nNODES["iss-comment-body"].value = "thanks";\n'
        'click(NODES["iss-comment-submit"]);\nawait settle();\nemit();\n',
        url="https://x.example.com/me/issues?report=42",
        responses={
            _LIST_URL: _LIST_OK,
            "/api/issues/42": _DETAIL,
            "/api/issues/iss_abc123/comments": {"status": 201, "body": _COMMENT},
        },
    )
    assert "/api/issues/iss_abc123/comments" in res["asked"], "the canonical id is what the write addresses"
    assert res["asked"].count(_LIST_URL) == 2, "the list is refreshed after the comment lands"
    assert res["comments"] == ["c1"]


# ---------------------------------------------------------------------------
# Live refresh
# ---------------------------------------------------------------------------

_COMMENT = {"id": "c1", "body": "thanks", "author_kind": "reporter", "created_at": "2026-09-10T11:00:00Z"}
_REPLY = {"id": "c2", "body": "on it", "author_kind": "support", "created_at": "2026-09-10T12:00:00Z"}
_DETAIL_URL = "/api/issues/iss_abc123"
_OPEN = "https://x.example.com/me/issues?report=iss_abc123"
#: The drawer's first fetch, then every refresh after it: a reply has landed.
_THEN_A_REPLY = [_DETAIL, {"status": 200, "body": {**_ROW, "comments": [_REPLY], "status": "awaiting_customer"}}]


def test_a_reply_that_lands_while_the_drawer_is_open_appears_without_a_reload():
    res = _run(
        "boot();\nawait settle();\ntick();\nawait settle();\nemit();\n",
        url=_OPEN,
        responses={_LIST_URL: _LIST_OK, _DETAIL_URL: _THEN_A_REPLY},
    )
    assert res["asked"].count(_DETAIL_URL) == 2
    assert res["comments"] == ["c2"]


def test_a_refresh_does_not_touch_what_the_reader_is_typing():
    """`renderDetail` empties the reply box, which is right for another report
    and wrong mid-sentence. The refresh must not go through it."""
    res = _run(
        'boot();\nawait settle();\nNODES["iss-comment-body"].value = "half a sen";\n'
        "tick();\nawait settle();\nemit();\n",
        url=_OPEN,
        responses={_LIST_URL: _LIST_OK, _DETAIL_URL: _THEN_A_REPLY},
    )
    assert res["comments"] == ["c2"], "sanity: the refresh did land"
    assert res["draft"] == "half a sen"


def test_a_refresh_repaints_the_status_badge():
    res = _run(
        "boot();\nawait settle();\ntick();\nawait settle();\n"
        # The last badge: the harness's `textContent = ""` does not drop
        # children the way a real element's does.
        'emit({badge: byId("iss-detail-badges").children.at(-1).textContent});\n',
        url=_OPEN,
        responses={_LIST_URL: _LIST_OK, _DETAIL_URL: _THEN_A_REPLY},
    )
    assert res["badge"] == "Waiting for you"


def test_a_comment_the_refresh_showed_first_is_not_shown_twice():
    """The refresh can read the comment after it commits and before its own
    201 is handled. The card is keyed by id, so the 201 finds it there."""
    res = _run(
        'boot();\nawait settle();\nNODES["iss-comment-body"].value = "thanks";\n'
        'tick();\nawait settle();\nclick(NODES["iss-comment-submit"]);\nawait settle();\nemit();\n',
        url=_OPEN,
        responses={
            _LIST_URL: _LIST_OK,
            _DETAIL_URL: [_DETAIL, {"status": 200, "body": {**_ROW, "comments": [_COMMENT]}}],
            "/api/issues/iss_abc123/comments": {"status": 201, "body": _COMMENT},
        },
    )
    assert res["comments"] == ["c1"]


def test_a_hidden_tab_is_not_polled_and_catches_up_when_it_is_seen():
    res = _run(
        "boot();\nawait settle();\ndocument.hidden = true;\ntick(3);\nawait settle();\n"
        "const whileHidden = ASKED.length;\n"
        "document.hidden = false;\n(docListeners.visibilitychange || []).forEach((fn) => fn());\nawait settle();\n"
        "emit({whileHidden});\n",
        url=_OPEN,
        responses={_LIST_URL: _LIST_OK, _DETAIL_URL: _THEN_A_REPLY},
    )
    assert res["whileHidden"] == 2, "only the page's own two loads"
    assert res["asked"].count(_DETAIL_URL) == 2 and res["asked"].count(_LIST_URL) == 2
    assert res["comments"] == ["c2"]


def test_a_failed_list_refresh_keeps_the_rows_and_says_nothing():
    res = _run(
        "boot();\nawait settle();\ntick(3);\nawait settle();\nemit();\n",
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: [_LIST_OK, {"throws": True}]},
    )
    assert res["asked"] == [_LIST_URL, _LIST_URL]
    assert res["rows"] == ["iss_abc123"] and res["tableHidden"] is False
    assert res["toasts"] == []


def test_a_late_delivered_reply_takes_its_place_by_time_not_arrival():
    """The server orders the thread by `created_at`. A reply the sweep
    delivers after the reporter's newer comment must sit above it, where a
    reload would put it."""
    early = {**_REPLY, "id": "c0", "created_at": "2026-09-10T10:30:00Z"}
    res = _run(
        "boot();\nawait settle();\ntick();\nawait settle();\nemit();\n",
        url=_OPEN,
        responses={
            _LIST_URL: _LIST_OK,
            _DETAIL_URL: [
                {"status": 200, "body": {**_ROW, "comments": [_COMMENT]}},
                {"status": 200, "body": {**_ROW, "comments": [early, _COMMENT]}},
            ],
        },
    )
    assert res["comments"] == ["c0", "c1"]


def test_a_same_second_reply_breaks_the_tie_by_id_as_the_server_does():
    """`list_comments` orders `created_at, id`. A late comment stamped the
    same second as one on screen must land where a reload would put it."""
    b = {**_COMMENT, "id": "isc_b", "created_at": "2026-09-10T12:00:00Z"}
    a = {**_REPLY, "id": "isc_a", "created_at": "2026-09-10T12:00:00Z"}
    res = _run(
        "boot();\nawait settle();\ntick();\nawait settle();\nemit();\n",
        url=_OPEN,
        responses={
            _LIST_URL: _LIST_OK,
            _DETAIL_URL: [
                {"status": 200, "body": {**_ROW, "comments": [b]}},
                {"status": 200, "body": {**_ROW, "comments": [a, b]}},
            ],
        },
    )
    assert res["comments"] == ["isc_a", "isc_b"]


def test_a_quiet_refresh_after_a_failed_filter_load_shows_the_table_again():
    """A loud load hides the table first, so nothing on screen matches the
    last signature any more. The quiet refresh bringing the same rows back
    must repaint rather than take the no-change shortcut (Devin review)."""
    res = _run(
        'const seg = byId("iss-status-filter").appendChild(new El("button"));\n'
        'seg.className = "fbar-seg__btn";\nseg.setAttribute("data-status", "active");\n'
        "boot();\nawait settle();\nclick(seg);\nawait settle();\n"
        "const hiddenAfterFailure = byId(\"iss-table-wrap\").hidden;\n"
        "tick(3);\nawait settle();\nemit({hiddenAfterFailure});\n",
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: [_LIST_OK, {"throws": True}, _LIST_OK]},
    )
    assert res["hiddenAfterFailure"] is True, "sanity: the failed load hid the table"
    assert res["tableHidden"] is False
    # The last row: the harness's `textContent = ""` keeps old children, so a
    # repaint stacks rather than replaces here.
    assert res["rows"][-1:] == ["iss_abc123"]


def test_a_refresh_during_a_failed_open_paints_nothing_onto_the_last_report():
    """Opening another report drops the previous row at once. Kept, the tick
    during a slow or failed open merged the new report onto the old one."""
    res = _run(
        "boot();\nawait settle();\n"
        'click(byId("iss-tbody").children[1]);\nawait settle();\n'
        "tick();\nawait settle();\nemit();\n",
        url=_OPEN,
        responses={
            "/api/issues/mine?status=active&limit=200": {
                "status": 200,
                "body": {"data": [_ROW, _SECOND], "count": 2, "truncated": None},
            },
            _DETAIL_URL: _DETAIL,
            "/api/issues/iss_second": {"status": 500, "body": None},
        },
    )
    assert res["title"] == "Couldn't load"
    assert res["asked"].count("/api/issues/iss_second") == 1, "no refresh without a loaded report"


def test_a_quiet_refresh_stands_down_while_a_filter_load_is_out():
    """Taking a generation would drop the filter's answer, and a quiet
    refresh that then failed would leave its spinner over nothing."""
    res = _run(
        'const seg = byId("iss-status-filter").appendChild(new El("button"));\n'
        'seg.className = "fbar-seg__btn";\nseg.setAttribute("data-status", "active");\n'
        "boot();\nawait settle();\nclick(seg);\n"
        "tick(3);\nawait settle();\nemit();\n",
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK},
    )
    assert res["asked"] == [_LIST_URL, _LIST_URL], "the page load and the click, no third"
    assert res["tableHidden"] is False


def test_an_unchanged_list_is_not_rebuilt():
    """Rebuilding 200 rows every 30 seconds drops a reader's selection for
    nothing. The same answer only re-reads the relative times."""
    res = _run(
        "boot();\nawait settle();\nconst before = byId(\"iss-tbody\").children[0];\n"
        "tick(3);\nawait settle();\nemit({same: byId(\"iss-tbody\").children[0] === before});\n",
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK},
    )
    assert res["asked"] == [_LIST_URL, _LIST_URL]
    assert res["same"] is True


def test_an_unparseable_location_costs_the_page_nothing():
    """Both helpers are wrapped. The read runs at boot; the WRITE only runs on
    an open, so the click is what exercises the second one.

    The title is the assertion that pins the write: `syncReportUrl` is called
    from inside the fetch handler, so an escaping throw is swallowed by the
    chain's own `.catch` and reappears as the drawer's "Couldn't load" — the
    panel stays open and the list stays rendered either way, which is why
    neither of those alone would notice."""
    res = _run(
        'globalThis.location = {get href() { throw new Error("hostile"); }};\n' + _click_row(),
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": _DETAIL},
    )
    assert res["rows"] == ["iss_abc123"], "the list rendered"
    assert res["open"] is True, "the drawer still opened"
    assert res["title"] == "#42 Tables render raw while streaming", "and it rendered the report, not a failure"


# ── the status a support tracker parks a report in ──────────────────────────


_BADGE = 'boot();\nawait settle();\nemit({badge: byId("iss-tbody").children[0].querySelector(".badge").textContent});\n'


def _badge_for(status: str, *, mode: str = "mine") -> str:
    """The badge the shipped `statusBadge` renders for one row, in one mode."""
    list_url = _LIST_URL if mode == "mine" else "/api/admin/issues?status=active&limit=200"
    res = _run(
        _BADGE,
        url=f"https://x.example.com/{'me/issues' if mode == 'mine' else 'admin/issues'}",
        responses={list_url: {"status": 200, "body": {"data": [{**_ROW, "status": status}], "count": 1}}},
        mode=mode,
    )
    return res["badge"]


def test_a_parked_report_says_whose_move_it_is():
    """`awaiting_customer` is the support tracker saying the ball is the
    reporter's. It is not resolved, so without a branch of its own it reads
    "Open" and the reporter is told nothing at all. The wording turns around
    with the audience, because on the admin queue "Waiting for you" would name
    the wrong person."""
    assert _badge_for("awaiting_customer") == "Waiting for you"
    assert _badge_for("awaiting_customer", mode="admin") == "Waiting on reporter"


def test_the_two_statuses_that_were_always_there_are_unmoved():
    assert _badge_for("open") == "Open"
    assert _badge_for("resolved") == "Resolved"


def test_a_status_this_page_has_never_heard_of_reads_open():
    """The fallback is what lets the tracker grow a workflow without stranding
    a report here: telling a reporter their open report is resolved is worse
    than the reverse, so anything unrecognised reads Open."""
    assert _badge_for("something_new_over_there") == "Open"
