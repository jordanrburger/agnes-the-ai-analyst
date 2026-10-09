"""Registering a tool the source already has updates that row, whatever id it carries.

The register form on an MCP source's page listed "Already registered — choose a
mode to re-overwrite" and then POSTed every selection under
`<source>__<original name>`. The API answers 409 `tool_id_exists` for an id it
already has, so re-registering a row this page had made failed with the raw
code; and a row registered any other way (`agnes admin mcp` writes
`<source>.<exposed name>`, the API mints an id) has a different id, so the same
POST inserted a SECOND row for the same upstream tool.

`toolRequestFor` decides the request for one selection. It is lifted out of the
rendered page and run under node, so what is asserted is the request that would
be sent, not a string in the template.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from src import identifier_validation
from src.sql_safe import is_safe_identifier


def _page(seeded_app) -> str:
    from src.repositories import mcp_sources_repo

    mcp_sources_repo().upsert(id="src_page", name="page_src", transport="http", url="https://mcp.example.com/mcp")
    resp = seeded_app["client"].get(
        "/admin/mcp-sources/src_page",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert resp.status_code == 200
    return resp.text


def _extract_function(tpl: str, signature: str) -> str:
    """Brace-matched extraction — a slice to the next known name would break the
    day an unrelated function is added between them."""
    start = tpl.index(signature)
    depth = 0
    started = False
    for i in range(start, len(tpl)):
        ch = tpl[i]
        if ch == "{":
            depth += 1
            started = True
        elif ch == "}":
            depth -= 1
            if started and depth == 0:
                return tpl[start : i + 1]
    raise AssertionError(f"unbalanced braces extracting {signature!r}")


def _request_for(seeded_app, selection: dict, registered: list[dict]) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    fn = _extract_function(_page(seeded_app), "function toolRequestFor(")
    script = f"""
const TOOLS_API = '/api/admin/mcp-tools';
const SOURCE_ID = 's7';
{fn}
const out = toolRequestFor({json.dumps(selection)}, {json.dumps(registered)});
console.log(JSON.stringify(out));
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _selection(name: str = "get_data_apps", **over) -> dict:
    sel = {
        "source_id": "s7",
        "original_name": name,
        "exposed_name": f"keboola_{name}",
        "mode": "materialize",
        "description": "lists apps",
        "input_schema": {"type": "object"},
        "schedule": "daily 03:00",
        "enabled": True,
    }
    sel.update(over)
    return sel


@pytest.mark.parametrize(
    "tool_id",
    [
        "s7.keboola_get_data_apps",  # `agnes admin mcp`: <source>.<exposed name>
        "0f6c2c9e-5f3a-4b1c-8d7e-6f5a4b3c2d1e",  # the API minting one
        "s7__get_data_apps",  # what this page (and the builder) registers itself
    ],
    ids=["cli", "api-minted", "page-made"],
)
def test_an_already_registered_tool_is_updated_in_place(seeded_app, tool_id):
    req = _request_for(
        seeded_app,
        _selection(),
        [{"tool_id": tool_id, "original_name": "get_data_apps", "exposed_name": "old", "mode": "passthrough"}],
    )
    assert req["method"] == "PUT", f"a re-register was sent as {req['method']}: it inserts a second row or 409s"
    assert req["url"] == f"/api/admin/mcp-tools/{tool_id}"
    body = req["body"]
    assert body["mode"] == "materialize"
    assert body["exposed_name"] == "keboola_get_data_apps"
    assert body["schedule"] == "daily 03:00"
    # Whether a row is callable is not what a re-register decides: a disabled row
    # would come back with every group it was ever granted to, and this page does
    # not even show that a row is disabled.
    assert "enabled" not in body
    for key in ("tool_id", "source_id", "original_name"):
        assert key not in body, f"{key} is the row's identity and is not what a re-register changes"


def test_a_re_register_does_not_wipe_a_description_the_upstream_did_not_send(seeded_app):
    """Every field of a PUT that is present is SET, so a null description would
    erase the one on the row."""
    req = _request_for(
        seeded_app,
        _selection(description=None, input_schema=None, mode="passthrough", schedule=None),
        [{"tool_id": "s7.x", "original_name": "get_data_apps", "exposed_name": "x", "mode": "materialize"}],
    )
    body = req["body"]
    assert "description" not in body and "input_schema" not in body, body
    # ...but leaving materialize mode has to be able to clear the schedule.
    assert "schedule" in body and body["schedule"] is None


def test_a_tool_the_source_does_not_have_is_created_under_the_deterministic_id(seeded_app):
    req = _request_for(seeded_app, _selection("create_widget"), [])
    assert req["method"] == "POST"
    assert req["url"] == "/api/admin/mcp-tools"
    assert req["body"]["tool_id"] == "s7__create_widget"
    assert req["body"]["source_id"] == "s7"
    assert req["body"]["original_name"] == "create_widget"


