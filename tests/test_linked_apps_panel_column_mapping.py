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
  const heldAll = {};
  global.hold = {};
  const ok = (body) => ({ ok: true, status: 200, json: () => Promise.resolve(body) });
  global.fetch = function (url, opts) {
    opts = opts || {};
    const method = opts.method || 'GET';
    calls.push({ url: String(url), method });
    let key = null, body = {};
    if (url.indexOf('/materialize') >= 0) { key = 'materialize'; body = %(materialize)s; }
    else if (url.endsWith('/projection-map')) { key = 'put-map'; }
    else if (method === 'PUT' && url.indexOf('/api/admin/mcp-tools/') >= 0) { key = 'put-mode'; }
    else if (url.indexOf('/api/data-apps') >= 0) { key = 'list'; body = %(apps)s; }
    if (key && global.hold[key]) {
      return new Promise((resolve, reject) => {
        const release = (fail) => (fail ? reject(new Error('boom')) : resolve(ok(body)));
        held[key] = release;
        (heldAll[key] = heldAll[key] || []).push(release);
      });
    }
    return Promise.resolve(ok(body));
  };
  const src = require('fs').readFileSync(%(panel)s, 'utf8');
  new Function('window', src)(global.window);
  const panel = window.LinkedAppsPanel.create({
    sourceId: 'src1', toolId: 'src1__get_data_apps',
    candidates: [{ tool_id: 'src1__get_data_apps', name: 'get_data_apps', rank: 0 }],
    groups: () => [{ id: 'g1', name: 'Everyone' }], onChange: () => {},
  });
  const READ = { hasAttribute: (a) => a === 'data-la-read' };
  const SAVE = { hasAttribute: (a) => a === 'data-la-map-save' };
  const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0)); };
  const count = (pred) => calls.filter(pred).length;
  (async () => {
    %(first_read)s
    %(tail)s
    console.log(JSON.stringify(Object.assign({ calls, html: panel.html() }, globalThis.extra || {})));
  })();
"""


def _run_held(tail: str, apps: list | None = None, first_read: bool = True) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _HOLD_HARNESS % {
        "materialize": json.dumps(_materialize(1, None)),
        "panel": repr(str(PANEL)),
        "apps": json.dumps(apps if apps is not None else []),
        "first_read": "panel.handle(READ); await settle();" if first_read else "",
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


def _grants(got: dict, upto_key: str | None = None) -> int:
    return len([c for c in got["calls"] if c["url"].endswith("/api/admin/grants")])


def test_publishing_is_refused_while_a_mapping_save_is_in_flight():
    """Saving a mapping can re-key the apps: grants are keyed by slug, the slug
    comes from the id. Publishing the PREVIOUS rows while the PUT and the re-read
    are in flight grants slugs the re-read is about to hide, and reports success
    for apps nobody was given. Refused in ``publish()`` itself, so a stale-DOM or
    programmatic click cannot get round a disabled button."""
    got = _run_held(
        """
    global.hold['put-map'] = true;
    panel.handle(SAVE); await settle();                 // PUT pending
    const during = await panel.publish();
    const grantsDuring = count((c) => c.url.endsWith('/api/admin/grants'));
    const busy = panel.state().busy;
    held['put-map'](); await settle();                  // save lands, the re-read finishes
    const after = await panel.publish();
    globalThis.extra = { during, grantsDuring, busy, after };
""",
        apps=_ONE_APP,
    )
    assert got["busy"] is True
    assert got["during"], "publish() returned no refusal while the save was in flight"
    assert got["grantsDuring"] == 0, "a grant was sent for the rows about to be re-keyed"
    assert got["after"] == [], "publishing stays refused after the work has finished"
    assert _grants(got) == 1, "one app x one group once the panel is idle"


def test_publishing_is_refused_while_a_read_is_in_flight():
    got = _run_held(
        """
    global.hold['materialize'] = true;
    panel.handle(READ); await settle();                 // read again: pending
    const during = await panel.publish();
    const grantsDuring = count((c) => c.url.endsWith('/api/admin/grants'));
    held['materialize'](); await settle();
    globalThis.extra = { during, grantsDuring, busy: panel.state().busy };
""",
        apps=_ONE_APP,
    )
    assert got["during"] and got["grantsDuring"] == 0
    assert got["busy"] is False, "the panel is still busy after the read finished"


def test_a_read_that_lands_after_the_source_changed_is_discarded():
    """``setSource`` reset the state but not the in-flight promise, so the old
    read's answer installed ITS columns and mapping and then listed the NEW
    source's apps; Save would have sent one server's column to another server's
    tool."""
    got = _run_held(
        """
    global.hold['materialize'] = true;
    panel.handle(READ); await settle();                 // server A's read is pending
    panel.setSource('src2', 'src2__get_data_apps', []); // the admin picks server B
    held['materialize'](); await settle();              // A's answer arrives late
    const state = panel.state(), htmlAfter = panel.html();
    const listedB = count((c) => c.url.indexOf('source=src2') >= 0);
    global.hold['materialize'] = false;
    panel.handle(READ); await settle();                 // B is readable at once
    globalThis.extra = { state, htmlAfter, listedB };
