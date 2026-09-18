"""The `/me/issues` (and `/admin/issues`) row tells the truth about its ticket.

Three things changed together, and they are one behaviour, not three:

* **No `kind` on any input surface.** Reporters picked it unreliably, so the
  classification that counts is the one triage applies in the support tracker.
  The column and the API field stay — `kind` is ``NOT NULL`` defaulting to
  ``bug``, so with no caller sending one every new report lands as ``bug``,
  the API stays backward compatible, and a programmatic caller (the planned
  ``semantic_feedback`` fold-in as ``kind='wrong_answer'``) still works.
* **`external_category` renders in the slot `kind` used to hold.** Null
  renders as NOTHING, never a default: null means only "this row has not been
  pushed since the tracker started sending a category", a shrinking set of
  legacy rows, and a stand-in would be the row inventing a verdict.
* **`external_key` is the identifier, falling back to `#42`.** A report still
  sitting in the outbound queue has no ticket, so nothing on the row may
  claim one — that includes the admin drawer's "Tracked as …" banner.

The rendering tests EXECUTE the shipped `renderRow` under node against a
minimal fake DOM rather than grepping its source: a grep proves the text is
in the file, not that the cell holds it. The node dependency follows the
precedent in `tests/test_issue_dialog_template.py` and skips when node is
absent. What node cannot reach — the drawer's own DOM-heavy `renderDetail`,
and the dialog/CLI/MCP input surfaces — is pinned at its own layer.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_PAGES_JS = _ROOT / "app" / "web" / "static" / "js" / "issue_pages.js"
_REPORT_JS = _ROOT / "app" / "web" / "static" / "js" / "issue_report.js"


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
function openDetail() {}
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def _any_category(rows: list[dict]) -> bool:
    """Run the shipped `anyCategory` over `rows`."""
    src = _pages_js()
    harness = (
        _slice(src, "function issueRef(row)", "function anyCategory(rows)")
        + _slice(src, "function anyCategory(rows)", "// Applied to the header cell")
        + "console.log(JSON.stringify(anyCategory(" + json.dumps(rows) + ")));"
    )
    proc = subprocess.run([_node(), "-e", harness], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _render_rows(rows: list[dict], *, is_admin: bool) -> list[dict]:
    """Run the shipped `renderRow` over `rows` and report each cell."""
    node = _node()
    src = _pages_js()
    harness = (
        _FAKE_DOM
        + "var IS_ADMIN = " + ("true" if is_admin else "false") + ";\n"
        + _slice(src, "function issueRef(row)", "function toast(")
        + _slice(src, "function el(tag, opts)", "function getJson(url)")
        + _slice(src, "function renderRow(row)", "// ── Detail drawer")
        + "var out = " + json.dumps(rows) + ".map(function (row) {\n"
        + "  var tr = renderRow(row);\n"
        + "  var cells = tr.children.map(function (td) {\n"
        + "    return { text: td.textContent, field: td.attrs['data-field'] || null,\n"
        + "             badges: td.children.map(function (b) { return b.textContent; }) };\n"
        + "  });\n"
        + "  return { cells: cells, texts: cells.map(function (c) { return c.text; }) };\n"
        + "});\n"
        + "console.log(JSON.stringify(out));"
    )
    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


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
        body = _slice(_pages_js(), "function renderDetail(row)", "function renderContext(row)")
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
        body = _slice(_pages_js(), "function renderDetail(row)", "function renderContext(row)")
        assert "if (category) badges.appendChild(badge(category));" in body
        assert "kindLabel" not in _pages_js()

    def test_the_tracked_banner_stays_behind_the_key(self):
        """"Tracked as X — resolve it in the support tracker" is a promise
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
    def test_the_rendered_dialog_has_no_kind_picker(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        client = seeded_app["client"]
        client.cookies.set("access_token", seeded_app["analyst_token"])
        try:
            html = client.get("/library").text
        finally:
            client.cookies.clear()
        assert 'id="issue-dialog"' in html, "the dialog itself must still render"
        assert 'name="issue-kind"' not in html
        assert "issue-dialog__kind" not in html

    def test_the_post_body_carries_no_kind(self):
        src = _REPORT_JS.read_text(encoding="utf-8")
        payload = _slice(src, "var payload = {", "return fetch(\"/api/issues\"")
        assert "kind" not in payload, (
            "the browser must send no kind at all — the server's NOT NULL default is what "
            "decides, so a client-side default here would just be the picker again"
        )
        assert 'input[name="issue-kind"]' not in src


class TestTheCliNoLongerAsks:
    def test_report_has_no_kind_option(self):
        from typer.testing import CliRunner

        from cli.main import app

        result = CliRunner().invoke(app, ["issue", "report", "x", "--kind", "bug"])
        assert result.exit_code == 2
        assert "No such option: --kind" in result.stderr

    def test_the_request_body_carries_no_kind(self):
        src = (_ROOT / "cli" / "commands" / "issue.py").read_text(encoding="utf-8")
        assert '"kind"' not in src


class TestTheMcpToolsNoLongerAsk:
    @pytest.mark.parametrize(
        "path", ["app/api/mcp/foundation_tools.py", "cli/mcp/server.py"]
    )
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
    """`external_category` is written only by an inbound push from a
    configured support tracker. An instance that never connected one — the
    default — would otherwise ship a Category column blank on every row for
    ever, which is worse than no column.
    """

    def test_no_row_carries_a_category(self):
        assert _any_category([_QUEUED, dict(_QUEUED, id="iss_c", number=44)]) is False

    def test_an_empty_page_is_not_a_reason_to_show_it(self):
        assert _any_category([]) is False

    def test_one_triaged_row_is_enough(self):
        assert _any_category([_QUEUED, _FILED]) is True

    def test_the_header_and_the_body_cells_move_together(self):
        """Hiding one without the other shifts the table a column out of its
        heading — a worse lie than the blank column it was fixing."""
        body = _slice(_pages_js(), "function applyCategoryColumn(rows)", "function toast(")
        assert 'getElementById("iss-col-category")' in body
        assert '[data-field="category"]' in body
        assert body.count("hidden = hide") == 2, "the header cell and the body cells must both move"
        assert "cells[i].hidden = hide" in body

    def test_the_header_cell_is_addressable_on_both_pages(self):
        for page in ("me_issues.html", "admin_issues.html"):
            html = (_ROOT / "app" / "web" / "templates" / page).read_text(encoding="utf-8")
            assert '<th id="iss-col-category">Category</th>' in html, page

    def test_the_list_decides_after_the_rows_are_in_the_dom(self):
        """`applyCategoryColumn` reads the rendered cells, so it has to run
        after the append loop, not before it."""
        body = _slice(_pages_js(), "function loadList()", "function renderRow(row)")
        assert body.index("tbody.appendChild(renderRow(row))") < body.index("applyCategoryColumn(rows)")


class TestTheLocalNumberStaysReachable:
    """`repo.get()` resolves a number or an `iss_…` id — never `SUP-123`. So
    a page that shows only the tracker's key hands the reporter an identifier
    `agnes issue show` and the `get_issue` MCP tool both answer 404 for.
    """

    def test_the_drawer_sub_carries_the_number_when_the_title_carries_the_key(self):
        body = _slice(_pages_js(), "function renderDetail(row)", "function renderContext(row)")
        assert '(row.external_key ? "#" + row.number + " \u00b7 " : "")' in body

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


class TestTheOperatorMirrorStatesNoClassification:
    """The chat summary used to open "New issue #42 (bug)". With no caller
    sending a kind the parenthetical was a constant, printed in the one place
    an operator reads it as a verdict."""

    def test_the_headline_carries_no_kind(self):
        from app.services.issue_notifier import build_text

        text = build_text(
            {"id": "iss_a", "number": 42, "title": "Tables render raw", "created_by_email": "a@example.com"},
            public_base_url="https://example.com",
        )
        assert text.startswith("New issue #42 from a@example.com")
        assert "bug" not in text