def test_a_row_whose_name_merely_contains_the_name_is_not_the_same_tool(seeded_app):
    req = _request_for(
        seeded_app,
        _selection("get_data_apps"),
        [{"tool_id": "s7.x", "original_name": "get_data_apps_v2", "exposed_name": "x", "mode": "passthrough"}],
    )
    assert req["method"] == "POST", "a different tool was overwritten because its name contains this one"


def _save_tools(
    seeded_app,
    *,
    rows: list[dict],
    proposals: list[dict],
    registered: list[dict],
    ok: bool = True,
    fail_after: int | None = None,
):
    """Run the page's REAL save handler under node against fake rows and a scripted
    `fetch`, and return what it sent and what it told the admin.

    `rows` are what the admin left in the table: name, mode, exposed name, schedule.
    """
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    page = _page(seeded_app)
    fns = "\n".join(_extract_function(page, sig) for sig in ("function toolRequestFor(", "async function saveTools("))
    safe_name = re.search(r"^const SAFE_TABLE_NAME = .*?;$", page, re.MULTILINE).group(0)
    script = f"""
const TOOLS_API = '/api/admin/mcp-tools';
const SOURCE_ID = 's7';
const proposals = {json.dumps(proposals)};
const registered = {json.dumps(registered)};
const toasts = [];
const toast = (msg, kind, ms) => toasts.push([kind, msg, ms]);
let reloaded = 0;
const loadRegistered = async () => {{ reloaded++; }};
const calls = [];
const failAfter = {json.dumps(fail_after)};
global.fetch = async (url, opts) => {{
  calls.push({{ url, method: (opts || {{}}).method, body: JSON.parse((opts || {{}}).body || 'null') }});
  const good = {str(ok).lower()} && (failAfter === null || calls.length <= failAfter);
  return {{ ok: good, status: good ? 200 : 409, json: async () => ({{ detail: 'boom' }}) }};
}};
const rows = {json.dumps(rows)}.map((r) => ({{
  dataset: {{ toolName: r.name }},
  querySelector: (sel) => {{
    if (sel.startsWith('input[type="radio"]')) return {{ value: r.mode }};
    if (sel === '[data-field="exposed_name"]') return {{ value: r.exposed }};
    if (sel === '[data-field="schedule"]') return {{ value: r.schedule || '' }};
    return null;
  }},
}}));
const btn = {{ disabled: false }};
global.document = {{
  getElementById: () => btn,
  querySelectorAll: () => rows,
}};
{safe_name}
{fns}
(async () => {{
  await saveTools();
  console.log(JSON.stringify({{ calls, toasts, reloaded, btnEnabledAgain: btn.disabled === false }}));
}})();
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _row(name, mode="passthrough", exposed=None, schedule=""):
    return {"name": name, "mode": mode, "exposed": exposed or f"keboola_{name}", "schedule": schedule}


def test_the_save_handler_updates_an_existing_row_and_creates_a_new_one(seeded_app):
    """The call site, not just the function: the request that goes out is the one
    `toolRequestFor` decided. Two rows that a mutation of the loop would confuse."""
    res = _save_tools(
        seeded_app,
        rows=[_row("get_data_apps", "materialize", schedule="daily 03:00"), _row("create_widget")],
        proposals=[
            {"name": "get_data_apps", "read_only": True, "description": "lists apps"},
            {"name": "create_widget", "read_only": None, "description": "makes a widget"},
        ],
        registered=[{"tool_id": "s7.keboola_get_data_apps", "original_name": "get_data_apps"}],
    )
    by_url = {c["url"]: c for c in res["calls"]}
    updated = by_url["/api/admin/mcp-tools/s7.keboola_get_data_apps"]
    assert updated["method"] == "PUT" and updated["body"]["mode"] == "materialize"
    created = by_url["/api/admin/mcp-tools"]
    assert created["method"] == "POST" and created["body"]["tool_id"] == "s7__create_widget"
    kind, msg, *_ = res["toasts"][0]
    # `create_widget` is unmarked, so the create is a mutating tool and the toast says so.
    assert kind == "success" and msg.startswith("Saved 2 tool(s)."), res["toasts"]
    assert res["reloaded"] == 1 and res["btnEnabledAgain"]


@pytest.mark.parametrize(
    "proposal, mutating",
    [
        ({"read_only": True}, False),  # the upstream declared a read
        ({"read_only": False}, True),  # ...declared a write
        ({"read_only": None}, True),  # ...said nothing: not the same as safe
        ({}, True),  # no hint at all
        ({"read_only": True, "suggested_mode": "skip", "reason": "mutating-named or write-described tool"}, True),
    ],
    ids=["declared-read", "declared-write", "unmarked", "no-hint", "write-named"],
)
def test_a_new_tool_is_registered_as_mutating_unless_the_upstream_declared_a_read(seeded_app, proposal, mutating):
    """The page never sent `mutating`, so the API defaulted it to False: a write
    tool registered here was a plain read for every grant. The builder and the CLI
    have always applied "the server saying nothing is not the server saying it is
    safe"; this is the same rule."""
    res = _save_tools(
        seeded_app,
        rows=[_row("save_comment")],
        proposals=[{"name": "save_comment", **proposal}],
        registered=[],
    )
    (call,) = res["calls"]
    assert call["method"] == "POST" and call["body"]["mutating"] is mutating, call["body"]


