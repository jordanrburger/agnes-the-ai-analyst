"""``/me/issues`` and ``/admin/issues`` — the reporter and admin-queue web
pages for issue reports (issue reporting, step 3 of the design, pulled
forward on its own — see docs/superpowers/specs/2026-09-09-issue-reporting-
step1-design.md). Both are static shells: list/detail/comment/resolve are
fetched client-side from the EXISTING JSON API (app/api/issues.py) by
js/issue_pages.js, so these tests only cover the two new page ROUTES —
gating, chrome, and that the shell wires the right JS/markup for its mode.

Issue reports are a Postgres-only table pair (A3 PG-first ratchet), so both
routes are gated on ``_issue_reporting_available()`` — same flag, same
reasoning, as the rail's "Report a problem" button
(tests/test_issue_dialog_template.py). Patches
``app.web.router._issue_reporting_available`` directly rather than
``src.repositories.use_pg`` for the same reason that file gives: flipping
``use_pg()`` globally would exercise untested PG code paths other parts of
the page render touch.
"""

from __future__ import annotations

import re


def _auth_client(seeded_app, token: str):
    client = seeded_app["client"]
    client.cookies.set("access_token", token)
    return client


def _headers(html: str) -> list[str]:
    """The list table's header cells, in order. Category is absent from both:
    the seeded instance has no tracker that categorizes. The row's own order
    is pinned in `tests/test_issue_row_identity.py`."""
    thead = html[html.index('id="iss-table"') :]
    thead = thead[: thead.index("</thead>")]
    return re.findall(r"<th>([^<]*)</th>", thead)


