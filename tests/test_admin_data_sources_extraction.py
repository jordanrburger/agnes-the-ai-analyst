"""The SharePoint source card's extraction block (2026-08-31 design §4/§6).

The card's own markup contributes three EMPTY anchors; everything visible is
rendered by the `extraction-observability` script. So the page test asserts
the anchors exist, and the rendering tests execute the real functions under
`node` against a seeded status payload — the same pattern
`TestSharePointSourceCardRendering` uses for the card's other halves.

Every assertion here is a rule, not a pixel: absolute counters and no
fraction/bar/ETA, a stalled run drawn without a live pulse, stale numbers
kept and marked rather than blanked, a typed 501 that explains itself, and
no Stop control while the crawl has no cancel flag.
"""

from __future__ import annotations

from tests import _ds_page_source

import json
import re
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests._admin_data_sources_source import read_admin_data_sources_source


def _extract_block(text: str, opener: str) -> str:
    """The brace-balanced body of one declaration, from its signature."""
    start = text.index(opener)
    depth = 0
    started = False
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "{":
            depth += 1
            started = True
        elif ch == "}":
            depth -= 1
            if started and depth == 0:
                return text[start : i + 1]
    raise AssertionError(f"unbalanced braces extracting {opener!r}")


_SIGNATURES = (
    "function _esc(s) {",
    "function _extS(id) {",
    "function _extEsc(v) {",
    "function _extTime(iso) {",
    "function _extDuration(seconds) {",
    "function _extNum(n) {",
    "function _extTruncMiddle(path, max) {",
    "const EXT_DOT = {",
    "function _extDot(outcome) {",
    "function _extIsFactsPhase(run) {",
    "function _extPhaseCountText(run) {",
    "function _extLiveLine(connId, status) {",
    "function _extScanOcrPausedLine(run) {",
    "function _extRunLine(run) {",
    "const EXT_STOP_REASON_TEXT = {",
    "function _extStopReasonText(reason) {",
    "function _extThrottleLine(run) {",
    "function _extActivityHtml(activity) {",
    "function _extErrorsSummaryHtml(connId, runId, errorCount) {",
    "async function _extLoadErrorDetail(details) {",
    "function _extErrorItemsHtml(runDetail) {",
    "function _extFailedOrSkippedItemsHtml(items, truncated, heading) {",
    "function _extShardCountText(run) {",
    "function _extShardsHtml(shards) {",
    "function _extTriggerText(trigger) {",
    "function _extRunRowHtml(connId, st) {",
    "function _extConfigRowHtml(connId) {",
    "function _extPanelHtml(tone, title, body, connId, retry) {",
    "function _extRenderRunNowButton(connId, status) {",
    "function _extFactsJobLine(job) {",
    "function _extFactsPendingLine(status) {",
    "function _extFactsEta(seconds) {",
    "function _extFactsThroughputNote(status) {",
    "function _extRenderFactsButton(connId, status) {",
    "function _extNotIndexedCounts(status) {",
    "function _extRenderHeadTiles(connId, status) {",
    "function _extRenderNotIndexedPanel(connId, status) {",
    "function _extRenderFactsPanel(connId, status) {",
    "function _relAge(minutes) {",
    "function _spLastRunTile(lastCrawl) {",
    "function _spStateChip(fs, status) {",
    "function _extStateChip(connId, status) {",
    "function _extRender(connId) {",
    "function _extRenderNextRun(connId, status) {",
    "function _extRenderRunsCount(connId, status) {",
    "function _spPanelHtml(title, toolbarHtml, bodyHtml) {",
    "function _spRunsPanelHtml(row) {",
    "function _extRunsHtml(connId, body) {",
    "const EXT_ORIGIN_LABEL = {",
    "function _extConfigHtml(body) {",
    "function _extMaybeFetchOnExpand(connId) {",
)