@pytest.mark.parametrize(
    "proposal, sent",
    [
        ({"read_only": False}, True),  # the upstream now says it writes
        # A name that looks like a write is a guess: a new row is registered as a write, but a
        # re-register does not override the flag on it.
        ({"read_only": True, "suggested_mode": "skip", "reason": "mutating-named or write-described tool"}, None),
        ({"read_only": None}, None),  # the upstream says nothing: the stored flag stands
        ({"read_only": True}, None),  # a declared read never loosens it
    ],
    ids=["declared-write", "write-named-not-declared", "unmarked", "declared-read"],
)
def test_a_re_register_only_tightens_mutating_on_an_explicit_declaration(seeded_app, proposal, sent):
    """Silence is not evidence, so it does not override an admin's own correction
    of the flag; a declared write does tighten it; nothing ever loosens it."""
    res = _save_tools(
        seeded_app,
        rows=[_row("search")],
        proposals=[{"name": "search", **proposal}],
        registered=[{"tool_id": "s7.x", "original_name": "search"}],
    )
    body = res["calls"][0]["body"]
    assert body.get("mutating") is sent, body


def test_the_create_body_does_not_carry_the_internal_marker(seeded_app):
    res = _save_tools(
        seeded_app,
        rows=[_row("create_widget")],
        proposals=[{"name": "create_widget", "read_only": False}],
        registered=[],
    )
    assert "declared_write" not in res["calls"][0]["body"], res["calls"][0]["body"]


def test_the_id_of_an_existing_row_is_url_encoded(seeded_app):
    """`agnes admin mcp tool add --tool-id` takes any string."""
    res = _save_tools(
        seeded_app,
        rows=[_row("get_data_apps")],
        proposals=[{"name": "get_data_apps", "read_only": True}],
        registered=[{"tool_id": "s7.we ird/id#1", "original_name": "get_data_apps"}],
    )
    assert res["calls"][0]["url"] == "/api/admin/mcp-tools/s7.we%20ird%2Fid%231"


def test_a_failed_row_is_named_and_the_rest_still_go(seeded_app):
    res = _save_tools(
        seeded_app,
        rows=[_row("a_tool"), _row("b_tool")],
        proposals=[{"name": "a_tool"}, {"name": "b_tool"}],
        registered=[],
        ok=False,
    )
    assert len(res["calls"]) == 2, "one failure stopped the others"
    kind, msg, ms = res["toasts"][0]
    assert kind == "error" and "a_tool" in msg and "b_tool" in msg
    assert ms >= 10000, "a failure that names rows must stay up long enough to read them"


def test_the_form_offers_the_exposed_name_the_row_already_has(seeded_app):
    """The input was seeded with the page's suggestion for every tool, so a
    re-register PUT renamed the tool and agents calling it by name lost it."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    page = _page(seeded_app)
    fn = _extract_function(page, "function exposedNameFor(")
    sug = _extract_function(page, "function suggestExposedName(")
    script = f"""
{sug}
{fn}
const registered = [{{ tool_id: 's7.x', original_name: 'get_data_apps', exposed_name: 'crm_apps' }}];
console.log(JSON.stringify([
  exposedNameFor({{ name: 'get_data_apps' }}, registered, 'Keboola CRM'),
  exposedNameFor({{ name: 'create_widget' }}, registered, 'Keboola CRM'),
]));
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == ["crm_apps", "keboola_crm_create_widget"]


