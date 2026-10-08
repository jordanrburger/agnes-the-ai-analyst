"""The "Report a problem" rail entry + dialog partial (issue reporting, step 1).

Issue reports are a Postgres-only table pair (A3 PG-first ratchet) — the rail
button, the user-menu item, and the dialog partial (`_issue_dialog.html`) must
all be gated on `can_report_issue` so a DuckDB-backed instance renders no
button rather than one that answers a typed 501. See
`app/web/router.py::_issue_reporting_available` and
`docs/superpowers/specs/2026-09-09-issue-reporting-step1-design.md`.

Patches `app.web.router._issue_reporting_available` directly rather than
`src.repositories.use_pg` — `/library`'s own body touches a lot of
DuckDB-backed repositories on every render, and flipping `use_pg()` globally
for the whole page (rather than just the one gate under test) would exercise
an untested PG code path this test isn't about. `_issue_reporting_available()`
itself is now switch x backend (TCRD-396: OFF by default everywhere via the
`issue_reports` switch, `app/switches.py`), unit-tested directly below in
`TestIssueReportingAvailableFlag` rather than through a full page render —
same reasoning as `TestWebJourneyMetricsFlag` in `tests/test_chat_web_route.py`.
"""

from __future__ import annotations

import re


def _auth_client(seeded_app, token: str):
    client = seeded_app["client"]
    client.cookies.set("access_token", token)
    return client


class TestIssueReportingAvailableFlag:
    """``_issue_reporting_available()`` (TCRD-396) — the pure switch x backend
    predicate behind ``can_report_issue``, unit-tested directly rather than
    through a full page render (see the module docstring)."""

    def test_true_when_switch_on_and_backend_is_postgres(self, monkeypatch):
        from app.web.router import _issue_reporting_available

        monkeypatch.setattr("app.switches.switch_value", lambda name: True)
        monkeypatch.setattr("src.repositories.use_pg", lambda: True)
        assert _issue_reporting_available() is True

    def test_false_when_switch_off_even_with_postgres_backend(self, monkeypatch):
        """OFF is the default (TCRD-396) — the feature shipped to every
        instance, Cuesta included, with no way to withhold it."""
        from app.web.router import _issue_reporting_available

        monkeypatch.setattr("app.switches.switch_value", lambda name: False)
        monkeypatch.setattr("src.repositories.use_pg", lambda: True)
        assert _issue_reporting_available() is False

    def test_false_when_backend_is_duckdb_even_with_switch_on(self, monkeypatch):
        """The switch alone is not enough — issue_reports/issue_comments are
        a Postgres-only table pair (A3 ratchet), so opting in on DuckDB must
        still show no button rather than one that 501s."""
        from app.web.router import _issue_reporting_available

        monkeypatch.setattr("app.switches.switch_value", lambda name: True)
        monkeypatch.setattr("src.repositories.use_pg", lambda: False)
        assert _issue_reporting_available() is False

    def test_false_when_use_pg_raises(self, monkeypatch):
        """A repo-factory error must not surface here — the gate is decoration
        (a hidden button), not a page the reader needs answered."""
        from app.web.router import _issue_reporting_available

        def _boom():
            raise RuntimeError("backend unavailable")

        monkeypatch.setattr("app.switches.switch_value", lambda name: True)
        monkeypatch.setattr("src.repositories.use_pg", _boom)
        assert _issue_reporting_available() is False