def _run_js(body: str, *, state: dict | None = None) -> dict:
    tpl = _ds_page_source.page_source()
    fns = "\n".join(_extract_block(tpl, sig) for sig in _SIGNATURES)
    script = f"""
const EXT_MAX_FAILURES = 3;
const SOURCE_PIPELINES = {{}};
{fns}

const _extState = {json.dumps(state or {})};
const _elements = {{
  "ext-block-sp1": {{ hidden: true, innerHTML: "" }},
  "sp-liveline-sp1": {{ hidden: true, innerHTML: "" }},
  "sp-chip-sp1": {{ className: "", textContent: "" }},
  "sp-tile-lastrun-sp1": {{ className: "", title: "", textContent: "" }},
  "sp-tile-notindexed-sp1": {{ textContent: "" }},
  "sp-tile-spent-sp1": {{ textContent: "" }},
  "sp-notindexed-body-sp1": {{ innerHTML: "" }},
  "sp-facts-body-sp1": {{ innerHTML: "" }},
  "sp-history-count-sp1": {{ textContent: "" }},
  "sp-runnow-btn-sp1": {{ dataset: {{ extractionReady: "1" }}, disabled: false, title: "", style: {{}} }},
  "sp-stop-btn-sp1": {{ dataset: {{}}, disabled: false, textContent: "", style: {{}} }},
  "sp-cancel-btn-sp1": {{ dataset: {{}}, disabled: false, textContent: "", style: {{}} }},
  "ext-facts-btn-sp1": {{ dataset: {{ factsReady: "1" }}, disabled: false, title: "" }},
}};
const document = {{ getElementById: (id) => _elements[id] }};

{body}
"""
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
        f.write(script)
        path = f.name
    try:
        proc = subprocess.run(["node", path], capture_output=True, text=True)
    finally:
        Path(path).unlink(missing_ok=True)
    if proc.returncode == 127:
        pytest.skip("node unavailable")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


_RUNNING = {
    "connection_id": "sp1",
    "running": {
        "id": "er_1",
        "outcome": "running",
        "stored_status": "running",
        "stale_s": 4.0,
        "liveness_note": None,
        "started_at": "2026-08-31T14:02:00+00:00",
        "checkpoint_at": "2026-08-31T14:08:41+00:00",
        "elapsed_s": 391.0,
        "files_done": 812,
        "files_seen": 812,
        "new": 800,
        "changed": 12,
        "unchanged": 0,
        "http_429": 4,
        "throttle_wait_s": 38.0,
        "usage": {},
    },
    "last_completed": None,
    "runs_total": 8,
    "can_stop": False,
    "as_of": "2026-08-31T14:08:44+00:00",
}


def _state(**over):
    st = {"failures": 0, "stopped": False, "data": None, "lastOk": None, "error": None}
    st.update(over)
    return {"sp1": st}


class TestCardAnchors:
    """The card contributes empty anchors and nothing else — so the block can
    be rendered entirely by its own script with no load-order coupling."""

    def test_page_renders_for_an_admin(self, seeded_app):
        """The extraction-observability script itself moved into a static,
        cache-eligible asset (perf follow-up, 2026-09-03) — the HTML response
        now only references it (`<script src="…data_sources_extraction_
        observability.js…">`), it does not inline it. This still proves the
        FULL chain an admin's browser walks: the page loads, and the asset it
        references actually serves the extraction-observability code —
        fetched through the SAME client, the way a browser would."""
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["admin_token"])
        try:
            resp = c.get("/_legacy/admin/data-sources", headers={"Accept": "text/html"})
        finally:
            c.cookies.clear()
        assert resp.status_code == 200, resp.text
        body = resp.text
        assert "data_sources_page.js" in body
        assert "data_sources_extraction_observability.js" in body

        # The card markup (incl. the anchor) lives in the page script;
        # the poll/drawer behavior lives in the extraction-observability
        # script — both fetched through the SAME client, the way a browser
        # would, proving the full chain rather than just the reference.
        page_js = c.get("/static/js/admin/data_sources_page.js")
        assert page_js.status_code == 200, page_js.text
        assert "ext-block-" in page_js.text

        ext_js = c.get("/static/js/admin/data_sources_extraction_observability.js")
        assert ext_js.status_code == 200, ext_js.text
        assert "toggleExtractionDrawer" in ext_js.text
        # The poll cadence the design fixes (3 s active / 30 s idle) is in the
        # shipped asset, not invented per render.
        assert "EXT_POLL_ACTIVE_MS = 3000" in ext_js.text
        assert "EXT_POLL_IDLE_MS = 30000" in ext_js.text


# --------------------------------------------------------------------------
# Expanding a card must show its extraction status immediately (2026-09 live
# walkthrough, design gap 1): the block stayed empty behind "Run extraction
# now" / "View configuration" until the poll's own idle cadence caught up —
# up to 30s on a fresh page. `_extMaybeFetchOnExpand` is the poll's own
# `_extFetchOne` reused (never a second fetch path), and `setSourceOpen` is
# wrapped so every expand path on the page reaches it with no second
# listener to keep in sync.
# --------------------------------------------------------------------------