class TestMeIssuesPage:
    def test_renders_for_entitled_user(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            resp = client.get("/_legacy/me/issues")
        finally:
            client.cookies.clear()
        assert resp.status_code == 200, resp.text
        html = resp.text

        assert 'id="iss-page"' in html
        assert 'data-mode="mine"' in html
        assert 'id="iss-status-filter"' in html
        assert 'id="iss-detail"' in html
        assert "issue_pages.js" in html
        assert "My reports" in html
        # The reporter's own filings, not the admin queue's Reporter column.
        assert "<th>Reporter</th>" not in html
        assert _headers(html) == ["ID", "Title", "Status", "Updated", "Created"]

    def test_redirects_home_when_reporting_unavailable(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: False)
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            resp = client.get("/me/issues", follow_redirects=False)
        finally:
            client.cookies.clear()
        assert resp.status_code == 302, resp.text
        assert resp.headers["location"] == "/"

    def test_requires_sign_in(self, seeded_app):
        client = seeded_app["client"]
        client.cookies.clear()
        resp = client.get("/me/issues", follow_redirects=False)
        assert resp.status_code in (302, 303, 401)


class TestAdminIssuesPage:
    def test_renders_for_admin(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        client = _auth_client(seeded_app, seeded_app["admin_token"])
        try:
            resp = client.get("/_legacy/admin/issues")
        finally:
            client.cookies.clear()
        assert resp.status_code == 200, resp.text
        html = resp.text

        assert 'id="iss-page"' in html
        assert 'data-mode="admin"' in html
        assert _headers(html) == ["ID", "Title", "Reporter", "Status", "Updated", "Created"]
        assert 'id="iss-resolve-btn"' in html
        assert "issue_pages.js" in html
        assert "Issue reports" in html

    def test_redirects_home_when_reporting_unavailable(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: False)
        client = _auth_client(seeded_app, seeded_app["admin_token"])
        try:
            resp = client.get("/admin/issues", follow_redirects=False)
        finally:
            client.cookies.clear()
        assert resp.status_code == 302, resp.text
        assert resp.headers["location"] == "/"

    def test_refuses_non_admin(self, seeded_app, monkeypatch):
        """require_admin is a FastAPI dependency, so it is resolved (and
        raises) before the handler body's own _issue_reporting_available
        check ever runs — true regardless of the PG-backend flag."""
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            resp = client.get("/admin/issues", follow_redirects=False)
        finally:
            client.cookies.clear()
        assert resp.status_code == 403, resp.text


class TestIssuePagesServeTheSpaShell:
    def test_canonical_paths_serve_the_shell_and_legacy_the_jinja_page(self, seeded_app, monkeypatch):
        from app.web import spa

        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        monkeypatch.setitem(spa.GUARDS, "issue_reports", lambda: True)
        for path, token_key in (("/me/issues", "analyst_token"), ("/admin/issues", "admin_token")):
            client = _auth_client(seeded_app, seeded_app[token_key])
            try:
                spa = client.get(path)
                legacy = client.get(f"/_legacy{path}")
            finally:
                client.cookies.clear()
            assert spa.status_code == legacy.status_code == 200, path
            assert 'id="agnes-spa"' in spa.text and 'id="agnes-bootstrap"' in spa.text, path
            assert 'id="agnes-spa"' not in legacy.text, path
            assert 'id="iss-page"' in legacy.text, path
            assert 'id="iss-page"' not in spa.text, path


class TestAdminNavEntry:
    def test_issue_reports_row_registered(self):
        from app.web.admin_nav import ADMIN_NAV_SECTIONS, _section_entries

        rows = [entry for section in ADMIN_NAV_SECTIONS for entry in _section_entries(section)]
        matches = [r for r in rows if r["href"] == "/admin/issues"]
        assert len(matches) == 1, "expected exactly one /admin/issues entry in ADMIN_NAV_SECTIONS"
        assert matches[0]["when"] == "can_report_issue"

    def test_row_renders_only_when_flag_is_true(self, seeded_app, monkeypatch):
        client = _auth_client(seeded_app, seeded_app["admin_token"])
        try:
            monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
            resp_on = client.get("/admin/users")
            assert resp_on.status_code == 200, resp_on.text
            assert 'href="/admin/issues"' in resp_on.text

            monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: False)
            resp_off = client.get("/admin/users")
            assert resp_off.status_code == 200, resp_off.text
            assert 'href="/admin/issues"' not in resp_off.text
        finally:
            client.cookies.clear()


class TestTheDetailDrawerSurvivesFastClicking:
    """Two rows opened in quick succession must not cross their responses.

    `openDetail` starts a fetch per click and the first to ARRIVE is not
    necessarily the one asked for last. Without a guard the drawer could show
    issue A's text while the comment box and Resolve button still addressed
    issue B, because those read `currentDetailId` (#2402).
    """

    def _source(self) -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_pages.js").read_text(
            encoding="utf-8"
        )

    def test_a_stale_response_is_dropped(self):
        src = self._source()
        assert "if (generation !== detailGeneration) return;" in src, (
            "openDetail must ignore a response that does not belong to the current opening"
        )

    def test_the_guard_is_keyed_on_the_opening_not_the_issue_id(self):
        """Keyed on the id alone, closing and reopening the SAME report let an
        abandoned request back in: its id matches again, so it could land its
        older snapshot over what the second opening had already fetched, or
        over a comment posted since (#2402)."""
        src = self._source()
        assert "var generation = ++detailGeneration;" in src
        # close() must move the counter too, or a response outstanding when
        # the drawer closed is still "current" for the next opening.
        assert "detailGeneration++;" in src
        assert "currentDetailId !== id" not in src, "the id-keyed guard is the one this replaced"

    def test_the_guard_precedes_any_rendering(self):
        """The bail-out has to come BEFORE the handler touches the DOM —
        after `loading.hidden = false` it would already have flickered the
        wrong state onto the active drawer."""
        src = self._source()
        handler = src[
            src.index("getJson('/api/issues/")
            if "getJson('/api/issues/" in src
            else src.index('getJson("/api/issues/') :
        ]
        body = handler[: handler.index("});")]
        guard = body.index("generation !== detailGeneration")
        assert guard < body.index("loading.hidden = true")


class TestTheDrawerIsReachableByAssistiveTech:
    """The panel ships `aria-hidden="true"` so it is out of the accessibility
    tree while closed. Clearing `hidden` and adding `is-open` does not undo
    that, so the state has to be flipped explicitly both ways — otherwise a
    screen-reader user gets a drawer they can see nothing of (review on
    #2402)."""

    def _source(self) -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_pages.js").read_text(
            encoding="utf-8"
        )

    def test_opening_exposes_it_and_closing_hides_it_again(self):
        src = self._source()
        assert 'setAttribute("aria-hidden", "false")' in src
        assert 'setAttribute("aria-hidden", "true")' in src

    def test_the_closed_markup_starts_hidden(self):
        from pathlib import Path

        drawer = (
            Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "_issue_detail_drawer.html"
        ).read_text(encoding="utf-8")
        assert 'aria-hidden="true"' in drawer


