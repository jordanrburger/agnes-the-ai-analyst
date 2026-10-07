"""``/admin/issues`` surfaces and clears ``external_error``.

``external_error`` is the one stamp in the support mirror with **no
automatic recovery behind it**. A transient failure leaves the row in the
outbound queue and the next tick re-sends; a permanent one stamps this
column, and nothing clears it — so a report parked by a misclassified
failure stays out of the queue until a human acts. Until this page showed
it, a web-only admin could not see that a report was parked, let alone why.

The route it clears through (``POST
/api/admin/issues/{id}/unlink-external``) and everything it releases are
tested against a live database in
``tests/db_pg/test_issue_external_unlink_pg.py``. What is pinned HERE is the
half that lives in the browser: that the queue shows the stamp, that the
drawer shows the tracker's own words rather than a paraphrase, and that the
required ``reason`` is never defaulted, prefilled or skippable — the
mechanism that keeps clearing a deliberate act rather than a convenience
click beside Resolve.

There is no jsdom dependency in this repo, so — following the precedent in
``tests/test_chat_js_feedback.py`` and the rest of
``tests/test_issue_pages.py`` — the JS half is pinned by slicing the shipped
source and asserting on the function bodies rather than by executing them.
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
JS = _ROOT / "app" / "web" / "static" / "js" / "issue_pages.js"
DRAWER = _ROOT / "app" / "web" / "templates" / "_issue_detail_drawer.html"
CSS = _ROOT / "app" / "web" / "static" / "css" / "issue_pages.css"


def _js() -> str:
    return JS.read_text(encoding="utf-8")


def _fn(src: str, name: str) -> str:
    """The body of one top-level ``function name(`` up to the next one.

    The last function in the file is followed by the wiring section rather
    than by another ``function``, so both terminators are tried.
    """
    start = src.index("function " + name + "(")
    ends = [src.find(marker, start + 1) for marker in ("\n  function ", "\n  // \u2500\u2500 Wiring")]
    stop = min((e for e in ends if e != -1), default=len(src))
    return src[start:stop]


def _auth_client(seeded_app, token: str):
    client = seeded_app["client"]
    client.cookies.set("access_token", token)
    return client


class TestTheQueueShowsWhatIsParked:
    """An operator has to be able to see which reports the sender gave up on.

    The words come from the tracker's own refusal (``support_sender``
    builds them as ``"<status> <code> from support intake"``), so they are
    shown verbatim: paraphrasing a refusal is how an operator ends up
    fixing the wrong thing.
    """

    def test_the_list_marks_a_parked_row(self):
        row = _fn(_js(), "renderRow")
        assert "row.external_error" in row, "the queue must mark a parked report"
        assert 'badge("Parked", "danger")' in row

    def test_the_parked_marker_is_admin_only(self):
        """``/me/issues`` renders the same table through the same function.
        A reporter has no business reading the tracker's refusal text."""
        row = _fn(_js(), "renderRow")
        assert "if (IS_ADMIN && row.external_error)" in row, (
            "the parked marker must sit behind the same IS_ADMIN guard as the Reporter cell"
        )

    def test_the_tracker_words_are_never_built_into_markup(self):
        """`external_error` carries a string the TRACKER authored. It goes
        through textContent / setAttribute, never innerHTML — the same rule
        the rest of this file follows for anything a reporter typed."""
        assert ".innerHTML" not in _js()

    def test_the_drawer_shows_the_error_verbatim(self):
        body = _fn(_js(), "renderExternal")
        assert "errBox.textContent = row.external_error || \"\";" in body, (
            "the drawer must show the tracker's own words, not a paraphrase"
        )