def test_a_materialized_tool_needs_a_name_the_sync_engine_can_catalog(seeded_app):
    """The exposed name of a materialized tool becomes its table name, and the
    orchestrator drops a table whose name is not a safe identifier without a word.
    The CLI's passthrough default is dotted (`lin.get_issue`), so seeding the form
    from the row's own name can put one here."""
    res = _save_tools(
        seeded_app,
        rows=[_row("get_issue", "materialize", exposed="lin.get_issue", schedule="daily 03:00")],
        proposals=[{"name": "get_issue", "read_only": True}],
        registered=[{"tool_id": "s7.lin.get_issue", "original_name": "get_issue", "exposed_name": "lin.get_issue"}],
    )
    assert res["calls"] == [], "a name the orchestrator would drop was sent"
    kind, msg, *_ = res["toasts"][0]
    assert kind == "error" and "lin.get_issue" in msg and "underscores" in msg


def test_a_dotted_name_is_still_fine_for_a_passthrough_tool(seeded_app):
    res = _save_tools(
        seeded_app,
        rows=[_row("get_issue", "passthrough", exposed="lin.get_issue")],
        proposals=[{"name": "get_issue", "read_only": True}],
        registered=[{"tool_id": "s7.lin.get_issue", "original_name": "get_issue", "exposed_name": "lin.get_issue"}],
    )
    assert len(res["calls"]) == 1 and res["calls"][0]["method"] == "PUT"


_NAME_CASES = [
    "crm_apps",
    "lin.get_issue",
    "get-docs",
    "_internal",
    "crm2",
    "2crm",
    "",
    "a" * 64,
    "a" * 65,
    "drop table",
]


def test_saving_a_new_mutating_tool_says_what_that_means(seeded_app):
    """`Saved 1 tool(s).` reads as "callable". A mutating tool is refused for a
    group until an admin opts that group in per tool."""
    res = _save_tools(
        seeded_app,
        rows=[_row("save_comment"), _row("get_issue")],
        proposals=[{"name": "save_comment", "read_only": None}, {"name": "get_issue", "read_only": True}],
        registered=[],
    )
    kind, msg, *_ = res["toasts"][0]
    assert kind == "success" and "1 new passthrough tool(s) are registered as mutating" in msg, msg
    assert "allow_mutating" in msg, msg


def test_saving_only_declared_reads_adds_no_warning(seeded_app):
    res = _save_tools(
        seeded_app,
        rows=[_row("get_issue")],
        proposals=[{"name": "get_issue", "read_only": True}],
        registered=[],
    )
    assert res["toasts"] == [["success", "Saved 1 tool(s).", 3500]], res["toasts"]


def _registered_row_html(seeded_app, row: dict) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    page = _page(seeded_app)
    esc = _extract_function(page, "function esc(")
    fn = _extract_function(page, "function registeredRowHtml(")
    script = f"{esc}\n{fn}\nconsole.log(JSON.stringify(registeredRowHtml({json.dumps(row)})));"
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_ROW = {"tool_id": "s7.x", "original_name": "get_data_apps", "exposed_name": "crm_apps", "mode": "materialize"}


def test_a_disabled_row_is_marked_and_not_offered_a_run(seeded_app):
    html = _registered_row_html(seeded_app, {**_ROW, "enabled": False})
    assert ">disabled<" in html, "nothing on the page says the row is disabled"
    assert 'class="mode-pill mode-disabled"' in html, "the pill has no look of its own"
    assert ".mode-disabled" in _page(seeded_app), "the pill's class has no CSS"
    assert re.search(r'data-act="materialize"[^>]* disabled>', html), "a disabled row is offered Materialize now"


def test_an_enabled_row_is_not_marked_and_can_be_run(seeded_app):
    html = _registered_row_html(seeded_app, {**_ROW, "enabled": True})
    assert ">disabled<" not in html
    assert not re.search(r'data-act="materialize"[^>]* disabled>', html)


def test_the_notes_stay_long_enough_to_be_read(seeded_app):
    """A 3.5-second toast cannot carry a 175-character instruction."""
    res = _save_tools(
        seeded_app,
        rows=[_row("save_comment")],
        proposals=[{"name": "save_comment", "read_only": None}],
        registered=[],
    )
    _kind, msg, ms = res["toasts"][0]
    assert "allow_mutating" in msg and ms >= 10000, (ms, msg)
    plain = _save_tools(
        seeded_app, rows=[_row("get_issue")], proposals=[{"name": "get_issue", "read_only": True}], registered=[]
    )
    assert plain["toasts"][0][2] in (None, 3500), "a plain save started to linger"


def test_a_materialized_tool_gets_no_allow_mutating_note(seeded_app):
    """No group calls a materialized tool; it is read as a table."""
    res = _save_tools(
        seeded_app,
        rows=[_row("get_data_apps", "materialize", exposed="crm_apps", schedule="daily 03:00")],
        proposals=[{"name": "get_data_apps", "read_only": None}],
        registered=[],
    )
    assert res["toasts"][0][1] == "Saved 1 tool(s)."


