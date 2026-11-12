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

The rendering of the row is pinned by the React page's own tests. The input
surfaces are pinned where they
live: the dialog in `tests/test_issue_dialog_template.py`, `--kind` in
`tests/test_cli_issue.py`, the posted MCP payloads in
`tests/test_mcp_issue_tools.py`; only the cross-server signature check is
here, because neither of those files compares the two transports.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_REPORT_JS = _ROOT / "app" / "web" / "static" / "js" / "issue_report.js"


def _slice(src: str, start: str, end: str) -> str:
    a = src.index(start)
    return src[a : src.index(end, a)]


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

    def test_the_cli_header_says_when_the_ticket_is_closed_and_what_it_follows(self):
        from cli.issue_render import header_line

        row = {"number": 7, "status": "resolved", "created_at": "2026-10-07T10:00:00Z", "created_by": "u1"}
        assert header_line({**row, "external_replies_closed": True}).startswith(
            "#7 \u00b7 resolved \u00b7 ticket closed \u00b7 filed"
        )
        assert "ticket closed" not in header_line({**row, "external_replies_closed": False})
        moved = {**row, "external_key": "EXT-42", "external_key_history": ["EXT-9"]}
        assert header_line(moved).startswith("#7 \u00b7 EXT-42 \u00b7 follows EXT-9 \u00b7 resolved")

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
        from app.web.route_helpers import support_tracker_categorizes

        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", "push-secret-for-tests-" + "x" * 16)
        # No repo call needed, so a backend that cannot answer is irrelevant.
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo", lambda: (_ for _ in ()).throw(AssertionError("must not be asked"))
        )
        assert support_tracker_categorizes() is True

    def test_a_stored_category_alone_is_enough(self, monkeypatch):
        """The retired-tracker case: push off, categories still on the rows."""
        from app.web.route_helpers import support_tracker_categorizes

        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        monkeypatch.setattr("app.support_config._get_value", lambda *a, **k: None)
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo", lambda: type("R", (), {"any_external_category": lambda self: True})()
        )
        assert support_tracker_categorizes() is True

    def test_neither_is_the_only_way_to_hide_the_column(self, monkeypatch):
        from app.web.route_helpers import support_tracker_categorizes

        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        monkeypatch.setattr("app.support_config._get_value", lambda *a, **k: None)
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo",
            lambda: type("R", (), {"any_external_category": lambda self: False})(),
        )
        assert support_tracker_categorizes() is False

    def test_an_unreadable_config_still_asks_what_is_stored(self, monkeypatch):
        """The two questions are independent. A config read that raised says
        nothing about the categories already on the rows, so it must not
        short-circuit to "no" the way a missing secret does."""
        from app.web.route_helpers import support_tracker_categorizes

        def _boom(*a, **k):
            raise RuntimeError("config unreadable")

        monkeypatch.setattr("app.support_config.configured", _boom)
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo", lambda: type("R", (), {"any_external_category": lambda self: True})()
        )
        assert support_tracker_categorizes() is True

    def test_an_unreadable_backend_hides_the_column_rather_than_breaking_the_page(self, monkeypatch):
        from app.web.route_helpers import support_tracker_categorizes

        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        monkeypatch.setattr("app.support_config._get_value", lambda *a, **k: None)
        monkeypatch.setattr(
            "src.repositories.issue_reports_repo", lambda: (_ for _ in ()).throw(RuntimeError("no backend"))
        )
        assert support_tracker_categorizes() is False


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
        from app.web import route_helpers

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
        return route_helpers.support_mirror_gap(), calls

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