class TestClearingIsDeliberate:
    """Clearing hands the report's status back to the local Resolve, so it
    is a transfer of authority, not a convenience. The required ``reason``
    is the mechanism: the UI must not default it, prefill it, or let it be
    skipped."""

    def test_the_button_ships_disabled(self):
        drawer = DRAWER.read_text(encoding="utf-8")
        clear = drawer[drawer.index("iss-external-clear") - 400 : drawer.index("iss-external-clear") + 200]
        assert "disabled=True" in clear, "the clear button must ship disabled until a reason is typed"

    def test_the_reason_field_carries_no_value(self):
        """`ds.drawer_field`'s `value` defaults to empty; passing one here
        would prefill the audit trail's only explanation.

        Sliced from the macro CALL, not from the `id=` argument: a `value=`
        passed before `id=` is exactly the shape that would slip past a
        narrower slice.
        """
        drawer = DRAWER.read_text(encoding="utf-8")
        field = drawer[drawer.index("ds.drawer_field(id=\"iss-external-reason\"") : drawer.index("iss-external-clear")]
        assert "value=" not in field
        assert "optional=True" not in field, "the reason is required, and the label must say so"

    def test_every_render_clears_what_was_typed_before(self):
        """The drawer is one set of controls reused for every report. A
        reason left in the box from the last report would be submitted as
        the explanation for this one.

        And the reset has to precede the EARLY RETURN: hiding the panel does
        not empty it, so resetting only on the visible branch left a typed
        reason and an armed button sitting behind the hidden panel of the
        next report opened.
        """
        body = _fn(_js(), "renderExternal")
        assert "reason.value = \"\";" in body
        assert "btn.disabled = true;" in body
        assert body.index("reason.value") < body.index("box.hidden = true;")
        assert body.index("btn.disabled = true;") < body.index("box.hidden = true;")

    def test_typing_is_what_enables_the_button(self):
        js = _js()
        assert 'getElementById("iss-external-reason")' in js
        wiring = js[js.index("// ── Wiring") :]
        assert 'addEventListener("input"' in wiring
        assert "!reasonInput.value.trim()" in wiring

    def test_the_submit_refuses_a_blank_reason_itself(self):
        """The third guard, and the one that survives someone re-enabling
        the button from a console. The server's `400 missing_reason` is the
        fourth."""
        body = _fn(_js(), "submitClearExternal")
        assert "if (!reason) {" in body
        guard = body.index("if (!reason) {")
        assert guard < body.index("postJson("), "the blank check must precede the request"

    def test_the_request_goes_to_the_unlink_route_with_the_reason(self):
        body = _fn(_js(), "submitClearExternal")
        assert '"/unlink-external"' in body
        assert "{ reason: reason }" in body

    def test_the_action_pins_the_issue_and_the_opening(self):
        """Same rule as comment and resolve: a response landing after the
        admin switched reports must not stamp this report's cleared state
        onto another's panel (#2402)."""
        body = _fn(_js(), "submitClearExternal")
        assert "var issueId = currentDetailId;" in body
        assert "var generation = detailGeneration;" in body
        assert "encodeURIComponent(currentDetailId)" not in body

    def test_the_shared_button_is_restored_before_every_guard_return(self):
        """The shared button must never be left dead for the next report —
        and must never be left ARMED over a blank reason either.

        An unconditional `disabled = false` does the first and breaks the
        second: open another report while a clear is in flight,
        `renderExternal` empties the box, then the response lands and arms
        Clear over nothing. Restoring from the box is what does both jobs.
        """
        body = _fn(_js(), "submitClearExternal")
        assert "btn.disabled = false" not in body, "an unconditional re-enable arms Clear over a blank reason"
        restore = "btn.disabled = !reasonBox.value.trim();"
        assert body.count(restore) == 2, "both the then and the catch must restore it"
        for guard in ("if (generation !== detailGeneration) {", "if (generation !== detailGeneration) return;"):
            assert body.index(restore) < body.index(guard)


