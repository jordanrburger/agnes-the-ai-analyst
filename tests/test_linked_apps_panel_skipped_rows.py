"""A read that skips every row must not read as "the server has no apps".

``linked_projection.skipped`` was added so that "0 new, 0 updated" over N
dropped rows sends the reader at the columns rather than upstream (#1373).
The shared panel carried the count but rendered it only under the app rows —
and when every row is skipped there are no rows, so the one case the counter
exists for showed "The server listed no apps. It answered, and the list was
empty." Live case: a Keboola project with one running app, read through
``get_data_apps``, reported as empty.

Driven under node against the SHIPPED panel with a scripted ``fetch``, so the
assertion is on what an admin sees after a real read sequence (PUT the tool
into materialize mode → POST materialize → GET the linked rows), not on a
string in the source.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "app" / "web" / "static" / "js" / "components" / "linked_apps_panel.js"

#: What ``POST /materialize`` answered on the live run: the tool wrote a
#: one-row table, the projection could link none of it, and it named the
#: columns on offer.
_ALL_SKIPPED = {
    "tables": [{"table": "get_data_apps", "rows": 1, "size_bytes": 6572}],
    "errors": [],
    "linked_projection": {
        "created": 0,
        "updated": 0,
        "hidden": 0,
        "skipped": 1,
        "columns": ["component_id", "configuration_id", "deployment_url", "state"],
        "projection_map": None,
    },
}


#: The lister answered with an empty table. The projection ran, saw no rows, and its
#: safety valve left every cataloged row alone.
_EMPTIED = {
    "tables": [{"table": "get_data_apps", "rows": 0, "size_bytes": 0}],
    "errors": [],
    "linked_projection": {
        "created": 0,
        "updated": 0,
        "hidden": 0,
        "skipped": 0,
        "columns": [],
        "projection_map": None,
    },
}

#: A row an EARLIER read cataloged. The projection's safety valve keeps existing
#: linked rows when a run yields nothing linkable, so the listing the panel GETs
#: after a fully skipped re-read is not empty — and says nothing about THIS read.
_CATALOGUED = [{"id": "app_1", "slug": "kbc-1-abc", "name": "Sales", "external_url": "https://example.com/a"}]


def _read_then_render(materialize_response: dict, apps: list) -> dict:
    """Run one read through the shipped panel and return what it renders.

    Returns ``{"html": ..., "summary": ..., "state": ..., "calls": [...]}``.
    """
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = f"""
      global.window = {{}};
      const calls = [];
      global.fetch = function (url, opts) {{
        opts = opts || {{}};
        calls.push({{ url: String(url), method: opts.method || 'GET', body: opts.body || null }});
        let body = null;
        if (url.indexOf('/materialize') >= 0) body = {json.dumps(materialize_response)};
        else if (url.indexOf('/api/data-apps') >= 0) body = {json.dumps(apps)};
        else body = {{}};
        return Promise.resolve({{ ok: true, status: 200, json: () => Promise.resolve(body) }});
      }};
      const src = require('fs').readFileSync({str(PANEL)!r}, 'utf8');
      new Function('window', src)(global.window);
      const panel = window.LinkedAppsPanel.create({{
        sourceId: 'src1', toolId: 'src1__get_data_apps',
        candidates: [{{ tool_id: 'src1__get_data_apps', name: 'get_data_apps', rank: 0 }}],
        groups: () => [], onChange: () => {{}},
      }});
      panel.handle({{ hasAttribute: (a) => a === 'data-la-read' }});
      (async () => {{
        for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0));
        console.log(JSON.stringify({{ html: panel.html(), summary: panel.summary(), state: panel.state(), calls }}));
      }})();
    """
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_read_that_skipped_every_row_says_so():
    got = _read_then_render(_ALL_SKIPPED, [])
    html = got["html"]
    assert "The server listed no apps" not in html, "every row was skipped, yet the panel reports an empty upstream"
    assert "could not be read" in html
    assert "The server listed 1 app, but none could be read" in html, "the count is not stated"


def test_the_columns_on_offer_are_named_so_the_admin_can_map_them():
    html = _read_then_render(_ALL_SKIPPED, [])["html"]
    for col in ("configuration_id", "deployment_url"):
        assert col in html, f"{col} was on offer and the panel does not say so"


def test_the_panel_hands_the_page_the_skipped_count():
    """The standalone page's left pane reads ``state()``; this is the contract
    its preview branch depends on, exercised as behavior rather than as text."""
    assert _read_then_render(_ALL_SKIPPED, [])["state"]["skipped"] == 1
    assert _read_then_render(_ALL_SKIPPED, [])["state"]["total"] == 0


def test_the_summary_does_not_call_a_fully_skipped_read_empty():
    got = _read_then_render(_ALL_SKIPPED, [])
    assert got["summary"] != "none listed"
    assert "1" in got["summary"]


def test_a_genuinely_empty_read_still_reads_as_empty():
    """The other branch stays: skipped 0 and no rows IS an empty upstream."""
    empty = json.loads(json.dumps(_ALL_SKIPPED))
    empty["tables"] = []
    empty["linked_projection"].update({"skipped": 0, "columns": []})
    got = _read_then_render(empty, [])
    assert "The server listed no apps" in got["html"]
    assert got["summary"] == "none listed"


def test_the_standalone_pages_preview_does_not_call_a_fully_skipped_read_empty():
    """The left pane of ``/admin/linked-apps`` previews the outcome from the
    panel's ``state()``; with every row skipped it said "That server lists no
    apps" while the panel beside it said the opposite. Two panes, one read,
    two verdicts — the drift the shared panel exists to prevent."""
    import re

    page = (ROOT / "app" / "web" / "static" / "js" / "components" / "linked_apps_page.js").read_text(encoding="utf-8")
    body = re.search(r"function previewBody\(\) \{(.*?)\n  \}", page, re.DOTALL)
    assert body, "previewBody moved — re-point this guard"
    body = body.group(1)
    # A source-level check, and only as strong as one can be: the state it reads
    # is proven as behavior above, so this pins that the page asks it, keys the
    # verdict on what THIS read linked (not on how many rows the catalogue holds,
    # which a fully skipped re-read leaves untouched), and asks BEFORE either the
    # empty or the rows verdict can return.
    verdict = re.search(r"if \(progress\.skipped && !progress\.linked\) \{(.*?)\n    \}\n", body, re.DOTALL)
    assert verdict, "the preview has no fully-skipped verdict keyed on progress.linked"
    assert "return previewNothing(" in verdict.group(1)
    at = body.index("if (progress.skipped && !progress.linked) {")
    assert at < body.index("if (!progress.total) {"), "the empty verdict can return first"
    assert at < body.index("thePanel().chosen()"), "the rows verdict can return first"
    # publishing still shares what is left on in step 2, and the pane must not imply it does not:
    # both verdicts that leave an earlier read's rows behind say so through one helper
    assert "keptWords(progress.total)" in verdict.group(1), (
        "the fully-skipped verdict does not say what publishing does"
    )
    helper = re.search(r"function keptWords\(n\) \{(.*?)\n  \}", page, re.DOTALL)
    assert helper and "publishing still shares" in helper.group(1)
    # an emptied upstream over a catalogue is answered as well, before the rows verdict
    emptied = re.search(r"if \(progress\.emptied\) \{(.*?)\n    \}\n", body, re.DOTALL)
    assert emptied, "the preview never asks about an emptied upstream"
    assert "keptWords(progress.total)" in emptied.group(1) and "return previewNothing(" in emptied.group(1)
    assert body.index("if (progress.emptied) {") < body.index("if (!progress.total) {")
    assert body.index("if (progress.emptied) {") < body.index("thePanel().chosen()")
    # while an old request drains, the pane says so instead of claiming the new server is being
    # read. Matched on the BLOCK, so a return belonging to the next check cannot satisfy it.
    draining = re.search(r"if \(progress\.draining\) \{(.*?)\n    \}\n", body, re.DOTALL)
    assert draining and "return previewNothing(" in draining.group(1), "the draining verdict does not return"
    assert body.index("if (progress.draining)") < body.index("if (!progress.fetched)")


def test_a_fully_skipped_reread_is_not_hidden_behind_what_an_earlier_read_cataloged():
    """The projection keeps existing linked rows when a run links nothing, so the
    listing GET after such a re-read is NOT empty. ``st.apps.length`` describes the
    catalogue, not this read, and a panel that keys the verdict on it shows an
    earlier read's rows as the current result: a source that cataloged Sales, then
    changed its schema so its one row skips, read as "1 of 1"."""
    got = _read_then_render(_ALL_SKIPPED, _CATALOGUED)
    html = got["html"]
    assert "The server listed 1 app, but none could be read" in html
    assert "earlier read" in html, "the rows left over are not said to be from an earlier read"
    assert "Sales" in html, "the cataloged rows an admin may still publish vanished"
    assert "none readable" in got["summary"]
    assert got["state"]["skipped"] == 1
    assert got["state"]["linked"] == 0
    assert got["state"]["total"] == 1


def test_a_partly_skipped_read_is_not_called_fully_skipped():
    """Two rows linked, one did not: that is the ordinary partial note under the
    rows, not the "none could be read" verdict."""
    partial = json.loads(json.dumps(_ALL_SKIPPED))
    partial["linked_projection"].update({"created": 1, "updated": 1})
    got = _read_then_render(partial, _CATALOGUED)
    assert "none could be read" not in got["html"]
    assert "1 row could not be read" in got["html"]
    assert "none readable" not in got["summary"]
    assert got["state"]["linked"] == 2


def test_the_snapshot_sentence_is_not_shown_under_an_earlier_reads_rows():
    """ "This is what the server listed when you read it" under rows the verdict
    has just called leftovers from an EARLIER read says the opposite of the
    verdict. It describes a read that produced the rows, so it goes when the read
    did not."""
    for apps in (_CATALOGUED, []):
        html = _read_then_render(_ALL_SKIPPED, apps)["html"]
        assert "This is what the server listed when you read it" not in html, apps


def test_an_emptied_upstream_over_a_catalogue_is_not_presented_as_current():
    """The same root as a fully skipped re-read, reached another way: the lister
    now answers with nothing, the projection's safety valve keeps every cataloged
    row, and a panel keyed on the catalogue shows them as "1 of 1" as though the
    server still listed them."""
    got = _read_then_render(_EMPTIED, _CATALOGUED)
    assert "The server listed no apps" in got["html"]
    assert "earlier read" in got["html"]
    assert "Sales" in got["html"], "the cataloged rows an admin may still publish vanished"
    assert "This is what the server listed when you read it" not in got["html"]
    assert got["summary"].startswith("none listed")
    assert got["state"]["emptied"] is True
    assert (got["state"]["linked"], got["state"]["skipped"], got["state"]["total"]) == (0, 0, 1)


def test_a_read_the_projection_never_saw_is_not_called_emptied():
    """No ``linked_projection`` in the response means the projection did not run
    (a tool that is not the lister, a table that is not there). That says nothing
    about the upstream, so the catalogue reads as the catalogue."""
    no_projection = {"tables": [], "errors": []}
    got = _read_then_render(no_projection, _CATALOGUED)
    assert "The server listed no apps" not in got["html"]
    assert got["state"]["emptied"] is False
    assert got["summary"] == "1 of 1"


def test_an_ordinary_clean_read_is_not_called_emptied():
    """``emptied()`` must key on the read having linked NOTHING. Without that, every
    ordinary read over a non-empty catalogue reads "none listed, 1 kept" and "The
    server listed no apps"."""
    for created, updated in ((1, 0), (0, 1)):
        clean = {
            "tables": [{"table": "get_data_apps", "rows": 1, "size_bytes": 1}],
            "errors": [],
            "linked_projection": {
                "created": created,
                "updated": updated,
                "hidden": 0,
                "skipped": 0,
                "columns": ["id"],
                "projection_map": None,
            },
        }
        got = _read_then_render(clean, _CATALOGUED)
        assert got["state"]["emptied"] is False, (created, updated)
        assert got["summary"] == "1 of 1"
        assert "The server listed no apps" not in got["html"]
