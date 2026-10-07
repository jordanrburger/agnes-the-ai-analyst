"""The `/me/issues` (and `/admin/issues`) row tells the truth about its ticket.

Three things changed together, and they are one behaviour, not three:

* **No `kind` on any input surface.** Reporters picked it unreliably, so the
  classification that counts is the one triage applies in the support tracker.
  The column and the API field stay — `kind` is ``NOT NULL`` defaulting to
  ``bug``, so with no caller sending one every new report lands as ``bug``,
  the API stays backward compatible, and a programmatic caller (the planned
  ``semantic_feedback`` fold-in as ``kind='wrong_answer'``) still works.
* **`external_category` renders in the slot `kind` used to hold.** Null
  renders as NOTHING, never a default: null means no verdict has been
  reached — filed but not triaged yet, or older than the tracker sending
  categories at all — and a stand-in would be the row inventing one. Whether
  the column exists at all is an instance-wide answer taken server-side
  (`_support_tracker_categorizes`), never read off the rows on screen.
* **`external_key` is the identifier, falling back to `#42`.** A report still
  sitting in the outbound queue has no ticket, so nothing on the row may
  claim one — that includes the admin drawer's "Tracked as …" banner.

The rendering tests EXECUTE the shipped `renderRow` under node against a
minimal fake DOM rather than grepping its source: a grep proves the text is
in the file, not that the cell holds it. The node dependency follows the
precedent in `tests/test_issue_dialog_template.py` and skips when node is
absent. What node cannot reach — the drawer's own DOM-heavy `renderDetail`
— is pinned on the source it ships. The input surfaces are pinned where they
live: the dialog in `tests/test_issue_dialog_template.py`, `--kind` in
`tests/test_cli_issue.py`, the posted MCP payloads in
`tests/test_mcp_issue_tools.py`; only the cross-server signature check is
here, because neither of those files compares the two transports.
"""

from __future__ import annotations

import functools
import json
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_PAGES_JS = _ROOT / "app" / "web" / "static" / "js" / "issue_pages.js"
_REPORT_JS = _ROOT / "app" / "web" / "static" / "js" / "issue_report.js"


@functools.cache
def _pages_js() -> str:
    return _PAGES_JS.read_text(encoding="utf-8")


def _slice(src: str, start: str, end: str) -> str:
    a = src.index(start)
    return src[a : src.index(end, a)]


# ---------------------------------------------------------------------------
# The row, executed
# ---------------------------------------------------------------------------

#: Just enough DOM for `el()` and `renderRow()`: an element that records its
#: text, attributes and children. Deliberately not jsdom — the repo has no
#: such dependency, and the row needs five methods.
_FAKE_DOM = """
function Node(tag) {
  this.tag = tag;
  this.attrs = {};
  this.children = [];
  this.textContent = "";
  this.className = "";
}
Node.prototype.setAttribute = function (k, v) { this.attrs[k] = v; };
Node.prototype.appendChild = function (c) { this.children.push(c); return c; };
Node.prototype.addEventListener = function () {};
var document = { createElement: function (tag) { return new Node(tag); } };
function relTime(iso) { return "3d"; }
function absTime(iso) { return "abs:" + iso; }
function openDetail() {}
"""


@functools.cache
def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