class TestThePanelOnlyExistsForAdmins:
    def test_the_admin_queue_renders_it(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        client = _auth_client(seeded_app, seeded_app["admin_token"])
        try:
            html = client.get("/_legacy/admin/issues").text
        finally:
            client.cookies.clear()
        assert 'id="iss-external"' in html
        assert 'id="iss-external-reason"' in html
        assert 'id="iss-external-clear"' in html

    def test_the_reporters_page_does_not(self, seeded_app, monkeypatch):
        """`/me/issues` includes the same drawer partial. The external
        panel is admin-only markup, not admin-only CSS."""
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            html = client.get("/_legacy/me/issues").text
        finally:
            client.cookies.clear()
        assert 'id="iss-external"' not in html
        assert 'id="iss-external-reason"' not in html


class TestTheBannerNoLongerSendsAWebAdminToTheCli:
    """Before this page had the control, the only thing a web-only admin
    could be told was to go and run a CLI command. Leaving that sentence in
    place beside a working button is how an operator ends up doing neither."""

    def test_the_tracked_banner_points_at_the_panel(self):
        body = _fn(_js(), "renderResolve")
        assert "agnes admin issue unlink" not in body
        assert "Use the External tracker panel to clear the external link" in body
        assert "below" not in body, "the panel's position is layout — do not pin it into a sentence"


class TestThePanelSharesTheDrawersBoxStyle:
    """`.iss-external` and `.iss-resolve` are one box, declared once — two
    copies of the same five declarations drift apart the first time either
    panel is restyled.

    Raw-hex/token discipline is NOT re-asserted here:
    ``tests/test_design_system_contract.py`` already sweeps every sheet under
    ``static/css``, and a per-panel copy of that rule would only add a second
    place to fail for an unrelated reason.
    """

    def test_one_declaration_serves_both_panels(self):
        css = CSS.read_text(encoding="utf-8")
        assert ".iss-resolve,\n.iss-external {" in css
        assert css.count(".iss-external {") == 1, "the panel must not re-declare the shared box"


class TestTwoActionsOnOneParkedReportCannotUndoEachOther:
    """A parked report (open, stamped, no key) shows Resolve AND Clear at the
    same time — this PR is what puts them on screen together.

    Each disables only its own button, so both can be in flight at once, and
    both pin the SAME `detailGeneration` because they are the same opening.
    A Clear whose refreshed row was read before a concurrent Resolve
    committed could therefore land last and paint the report open again
    (Devin review on #2642). The fence is the row's own `updated_at`: every
    mutating repository method sets it to `current_timestamp`, so the write
    that COMMITTED last carries the later stamp — which start-order tracking
    would get wrong, since sending first does not mean committing first.
    """

    def test_both_mutations_go_through_the_fence(self):
        js = _js()
        for name in ("submitResolve", "submitClearExternal"):
            body = _fn(js, name)
            assert "applyMutationRow(res.body);" in body, f"{name} must not merge the row itself"
            assert "currentDetailRow = Object.assign" not in body, (
                f"{name} bypasses the fence by merging directly"
            )

    def test_the_fence_drops_a_strictly_older_row(self):
        body = _fn(_js(), "applyMutationRow")
        assert "Date.parse(row.updated_at) < Date.parse(seen)" in body
        assert "return false;" in body

    def test_the_fence_still_applies_a_row_with_no_stamp(self):
        """A missing `updated_at` on either side must not blank the drawer."""
        body = _fn(_js(), "applyMutationRow")
        guard = body.index("if (seen && row && row.updated_at")
        assert guard < body.index("currentDetailRow = Object.assign"), (
            "the fence must guard the merge, not replace it"
        )


class TestTheClearCopyMatchesWhatClearingDoes:
    """`list_pending_reports` selects `status <> 'resolved'`, so clearing a
    RESOLVED parked report releases it without refiling it — pinned server
    side by `test_unlinking_a_resolved_report_does_not_refile_it`. One static
    sentence promising a refile left an admin waiting for a ticket that is
    never raised (Devin review on #2642)."""

    def test_the_effect_copy_branches_on_status(self):
        body = _fn(_js(), "renderExternal")
        assert 'row.status === "resolved"' in body
        assert 'getElementById("iss-external-effect")' in body

    def test_the_resolved_branch_promises_no_refile(self):
        body = _fn(_js(), "renderExternal")
        resolved = body[body.index('row.status === "resolved"') : body.index('        : "Clearing releases')]
        assert "is not filed again" in resolved
        assert "file it again" not in resolved, "the resolved branch must not promise a retry"

    def test_the_template_no_longer_hard_codes_one_outcome(self):
        drawer = DRAWER.read_text(encoding="utf-8")
        assert 'id="iss-external-effect"' in drawer
        assert "the next send attempt can file it again" not in drawer, (
            "the consequence is status-dependent and belongs in the JS"
        )