class TestRailReportButton:
    def test_rail_has_report_button_on_postgres(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            resp = client.get("/library")
        finally:
            client.cookies.clear()
        assert resp.status_code == 200, resp.text
        html = resp.text

        assert 'id="rail-report-issue"' in html
        assert "Report a problem" in html
        # ONE door, and it is in the `?` menu.
        #
        # There were two: a rail-foot <button aria-label="Report a problem"> and
        # an `id="rail-report-issue-menu"` item in the ACCOUNT menu, the same
        # control rendered twice onto the same dialog. The sidebar IA pass gave
        # support a single home — the `?` in the bottom-left corner — and the
        # duplicate went with it. If a second ever comes back, this is where it
        # should fail.
        assert 'id="rail-report-issue-menu"' not in html
        # Counted inside the RAIL, which is where the duplication was: the
        # dialog's own <h3> says "Report a problem" too, and that is the dialog
        # naming itself, not a second way in.
        rail = html.split('<nav class="rail', 1)[1].split("</nav>", 1)[0]
        assert rail.count(">Report a problem<") == 1
        panel = html.split('id="railHelpPanel"', 1)[1].split("</div>", 1)[0]
        assert 'id="rail-report-issue"' in panel
        # The accessible name is the button's own text now, not a duplicated
        # `aria-label` — the foot row needed one because its label was hidden in
        # the collapsed strip; a menu item's label is always on screen.
        assert 'id="issue-dialog"' in html
        assert "Include a screenshot of this page" in html
        # ...and no kind picker. Reporters chose it unreliably; the
        # classification that counts is the one triage applies in the support
        # tracker (`external_category`), which the /me/issues row renders.
        assert 'name="issue-kind"' not in html
        assert "issue-dialog__kind" not in html
        assert "client_diag.js" in html
        assert "issue_report.js" in html

    def test_rail_hides_report_button_on_duckdb(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: False)
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            resp = client.get("/library")
        finally:
            client.cookies.clear()
        assert resp.status_code == 200, resp.text
        html = resp.text

        assert 'id="rail-report-issue"' not in html
        assert 'id="rail-report-issue-menu"' not in html
        assert 'id="issue-dialog"' not in html
        # The vendored script tags stay off the gate too — no reason to load
        # css/drawer.css or issue_dialog.css for a dialog that never renders.
        assert "css/issue_dialog.css" not in html
        # The diagnostics ring buffer follows the same gate: with no dialog
        # nothing could ever read it, so instrumenting every fetch on every
        # page would have no consumer (#2402). Matched as a
        # SCRIPT TAG, not a substring — `_app_scripts.html` names the file in
        # an HTML comment that ships with every page either way.
        assert not re.search(r"<script[^>]+client_diag\.js", html)


class TestScriptLoadOrder:
    def test_client_diag_is_the_first_script_and_not_deferred(self):
        text = _app_scripts_source()
        first_script = text.index("<script")
        # The exact static_url() call, not the bare "js/client_diag.js"
        # substring — that also appears in this script tag's own prose
        # comment ("See app/web/static/js/client_diag.js."), which precedes
        # the tag itself and would otherwise match first.
        diag_idx = text.index("static_url('js/client_diag.js')")
        tag_start = text.rfind("<script", 0, diag_idx)
        assert tag_start == first_script, "client_diag.js must be the first <script> tag in _app_scripts.html"
        tag_end = text.index(">", diag_idx)
        tag = text[tag_start : tag_end + 1]
        assert "defer" not in tag, "client_diag.js must be non-deferred"

    def test_issue_report_js_is_deferred(self):
        text = _app_scripts_source()
        idx = text.index("static_url('js/issue_report.js')")
        tag_start = text.rfind("<script", 0, idx)
        tag_end = text.index(">", idx)
        tag = text[tag_start : tag_end + 1]
        assert "defer" in tag, "issue_report.js must be deferred"

    def test_html_to_image_url_is_stamped_next_to_mermaid(self):
        text = _app_scripts_source()
        assert "_agHtmlToImageUrl" in text
        assert "vendor/html-to-image.min.js" in text
        assert "_agMermaidUrl" in text


def _app_scripts_source() -> str:
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "_app_scripts.html"
    return path.read_text(encoding="utf-8")


class TestTheLegacyBaseCarriesTheDialogToo:
    """`_app_rail.html` is shared by BOTH base layouts.

    It renders the report button, so any layout that includes the rail must
    also include the dialog the button opens — otherwise the button appears
    and clicking it does nothing, because `issue_report.js` returns early
    when `#issue-dialog` is absent. Three live catalog detail pages still
    extend `base.html` (#2402).
    """

    def _sources(self) -> tuple[str, str]:
        from pathlib import Path

        root = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"
        return (
            (root / "base.html").read_text(encoding="utf-8"),
            (root / "base_ds.html").read_text(encoding="utf-8"),
        )

    def test_every_layout_including_the_rail_also_includes_the_dialog(self):
        for src in self._sources():
            if "_app_rail.html" in src:
                assert "_issue_dialog.html" in src, (
                    "a layout that renders the rail's report button must include "
                    "_issue_dialog.html, or the button is dead on those pages"
                )

    def test_the_legacy_base_gates_the_dialog_like_the_new_one(self):
        legacy, _ = self._sources()
        # The include sits inside a can_report_issue gate, not unconditionally:
        # a DuckDB instance renders no button, so it needs no dialog either.
        idx = legacy.index("_issue_dialog.html")
        assert "can_report_issue" in legacy[max(0, idx - 400) : idx]

    def test_the_legacy_base_loads_the_dialog_stylesheets(self):
        legacy, _ = self._sources()
        assert "css/issue_dialog.css" in legacy
        assert "css/drawer.css" in legacy


class TestTheDialogIsExcludedFromTheCaptureNotHidden:
    """Saving must not make the window blink.

    The capture used to hide the dialog and restore it just before closing,
    so a reporter saw the form vanish, come back, and vanish again — and the
    "Capturing…" label, which lives on the dialog's own button, was invisible
    for exactly the seconds it had something to say. The dialog now stays on
    screen and is dropped from the picture by the capture filter instead.
    """

    def _source(self) -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_report.js").read_text(
            encoding="utf-8"
        )

    def test_the_capture_filter_drops_the_dialog(self):
        src = self._source()
        assert "if (node === dlg) return true;" in src

    def test_visibility_is_only_touched_by_open_and_close(self):
        """Exactly two writes to the `is-open` class: `open()` adds it and
        `close()` removes it. A third would be the flicker coming back."""
        src = self._source()
        assert src.count('classList.add("is-open")') == 1
        assert src.count('classList.remove("is-open")') == 1