class TestFetchOnExpandDecision:
    """`_extMaybeFetchOnExpand`'s own guard: fetch once, only for a
    SharePoint card, only when there is nothing live to show yet."""

    def _run(self, *, cached_state=None):
        return _run_js(
            """
const fetchCalls = [];
async function _extFetchOne(connId) { fetchCalls.push(connId); }
_extMaybeFetchOnExpand("sp1");
console.log(JSON.stringify({ fetchCalls }));
""",
            state=_state(**(cached_state or {})),
        )

    def test_fetches_when_nothing_is_cached_yet(self):
        out = self._run()
        assert out["fetchCalls"] == ["sp1"]


class TestSetSourceOpenWiring:
    """`setSourceOpen` — every expand path on the page (the caret, a click
    on the head, and every "open this card" helper elsewhere) — is wrapped,
    not reimplemented, so the immediate fetch reaches all of them."""

    def _run(self, body: str) -> dict:
        tpl = read_admin_data_sources_source()
        fns = "\n".join(
            _extract_block(tpl, sig)
            for sig in (
                "function setSourceOpen(id, open) {",
                'if (typeof setSourceOpen === "function") {',
            )
        )
        script = f"""
const CSS = {{ escape: (s) => s }};
const _body = {{ hidden: true }};
const _caret = {{ setAttribute: () => {{}} }};
const document = {{
  getElementById: () => _body,
  querySelector: () => _caret,
}};
const calls = [];
function _extMaybeFetchOnExpand(id) {{ calls.push(id); }}

{fns}

{body}
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    def test_expanding_calls_the_immediate_fetch_hook(self):
        out = self._run('setSourceOpen("sp1", true); console.log(JSON.stringify({ calls }));')
        assert out["calls"] == ["sp1"]


class TestRunRow:
    def test_a_scan_ocr_pause_shows_on_a_live_run(self):
        """TCRD-296 gap #68 — a permanent provider refusal pauses scan OCR
        for the rest of the run without failing the run itself, so it has
        no `run.error` of its own; `run.scan_ocr.disabled_reason` is what
        names it on the card."""
        paused = json.loads(json.dumps(_RUNNING))
        paused["running"]["scan_ocr"] = {"disabled_reason": "http_400"}
        out = _run_js(
            'console.log(JSON.stringify({html: _extRunRowHtml("sp1", _extState["sp1"])}));',
            state=_state(data=paused),
        )
        html = out["html"]
        assert "OCR: paused" in html
        assert "http_400" in html

    def test_a_last_run_that_erred_on_everything_reads_as_a_failure_not_green(self):
        """The production incident this guards: a card that shows a green
        dot and 'done' next to 1,263 silent failures is worse than showing
        nothing — it actively reassures. `outcome`/`status` come from the
        SERVER's recorded status (item 4's own guard); this only checks the
        card renders whatever the server says, honestly."""
        failed_last = {
            "running": None,
            "last_completed": {
                "id": "er_9",
                "outcome": "failed",
                "finished_at": "2026-08-31T10:00:00+00:00",
                "duration_s": 900.0,
                "files_done": 1551,
                "new": 0,
                "changed": 0,
                "unchanged": 0,
                "errors": 1263,
                "skips_total": 7,
                "skips_listed": 7,
                "usage": {},
            },
            "runs_total": 3,
            "can_stop": False,
        }
        out = _run_js(
            'console.log(JSON.stringify({html: _extRunRowHtml("sp1", _extState["sp1"])}));',
            state=_state(data=failed_last),
        )
        html = out["html"]
        assert "ext-dot--ok" not in html
        assert "ext-dot--danger" in html
        assert "failed" in html
        assert "1,263 error" in html or "1263 error" in html
        assert "ext-danger" in html

    def test_a_last_run_with_doomed_skips_names_the_count_and_the_fix(self):
        """2026-09-04 finding #66 item 5 — unlike `skipped_unsupported`,
        this IS worth an operator's attention (something is actually wrong
        with the file), so it gets the warn tone and names the way out."""
        last = {
            "running": None,
            "last_completed": {
                "id": "er_d1",
                "outcome": "done",
                "finished_at": "2026-08-31T10:00:00+00:00",
                "duration_s": 30.0,
                "files_done": 12,
                "errors": 0,
                "skipped_doomed": 42,
                "usage": {},
            },
            "runs_total": 1,
            "can_stop": False,
        }
        out = _run_js(
            'console.log(JSON.stringify({html: _extRunRowHtml("sp1", _extState["sp1"])}));',
            state=_state(data=last),
        )
        html = out["html"]
        assert "42 doomed skipped" in html
        assert "force reprocess to retry" in html
        assert "ext-warn" in html

    def test_an_exhausted_jobs_run_surfaces_as_last_failed_with_its_error(self):
        """2026-09 incident: a job the worker itself marked 'failed' (an
        exhausted attempts budget, or an unhandled exception past the last
        retry) closes its own `extraction_runs` row — the source card must
        show it, with the job's own error text, even though `last_completed`
        deliberately excludes a 'failed' row."""
        exhausted = {
            "running": None,
            "last_completed": None,
            "last_failed": {
                "id": "er_99",
                "outcome": "failed",
                "finished_at": "2026-09-02T03:00:00+00:00",
                "files_done": 4200,
                "new": 4000,
                "changed": 200,
                "error": "lease expired after max attempts",
                "usage": {},
            },
            "runs_total": 5,
            "can_stop": False,
        }
        out = _run_js(
            'console.log(JSON.stringify({html: _extRunRowHtml("sp1", _extState["sp1"])}));',
            state=_state(data=exhausted),
        )
        html = out["html"]
        assert "ext-dot--danger" in html
        assert "failed" in html
        assert "lease expired after max attempts" in html
        assert "ext-danger" in html

    def test_last_failed_wins_over_last_completed_when_both_are_present(self):
        """The server already gates `last_failed` to only exist when it is
        the more recent terminal outcome — the card must prefer it."""
        both = {
            "running": None,
            "last_completed": {
                "id": "er_old_done",
                "outcome": "done",
                "finished_at": "2026-08-01T10:00:00+00:00",
                "files_done": 10,
                "new": 10,
                "changed": 0,
                "usage": {},
            },
            "last_failed": {
                "id": "er_new_failed",
                "outcome": "failed",
                "finished_at": "2026-09-02T03:00:00+00:00",
                "files_done": 3,
                "new": 3,
                "changed": 0,
                "error": "boom",
                "usage": {},
            },
            "runs_total": 2,
            "can_stop": False,
        }
        out = _run_js(
            'console.log(JSON.stringify({html: _extRunRowHtml("sp1", _extState["sp1"])}));',
            state=_state(data=both),
        )
        html = out["html"]
        assert "3 files" in html  # the FAILED run's own count
        assert "10 files" not in html  # the older done run must not show
        assert "boom" in html


# --------------------------------------------------------------------------
# Every reprocessing action an operator needed the shell for (TCRD-296):
# "Retry failed (N)"/"Retry empty (N)" (the persisted crawl-state backlog
# counts) and "Re-run" (for a run that did not finish cleanly). Rules, not
# pixels: disabled while a run is live, N comes from the server never the
# client, Re-run only offers itself when there is something to re-run FROM.
# --------------------------------------------------------------------------

# The `Run now ▾` popover's own retry-count prefill
# (`toggleSpRunNowPopover`, data_sources_page.js) is a page.js DOM-wiring
# concern — pinned in `tests/test_admin_data_sources_page.py`, which
# already mocks the fuller DOM surface (`data-disclose`, `setSourceOpen`)
# that function needs.


# --------------------------------------------------------------------------
# The facts (LLM graph-extraction) phase — owner-frustration fix, 2026-09-02:
# a healthy multi-hour facts pass never checkpointed at all, so the SAME
# `files_done` the crawl froze at kept being shown next to a "stalled" chip
# for the whole run. Once `_RunRecorder.checkpoint_facts` starts writing
# again, the card must say WHICH phase is live and how far it has gotten,
# not just keep repeating the crawl's own numbers.
# --------------------------------------------------------------------------


_FACTS_RUNNING = json.loads(json.dumps(_RUNNING))
_FACTS_RUNNING["running"]["activity"] = {
    "phase": "facts",
    "current_path": "Engagements/northwind-rollout.docx",
    "current_started_at": "2026-08-31T14:08:30+00:00",
    "recent": [],
}
_FACTS_RUNNING["running"]["facts_progress"] = {"docs_done": 340, "docs_total": 1200}


class TestFactsPhaseRendering:
    def test_the_run_row_shows_document_progress_not_the_frozen_file_count(self):
        out = _run_js(
            'console.log(JSON.stringify({html: _extRunRowHtml("sp1", _extState["sp1"])}));',
            state=_state(data=_FACTS_RUNNING),
        )
        html = out["html"]
        assert "extracting facts" in html
        assert "340/1,200 documents processed" in html or "340/1200 documents processed" in html
        assert "812 files processed" not in html


class TestRunsDrawer:
    _RUNS = {
        "runs": [
            {
                "id": "er_2",
                "outcome": "interrupted",
                "started_at": "2026-08-30T21:00:00+00:00",
                "duration_s": 252.0,
                "files_done": 318,
                "new": 318,
                "skips_total": 0,
                "resumable": True,
                "error": None,
            },
            {
                "id": "er_1",
                "outcome": "failed",
                "started_at": "2026-08-30T15:00:00+00:00",
                "duration_s": 2.0,
                "files_done": 0,
                "skips_total": 0,
                "error": "CrawlError: sharepoint.enabled is false — refusing to run",
            },
        ],
        "total": 7,
    }

    def test_a_row_with_errors_gets_the_same_treatment_the_last_run_block_does(self):
        """`skips_total` already gets a warn line here — `errors` must too,
        with the run's own id threaded through for the lazy fetch."""
        runs = {
            "runs": [
                {
                    "id": "er_bad",
                    "outcome": "failed",
                    "started_at": "2026-08-31T09:00:00+00:00",
                    "duration_s": 900.0,
                    "files_done": 1551,
                    "new": 0,
                    "changed": 0,
                    "errors": 1263,
                    "skips_total": 7,
                    "skips_listed": 7,
                }
            ],
            "total": 1,
        }
        html = _run_js(f"console.log(JSON.stringify({{html: _extRunsHtml('sp1', {json.dumps(runs)})}}));")["html"]
        assert "1,263 error" in html or "1263 error" in html
        assert 'data-conn="sp1"' in html
        assert 'data-run="er_bad"' in html
        assert "7 not indexed" in html  # the pre-existing skips line, unaffected