class TestEveryAsyncPathIsGuarded:
    """Responses may arrive out of order; none may touch a drawer or table
    that has moved on. The list, the detail fetch, and both actions all pin
    the generation they were started under (#2402)."""

    def _source(self) -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_pages.js").read_text(
            encoding="utf-8"
        )

    def test_the_list_ignores_an_overtaken_response(self):
        src = self._source()
        assert "var generation = ++listGeneration;" in src
        assert "generation !== listGeneration" in src

    def test_every_drawer_action_pins_the_issue_and_the_opening(self):
        """Comment and resolve both used to read `currentDetailId` in their
        callbacks, so a response landing after the user switched reports
        wrote into the wrong drawer — while the server had correctly stored
        it on the original.

        Counted against the number of `postJson(` CALL SITES rather than
        against a hard-coded number. A hard-coded count only fires when
        somebody pins correctly and forgets to bump it, and stays silent on
        the actual bug — a new action that pins nothing leaves the count
        where it was. Tied to the call sites, an unpinned fourth action
        fails here on the day it is written.
        """
        src = self._source()
        actions = src.count('postJson("')  # call sites; the definition is `function postJson(url,`
        assert actions >= 3, "comment, resolve and clear-external at least"
        assert src.count("var issueId = currentDetailId;") == actions
        assert src.count("var generation = detailGeneration;") == actions
        # the request itself must address the pinned id, not the live one
        assert "encodeURIComponent(currentDetailId)" not in src

    def test_a_dropped_connection_never_strands_a_spinner(self):
        """`getJson` rejects on transport failure rather than returning a
        status, so every caller needs a rejection path or the loading state
        outlives the failure."""
        src = self._source()
        assert src.count(".catch(function () {") >= 4
        assert "Couldn't load reports — check your connection." in src
        assert "The report could not be fetched" in src


class TestTheDialogForgetsAFailedAttempt:
    """The global Escape handler hides the dialog without calling this
    module's `close()`, so state only that function cleared came back on the
    next open (#2402)."""

    def test_open_clears_the_fallback_and_any_inline_display(self):
        from pathlib import Path

        src = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_report.js").read_text(
            encoding="utf-8"
        )
        open_body = src[src.index("function open()") : src.index("function close()")]
        assert "fallback.hidden = true" in open_body
        assert 'dlg.style.display = ""' in open_body


class TestAbandonedActionsLeaveTheControlsUsable:
    """The drawer reuses ONE comment button and ONE resolve button for every
    report, so an early return at the stale-generation guard must not skip
    re-enabling them — otherwise switching reports mid-submit left the next
    opening with a dead control until a reload (#2402)."""

    def _source(self) -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_pages.js").read_text(
            encoding="utf-8"
        )

    def test_no_guard_returns_while_the_button_is_still_disabled(self):
        """Encoded as an ordering invariant on the source: every
        stale-generation guard is immediately preceded by the re-enable. The
        inverse order — guard first, restore after — is the bug, and must not
        appear anywhere."""
        src = self._source()
        guard = "if (generation !== detailGeneration)"
        restore = "btn.disabled = false;"

        good = len(re.findall(re.escape(restore) + r"\s*\n\s*" + re.escape(guard), src))
        assert good >= 4, f"expected every action guard to be preceded by a restore, found {good}"

        bad = re.findall(re.escape(guard) + r" return;\s*\n\s*" + re.escape(restore), src)
        assert not bad, "a guard returns before the shared button is re-enabled"


class TestAnOversizedScreenshotFilesNothing:
    """The size check runs BEFORE the report is created.

    Checking it at the upload site still filed the report, told the server to
    expect a screenshot (so the operator mirror waited 20 s for an upload that
    never came), then exited without printing the number — leaving a report
    the reporter did not believe existed, and would file again (#2402)."""

    def _source(self) -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "cli" / "commands" / "issue.py").read_text(encoding="utf-8")

    def test_the_check_precedes_the_create_call(self):
        src = self._source()
        report_body = src[src.index("def report(") : src.index('@issue_app.command("list")')]
        assert report_body.index("_MAX_SCREENSHOT_BYTES") < report_body.index("api_post("), (
            "the size check must run before the report is created, or an oversized file leaves an orphan"
        )

    def test_the_message_says_nothing_was_filed(self):
        assert "Nothing was filed." in self._source()


