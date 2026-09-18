"""One report, reachable by URL: ``?report=<ref>`` on /me/issues and
/admin/issues.

Until this landed, the drawer opened on click and nothing else, so a
notification could only ever link to the LIST and the reporter had to find
their own report in it. The deep link is deliberately not a second route or a
second panel — it is `openDetail`, the one already there, reached from the
query string.

These drive the SHIPPED module in node over a fake DOM (the harness
tests/test_chat_citation_panel.py established), not the source text: what is
at stake is which URL is fetched, what the drawer and the address bar end up
holding, and what a link to a report the caller cannot see does — none of
which a grep over the file can tell you. The two source-shape assertions that
remain are marked as such and say why.

The honesty of the miss has a server-side half too, pinned here against
``_owned_or_admin`` directly: someone else's report and a report that never
existed must produce the SAME 404, or the link becomes an existence oracle.
(The endpoint-level 404-not-403 boundary is
``tests/db_pg/test_issues_api_pg.py::test_owner_boundary_is_404_not_403``.)
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ISSUE_PAGES_JS = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_pages.js").resolve()

#: A DOM small enough to read and large enough to run the real module. Element
#: lookups auto-vivify: the page's markup is a static shell of ~25 ids and this
#: file cares about four of them, so listing the rest would be noise that goes
#: stale the next time the drawer grows a field.
_HARNESS = r"""
import fs from "node:fs";

class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.className = ""; this.textContent = "";
    this.hidden = false; this.attrs = {}; this.on = {}; this.style = {}; this.value = "";
    this.disabled = false;
  }
  appendChild(c) { this.children.push(c); return c; }
  remove() {}
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, fn) { (this.on[t] = this.on[t] || []).push(fn); }
  dispatch(t, e) { (this.on[t] || []).forEach((fn) => fn(e || {})); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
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
}

const NODES = {};
const byId = (id) => (NODES[id] = NODES[id] || new El("div"));
byId("iss-page").setAttribute("data-mode", MODE);

const body = new El("body");
globalThis.document = {
  body,
  getElementById: byId,
  createElement: (t) => new El(t),
  createTextNode: (s) => { const n = new El("#text"); n.textContent = String(s); return n; },
  addEventListener: () => {},
  querySelector: () => null,
  querySelectorAll: () => [],
};
globalThis.window = globalThis;

const LOC = { href: START_URL };
globalThis.location = LOC;
globalThis.history = {
  replaceState: (_s, _t, url) => { LOC.href = new URL(url, LOC.href).toString(); },
  pushState: () => { throw new Error("pushState: the drawer is a view, not a history entry"); },
};

const TOASTS = [];
globalThis.appToast = (t) => TOASTS.push(t);

const ASKED = [];
globalThis.fetch = async (url) => {
  ASKED.push(url);
  const r = RESPONSES[url];
  if (!r) throw new Error("no scripted response for " + url);
  if (r.throws) throw new Error("network");
  return { status: r.status, json: async () => r.body };
};