class TestErrorDetail:
    """`_extErrorItemsHtml` — the itemized rows rendered once the per-run
    fetch (`GET …/extraction/runs/{run_id}`, A3) resolves. Its shape mirrors
    `report.errors_detail`, the same `{items, total, listed, truncated}`
    envelope `skips` already uses server-side."""

    def _html(self, report_errors_detail):
        detail = {"report": {"errors_detail": report_errors_detail}}
        out = _run_js(f"console.log(JSON.stringify({{html: _extErrorItemsHtml({json.dumps(detail)})}}));")
        return out["html"]

    def test_each_item_shows_path_reason_status_and_message(self):
        html = self._html(
            {
                "items": [
                    {"path": "Reports/Q3.docx", "reason": "download_failed", "detail": "HTTP 500", "status_code": 500}
                ],
                "total": 1,
                "listed": 1,
                "truncated": False,
            }
        )
        assert "Reports/Q3.docx" in html
        assert "download_failed" in html
        assert "HTTP 500" in html
        assert "500" in html

    def _detail_html(self, **report):
        out = _run_js(f"console.log(JSON.stringify({{html: _extErrorItemsHtml({json.dumps({'report': report})})}}));")
        return out["html"]

    def test_doomed_items_are_rendered_with_their_own_heading(self):
        """2026-09-04 finding #66 item 5 — an operator opening the per-run
        detail can see WHICH documents were skipped as doomed, not only the
        count."""
        html = self._detail_html(
            skipped_doomed_items=[
                {
                    "path": "Finance/broken.xlsx",
                    "item_id": "item7",
                    "drive_id": "b!drive1",
                    "reason_type": "doomed",
                    "reason": "markitdown_reject: failed 2 time(s), most recently: could not convert",
                    "suffix": ".xlsx",
                    "error_class": "markitdown_reject",
                }
            ],
        )
        assert "Finance/broken.xlsx" in html
        assert "force reprocess" in html