@functools.cache
def _rendered(rows_json: str, is_admin: bool, show_category: bool) -> tuple:
    """Run the shipped `renderRow` over `rows` and report each cell.

    Memoized, and taking a LIST: one `node` spawn costs ~90 ms, which is a
    fast-lane test's entire budget, so each distinct case in this file is one
    spawn rather than one per assertion.
    """
    src = _pages_js()
    harness = (
        _FAKE_DOM
        + "var IS_ADMIN = "
        + ("true" if is_admin else "false")
        + ";\n"
        + "var SHOW_CATEGORY = "
        + ("true" if show_category else "false")
        + ";\n"
        + _slice(src, "function issueRef(row)", "function toast(")
        + _slice(src, "function el(tag, opts)", "function getJson(url)")
        + _slice(src, "function renderRow(row)", "function openDetail(id)")
        + "console.log(JSON.stringify("
        + rows_json
        + ".map(function (row) {\n"
        + "  return renderRow(row).children.map(function (td) {\n"
        + "    return { text: td.textContent, field: td.attrs['data-field'] || null,\n"
        + "             badges: td.children.map(function (b) { return b.textContent; }) };\n"
        + "  });\n"
        + "})));"
    )
    # `check=False` on purpose: a JS syntax error in the harness is a failure
    # of THIS test, and the assertion below reports node's stderr, which a
    # CalledProcessError traceback would bury.
    proc = subprocess.run([_node(), "-e", harness], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return tuple({"cells": cells, "texts": [c["text"] for c in cells]} for cells in json.loads(proc.stdout))


def _render_rows(rows: list[dict], *, is_admin: bool, show_category: bool = True) -> tuple:
    return _rendered(json.dumps(rows), is_admin, show_category)


def _cell(rendered: dict, field: str) -> str:
    for cell in rendered["cells"]:
        if cell["field"] == field:
            return cell["text"]
    raise AssertionError(f"no cell carries data-field={field!r}: {rendered}")


_FILED = {
    "id": "iss_a",
    "number": 42,
    "title": "Tables render raw",
    "status": "open",
    "comment_count": 0,
    "created_at": "2026-09-09T10:00:00Z",
    "external_key": "SUP-123",
    "external_category": "Technical issues",
}
_QUEUED = {
    "id": "iss_b",
    "number": 43,
    "title": "Still in the queue",
    "status": "open",
    "comment_count": 0,
    "created_at": "2026-09-09T10:00:00Z",
    "external_key": None,
    "external_category": None,
}


class TestTheIdentifierColumn:
    def test_a_filed_report_is_named_by_the_trackers_key(self):
        (filed,) = _render_rows([_FILED], is_admin=False)
        assert filed["texts"][0] == "SUP-123"

    def test_a_report_with_no_key_falls_back_to_the_local_number(self):
        """`external_key` is set only once the outbound send LANDS. Every
        report filed before the tracker was connected, and every one still in
        the outbound queue, has none — and `#43` is then the whole truth."""
        (queued,) = _render_rows([_QUEUED], is_admin=False)
        assert queued["texts"][0] == "#43"

    def test_a_queued_report_names_no_ticket_anywhere_on_its_row(self):
        """Not just the identifier cell: nothing in the row may imply that a
        ticket exists for a report the sender has not placed yet."""
        (queued,) = _render_rows([_QUEUED], is_admin=True)
        joined = " ".join(queued["texts"] + [b for c in queued["cells"] for b in c["badges"]]).lower()
        for claim in ("sup-", "tracked", "filed as", "mirrored"):
            assert claim not in joined, f"a queued report's row claims {claim!r}: {queued}"


class TestTheCategoryColumn:
    def test_the_trackers_category_renders_in_the_slot_kind_used_to_hold(self):
        (filed,) = _render_rows([_FILED], is_admin=False)
        assert _cell(filed, "category") == "Technical issues"

    def test_no_category_renders_nothing_not_a_default(self):
        """A dash, "Bug", or "Untriaged" would all be this row inventing a
        verdict nobody reached. Null means only "not pushed since the tracker
        started sending one"."""
        (queued,) = _render_rows([_QUEUED], is_admin=False)
        assert _cell(queued, "category") == ""

    def test_the_stored_kind_never_reaches_the_row(self):
        """`kind` is still on every row (NOT NULL, defaulting to `bug`) — it
        just is not what the column means any more, so a row carrying one
        must not render it."""
        row = dict(_QUEUED, kind="wrong_answer")
        (rendered,) = _render_rows([row], is_admin=False)
        joined = " ".join(rendered["texts"]).lower()
        assert "wrong answer" not in joined and "wrong_answer" not in joined

    def test_the_column_lands_in_the_same_place_in_both_modes(self):
        """The admin queue inserts Reporter between the identifier and the
        category, which is exactly why the cell is found by `data-field` and
        not by index."""
        (mine,) = _render_rows([_FILED], is_admin=False)
        (queue,) = _render_rows([_FILED], is_admin=True)
        assert _cell(mine, "category") == _cell(queue, "category") == "Technical issues"
        assert queue["texts"][1] != "Technical issues"


# ---------------------------------------------------------------------------
# The detail drawer (DOM-heavy; pinned on the source it ships)
# ---------------------------------------------------------------------------


class TestTheDetailDrawerAgrees:
    def test_the_title_uses_the_same_identifier_as_the_row(self):
        body = _slice(_pages_js(), "function renderHeader(row)", "function renderContext(row)")
        assert 'textContent = issueRef(row) + " " + (row.title || "")' in body, (
            "the drawer must name the report the same way the row does, or the same "
            "report reads as two different tickets depending on where you look"
        )
        # The one remaining `#42` in the drawer is the sub-line's, and it is
        # conditional: it appears only to keep the local number reachable when
        # the TITLE is showing a tracker key (see TestTheLocalNumberStaysReachable).
        assert body.count('"#" + row.number') == 1
        assert 'row.external_key ? "#" + row.number' in body

    def test_the_category_badge_is_omitted_rather_than_defaulted(self):
        body = _slice(_pages_js(), "function renderHeader(row)", "function renderContext(row)")
        assert "if (category) badges.appendChild(badge(category));" in body
        assert "kindLabel" not in _pages_js()

    def test_the_tracked_banner_stays_behind_the_key(self):
        """ "Tracked as X — resolve it in the support tracker" is a promise
        about a ticket, so it may only render once `external_key` names one."""
        body = _slice(_pages_js(), "function renderResolve(row)", "function renderComments(")
        tracked = body.index('"Tracked as "')
        branch = body.index("} else if (row.external_key) {")
        assert branch < tracked < body.index("} else {", branch), (
            "the Tracked-as banner must sit inside the external_key branch"
        )


# ---------------------------------------------------------------------------
# `kind` is gone from every input surface
# ---------------------------------------------------------------------------


class TestTheWebDialogNoLongerAsks:
    def test_the_post_body_carries_no_kind(self):
        src = _REPORT_JS.read_text(encoding="utf-8")
        payload = _slice(src, "var payload = {", 'return fetch("/api/issues"')
        assert "kind" not in payload, (
            "the browser must send no kind at all \u2014 the server's NOT NULL default is what "
            "decides, so a client-side default here would just be the picker again"
        )
        assert 'input[name="issue-kind"]' not in src


class TestTheMcpToolsNoLongerAsk:
    @pytest.mark.parametrize("path", ["app/api/mcp/foundation_tools.py", "cli/mcp/server.py"])
    def test_report_issue_takes_no_kind_on_either_server(self, path: str):
        """Both transports or neither: an agent's contract must not depend on
        which MCP server it happened to reach."""
        import ast

        tree = ast.parse((_ROOT / path).read_text(encoding="utf-8"))
        found = [
            n
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "report_issue"
        ]
        assert len(found) == 1, f"{path}: expected exactly one report_issue tool"
        assert "kind" not in [a.arg for a in found[0].args.args]


class TestAColumnThatCanNeverFillStaysOffTheTable:
    """`external_category` has exactly one writer: the inbound push at
    `POST /api/support/changes`, which needs `support.push_secret`. On an
    instance with no tracker pushing, the column is blank on every row for
    ever — so the decision is a CONFIGURATION answer, taken once server-side.

    Deciding it from the rows currently on screen would have made the column
    appear and disappear with the status filter: on **Open**, where nothing
    has been triaged yet, the table would silently lose a column.
    """

    def test_the_header_cell_is_gated_on_the_configuration_flag(self):
        for page in ("me_issues.html", "admin_issues.html"):
            html = (_ROOT / "app" / "web" / "templates" / page).read_text(encoding="utf-8")
            assert "{% if support_tracker_categorizes %}<th>Category</th>{% endif %}" in html, page

    def test_the_body_cells_read_the_same_fact_as_the_header(self):
        """One flag, stamped on the shell, read by both — not two sources that
        can disagree and shift the table out of its heading."""
        src = _pages_js()
        assert 'var SHOW_CATEGORY = root.getAttribute("data-category") === "1";' in src
        row = _slice(src, "function renderRow(row)", "function openDetail(id)")
        assert "if (SHOW_CATEGORY) {" in row
        for page, mode in (("me_issues.html", "mine"), ("admin_issues.html", "admin")):
            html = (_ROOT / "app" / "web" / "templates" / page).read_text(encoding="utf-8")
            assert (
                f'data-mode="{mode}"' in html
                and 'data-category="{{ 1 if support_tracker_categorizes else 0 }}"' in html
            )

    def test_the_cell_is_omitted_entirely_not_blanked(self):
        (filed,) = _render_rows([_FILED], is_admin=False, show_category=False)
        assert len(filed["cells"]) == 5
        assert "Technical issues" not in filed["texts"]

    def test_the_page_passes_the_flag_through(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        monkeypatch.setattr("app.web.router._support_tracker_categorizes", lambda: False)
        client = seeded_app["client"]
        client.cookies.set("access_token", seeded_app["analyst_token"])
        try:
            off = client.get("/_legacy/me/issues").text
            monkeypatch.setattr("app.web.router._support_tracker_categorizes", lambda: True)
            on = client.get("/_legacy/me/issues").text
        finally:
            client.cookies.clear()
        assert "<th>Category</th>" not in off and 'data-category="0"' in off
        assert "<th>Category</th>" in on and 'data-category="1"' in on


class TestTheLocalNumberStaysReachable:
    """`repo.get()` resolves a number or an `iss_…` id — never `SUP-123`. So
    a page that shows only the tracker's key hands the reporter an identifier
    `agnes issue show` and the `get_issue` MCP tool both answer 404 for.
    """

    def test_the_cli_header_leads_with_the_number_not_the_key(self):
        from cli.commands.issue import _header_line

        filed = _header_line(
            {
                "number": 42,
                "external_key": "SUP-123",
                "external_category": "Technical issues",
                "status": "open",
                "created_at": "2026-09-09T10:00:00Z",
                "created_by_email": "a@example.com",
            }
        )
        assert filed.startswith("#42 \u00b7 SUP-123 \u00b7 Technical issues \u00b7 open \u00b7 filed")

    def test_the_cli_header_names_no_ticket_and_no_category_when_there_is_none(self):
        from cli.commands.issue import _header_line

        queued = _header_line(
            {
                "number": 43,
                "external_key": None,
                "external_category": None,
                "status": "open",
                "created_at": "2026-09-09T10:00:00Z",
                "created_by": "u1",
            }
        )
        assert queued.startswith("#43 \u00b7 open \u00b7 filed")
        assert "None" not in queued

    def test_both_cli_groups_share_one_header_and_one_truncation(self):
        """`agnes issue show` and `agnes admin issue show` print the same
        report; a second copy of the rule is how they drift."""
        from cli.commands.admin_issue import _fit as admin_fit
        from cli.commands.admin_issue import _header_line as admin_header
        from cli.commands.issue import _fit, _header_line

        row = {"number": 7, "external_key": "SUP-9", "status": "open", "created_at": "t", "created_by": "u"}
        assert admin_header(row) == _header_line(row)
        assert admin_fit("Technical issues", 12) == _fit("Technical issues", 12) == "Technical \u2026"


class TestTheAgentReadingTheTableIsToldTheSameThing:
    """`agnes_issues` is how an agent answers "what have I reported?".

    Its `kind` column description still listed five values as if a reporter
    chose one, which is now a constant — and an agent reading that would
    classify a report by it. What a report IS lives in `external_category`,
    and what identifies it in `external_key`.
    """

    def _columns(self) -> dict:
        from connectors.internal.access import INTERNAL_TABLES_BY_ID

        return INTERNAL_TABLES_BY_ID["agnes_issues"].column_descriptions

    def test_kind_no_longer_advertises_a_picker(self):
        kind = self._columns()["kind"]
        assert "wrong_answer" not in kind and "question | other" not in kind
        assert "external_category" in kind, "it must point at what classifies a report now"

    def test_the_two_columns_the_row_renders_are_documented(self):
        cols = self._columns()
        for column in ("external_key", "external_category"):
            assert cols.get(column), f"agnes_issues.{column} has no description"
            assert "NULL" in cols[column], (
                f"{column}'s description must say what null means — an agent that reads a null as "
                "'untracked' or invents a default is the same mistake the row itself avoids"
            )


class TestRetiringATrackerDoesNotHideWhatItAlreadyWrote:
    """The configuration answers "can a category arrive NEXT", which is not
    the same question as "is one already stored". An operator who retires the
    tracker turns the inbound push off and every category it wrote stays on
    its rows; hiding the column then takes real, still-true data off the page.
    """

    def test_a_configured_tracker_alone_is_enough(self, monkeypatch):
        from app.web.router import _support_tracker_categorizes

        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", "push-secret-for-tests-" + "x" * 16)
        # No repo call needed, so a backend that cannot answer is irrelevant.
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo", lambda: (_ for _ in ()).throw(AssertionError("must not be asked"))
        )
        assert _support_tracker_categorizes() is True

    def test_a_stored_category_alone_is_enough(self, monkeypatch):
        """The retired-tracker case: push off, categories still on the rows."""
        from app.web.router import _support_tracker_categorizes

        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        monkeypatch.setattr("app.support_config._get_value", lambda *a, **k: None)
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo", lambda: type("R", (), {"any_external_category": lambda self: True})()
        )
        assert _support_tracker_categorizes() is True

    def test_neither_is_the_only_way_to_hide_the_column(self, monkeypatch):
        from app.web.router import _support_tracker_categorizes

        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        monkeypatch.setattr("app.support_config._get_value", lambda *a, **k: None)
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo",
            lambda: type("R", (), {"any_external_category": lambda self: False})(),
        )
        assert _support_tracker_categorizes() is False

    def test_an_unreadable_config_still_asks_what_is_stored(self, monkeypatch):
        """The two questions are independent. A config read that raised says
        nothing about the categories already on the rows, so it must not
        short-circuit to "no" the way a missing secret does."""
        from app.web.router import _support_tracker_categorizes

        def _boom(*a, **k):
            raise RuntimeError("config unreadable")

        monkeypatch.setattr("app.support_config.configured", _boom)
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo", lambda: type("R", (), {"any_external_category": lambda self: True})()
        )
        assert _support_tracker_categorizes() is True

    def test_an_unreadable_backend_hides_the_column_rather_than_breaking_the_page(self, monkeypatch):
        from app.web.router import _support_tracker_categorizes

        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        monkeypatch.setattr("app.support_config._get_value", lambda *a, **k: None)
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo", lambda: (_ for _ in ()).throw(RuntimeError("no backend"))
        )
        assert _support_tracker_categorizes() is False