class TestTheAdminQueueSaysWhenNothingIsMirrored:
    """#2655: reports pile up locally, every row's tracker link is empty, and
    the page that shows them says nothing about why.

    The second surface beside the once-per-process log line in
    ``app/support_config.py``, chosen because an operator reads this page and
    does not tail the log. Same two-part condition as the log: reports exist
    AND the mirror cannot run. An instance that deliberately mirrors nowhere
    and has no reports sees nothing, which is what keeps it from nagging.
    """

    def _render(self, seeded_app, monkeypatch, gap):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        monkeypatch.setattr("app.web.router._support_mirror_gap", lambda: gap)
        client = _auth_client(seeded_app, seeded_app["admin_token"])
        try:
            return client.get("/_legacy/admin/issues").text
        finally:
            client.cookies.clear()

    def test_it_names_the_variables_and_says_what_each_is_for(self, seeded_app, monkeypatch):
        html = self._render(
            seeded_app,
            monkeypatch,
            [("AGNES_SUPPORT_INTAKE_URL", "the https endpoint"), ("AGNES_SUPPORT_CUTOVER_AT", "the instant")],
        )
        assert "Some reports here are waiting for a tracker" in html
        assert "AGNES_SUPPORT_INTAKE_URL" in html
        assert "the https endpoint" in html
        assert "AGNES_SUPPORT_CUTOVER_AT" in html
        assert "the instant" in html

    def test_nothing_renders_when_there_is_no_gap(self, seeded_app, monkeypatch):
        html = self._render(seeded_app, monkeypatch, [])
        assert "Some reports here are waiting for a tracker" not in html
        assert "AGNES_SUPPORT_" not in html

    def test_it_does_not_claim_the_whole_queue(self, seeded_app, monkeypatch):
        """One waiting report does not make every row unmirrored. The notice
        is rendered beside a table that may be showing tracker keys, so it
        speaks for the reports that are waiting and says so."""
        html = self._render(seeded_app, monkeypatch, [("AGNES_SUPPORT_INTAKE_URL", "the https endpoint")])
        assert "Nothing here is mirrored" not in html
        assert "already carrying a tracker key are unaffected" in html

    def test_it_does_not_read_as_a_fault_to_fix(self, seeded_app, monkeypatch):
        """Mirroring nowhere is a valid configuration and most instances are
        in it. The notice answers a question; it must not demand an action."""
        html = self._render(seeded_app, monkeypatch, [("AGNES_SUPPORT_INTAKE_URL", "the https endpoint")])
        assert "is a valid choice" in html

    def test_the_reporter_page_never_shows_it(self, seeded_app, monkeypatch):
        """`/me/issues` is a reporter's own filings. Instance configuration is
        not theirs to see and not theirs to act on.

        Two assertions, because the rendered page alone would stay green if
        somebody added the context key to the `/me/issues` route: the template
        must not reference it either, which is what actually makes the notice
        admin-only rather than a check someone can forget.
        """
        from pathlib import Path

        reporter_template = (
            Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "me_issues.html"
        ).read_text(encoding="utf-8")
        assert "support_mirror_gap" not in reporter_template

        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        monkeypatch.setattr(
            "app.web.router._support_mirror_gap", lambda: [("AGNES_SUPPORT_INTAKE_URL", "the https endpoint")]
        )
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            html = client.get("/_legacy/me/issues").text
        finally:
            client.cookies.clear()
        assert "AGNES_SUPPORT_" not in html


class TestBothPagesOpenOnEveryUnresolvedReport:
    """The filter tab is `active`, not the literal status `open`.

    The list narrows on exact equality server-side, so a tab sending `open`
    would hide a report the support tracker moved to `awaiting_customer` on
    the one screen its reporter opens to find out whether anyone has answered.

    The template is what a CLICK sends, which is why it is asserted here;
    `tests/test_issue_deeplink.py` drives the shipped JS and pins what the
    FIRST load asks for, and the badge each status renders.
    """

    def test_the_open_tab_does_not_filter_on_the_literal_status(self):
        from pathlib import Path

        for page in ("me_issues.html", "admin_issues.html"):
            tabs = (Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / page).read_text(
                encoding="utf-8"
            )
            assert 'data-status="active"' in tabs, page
            assert 'data-status="open"' not in tabs, page