class TestStopReasonVocabularyAgrees:
    """The stop-reason contract has ONE producer (the crawl's `_stop_reason`)
    and, on this side, TWO consumers: `RESUMABLE_STOP_REASONS` in Python
    decides whether Agnes promises "your work is safe", and
    `EXT_STOP_REASON_TEXT` in the template decides how the reason reads.
    Two tables written against one upstream vocabulary is exactly the shape
    that drifts silently — a reason added to one and forgotten in the other
    fails nothing at runtime. This pins them to each other.
    """

    @staticmethod
    def _js_reason_keys() -> set:
        block = _extract_block(_ds_page_source.page_source(), "const EXT_STOP_REASON_TEXT = {")
        return set(re.findall(r"^\s*([a-z_]+):", block, re.M))

    def test_every_resumable_reason_has_a_human_phrase(self):
        """A resumable stop is the one an operator most needs to understand
        — it is the row that says "do not re-run this". Rendering it as a
        bare slug would undercut the reassurance sitting right beneath it."""
        from app.api.admin_extraction import RESUMABLE_STOP_REASONS

        missing = set(RESUMABLE_STOP_REASONS) - self._js_reason_keys()
        assert not missing, f"resumable stop reasons with no rendered phrase: {sorted(missing)}"

    def test_the_unresumable_reason_is_phrased_but_never_vouched_for(self):
        """`error` must read legibly AND must not be claimed resumable —
        the two tables disagreeing on this one is the costly direction."""
        from app.api.admin_extraction import RESUMABLE_STOP_REASONS

        assert "error" in self._js_reason_keys()
        assert "error" not in RESUMABLE_STOP_REASONS

    def test_no_phrase_exists_for_a_reason_python_has_never_heard_of(self):
        """A phrase without a matching upstream value is dead copy that will
        one day be attached to the wrong thing."""
        from app.api.admin_extraction import RESUMABLE_STOP_REASONS

        known = set(RESUMABLE_STOP_REASONS) | {"error"}
        assert self._js_reason_keys() <= known, (
            f"rendered phrases for reasons nothing produces: {sorted(self._js_reason_keys() - known)}"
        )