class TestTheGapIsOnlyReportedWhenItIsConfusing:
    """``_support_mirror_gap`` itself: the page's half of the two-part
    condition, and the failure posture of both reads it depends on."""

    def _gap(self, monkeypatch, *, gap, count, cutover=None):
        """Returns ``(answer, calls)`` where ``calls`` holds the ``cutover_at``
        of each repo read.

        The calls are recorded rather than just the answer because two things
        cannot be seen from the return value: `_support_mirror_gap` swallows
        exceptions by design, so a repo that raises cannot prove it was never
        reached; and a repo read given the wrong cutover answers a different
        question while looking identical.
        """
        from app.web import router

        monkeypatch.setattr("app.support_config.outbound_gap", lambda: gap)
        monkeypatch.setattr("app.support_config.cutover_at", lambda: cutover)
        calls = []

        class _Repo:
            def has_unmirrored(self, *, cutover_at):
                calls.append(cutover_at)
                if isinstance(count, Exception):
                    raise count
                return count

        monkeypatch.setattr("src.repositories.issue_reports_repo", lambda: _Repo())
        return router._support_mirror_gap(), calls

    def test_a_gap_with_reports_behind_it_is_reported(self, monkeypatch):
        answer, _ = self._gap(monkeypatch, gap=[("AGNES_SUPPORT_INTAKE_URL", "why")], count=4)
        assert answer == [("AGNES_SUPPORT_INTAKE_URL", "why")]

    def test_an_instance_with_nothing_waiting_is_not_ambiguous(self, monkeypatch):
        answer, _ = self._gap(monkeypatch, gap=[("AGNES_SUPPORT_INTAKE_URL", "why")], count=0)
        assert answer == []

    def test_the_configured_cutover_reaches_the_read(self, monkeypatch):
        """A report older than a configured cutover is excluded from delivery
        for ever, so it is not a backlog the named variables could drain. The
        boundary is only applied if it actually arrives at the query."""
        from datetime import UTC, datetime

        when = datetime(2026, 9, 15, tzinfo=UTC)
        _, calls = self._gap(monkeypatch, gap=[("AGNES_SUPPORT_CUTOVER_AT", "why")], count=1, cutover=when)
        assert calls == [when]

    def test_no_cutover_chosen_yet_applies_no_boundary(self, monkeypatch):
        _, calls = self._gap(monkeypatch, gap=[("AGNES_SUPPORT_INTAKE_URL", "why")], count=1, cutover=None)
        assert calls == [None]

    def test_a_configured_instance_never_counts_anything(self, monkeypatch):
        """The read is a query on every load of this page and only a gap can
        make its answer matter, so a working mirror must not pay for it."""
        answer, calls = self._gap(monkeypatch, gap=[], count=4)
        assert answer == []
        assert calls == [], "the repo was reached on an instance whose mirror works"

    def test_unreadable_app_state_says_nothing_rather_than_guessing(self, monkeypatch):
        answer, calls = self._gap(monkeypatch, gap=[("AGNES_SUPPORT_INTAKE_URL", "why")], count=RuntimeError("no pg"))
        assert answer == []
        assert len(calls) == 1


