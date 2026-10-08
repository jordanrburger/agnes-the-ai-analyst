"""The Add picker explains what a group already reaches through Everyone.

`/admin/access` → open a group → "+ Add to this group" lists everything the
group does not have yet. "Has" counted a grant inherited from Everyone the
same as one written against the group, so a candidate reached that way was
simply not offered — and a search for it answered "Nothing left matches".

That silence read as "this thing cannot be granted in the UI" on a real
instance: chat is seeded to Everyone on first boot (`app/chat/grant_seed.py`),
so on every instance the one item called "Cloud chat" was missing from every
other group's picker, with nothing on screen saying why or where it was.

A DIRECT grant is still withheld — the picker's subtitle promises "everything
the group does not have yet", and a row the group holds itself is a row on
the page behind the drawer. An INHERITED one is now shown, not offered: no
checkbox, a line saying Everyone has it (this group included), and the same
`Everyone →` link the group's own list uses, which is where a revoke can be
made if the admin wants the thing narrowed to one group.

Executed under node, not grepped: the module's real declarations run in
their real order (the harness in test_admin_access_renderers.py), the
overview is seeded the way `loadOverview` would, and `pickerCandidates` is
lifted out of the file verbatim rather than reimplemented.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.helpers.access_page import access_js

_SLICE_END = "  function renderGroups() {"

EVERYONE = "ev-0000"
FINANCE = "fin-0001"

#: What `/api/admin/access-overview` sends, cut down to what the picker reads.
OVERVIEW = {
    "groups": [
        {"id": EVERYONE, "name": "Everyone", "is_system": True, "is_everyone": True},
        {"id": FINANCE, "name": "Finance", "is_system": False, "is_everyone": False},
    ],
    "grants": [],
    "families": [
        {"key": "knowledge", "display_name": "Knowledge", "blurb": ""},
        {"key": "capability", "display_name": "Capabilities", "blurb": ""},
        {"key": "surface", "display_name": "Surfaces", "blurb": ""},
    ],
    "resources": [
        {
            "type_key": "data_package",
            "type_display": "Data packages",
            "family": "knowledge",
            "blocks": [{"name": "Data packages", "items": [{"resource_id": "pkg-1", "name": "Finance data"}]}],
        },
        {
            "type_key": "chat",
            "type_display": "Cloud chat",
            "family": "surface",
            "blocks": [
                {
                    "name": "Cloud chat",
                    "items": [
                        {
                            "resource_id": "chat",
                            "name": "Cloud chat",
                            "description": "Access to the cloud-hosted Claude chat (the /chat web UI and the Slack DM bot).",
                        }
                    ],
                }
            ],
        },
    ],
}


def _grant(group_id: str, rtype: str, rid: str) -> dict:
    return {
        "id": f"g-{group_id}-{rtype}-{rid}",
        "group_id": group_id,
        "resource_type": rtype,
        "resource_id": rid,
        "requirement": "available",
    }


def _declarations() -> str:
    js = access_js()
    start = js.index('"use strict";') + len('"use strict";')
    return js[start : js.index(_SLICE_END)]


def _picker_candidates() -> str:
    """`pickerCandidates`, verbatim, up to the function's closing brace."""
    js = access_js()
    start = js.index("  function pickerCandidates() {")
    return js[start : js.index("\n  }\n", start) + len("\n  }\n")]