def test_the_note_survives_a_partial_failure(seeded_app):
    """One row was created, one failed. The one that was created is still mutating."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    # A scripted fetch that fails only the second request.
    res = _save_tools(
        seeded_app,
        rows=[_row("save_comment"), _row("get_issue")],
        proposals=[{"name": "save_comment", "read_only": None}, {"name": "get_issue", "read_only": True}],
        registered=[],
        fail_after=1,
    )
    kind, msg, _ms = res["toasts"][0]
    assert kind == "error" and "get_issue" in msg and "allow_mutating" in msg, msg
    # The server's own detail must not run into the note.
    assert re.search(r"boom\. \d+ new passthrough", msg), msg


def test_tightening_an_existing_tool_is_said_too(seeded_app):
    res = _save_tools(
        seeded_app,
        rows=[_row("search")],
        proposals=[{"name": "search", "read_only": False}],
        registered=[{"tool_id": "s7.x", "original_name": "search"}],
    )
    assert "1 existing tool(s) are now mutating" in res["toasts"][0][1], res["toasts"]


@pytest.mark.parametrize(
    "row, said",
    [
        ({"mode": "passthrough", "mutating": False}, True),  # a real tightening
        ({"mode": "passthrough", "mutating": True}, False),  # already mutating: nothing changed
        ({"mode": "materialize", "mutating": False}, False),  # no group calls a table
    ],
    ids=["was-a-read", "already-mutating", "materialized"],
)
def test_only_a_real_tightening_is_said(seeded_app, row, said):
    res = _save_tools(
        seeded_app,
        rows=[_row("search", row["mode"], exposed="crm_search", schedule="daily 03:00")],
        proposals=[{"name": "search", "read_only": False}],
        registered=[{"tool_id": "s7.x", "original_name": "search", "exposed_name": "crm_search", **row}],
    )
    assert ("are now mutating" in res["toasts"][0][1]) is said, res["toasts"]


def _clash_run(seeded_app, rows, registered=()):
    return _save_tools(
        seeded_app,
        rows=rows,
        proposals=[{"name": r["name"], "read_only": True} for r in rows],
        registered=list(registered),
    )


def test_two_tools_with_one_exposed_name_are_refused(seeded_app):
    """The sanitized default maps every unsafe character to `_` and cuts at 64, so
    `get-docs` and `get.docs` suggest one name — and one table, or one reachable tool."""
    res = _clash_run(seeded_app, [_row("get-docs", exposed="crm_get_docs"), _row("get.docs", exposed="crm_get_docs")])
    assert res["calls"] == [], "two tools with one name were sent"
    kind, msg, _ms = res["toasts"][0]
    assert kind == "error" and "crm_get_docs" in msg and "get-docs" in msg and "get.docs" in msg, msg


def test_a_name_another_registered_tool_already_has_is_refused(seeded_app):
    res = _clash_run(
        seeded_app,
        [_row("create_widget", exposed="crm_apps")],
        registered=[{"tool_id": "s7.x", "original_name": "get_data_apps", "exposed_name": "crm_apps"}],
    )
    assert res["calls"] == [] and "crm_apps" in res["toasts"][0][1]


def test_re_saving_a_tool_under_its_own_name_is_not_a_clash(seeded_app):
    res = _clash_run(
        seeded_app,
        [_row("get_data_apps", exposed="crm_apps")],
        registered=[{"tool_id": "s7.x", "original_name": "get_data_apps", "exposed_name": "crm_apps"}],
    )
    assert len(res["calls"]) == 1 and res["calls"][0]["method"] == "PUT"


_AB = [
    {"tool_id": "s7.a", "original_name": "a_tool", "exposed_name": "crm_a"},
    {"tool_id": "s7.b", "original_name": "b_tool", "exposed_name": "crm_b"},
]
_RELEASE_HINT = "still holds one of those names"


def test_a_swap_is_refused_before_anything_is_sent(seeded_app):
    """The requests go out one by one, so `a_tool` would take `crm_b` while `b_tool` still had it,
    and a failure of the second request would leave two rows on one name."""
    res = _clash_run(seeded_app, [_row("a_tool", exposed="crm_b"), _row("b_tool", exposed="crm_a")], registered=_AB)
    assert res["calls"] == [], "a swap was sent"
    kind, msg, ms = res["toasts"][0]
    assert kind == "error" and "crm_a" in msg and "crm_b" in msg and _RELEASE_HINT in msg, msg
    # A swap cannot be done by saving one rename at a time; the message has to say how it can.
    assert "temporary" in msg, msg
    assert ms >= 14000, f"a two-sentence hint shown for {ms} ms cannot be read"


@pytest.mark.parametrize("a_first", [True, False], ids=["taker-first", "leaver-first"])
def test_a_rename_into_a_name_another_row_is_giving_up_is_refused(seeded_app, a_first):
    """Not only a swap: `a_tool` wants the name `b_tool` leaves in the same save, in either row order."""
    rows = [_row("a_tool", exposed="crm_b"), _row("b_tool", exposed="crm_b2")]
    res = _clash_run(seeded_app, rows if a_first else rows[::-1], registered=_AB)
    assert res["calls"] == [], "a rename that relied on a later request was sent"
    msg = res["toasts"][0][1]
    assert "crm_b (b_tool and a_tool)" in msg and _RELEASE_HINT in msg, msg
    assert msg.count("crm_b (") == 1, "one collision is listed once"


def test_a_name_no_one_gives_up_gets_no_release_hint(seeded_app):
    """The hint is only true when the holder is moving off the name in this same save."""
    held_elsewhere = _clash_run(seeded_app, [_row("a_tool", exposed="crm_b")], registered=_AB)
    kept = _clash_run(seeded_app, [_row("a_tool", exposed="crm_b"), _row("b_tool", exposed="crm_b")], registered=_AB)
    twins = _clash_run(seeded_app, [_row("get-docs", exposed="crm_x"), _row("get.docs", exposed="crm_x")])
    for res in (held_elsewhere, kept, twins):
        _kind, msg, ms = res["toasts"][0]
        assert res["calls"] == [] and _RELEASE_HINT not in msg and ms == 10000, res["toasts"]
    # One collision is one entry, whichever row comes first and whoever keeps the name.
    assert kept["toasts"][0][1].count("crm_b (") == 1, kept["toasts"]
    assert twins["toasts"][0][1].count("crm_x (") == 1, twins["toasts"]


@pytest.mark.parametrize(
    "steps",
    [
        [(("crm_a", "crm_b"), ("b_tool", "crm_b2")), (("crm_a", "crm_b2"), ("a_tool", "crm_b"))],
        [
            (("crm_a", "crm_b"), ("a_tool", "crm_tmp")),
            (("crm_tmp", "crm_b"), ("b_tool", "crm_a")),
            (("crm_tmp", "crm_a"), ("a_tool", "crm_b")),
        ],
    ],
    ids=["chain-in-two-saves", "swap-in-three-saves"],
)
def test_the_way_out_the_hint_names_works(seeded_app, steps):
    """The message tells the admin to save the renames one at a time, through a temporary name for
    a swap. Each save here runs against the rows the previous one left, and each is sent."""
    for (a, b), (tool, exposed) in steps:
        registered = [
            {"tool_id": "s7.a", "original_name": "a_tool", "exposed_name": a},
            {"tool_id": "s7.b", "original_name": "b_tool", "exposed_name": b},
        ]
        res = _clash_run(seeded_app, [_row(tool, exposed=exposed)], registered=registered)
        assert [c["method"] for c in res["calls"]] == ["PUT"], (tool, exposed, res["toasts"])
        assert res["calls"][0]["body"]["exposed_name"] == exposed


def test_renames_into_free_names_still_go_through(seeded_app):
    """The rule refuses a name that is taken right now, not renaming."""
    res = _clash_run(seeded_app, [_row("a_tool", exposed="crm_a2"), _row("b_tool", exposed="crm_b2")], registered=_AB)
    assert [c["method"] for c in res["calls"]] == ["PUT", "PUT"], res["toasts"]


def test_the_real_toast_honors_how_long_it_was_asked_to_stay(seeded_app):
    """Every other test replaces `toast` with a recorder, so this is the only one that
    runs it: the message stays up for `ms`, and for 3.5 seconds when not asked."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    fn = _extract_function(_page(seeded_app), "function toast(")
    script = f"""
const delays = [];
global.setTimeout = (fn, ms) => {{ delays.push(ms); return 0; }};
global.requestAnimationFrame = (f) => f();
const stack = {{ appendChild() {{}} }};
global.document = {{ createElement: () => ({{ classList: {{ add() {{}}, remove() {{}} }}, remove() {{}} }}), getElementById: () => stack }};
{fn}
toast('a', 'error', 12345);
toast('b');
console.log(JSON.stringify(delays));
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [12345, 3500]


def test_both_blocking_errors_are_reported_together(seeded_app):
    res = _save_tools(
        seeded_app,
        rows=[
            _row("a_tool", "materialize", exposed="crm_a", schedule=""),
            _row("b_tool", "materialize", exposed="lin.b", schedule="daily 03:00"),
        ],
        proposals=[{"name": "a_tool"}, {"name": "b_tool"}],
        registered=[],
    )
    assert res["calls"] == []
    _kind, msg, _ms = res["toasts"][0]
    assert "Schedule is required" in msg and "a_tool" in msg and "lin.b" in msg, msg
    assert "ASCII letters" in msg, "the rule is ASCII-only and the message must say so"
    assert _ms >= 10000, "blocking errors must stay up long enough to read"


@pytest.mark.parametrize(
    "source, tool, expected",
    [
        ("Keboola CRM", "create_widget", "keboola_crm_create_widget"),
        ("context7", "get-library-docs", "context7_get_library_docs"),  # a hyphen is not a table-name character
        ("2fa", "search", "t_2fa_search"),  # a leading digit is not either
        ("crm", "lin.get_issue", "crm_lin_get_issue"),
        ("s" * 40, "t" * 40, ("s" * 40 + "_" + "t" * 40)[:64]),
    ],
)
def test_the_suggested_exposed_name_is_always_a_safe_table_name(seeded_app, source, tool, expected):
    """The page's own default used to trip the page's own rule for materialize."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    page = _page(seeded_app)
    fn = _extract_function(page, "function suggestExposedName(")
    safe = re.search(r"^const SAFE_TABLE_NAME = .*?;$", page, re.MULTILINE).group(0)
    script = f"{safe}\n{fn}\nconst n = suggestExposedName({json.dumps(tool)}, {json.dumps(source)});\nconsole.log(JSON.stringify([n, SAFE_TABLE_NAME.test(n)]));"
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    name, safe_ok = json.loads(out.stdout)
    assert name == expected and safe_ok is True, (name, safe_ok)


def _js_accepts(page: str, names: list[str]) -> list[bool]:
    """The page's OWN regex, evaluated by the JS engine — not translated to Python."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    safe = re.search(r"^const SAFE_TABLE_NAME = .*?;$", page, re.MULTILINE).group(0)
    script = f"{safe}\nconsole.log(JSON.stringify({json.dumps(names)}.map((n) => SAFE_TABLE_NAME.test(n))));"
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_page_rule_is_at_least_as_strict_as_the_servers_for_every_case(seeded_app):
    """Run under the JS engine, against BOTH server-side copies (the API's and the one the
    orchestrator applies). The engines disagree on a trailing newline: Python's `$` matches
    before it, so the servers accept `abc\\n`. The page refuses it, which is the safe
    direction, and this test does not pin the servers' side of that."""
    names = _NAME_CASES + ["abc\n", "é_x", "a b", "a.b", "a-b", "9"]
    js = dict(zip(names, _js_accepts(_page(seeded_app), names), strict=True))
    for name in names:
        for server in (is_safe_identifier, identifier_validation.is_safe_identifier):
            if server(name):
                continue
            assert js[name] is False, f"the page takes {name!r}, which {server.__module__} refuses"
    for name in _NAME_CASES:
        assert js[name] is is_safe_identifier(name) is identifier_validation.is_safe_identifier(name), name
    assert js["abc\n"] is False


_STUB = r"""
// A forgiving recording DOM for running a page's whole inline script: any element property that is not
// modelled is a callable/chainable stub, browser globals that a page may touch at load exist, and a stray
// error (uncaught exception / unhandled rejection) is reported instead of killing the process.
const vm = require('vm');
const listeners = {};
const errors = [];
process.on('unhandledRejection', (e) => errors.push('unhandledRejection: ' + (e && e.message)));
process.on('uncaughtException', (e) => errors.push('uncaughtException: ' + (e && e.message)));

function chain(label) {                       // callable + chainable + primitive-coercible universal stub
  const f = function () { return chain(label + '()'); };
  return new Proxy(f, {
    get: (_o, k) => (k === Symbol.toPrimitive ? () => '' : k === 'then' ? undefined : k === 'length' ? 0 : chain(label + '.' + String(k))),
    set: () => true, apply: () => chain(label + '()'), construct: () => chain('new ' + label),
  });
}
function el(id) {
  const t = { style: {}, dataset: {}, children: [], value: '', checked: false, innerHTML: '', textContent: '',
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    appendChild(c) { this.children.push(c); return c; }, remove() {}, setAttribute() {}, getAttribute: () => null,
    querySelector: () => el(id + '>q'), querySelectorAll: () => [], focus() {}, click() {},
    addEventListener(ev, fn) { ((listeners[id] = listeners[id] || {})[ev] = listeners[id][ev] || []).push(fn); } };
  return new Proxy(t, { get: (o, k) => (k in o ? o[k] : chain(id + '.' + String(k))), set: (o, k, v) => { o[k] = v; return true; } });
}
const els = {};
const doc = { getElementById: (id) => (els[id] = els[id] || el(id)), querySelector: () => el('q'), querySelectorAll: () => [],
  createElement: (tag) => el('new-' + tag), addEventListener() {}, removeEventListener() {}, dispatchEvent() { return true; },
  body: el('body'), head: el('head'), documentElement: el('html'), cookie: '' };
const noop = function () {};
const sandbox = { document: doc, console, setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {}, requestAnimationFrame: (f) => f(),
  queueMicrotask, structuredClone, performance, URL, URLSearchParams, AbortController, TextEncoder, TextDecoder, atob, btoa, Blob,
  encodeURIComponent, decodeURIComponent, Intl, crypto: { randomUUID: () => '00000000-0000-4000-8000-000000000000', getRandomValues: (a) => a },
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}), text: async () => '' }), location: { href: '', search: '', hash: '', pathname: '/' },
  navigator: { clipboard: { writeText: async () => {}, readText: async () => '' }, userAgent: 'stub' }, confirm: () => true, alert: noop, history: { replaceState: noop, pushState: noop },
  getComputedStyle: () => ({}), localStorage: { getItem: () => null, setItem: noop, removeItem: noop }, sessionStorage: { getItem: () => null, setItem: noop, removeItem: noop },
  matchMedia: () => ({ matches: false, addEventListener: noop, removeEventListener: noop }),
  addEventListener: noop, removeEventListener: noop, dispatchEvent: () => true, requestIdleCallback: (f) => f(),
  Event: class { constructor(t) { this.type = t; } }, CustomEvent: class { constructor(t, o) { this.type = t; this.detail = o && o.detail; } },
  ResizeObserver: class { observe() {} disconnect() {} }, IntersectionObserver: class { observe() {} disconnect() {} }, MutationObserver: class { observe() {} disconnect() {} },
  FormData: class { append() {} }, XMLHttpRequest: class { open() {} send() {} } };
sandbox.window = sandbox; sandbox.self = sandbox; sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
try { new vm.Script(require('fs').readFileSync(0, 'utf8')).runInContext(ctx); } catch (e) { errors.push('load: ' + e.message); }
setTimeout(() => {
  let result = { loadErrors: errors.slice() };
  try {
    const save = (listeners['save-tools-btn'] || {}).click || [];
    vm.runInContext(`
      source = { name: 'Keboola CRM' };
      registered = [{ tool_id: 's7.x', original_name: 'get_data_apps', exposed_name: 'crm_apps', mode: 'passthrough', enabled: true }];
      proposals = [{ name: 'get_data_apps', suggested_mode: 'passthrough', description: 'd' },
                   { name: 'create_widget', suggested_mode: 'skip', reason: 'mutating-named', description: 'w' }];
      renderProposals();`, ctx);
    const html = els['discover-body'].innerHTML || '';
    result.saveListeners = save.length;
    result.isSaveTools = save.length === 1 && save[0] === sandbox.saveTools;
    result.exposedInputs = [...html.matchAll(/data-field="exposed_name" value="([^"]*)"/g)].map((m) => m[1]);
  } catch (e) { result.error = String(e); }
  process.stdout.write('\n__WIRING__' + JSON.stringify(result) + '\n');   // a marker, so page logging cannot corrupt the parse
}, 50);
"""


def test_the_page_wires_the_save_button_and_seeds_the_form(seeded_app):
    """The page's WHOLE inline script, run under a forgiving recording DOM: the Save button's
    click listener is the page's `saveTools`, and the proposals table is seeded from the
    registered row through `exposedNameFor`. A commented-out line or a helper called only in a
    comment cannot pass this, which a substring match could. The script is chosen by what it
    contains, the stub models the browser globals a page may touch at load, and a stray error
    is reported instead of crashing, so an unrelated addition to the page does not break it."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    scripts = re.findall(r"<script>(.*?)</script>", _page(seeded_app), re.DOTALL)
    page_script = next((sc for sc in scripts if "async function saveTools(" in sc), None)
    assert page_script is not None, "the page's inline script no longer defines saveTools"
    out = subprocess.run([node, "-e", _STUB], input=page_script, capture_output=True, text=True, check=False)
    marked = [ln for ln in out.stdout.splitlines() if ln.startswith("__WIRING__")]
    assert out.returncode == 0 and marked, f"the page script did not run under the stub: {out.stderr[:400]}"
    res = json.loads(marked[-1][len("__WIRING__") :])
    assert not res.get("loadErrors") and not res.get("error"), f"the page script raised under the stub: {res}"
    assert res["isSaveTools"], f"the Save button is not wired to saveTools: {res}"
    assert res["exposedInputs"] == ["crm_apps", "keboola_crm_create_widget"], (
        f"the form is not seeded from the row: {res}"
    )