""",
    )
    assert got["state"]["fetched"] is False
    assert (got["state"]["skipped"], got["state"]["linked"]) == (0, 0)
    assert "configuration_id" not in got["htmlAfter"], "A's columns are on screen under B"
    assert got["listedB"] == 0, "the stale read went on to list B's apps"
    assert [c for c in got["calls"] if c["url"].endswith("/src2/materialize")], "B could not be read at once"


def test_a_save_that_lands_after_the_source_changed_does_not_re_read_the_new_one():
    got = _run_held(
        """
    global.hold['put-map'] = true;
    panel.handle(SAVE); await settle();                 // PUT for A's tool pending
    panel.setSource('src2', 'src2__get_data_apps', []);
    const busyDuring = panel.state().busy, drainingDuring = panel.state().draining;
    const htmlDuring = panel.html();
    panel.handle(READ); await settle();                 // a dead save is still a request: refused
    const readsDuring = count((c) => c.url.endsWith('/src2/materialize'));
    held['put-map'](); await settle();
    globalThis.extra = { state: panel.state(), busyDuring, drainingDuring, htmlDuring, readsDuring };
""",
    )
    assert got["busyDuring"] is True, "the panel forgot a save that is still on its way"
    assert got["drainingDuring"] is True, "a dead save is not reported as draining"
    assert "Finishing the previous request" in got["htmlDuring"], "the disabled Read button gives no reason"
    assert "Finishing the previous read" not in got["htmlDuring"], "a save is not a read"
    assert got["readsDuring"] == 0, "a read started on top of a dead save"
    assert [c for c in got["calls"] if c["url"].endswith("/src2/materialize")] == []
    assert got["state"]["busy"] is False


def test_choosing_another_lister_mid_read_discards_the_old_read():
    got = _run_held(
        """
    global.hold['materialize'] = true;
    panel.handle(READ); await settle();
    panel.handleInput({ hasAttribute: (a) => a === 'data-la-lister', value: 'src1__other_tool' });
    held['materialize'](); await settle();
    globalThis.extra = { state: panel.state() };
""",
    )
    assert got["state"]["fetched"] is False, "the old lister's answer was installed under the new one"


@pytest.mark.parametrize(
    "change",
    [
        "panel.setSource('src1', 'src1__get_data_apps', []);",  # the same server picked again
        "panel.handleInput({ hasAttribute: (a) => a === 'data-la-lister', value: 'src1__other_tool' });",
    ],
    ids=["repick", "lister"],
)
def test_a_second_read_never_starts_while_an_old_one_is_still_running(change):
    """A dead read is still a running REQUEST. The extractor writes one fixed temp
    file per source and then unlinks and renames it, so two reads of one source at
    once destroy the extract they were both refreshing (both raised
    ``FileNotFoundError`` and ``extract.duckdb`` was gone). The panel's only
    single-flight was ``fetching`` staying up until the request settled; clearing
    it when the context changed opened exactly that window. The flags stay up
    until the dead chain settles, and its RESULT is what is discarded."""
    got = _run_held(
        f"""
    global.hold['materialize'] = true;
    panel.handle(READ); await settle();                 // the first read is on its way to the server
    const started = count((c) => c.url.endsWith('/materialize'));
    {change}
    panel.handle(READ); await settle();                 // must be refused
    const during = count((c) => c.url.endsWith('/materialize'));
    const busyDuring = panel.state().busy;
    global.hold['materialize'] = false;
    heldAll['materialize'][0](); await settle();        // the old read finishes and is discarded
    const freed = !panel.state().busy;
    panel.handle(READ); await settle();                 // now the new context can be read
    globalThis.extra = {{ started, during, busyDuring, freed, after: count((c) => c.url.endsWith('/materialize')),
                          state: panel.state() }};
"""
    )
    assert got["during"] == got["started"], "a second read started while the first was still running"
    assert got["busyDuring"] is True
    assert got["freed"] is True, "the panel stayed busy after the old read settled"
    assert got["after"] == got["started"] + 1
    assert got["state"]["fetched"] is True


def test_the_listing_stage_of_a_dead_read_is_discarded():
    """The guard between the read and the catalogue GET: a switch that lands while
    the GET is on its way must not install the old server's apps under the new one."""
    got = _run_held(
        """
    global.hold['list'] = true;
    panel.handle(READ); await settle();                 // the read is done, the catalogue GET is pending
    panel.setSource('src2', 'src2__get_data_apps', []);
    heldAll['list'][0](); await settle();
    globalThis.extra = { state: panel.state(), htmlAfter: panel.html() };
""",
        apps=_ONE_APP,
    )
    assert got["state"]["fetched"] is False and got["state"]["total"] == 0
    assert "Sales" not in got["htmlAfter"], "the old server's apps are on screen under the new one"