class TestTheColumnOrder:
    """The row and the header are two files, so the order is pinned on the
    row here and on the header in `tests/test_issue_pages.py`. Updated before
    Created: the one a reader scans for is what moved."""

    def test_a_reporters_row(self):
        (row,) = _render_rows([{**_FILED, "last_activity_at": "2026-09-10T10:00:00Z"}], is_admin=False)
        # The status cell's text is its badge's, which the harness reports apart.
        assert row["texts"] == ["SUP-123", "Tables render raw", "Technical issues", "", "3d", "3d"]
        assert row["cells"][3]["badges"] == ["Open"]
        assert [c["field"] for c in row["cells"]][-2:] == ["updated", "created"]

    def test_the_admin_queue_names_the_reporter_after_the_title(self):
        (row,) = _render_rows([{**_FILED, "created_by_email": "ana@example.com"}], is_admin=True)
        assert row["texts"][:3] == ["SUP-123", "Tables render raw", "ana@example.com"]
        assert len(row["texts"]) == 7

    def test_updated_is_last_activity_and_falls_back_to_created(self):
        """A report nobody has touched since filing has no separate activity,
        and a blank cell would read as missing data."""
        (row,) = _render_rows([_FILED], is_admin=False)
        assert row["texts"][-2:] == ["3d", "3d"]