class TestConfigDrawer:
    _CONFIG = {
        "effective": [
            {
                "key": "sharepoint.enabled",
                "label": "Enabled",
                "value": True,
                "origin": "env",
                "env_name": "AGNES_SHAREPOINT_ENABLED",
                "editable": False,
                "lock_reason": "set by the environment (AGNES_SHAREPOINT_ENABLED)",
                "note": None,
            },
            {
                "key": "extraction.crawler.max_file_mb",
                "label": "Max file size (MB)",
                "value": 50,
                "origin": "default",
                "env_name": None,
                "editable": False,
                "lock_reason": "deploy-time configuration",
                "note": "a document over this cap never appears in the collection",
            },
            {
                "key": None,
                "label": "Checkpoint granularity",
                "value": "every 200 delta rows",
                "origin": "builtin",
                "env_name": None,
                "editable": False,
                "lock_reason": "a code constant — there is no setting to change",
                "note": None,
            },
        ],
        "scopes": [
            {
                "display_path": "Finance/Contracts",
                "anonymize": True,
                "anonymization_declared": True,
                "audience_classes": [{"name": "Legal"}, {"name": "Finance"}],
                "no_group_warning": False,
            },
            {
                "display_path": "HR/Handbook",
                "anonymize": True,
                "anonymization_declared": False,
                "audience_classes": [],
                "no_group_warning": True,
            },
        ],
        "section_editable": False,
        "section_lock_reason": "The `extraction` section is not admin-writable.",
    }

    def _html(self):
        return _run_js(f"console.log(JSON.stringify({{html: _extConfigHtml({json.dumps(self._CONFIG)})}}));")["html"]

    def test_every_row_shows_its_origin(self):
        html = self._html()
        assert "env AGNES_SHAREPOINT_ENABLED" in html
        assert "built-in default" in html
        assert "built in" in html


_SCHEDULE_SIGNATURES = (
    "function _extS(id) {",
    "async function _extFetchOne(connId) {",
    "function _extConnectionIds() {",
    "function _extNextDelay() {",
    "async function _extTick() {",
    "function _extSchedule() {",
    "function _extAfterCardsPainted() {",
)


def _run_schedule_js(body: str) -> dict:
    """The poll's timing, on a fake clock.

    Cards on this page arrive over fetch, so the harness starts with none —
    which is exactly the state the script self-starts against in a browser.
    """
    tpl = _ds_page_source.page_source()
    fns = "\n".join(_extract_block(tpl, sig) for sig in _SCHEDULE_SIGNATURES)
    script = f"""
const EXT_POLL_ACTIVE_MS = 3000;
const EXT_POLL_IDLE_MS = 30000;
const EXT_POLL_MAX_BACKOFF_MS = 60000;
const EXT_MAX_FAILURES = 3;

let NOW = 0;
let CARDS = [];                 // no [data-ext-conn] until the cards paint
const requests = [];
const renders = [];
const timers = [];

const document = {{
  visibilityState: "visible",
  querySelectorAll: () => CARDS.map((id) => ({{ dataset: {{ extConn: id }} }})),
  getElementById: () => null,
}};
function setTimeout(fn, ms) {{ timers.push({{ id: timers.length + 1, at: NOW + ms, fn }}); return timers.length; }}
function clearTimeout(id) {{ const t = timers.find((x) => x.id === id); if (t) t.cancelled = true; }}
async function fetch(url) {{
  requests.push(NOW);
  return {{ ok: true, status: 200, json: async () => ({{ connection_id: "sp1", runs_total: 0, as_of: null }}) }};
}}
function _extRender(connId) {{ renders.push({{ t: NOW, connId }}); }}

const _extState = {{}};
let _extTimer = null;
let _extInFlight = false;

{fns}

async function runClock(untilMs) {{
  for (let guard = 0; guard < 200; guard++) {{
    const next = timers.filter((t) => !t.cancelled && !t.fired && t.at > NOW).sort((a, b) => a.at - b.at)[0];
    if (next) next.fired = true;
    if (!next || next.at > untilMs) break;
    NOW = next.at;
    await next.fn();
  }}
  NOW = untilMs;
}}

(async () => {{
{body}
}})();
"""
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
        f.write(script)
        path = f.name
    try:
        proc = subprocess.run(["node", path], capture_output=True, text=True)
    finally:
        Path(path).unlink(missing_ok=True)
    if proc.returncode == 127:
        pytest.skip("node unavailable")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