const settle = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)); };
// Read through `byId`, never the NODES map: a drawer that never opened has
// no entries at all, and a report that crashed on one would say nothing about
// the run it was describing.
const report = () => ({
  open: byId("iss-detail").hidden === false && byId("iss-detail").getAttribute("aria-hidden") === "false",
  title: byId("iss-detail-title").textContent,
  sub: byId("iss-detail-sub").textContent,
  contentHidden: byId("iss-detail-content").hidden,
  asked: ASKED,
  toasts: TOASTS,
  url: LOC.href,
  scroll: body.style.overflow,
  rows: byId("iss-tbody").children.map((tr) => tr.attrs["data-id"]),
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
_LIST_URL = "/api/issues/mine?status=open&limit=200"
_LIST_OK = {"status": 200, "body": {"data": [_ROW], "count": 1, "truncated": None}}
#: The endpoint's own wording for a report the caller cannot see. It reads the
#: same whether the id is unknown or belongs to someone else, which is the
#: point (app/api/issues.py::_owned_or_admin).
_MISS = {"status": 404, "body": {"detail": {"error": "issue_not_found", "message": "No issue 'iss_nope' you can see."}}}


def _run(script: str, *, url: str, responses: dict, mode: str = "mine") -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    preamble = (
        f"const MODE = {json.dumps(mode)};\n"
        f"const START_URL = {json.dumps(url)};\n"
        f"const JS_PATH = {json.dumps(str(ISSUE_PAGES_JS))};\n"
        f"const RESPONSES = {json.dumps(responses)};\n"
    )
    out = subprocess.run(
        [node, "--input-type=module", "-e", preamble + _HARNESS + script], capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_BOOT = "boot();\nawait settle();\nemit();\n"


# ── the link opens the drawer ───────────────────────────────────────────────


def test_a_link_by_id_opens_the_drawer():
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_abc123",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": {"status": 200, "body": _ROW}},
    )
    assert res["open"] is True
    assert res["contentHidden"] is False
    assert res["title"] == "#42 Tables render raw while streaming"
    assert "/api/issues/iss_abc123" in res["asked"]
    assert res["toasts"] == [], "a report that opened is not an error"


def test_a_link_by_number_opens_the_same_drawer():
    """`GET /api/issues/{id}` resolves `iss_…` and the number interchangeably
    (issue_reports_pg.py::get), so the link works with whichever one the
    sender had. Nothing in the client tells them apart — the ref goes to the
    endpoint as given, which is exactly why both spellings work."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=42",
        responses={_LIST_URL: _LIST_OK, "/api/issues/42": {"status": 200, "body": _ROW}},
    )
    assert res["open"] is True
    assert res["title"] == "#42 Tables render raw while streaming"
    assert "/api/issues/42" in res["asked"]


def test_the_admin_queue_takes_the_same_link():
    """Both pages are the same module; the operator mirror points at the
    admin queue, so the link has to work there too."""
    res = _run(
        _BOOT,
        url="https://x.example.com/admin/issues?report=42",
        responses={
            "/api/admin/issues?status=open&limit=200": {"status": 200, "body": {"data": [], "count": 0}},
            "/api/issues/42": {"status": 200, "body": _ROW},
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
            "/api/issues/iss_abc123": {"status": 200, "body": _ROW},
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


def test_an_unreachable_report_lands_on_the_list():
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_nope",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_nope": _MISS},
    )
    assert res["open"] is False, "no drawer parked on an error the reader cannot act on"
    assert res["tableHidden"] is False and res["rows"] == ["iss_abc123"], "the list is what they get instead"
    assert res["scroll"] == "", "and it scrolls — the drawer's body lock is released"


def test_the_miss_says_only_what_the_server_said():
    """The 404 is deliberately identical for an id that does not exist and one
    that belongs to someone else, so passing its wording through claims
    nothing about which. The client must not embroider it into "you do not
    have access", which would confirm the report exists."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_nope",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_nope": _MISS},
    )
    assert [t["msg"] for t in res["toasts"]] == ["No issue 'iss_nope' you can see."]
    assert [t["kind"] for t in res["toasts"]] == ["warn"]


def test_the_fallback_wording_asserts_nothing_either():
    """When the 404 carries no readable body there is no server sentence to
    pass through, and the client's own fallback is the whole message. It says
    the report is not available — not that it exists, not that it is hidden."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_nope",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_nope": {"status": 404, "body": None}},
    )
    assert [t["msg"] for t in res["toasts"]] == ["That report isn't available."]


def test_a_dead_link_is_dropped_from_the_address_bar():
    """Otherwise a reload re-runs the miss, and the reader gets the same toast
    every time they refresh a page they are only trying to use."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_nope",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_nope": _MISS},
    )
    assert res["url"] == "https://x.example.com/me/issues"


def test_a_dropped_connection_is_not_reported_as_a_missing_report():
    """A link that could not be fetched is not a link to nothing. The drawer
    keeps its own "couldn't load" state here rather than closing and claiming
    the report is unavailable."""
    res = _run(
        _BOOT,
        url="https://x.example.com/me/issues?report=iss_abc123",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": {"throws": True}},
    )
    assert res["open"] is True
    assert res["title"] == "Couldn't load"
    assert res["url"].endswith("?report=iss_abc123"), "the link is still worth retrying"


# ── the address bar follows the open drawer ─────────────────────────────────


def test_opening_by_click_makes_the_url_copyable():
    """The point of the feature is a link to one report; a reader who found it
    by clicking should be able to copy the address bar and send it, without a
    separate Copy-link affordance to notice."""
    res = _run(
        """
boot();
await settle();
NODES["iss-tbody"].children[0].dispatch("click");
await settle();
emit();
""",
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": {"status": 200, "body": _ROW}},
    )
    assert res["open"] is True
    assert res["title"] == "#42 Tables render raw while streaming"
    assert res["url"] == "https://x.example.com/me/issues?report=iss_abc123"


