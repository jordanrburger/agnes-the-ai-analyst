"""The columns an app's id, URL and name live in can be chosen where the list
is read.

#1373 gave the projection a per-tool ``projection_map`` and the retired
standalone wizard a step to set it: after a fetch, the columns the tool
actually emitted, one select per field, "Save mapping & re-fetch". The
builder that followed made it an escape hatch rather than a step — shown ONLY
when a read skipped rows the guesses could not read (ac47eff79) — and the
shared panel that replaced both carried the map through the API and dropped
the controls, so the only way to name a column became a hand-written ``PUT``
while the panel's own "columns did not match" note pointed at a fix the page
could not perform. These tests pin the controls back, with the escape-hatch
visibility rule.

Driven under node against the SHIPPED panel with a scripted ``fetch``: the
assertions are on the markup an admin sees and the requests their clicks send.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "app" / "web" / "static" / "js" / "components" / "linked_apps_panel.js"

_COLUMNS = ["component_id", "configuration_id", "data_app_id", "deployment_url", "state"]


def _materialize(skipped: int, projection_map: dict | None) -> dict:
    return {
        "tables": [{"table": "get_data_apps", "rows": 1, "size_bytes": 6572}],
        "errors": [],
        "linked_projection": {
            "created": 0 if skipped else 1,
            "updated": 0,
            "hidden": 0,
            "skipped": skipped,
            "columns": _COLUMNS,
            "projection_map": projection_map,
        },
    }


_ONE_APP = [{"id": "app_1", "slug": "kbc-1-abc", "name": "Sales", "external_url": "https://example.com/a"}]


def _run(materialize_response: dict, apps: list, actions_js: str = "") -> dict:
    """One read, then ``actions_js`` (which may use ``panel``), then a render."""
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
      const settle = async () => {{ for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0)); }};
      (async () => {{
        panel.handle({{ hasAttribute: (a) => a === 'data-la-read' }});
        await settle();
        {actions_js}
        await settle();
        console.log(JSON.stringify({{ html: panel.html(), calls,
          selector: window.LinkedAppsPanel.SELECTOR, input_selector: window.LinkedAppsPanel.INPUT_SELECTOR }}));
      }})();
    """
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _select(field: str, value: str) -> str:
    """JS for a change on the panel's select for ``field``, as a host routes it."""
    return (
        "panel.handleInput({ hasAttribute: (a) => a === 'data-la-map', "
        f"getAttribute: (a) => a === 'data-la-map' ? {field!r} : null, value: {value!r} }});"
    )


_SAVE = "panel.handle({ hasAttribute: (a) => a === 'data-la-map-save' });"


def test_after_a_read_the_columns_are_offered_per_field():
    html = _run(_materialize(1, None), [])["html"]
    for field in ("id", "url", "name"):
        assert f'data-la-map="{field}"' in html, f"no select for the {field} column"
    assert 'value="configuration_id"' in html, "the emitted columns are not the options"
    assert "data-la-map-save" in html, "there is nothing to save the mapping with"


def test_the_stored_mapping_is_what_the_selects_show():
    html = _run(_materialize(1, {"id": "data_app_id", "url": "deployment_url"}), _ONE_APP)["html"]
    assert 'value="data_app_id" selected' in html
    assert 'value="deployment_url" selected' in html


def test_saving_puts_the_mapping_on_the_tool_and_reads_again():
    got = _run(_materialize(1, None), [], _select("id", "configuration_id") + _SAVE)
    puts = [c for c in got["calls"] if c["method"] == "PUT" and c["url"].endswith("/projection-map")]
    assert len(puts) == 1, got["calls"]
    assert puts[0]["url"] == "/api/admin/mcp-tools/src1__get_data_apps/projection-map"
    assert json.loads(puts[0]["body"]) == {"projection_map": {"id": "configuration_id"}}
    calls = got["calls"]
    reads = [i for i, c in enumerate(calls) if c["url"].endswith("/materialize")]
    assert len(reads) == 2, "the saved mapping's effect is shown by reading again, not by a promise"
    put_at = next(i for i, c in enumerate(calls) if c["method"] == "PUT" and c["url"].endswith("/projection-map"))
    # Positions, not `list.index`: the two reads are identical requests, so
    # equality would find the first one and the order could never fail.
    assert reads[0] < put_at < reads[1]


def test_auto_everywhere_clears_the_mapping():
    """``null`` is how the panel says "back to the guesses". The endpoint turns
    an empty object into the same thing, but ``null`` states the intent."""
    got = _run(_materialize(1, {"id": "data_app_id"}), _ONE_APP, _select("id", "") + _SAVE)
    puts = [c for c in got["calls"] if c["method"] == "PUT" and c["url"].endswith("/projection-map")]
    assert len(puts) == 1
    assert json.loads(puts[0]["body"]) == {"projection_map": None}


def test_the_hosts_route_the_new_targets():
    """Both hosts dispatch by these selectors; a target missing from them is a
    control that renders and does nothing."""
    got = _run(_materialize(1, None), [])
    assert "[data-la-map-save]" in got["selector"]
    assert "[data-la-map]" in got["input_selector"]


def test_the_mapping_is_an_escape_hatch_not_a_step():
    """ac47eff79: "The mapping fields appear ONLY when the fetch reports rows
    the aliases could not read." A read that linked everything, with no mapping
    stored, has nothing to map, and four selects after every successful read is
    a step nobody asked for."""
    html = _run(_materialize(0, None), _ONE_APP)["html"]
    assert "data-la-map" not in html
    assert "data-la-map-save" not in html