class TestPollFollowsTheCards:
    """The poll must be armed by the paint, not by the idle interval.

    The script self-starts at parse time, when the connections fetch has not
    resolved and the page carries no card. That first tick finds nothing to
    ask about, and the scheduler — reading a still-empty state map — arms the
    IDLE interval, so the run row used to appear 30 s (and, when a mutation
    repainted over it mid-tick, 60 s) after the card it belongs to.
    """

    def test_the_first_request_follows_the_paint_not_the_idle_interval(self):
        out = _run_schedule_js("""
  await _extTick();                       // parse time: no cards on the page
  _extSchedule();
  await runClock(1500);                   // the connections fetch resolves
  CARDS = ["sp1"];
  await _extAfterCardsPainted();
  await runClock(2000);
  console.log(JSON.stringify({ first: requests.length ? requests[0] : null, count: requests.length }));
""")
        assert out["first"] == 1500, out
        assert out["count"] == 1, out

    def test_a_paint_with_nothing_known_yet_re_arms_the_cadence(self):
        """The pending idle timer is not the schedule any more — a live run
        must poll at the ACTIVE cadence from the paint, not inherit the 30 s
        wheel the empty page armed."""
        out = _run_schedule_js("""
  await _extTick();
  _extSchedule();
  await runClock(1500);
  CARDS = ["sp1"];
  await _extAfterCardsPainted();
  await runClock(40000);
  console.log(JSON.stringify({ requests }));
""")
        # 1500 (the paint), then the re-armed idle wheel — never a first ask
        # at 30 000 with the paint 28.5 s earlier.
        assert out["requests"][0] == 1500, out
        assert out["requests"][1] == 31500, out

    def test_a_repaint_over_known_state_redraws_without_asking_again(self):
        """A mutation's `loadConnections()` rebuilds the card and wipes the
        block. Redrawing it from cache costs nothing; asking again would put
        a request on every mutation."""
        out = _run_schedule_js("""
  CARDS = ["sp1"];
  await _extTick();                       // one real read
  const after = requests.length;
  NOW = 5000;
  _extAfterCardsPainted();                // the card was rebuilt underneath
  console.log(JSON.stringify({
    requests_before: after,
    requests_after: requests.length,
    repainted: renders.filter((r) => r.t === 5000).map((r) => r.connId),
  }));
""")
        assert out["requests_before"] == 1, out
        assert out["requests_after"] == 1, out
        assert out["repainted"] == ["sp1"], out

    def test_the_paint_hook_is_called_from_every_card_paint(self):
        tpl = _ds_page_source.page_source()
        # Guarded by `typeof`: the hook lives in a later script block than the
        # renderers that call it, and the parser may run a fetch continuation
        # between the two.
        assert tpl.count('if (typeof _extAfterCardsPainted === "function") _extAfterCardsPainted();') == 2