def test_closing_takes_the_param_back_out():
    res = _run(
        """
boot();
await settle();
NODES["iss-tbody"].children[0].dispatch("click");
await settle();
NODES["iss-detail"].dispatch("click", {target: {closest: (s) => ({})}});
emit();
""",
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": {"status": 200, "body": _ROW}},
    )
    assert res["open"] is False
    assert res["url"] == "https://x.example.com/me/issues", "a reload lands on the list, not on a reopened drawer"


def test_the_readers_own_filter_survives_a_report_link():
    """`?report=` is one key among whatever else the URL carries. Rewriting
    the whole query string would drop the rest."""
    res = _run(
        """
boot();
await settle();
NODES["iss-tbody"].children[0].dispatch("click");
await settle();
emit();
""",
        url="https://x.example.com/me/issues?tab=mine",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": {"status": 200, "body": _ROW}},
    )
    assert res["url"] == "https://x.example.com/me/issues?tab=mine&report=iss_abc123"


def test_the_click_path_still_opens_what_was_clicked():
    """No regression: the row's own id is what is fetched and rendered, with
    the deep-link branch out of the way."""
    res = _run(
        """
boot();
await settle();
NODES["iss-tbody"].children[1].dispatch("click");
await settle();
emit();
""",
        url="https://x.example.com/me/issues",
        responses={
            _LIST_URL: {
                "status": 200,
                "body": {"data": [_ROW, {**_ROW, "id": "iss_second", "number": 43, "title": "Second"}], "count": 2},
            },
            "/api/issues/iss_second": {"status": 200, "body": {**_ROW, "id": "iss_second", "number": 43, "title": "Second"}},
        },
    )
    assert res["title"] == "#43 Second"
    assert res["asked"] == [_LIST_URL, "/api/issues/iss_second"]
    assert res["url"] == "https://x.example.com/me/issues?report=iss_second"


def test_the_drawer_never_becomes_a_history_entry():
    """`pushState` throws in the harness. This page wires no `popstate`
    handler, so a history entry per open would leave Back doing nothing
    visible until it had walked back through every report the reader looked
    at. `replaceState` keeps Back meaning "leave this page", as it does
    today."""
    res = _run(
        """
boot();
await settle();
NODES["iss-tbody"].children[0].dispatch("click");
await settle();
NODES["iss-detail"].dispatch("click", {target: {closest: () => ({})}});
emit();
""",
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK, "/api/issues/iss_abc123": {"status": 200, "body": _ROW}},
    )
    assert res["url"] == "https://x.example.com/me/issues"


def test_an_unparseable_location_costs_the_page_nothing():
    """Both helpers are wrapped: a location that will not round-trip through
    `URL` must not take the list down with it."""
    res = _run(
        """
globalThis.location = {get href() { throw new Error("hostile"); }};
boot();
await settle();
process.stdout.write(JSON.stringify({rows: NODES["iss-tbody"].children.map((t) => t.attrs["data-id"])}));
""",
        url="https://x.example.com/me/issues",
        responses={_LIST_URL: _LIST_OK},
    )
    assert res["rows"] == ["iss_abc123"]


# ── the server half of the same promise ─────────────────────────────────────


def test_the_404_is_the_same_whether_the_report_is_missing_or_someone_elses(monkeypatch):
    """The client passes the server's sentence through verbatim, so the
    sentence is what must not leak. An unknown id and a report owned by
    someone else have to be indistinguishable, or `?report=` turns the drawer
    into an existence oracle for anyone who can guess an id."""
    from fastapi import HTTPException

    import app.api.issues as issues

    monkeypatch.setattr(issues, "is_user_admin", lambda _uid: False)
    user = {"id": "u_me", "email": "me@example.com"}

    class Repo:
        def __init__(self, row):
            self._row = row

        def get(self, ref):
            return self._row

    def refuse(repo) -> HTTPException:
        with pytest.raises(HTTPException) as exc:
            issues._owned_or_admin(repo, "iss_x", user)
        return exc.value

    missing = refuse(Repo(None))
    theirs = refuse(Repo({"id": "iss_x", "number": 7, "created_by": "u_someone_else"}))

    assert missing.status_code == theirs.status_code == 404
    assert missing.detail == theirs.detail