def test_a_stored_mapping_keeps_the_controls_up_even_when_every_row_reads():
    """The retired builder latched its controls open on the first skipped read.
    A gate on ``skipped`` alone is stateless, and so a mapping that still reads
    clean — or one that is wrong but links SOME rows, an id pointed at a column
    that is not an id — had no UI: it could be neither seen nor undone. While a
    mapping is stored the controls stay, showing what it is."""
    html = _run(_materialize(0, {"id": "data_app_id"}), _ONE_APP)["html"]
    assert 'data-la-map="id"' in html
    assert 'value="data_app_id" selected' in html


def test_a_stale_name_mapping_is_shown_even_though_no_row_is_skipped():
    """A mapped column is authoritative even when empty, so a ``name`` mapped to
    a column the tool stopped emitting yields an empty NAME, not a skipped row.
    ``skipped`` stays 0 and only the stored mapping can bring the stale-column
    fix into view."""
    html = _run(_materialize(0, {"name": "gone_col"}), _ONE_APP)["html"]
    assert 'value="gone_col" selected' in html
    assert "not emitted" in html


def test_a_stored_column_the_tool_no_longer_emits_is_shown_not_hidden():
    """A stored ``{id: gone_col}`` with no such column left no ``<option>``
    selected, so the browser drew the first one — "auto" — while Save re-sent
    ``gone_col``. The admin saw a clean slate over the very mapping that was
    keeping every row skipped."""
    html = _run(_materialize(1, {"id": "gone_col"}), [])["html"]
    assert 'value="gone_col" selected' in html, "the stored column is not shown"
    assert "not emitted" in html
    # four fields, one of them holds the stale name, so only three read "auto"
    assert html.count('<option value="" selected>') == 3


def test_changing_the_id_column_says_it_re_keys_the_apps():
    """Grants are keyed by the app's slug and the slug is derived from its id,
    so pointing the id at another column hides every old row with its grants
    and creates new ones with none. One click on "auto" does exactly that for
    an instance that mapped ``data_app_id`` before ``configuration_id`` became
    the guess."""
    html = _run(_materialize(1, {"id": "data_app_id"}), [])["html"]
    assert "hidden" in html
    assert "grant" in html.lower()
    # the one-click hazard is choosing "auto", which resolves to configuration_id
    assert "auto" in html.split("re-keys")[1].split("</div>")[0], "the note does not say that auto counts"


_HOLD_HARNESS = """
  global.window = {};
  const calls = [];
  const held = {};
  global.hold = {};
  const ok = (body) => ({ ok: true, status: 200, json: () => Promise.resolve(body) });
  global.fetch = function (url, opts) {
    opts = opts || {};
    const method = opts.method || 'GET';
    calls.push({ url: String(url), method });
    let key = null, body = {};
    if (url.indexOf('/materialize') >= 0) { key = 'materialize'; body = %(materialize)s; }
    else if (url.endsWith('/projection-map')) { key = 'put-map'; }
    else if (url.indexOf('/api/data-apps') >= 0) { body = []; }
    if (key && global.hold[key]) return new Promise((resolve) => { held[key] = () => resolve(ok(body)); });
    return Promise.resolve(ok(body));
  };
  const src = require('fs').readFileSync(%(panel)s, 'utf8');
  new Function('window', src)(global.window);
  const panel = window.LinkedAppsPanel.create({
    sourceId: 'src1', toolId: 'src1__get_data_apps',
    candidates: [{ tool_id: 'src1__get_data_apps', name: 'get_data_apps', rank: 0 }],
    groups: () => [], onChange: () => {},
  });
  const READ = { hasAttribute: (a) => a === 'data-la-read' };
  const SAVE = { hasAttribute: (a) => a === 'data-la-map-save' };
  const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0)); };
  const count = (pred) => calls.filter(pred).length;
  (async () => {
    panel.handle(READ); await settle();          // a first read that skipped rows: the controls are up
    %(tail)s
    console.log(JSON.stringify(Object.assign({ calls, html: panel.html() }, globalThis.extra || {})));
  })();
"""


def _run_held(tail: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _HOLD_HARNESS % {
        "materialize": json.dumps(_materialize(1, None)),
        "panel": repr(str(PANEL)),
        "tail": tail,
    }
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_saving_while_a_read_is_in_flight_does_nothing():
    """``fetchApps`` returns quietly while one is running, so a Save that
    slipped in mid-read sent its PUT and then had its "read again" swallowed:
    the list on screen did not reflect the mapping the button had just saved."""
    got = _run_held(
        """
    global.hold['materialize'] = true;
    panel.handle(READ); await settle();           // read again: now pending
    panel.handle(SAVE); await settle();           // must be refused
    globalThis.extra = { htmlDuring: panel.html() };
    held['materialize'](); await settle();
"""
    )
    puts = [c for c in got["calls"] if c["method"] == "PUT" and c["url"].endswith("/projection-map")]
    assert puts == [], "a mapping was saved while a read was still running"
    during = got["htmlDuring"]
    assert "data-la-map-save" in during
    assert re.search(r"data-la-map-save[^>]*disabled", during), "Save is clickable while a read runs"


def test_reading_while_a_save_is_in_flight_does_nothing():
    """The other interleaving: a read started with the OLD mapping while the PUT
    is still on its way would show the old mapping's list under a fresh save."""
    got = _run_held(
        """
    global.hold['put-map'] = true;
    panel.handle(SAVE); await settle();           // PUT pending
    panel.handle(READ); await settle();           // must be refused
    held['put-map'](); await settle();            // save lands, then exactly one re-read
"""
    )
    reads = [c for c in got["calls"] if c["url"].endswith("/materialize")]
    assert len(reads) == 2, f"expected the first read plus one after the save, got {len(reads)}"