class TestFactsPendingLine:
    """TCRD-296 gap #61: a pass that stopped on its own time budget with
    documents still pending used to leave nothing visible once the crawl
    that triggered it was long over. `facts_pending_documents`/
    `facts_pass_running` on the status payload drive one extra line, now in
    the Facts panel (`_extRenderFactsPanel`, source-card redesign §2.5) —
    not the Run row, since this is a facts fact, not a crawl one — distinct
    from `_extFactsJobLine` (which only ever shows a SPECIFIC job's
    id/status)."""

    _IDLE = {
        "connection_id": "sp1",
        "running": None,
        "last_completed": None,
        "facts_job": None,
        "runs_total": 0,
        "can_stop": True,
        "as_of": "2026-09-02T10:00:00+00:00",
    }

    def _facts_panel_html(self, data: dict) -> str:
        out = _run_js(
            "_extRenderFactsPanel('sp1', _extState.sp1.data);"
            'console.log(JSON.stringify({ html: _elements["sp-facts-body-sp1"].innerHTML }));',
            state=_state(data=data),
        )
        return out["html"]

    def test_a_pending_backlog_with_nothing_running_says_not_running(self):
        data = {**self._IDLE, "facts_pending_documents": 7, "facts_pass_running": False}
        html = self._facts_panel_html(data)
        assert "7 documents pending facts extraction" in html
        assert "not running" in html

    def test_an_active_provider_limit_condition_wins_over_the_pending_line(self):
        """TCRD-296 synthesis F.25 — an operator seeing a backlog needs to
        know WHY nothing is chasing it, not just that nothing currently is
        (which "not running" alone would also say for an unrelated reason,
        e.g. the auto-continuation chain hitting its cap)."""
        data = {
            **self._IDLE,
            "facts_pending_documents": 7,
            "facts_pass_running": False,
            "provider_limit": {"provider": "anthropic", "reason": "workspace_limit"},
        }
        html = self._facts_panel_html(data)
        assert "paused: provider limit" in html
        assert "anthropic" in html
        assert "pending facts extraction" not in html


# --------------------------------------------------------------------------
# Facts policy control (retry_mode / transport / provider) — the admin-UI
# control for `PATCH .../extraction/facts-config`
# (`app/api/admin_extraction.py::patch_extraction_facts_config`), so an admin
# without server or CLI access can set a per-connection override. Own render
# helper (`_extRenderFactsPolicy`) and own save function (`saveSpFactsPolicy`)
# so this control never entangles with the run-options row or the "Extract
# facts now" button next to it.
# --------------------------------------------------------------------------


def _run_facts_policy_js(body: str) -> dict:
    tpl = read_admin_data_sources_source()
    fns = "\n".join(
        _extract_block(tpl, sig)
        for sig in (
            "function _esc(s) {",
            "function _extRenderFactsPolicy(row) {",
            "function _extToggleVertexRegionInput(id) {",
        )
    )
    script = f"""
{fns}
{body}
"""
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
        f.write(script)
        path = f.name
    try:
        proc = subprocess.run(["node", path], capture_output=True, text=True)
    finally:
        Path(path).unlink(missing_ok=True)
    if proc.returncode == 127:
        pytest.skip("node unavailable")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


class TestFactsPolicyControlRendering:
    def test_an_untrusted_name_is_escaped_not_injected(self):
        row = {"id": "sp4", "name": "<img src=x onerror=alert(1)>", "config": {}}
        html = _run_facts_policy_js(
            f"console.log(JSON.stringify({{html: _extRenderFactsPolicy({json.dumps(row)})}}));"
        )["html"]
        assert "<img" not in html
        assert "&lt;img" in html


class TestHeadLastRunTileFollowsThePoll:
    """The head's `Last run` tile (issue #2595) is server-rendered at first
    paint and then refreshed by every status poll — `_extRenderHeadTiles`
    delegating to `_spLastRunTile` (data_sources_page.js), so the two callers
    can never word the same run differently.

    Reported symptom: a connection with 292 279 files indexed read "Never
    run", with no last run and no next run, on a card that had nowhere to
    print a checkpoint even once the poll landed."""

    def _tile(self, status: dict) -> dict:
        import json

        return _run_js(
            f"""
const _FIXED_NOW = new Date("2026-08-31T14:10:00Z").getTime();
Date.now = () => _FIXED_NOW;
_extRenderHeadTiles("sp1", {json.dumps(status)});
const el = _elements["sp-tile-lastrun-sp1"];
console.log(JSON.stringify({{ text: el.textContent, cls: el.className, title: el.title }}));
"""
        )

    def test_a_finished_run_reads_its_checkpoint(self):
        status = {
            "connection_id": "sp1",
            "running": None,
            "last_failed": None,
            "last_completed": {
                "id": "er_9",
                "outcome": "done",
                "stored_status": "done",
                "started_at": "2026-08-31T12:00:00+00:00",
                "finished_at": "2026-08-31T14:04:00+00:00",
                "checkpoint_at": "2026-08-31T14:04:00+00:00",
                "files_done": 292279,
            },
            "next_run_at": None,
            "as_of": "2026-08-31T14:10:00+00:00",
        }
        tile = self._tile(status)
        assert tile["text"] == "✓ 6 min ago"
        assert "is-ok" in tile["cls"]
        assert tile["title"]