def test_a_dead_read_does_not_go_on_to_read_after_the_context_changed():
    """The guard between the tool-mode PUT and the materialize POST."""
    got = _run_held(
        """
    global.hold['put-mode'] = true;
    panel.handle(READ); await settle();                 // the tool-mode PUT is pending
    const before = count((c) => c.url.endsWith('/materialize'));
    panel.setSource('src2', 'src2__get_data_apps', []);
    heldAll['put-mode'][0](); await settle();
    globalThis.extra = { before, after: count((c) => c.url.endsWith('/materialize')) };
"""
    )
    assert got["after"] == got["before"], "a dead read still dialled the server"


def test_a_dead_reads_failure_is_not_shown_under_the_live_context():
    got = _run_held(
        """
    global.hold['materialize'] = true;
    panel.handle(READ); await settle();
    panel.setSource('src2', 'src2__get_data_apps', []);
    heldAll['materialize'][0](true); await settle();     // the old read FAILS after the switch
    globalThis.extra = { state: panel.state(), htmlAfter: panel.html() };
"""
    )
    assert got["state"]["err"] is None
    assert "boom" not in got["htmlAfter"]
    assert got["state"]["busy"] is False


def test_a_dead_saves_failure_is_not_shown_under_the_live_context():
    got = _run_held(
        """
    global.hold['put-map'] = true;
    panel.handle(SAVE); await settle();
    panel.setSource('src2', 'src2__get_data_apps', []);
    heldAll['put-map'][0](true); await settle();         // the old save FAILS after the switch
    globalThis.extra = { state: panel.state(), htmlAfter: panel.html() };
"""
    )
    assert got["state"]["err"] is None
    assert "boom" not in got["htmlAfter"]
    assert got["state"]["busy"] is False


def test_the_new_source_is_not_told_it_is_being_read_while_the_old_read_drains():
    """After a switch the old request is still running, so the panel is busy and
    nothing new may start. But the pending request is the OLD source's: the new
    source's Read button reading "Reading…", and the preview "Asking <new server>
    what apps it has", said something false about it."""
    got = _run_held(
        """
    global.hold['materialize'] = true;
    panel.handle(READ); await settle();                 // A's read is on its way
    panel.setSource('src2', 'src2__get_data_apps', []);
    const during = { state: panel.state(), html: panel.html() };
    global.hold['materialize'] = false;
    heldAll['materialize'][0](); await settle();
    globalThis.extra = { during, after: panel.state(), htmlAfter: panel.html() };
""",
    )
    during = got["during"]
    assert during["state"]["busy"] is True
    assert during["state"]["draining"] is True
    assert during["state"]["fetching"] is False, "the new source is reported as being read"
    assert "Reading…" not in during["html"]
    assert "Finishing the previous request" in during["html"]
    assert (got["after"]["busy"], got["after"]["draining"]) == (False, False)
    assert "Finishing the previous request" not in got["htmlAfter"]


def test_a_read_or_save_started_after_a_context_change_is_live_not_draining():
    """``draining`` compares the generation a request started under with the current
    one. In a fresh panel both are 0, so a request that never recorded its own
    generation looks live by accident until the FIRST context change. After it, a
    perfectly live read of the new source must still be "Reading…" and not
    "Finishing the previous request…", and the same for a live save."""
    got = _run_held(
        """
    panel.setSource('src2', 'src2__get_data_apps', []);           // the context changed once already
    global.hold['materialize'] = true;
    panel.handle(READ); await settle();                           // a LIVE read of the new server
    const read = { state: panel.state(), html: panel.html() };
    global.hold['materialize'] = false;
    heldAll['materialize'][0](); await settle();
    global.hold['put-map'] = true;
    panel.handle(SAVE); await settle();                           // a LIVE save on the new tool
    const save = { state: panel.state() };
    held['put-map'](); await settle();
    globalThis.extra = { read, save };
""",
    )
    assert got["read"]["state"]["fetching"] is True and got["read"]["state"]["draining"] is False
    assert "Reading…" in got["read"]["html"] and "Finishing the previous request" not in got["read"]["html"]
    assert got["save"]["state"]["busy"] is True and got["save"]["state"]["draining"] is False


def test_a_fresh_or_finished_panel_is_not_reading():
    """An idle panel must never say it is reading. ``liveFetching`` written as a bare
    generation comparison is true whenever the two generations happen to be equal,
    which is exactly a panel that has never been touched — its enabled Read button
    would say "Reading…" and the preview "Asking <server> what apps it has"."""
    got = _run_held(
        """
    const fresh = { state: panel.state(), html: panel.html() };
    panel.handle(READ); await settle();
    globalThis.extra = { fresh, done: { state: panel.state(), html: panel.html() } };
""",
        first_read=False,
    )
    for phase in (got["fresh"], got["done"]):
        assert phase["state"]["fetching"] is False and phase["state"]["draining"] is False
        assert "Reading…" not in phase["html"] and "Finishing the previous" not in phase["html"]
    assert "+ Read the app list" in got["fresh"]["html"]