class TestOperatorWidgetHandOff:
    """When the instance injects a Marker.io widget (`instance.custom_scripts`),
    the rail's "Report a problem" hands the report to THAT widget — one form,
    the widget's, filed wherever the operator wired it — and carries every
    context chip the native dialog used to show along as custom data. The
    dialog + POST /api/issues path is the fallback for an instance without a
    widget, and for a hand-off whose widget method throws.
    """

    def _source(self) -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_report.js").read_text(
            encoding="utf-8"
        )

    def test_open_prefers_the_widget_and_falls_back_to_the_dialog(self):
        src = self._source()
        assert "window.Marker" in src
        open_body = src[src.index("function open() {") : src.index("function openDialog() {")]
        assert "if (!widget())" in open_body
        assert "openWidget()" in open_body
        # Both branches end in the dialog when there is no widget or the hand-off fails.
        assert open_body.count("openDialog()") == 2
        assert ".catch(" in open_body

    def test_hand_off_sets_reporter_custom_data_then_captures(self):
        src = self._source()
        body = src[src.index("function openWidget() {") : src.index("function open() {")]
        assert body.index("setReporter") < body.index("setCustomData") < body.index('capture("fullscreen")')
        assert 'getAttribute("data-reporter-email")' in body

    def test_widget_is_re_read_after_the_version_fetch(self):
        """The loader may swap its queue for the SDK — draining the queue —
        while the version fetch is in flight; calls sent to the abandoned
        queue afterwards never replay (third Devin round). So the widget
        object is taken AFTER the await, immediately before the calls, and a
        widget that vanished meanwhile rejects into the dialog fallback."""
        src = self._source()
        body = src[src.index("function openWidget() {") : src.index("function open() {")]
        assert body.index("version().then(") < body.index("var m = widget();") < body.index("setReporter")
        assert 'if (!m) throw new Error("widget gone");' in body
        # No click-time object is passed in — the signature takes nothing.
        assert "function openWidget(m)" not in src

    def test_custom_data_carries_every_dialog_chip(self):
        """The chips the native dialog rendered — page, version, browser, chat
        session, recent errors — must all reach the widget, under a prefix
        that cannot collide with the operator's own snippet."""
        src = self._source()
        body = src[src.index("function widgetCustomData(env) {") : src.index("function openWidget() {")]
        for key in (
            "agnes_page",
            "agnes_app_version",
            "agnes_browser",
            "agnes_chat_session_id",
            "agnes_recent_errors_count",
            "agnes_recent_errors",
        ):
            assert key in body, key
        # Recent errors go through the bounded serializer, never a raw dump.
        assert "boundedErrorsJson(errs)" in body

    def test_recent_errors_json_is_bounded_by_dropping_entries_not_characters(self):
        """Slicing the serialized string cuts a token in half and hands the
        widget malformed JSON (Devin review on #2444). The budget is met by
        dropping the OLDEST entries until the array fits."""
        src = self._source()
        body = src[src.index("function boundedErrorsJson(errs) {") : src.index("// Marker custom data is a flat map")]
        assert "WIDGET_ERRORS_MAX" in body and "WIDGET_ERRORS_CHARS" in body
        assert "items = items.slice(1)" in body
        assert ".slice(0, WIDGET_ERRORS_CHARS)" not in src

    def test_recent_errors_json_stays_parseable_under_node(self):
        """Run the real serializer: seven 300-character errors overflow the
        2 000-character budget; the result must still be a complete JSON array,
        within budget, keeping the newest entries."""
        import json
        import shutil
        import subprocess

        import pytest

        node = shutil.which("node")
        if not node:
            pytest.skip("node not available")
        src = self._source()
        snippet = src[src.index("  var WIDGET_ERRORS_MAX") : src.index("  // Marker custom data is a flat map")]
        harness = snippet + (
            'var big = "x".repeat(300); var errs = [];'
            'for (var i = 0; i < 7; i++) errs.push({ts: "t" + i, kind: "error", message: big, source: big, status: 500});'
            "var out = boundedErrorsJson(errs); var parsed = JSON.parse(out);"
            "console.log(JSON.stringify({len: out.length, kept: parsed.length, newest: parsed[parsed.length - 1].ts,"
            " empty: boundedErrorsJson([])}));"
        )
        result = json.loads(subprocess.run([node, "-e", harness], capture_output=True, text=True, check=True).stdout)
        assert result["len"] <= 2000
        assert 1 <= result["kept"] < 5
        assert result["newest"] == "t6"
        assert result["empty"] == "[]"

    def test_queued_widget_falls_back_to_the_dialog_after_a_bounded_wait(self):
        """Marker's loader stub queues every call and returns undefined, so a
        blocked widget script used to leave the click with no UI at all (Devin
        review on #2444). A queued capture now waits for the widget's own
        `load` event, bounded, and the native dialog opens past the deadline."""
        src = self._source()
        body = src[src.index("function openWidget() {") : src.index("function open() {")]
        # Queue vs loaded SDK is decided by the loader's `__cs` queue BEFORE
        # the call — `capture`'s return value is void in both states, so it
        # can never be the signal (second Devin round).
        assert "var queued = widgetIsQueue(m);" in body
        assert body.index("var queued = widgetIsQueue(m);") < body.index('m.capture("fullscreen")')
        assert "if (!queued) return;" in body
        assert "result.then" not in body
        # A queued call waits for `load`, bounded by the timeout; at the
        # deadline a widget that went live is left alone, only a still-absent
        # one has its queued capture cancelled before the dialog opens.
        assert "WIDGET_LOAD_TIMEOUT_MS" in body
        assert 'm.on("load"' in body
        assert "if (widgetWentLive(m))" in body
        assert body.index("widgetWentLive(m)") < body.index("cancelCapture")
        assert 'reject(new Error("widget did not load"))' in body

    def test_queue_detection_under_node(self):
        """Run the two detectors against a loader-shaped stub and an SDK-shaped
        object: the stub is a queue, the SDK is not, and a stub that was
        swapped for the SDK, lost its queue, or reports a visible UI counts as
        live at the deadline — never to be cancelled."""
        import json
        import shutil
        import subprocess

        import pytest

        node = shutil.which("node")
        if not node:
            pytest.skip("node not available")
        src = self._source()
        snippet = src[src.index("  function widgetIsQueue(m) {") : src.index("  var WIDGET_ERRORS_MAX")]
        harness = (
            "var window = {};" + snippet + "var noop = function () {};"
            "var stub = {__cs: [], capture: noop, isVisible: noop};"
            "var sdk = {capture: noop, isVisible: function () { return true; }};"
            "window.Marker = stub;"
            "var r = {q_stub: widgetIsQueue(stub), q_sdk: widgetIsQueue(sdk), still_queue: widgetWentLive(stub)};"
            "window.Marker = sdk; r.swapped = widgetWentLive(stub);"
            "var same = {__cs: [], capture: noop, isVisible: function () { return true; }};"
            "window.Marker = same; r.visible = widgetWentLive(same);"
            "delete same.__cs; same.isVisible = noop; r.lost_queue = widgetWentLive(same);"
            "window.Marker = undefined; r.gone = widgetWentLive(stub);"
            "console.log(JSON.stringify(r));"
        )
        r = json.loads(subprocess.run([node, "-e", harness], capture_output=True, text=True, check=True).stdout)
        assert r == {
            "q_stub": True,
            "q_sdk": False,
            "still_queue": False,
            "swapped": True,
            "visible": True,
            "lost_queue": True,
            "gone": False,
        }

    def test_dialog_root_stamps_the_reporter(self, seeded_app, monkeypatch):
        """The widget path needs the reporter client-side; the dialog root
        carries the signed-in user's own email and name, nothing else."""
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            resp = client.get("/library")
        finally:
            client.cookies.clear()
        assert resp.status_code == 200, resp.text
        html = resp.text
        assert 'id="issue-dialog"' in html
        assert 'data-reporter-email="' in html
        assert 'data-reporter-name="' in html