def _run(body: str, *, grants: list[dict], group: str, q: str = "") -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    overview = dict(OVERVIEW, grants=grants)
    boot = json.dumps(json.dumps({"viewer_user_id": "admin1", "words": {}}))
    script = f"""
const document = {{
  getElementById: (id) => (id === "ax-boot-data" ? {{ textContent: {boot} }} : null),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: () => {{}},
}};
const window = {{ location: {{ search: "", hash: "" }}, AgnesTime: null, AgnesKindGlyph: null }};
const sessionStorage = {{ getItem: () => null, setItem: () => {{}} }};
const M = (function () {{
{_declarations()}
  overview = {json.dumps(overview)};
  let pickerState = {{ mode: "resources", group: {json.dumps(group)},
    scope: addScopeFor({json.dumps(group)}, overview.groups), chosen: new Set(),
    q: {json.dumps(q)}, kind: "", fam: "", collapsed: new Set() }};
  let pickerRemoteFiles = {{ q: "", items: [], token: 0 }};
{_picker_candidates()}
  return {{ pickerHolding, pickerRowHtml, pickerCandidates, everyoneGroupId }};
}})();
let OUT;
{body}
console.log(JSON.stringify(OUT));
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _candidates(*, grants, group, q="chat"):
    """Family → [{type, rid, inherited}] as `pickerCandidates` returns them."""
    return _run(
        "OUT = Object.fromEntries([...M.pickerCandidates().entries()].map(([fam, rows]) => "
        "[fam, rows.map((r) => ({ type: r.t.type_key, rid: r.i.resource_id, inherited: !!r.inherited }))]));",
        grants=grants,
        group=group,
        q=q,
    )


class TestWhatTheOpenGroupHoldsOfACandidate:
    def test_nothing_held_is_offered(self):
        out = _run('OUT = M.pickerHolding("' + FINANCE + '", "chat", "chat");', grants=[], group=FINANCE)
        assert out == ""

    def test_a_direct_grant_is_held(self):
        out = _run(
            'OUT = M.pickerHolding("' + FINANCE + '", "chat", "chat");',
            grants=[_grant(FINANCE, "chat", "chat")],
            group=FINANCE,
        )
        assert out == "direct"

    def test_an_everyone_grant_is_inherited(self):
        out = _run(
            'OUT = M.pickerHolding("' + FINANCE + '", "chat", "chat");',
            grants=[_grant(EVERYONE, "chat", "chat")],
            group=FINANCE,
        )
        assert out == "inherited"

    def test_everyone_holds_its_own_grant_directly(self):
        """Opened on Everyone itself, the same row is a direct holding — the
        carrier does not inherit from itself."""
        out = _run(
            'OUT = M.pickerHolding("' + EVERYONE + '", "chat", "chat");',
            grants=[_grant(EVERYONE, "chat", "chat")],
            group=EVERYONE,
        )
        assert out == "direct"


class TestTheCandidateListShowsWhatEveryoneAlreadyGives:
    def test_the_seeded_case_a_search_for_chat_finds_cloud_chat(self):
        """The production shape: chat granted to Everyone, a search for
        "chat" from another group. It used to answer nothing at all."""
        out = _candidates(grants=[_grant(EVERYONE, "chat", "chat")], group=FINANCE)
        assert out == {"surface": [{"type": "chat", "rid": "chat", "inherited": True}]}

    def test_a_direct_grant_is_still_withheld(self):
        out = _candidates(grants=[_grant(FINANCE, "chat", "chat")], group=FINANCE)
        assert out == {}

    def test_a_grant_nobody_holds_is_offered_plainly(self):
        out = _candidates(grants=[], group=FINANCE)
        assert out == {"surface": [{"type": "chat", "rid": "chat", "inherited": False}]}

    def test_on_everyone_its_own_grant_is_withheld_not_explained(self):
        out = _candidates(grants=[_grant(EVERYONE, "chat", "chat")], group=EVERYONE)
        assert out == {}

    def test_the_search_still_narrows_inherited_rows(self):
        """An inherited row obeys the same search as an offered one — an
        explanation for a row the reader did not ask about is noise."""
        out = _candidates(grants=[_grant(EVERYONE, "chat", "chat")], group=FINANCE, q="finance data")
        assert out == {"knowledge": [{"type": "data_package", "rid": "pkg-1", "inherited": False}]}


class TestTheRowSaysWhoAlreadyHasIt:
    def _row(self, *, inherited: bool, on: bool = False) -> str:
        return _run(
            'const t = { type_key: "chat", type_display: "Cloud chat", family: "surface" };\n'
            'const i = { resource_id: "chat", name: "Cloud chat", description: "Access to the cloud-hosted Claude chat." };\n'
            f"OUT = M.pickerRowHtml({{ t, i, block: '', inherited: {json.dumps(inherited)} }}, {json.dumps(on)});",
            grants=[_grant(EVERYONE, "chat", "chat")],
            group=FINANCE,
        )

    def test_an_offered_row_is_the_tickable_button(self):
        html = self._row(inherited=False)
        assert 'data-pk-item="chat:chat"' in html
        assert 'aria-pressed="false"' in html
        assert "Everyone" not in html

    def test_a_ticked_row_says_so(self):
        html = self._row(inherited=False, on=True)
        assert 'aria-pressed="true"' in html
        assert "is-on" in html

    def test_an_inherited_row_cannot_be_ticked_and_points_at_everyone(self):
        html = self._row(inherited=True)
        # Not a candidate: nothing here writes a grant.
        assert "data-pk-item" not in html
        assert "aria-pressed" not in html
        assert 'data-pk-inherited="chat:chat"' in html
        # Says who already gives it — and links where that grant is edited,
        # the same `?by=group&group=` the group's own "Everyone →" line uses.
        assert "Everyone" in html
        assert f"?by=group&amp;group={EVERYONE}" in html or f"?by=group&group={EVERYONE}" in html
        # The name still reads as the thing it is.
        assert "Cloud chat" in html


class TestThePainterUsesTheOneRowRenderer:
    """`paintPicker` builds DOM and cannot run here; what CAN be pinned is
    that it draws rows through `pickerRowHtml` and nothing else, so the
    inherited variant proven above is the one on screen."""

    def test_paint_picker_draws_rows_through_picker_row_html(self):
        js = access_js()
        start = js.index("  function paintPicker() {")
        body = js[start : js.index("  function paintGroupPicker(els) {", start)]
        assert "pickerRowHtml(" in body
        # No second, inline copy of the row markup left behind.
        assert "data-pk-item=" not in body