def test_marker_launcher_is_hidden_and_stays_hidden_under_node():
    """The rail button is the entry point once it hands off to Marker, so
    Marker's floating launcher is hidden on `load` and re-hidden after every
    `show` (Marker re-shows it when a capture closes). `markerConfig.silent`
    only mutes console logging — a browse QA walk found the launcher still
    visible with it set (2026-09-24)."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    src = (Path(__file__).resolve().parents[1] / "app/web/static/js/issue_report.js").read_text()
    snippet = src[src.index("  function keepLauncherHidden(m) {") : src.index("  var WIDGET_ERRORS_MAX")]
    harness = (
        "var window = {};" + snippet + "var handlers = {}; var hides = 0;"
        "var m = {on: function (e, f) { (handlers[e] = handlers[e] || []).push(f); },"
        " hide: function () { hides++; }};"
        "window.Marker = m; keepLauncherHidden(m);"
        "handlers.load.forEach(function (f) { f(); }); var afterLoad = hides;"
        "handlers.show.forEach(function (f) { f(); }); var sync = hides;"
        "setTimeout(function () { console.log(JSON.stringify({afterLoad: afterLoad, sync: sync, later: hides})); }, 5);"
    )
    r = json.loads(subprocess.run([node, "-e", harness], capture_output=True, text=True, check=True).stdout)
    assert r == {"afterLoad": 1, "sync": 1, "later": 2}
    assert "keepLauncherHidden(widget());" in src
