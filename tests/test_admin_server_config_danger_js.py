"""The danger-zone dialog's trigger, and what the editor sends for a multi-line value, run for real.

`/admin/server-config` decides in the browser whether a save needs the confirmation dialog. The server is still the
gate (`tests/test_admin_server_config.py`), but a client that disagrees with it shows a bare 400 instead of the dialog,
or a dialog on a plain rename. Until now nothing ran this logic: a test asserting that the page's source mentions
`original.danger_fields` passes when `isDangerSave` is changed to never prompt.

The functions are sliced out of the shipped template and executed under node, the way the other page-script tests
in this suite do it (skipped where node is not installed). The slice starts at `diffPreview`, so the rows the dialog
lists are exercised too.

The comparison is exact, line breaks included (in a script a newline ends a `//` comment). A multi-line string leaf
is rendered as `<input type="text">`, whose value has no line breaks, so the page must send the STORED text back for a
field the operator did not touch: `keepMultiline`, tested below, and wired into the form, checked below too.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "admin_server_config.html"

#: A raw-markup leaf stored the way `config/instance.yaml.example` writes it (a `|` block scalar), and what a text
#: input reads back for it: the same text without its line breaks.
MULTILINE = "<svg>\n  <g/>\n</svg>\n"
FLATTENED = "<svg>  <g/></svg>"

#: A script whose second statement is commented out until a newline ends the comment.
SCRIPT_COMMENTED = {"name": "a", "html": "<script>a(); // b();</script>"}
SCRIPT_LIVE = {"name": "a", "html": "<script>a(); //\nb();</script>"}

#: (id, section, stored section, patch, expected touched leaves, expected "needs the dialog", expected diff rows)
CASES = [
    (
        "a multi-line leaf resent verbatim is not a change",
        "instance",
        {"logo_svg": MULTILINE},
        {"logo_svg": MULTILINE},
        [],
        False,
        [],
    ),
    (
        "a flattened leaf is a change: the comparison is exact",
        "instance",
        {"logo_svg": MULTILINE},
        {"logo_svg": FLATTENED},
        ["instance.logo_svg"],
        True,
        ["instance.logo_svg"],
    ),
    (
        "a new logo needs the dialog",
        "instance",
        {},
        {"logo_svg": "<svg/>"},
        ["instance.logo_svg"],
        True,
        ["instance.logo_svg"],
    ),
    (
        "blank defaults resent for unset leaves are not a change",
        "instance",
        {},
        {"name": "X", "support": "", "custom_scripts": []},
        [],
        False,
        ["instance.name", "instance.support", "instance.custom_scripts"],
    ),
    (
        "clearing a leaf is not a change worth a dialog",
        "instance",
        {"logo_svg": "<svg/>"},
        {"logo_svg": ""},
        [],
        False,
        ["instance.logo_svg"],
    ),
    (
        "a newline-only edit of a one-line leaf needs the dialog",
        "instance",
        {"support": "a // b"},
        {"support": "a //\nb"},
        ["instance.support"],
        True,
        ["instance.support"],
    ),
    (
        "moving the line breaks of a multi-line leaf needs the dialog",
        "instance",
        {"logo_svg": MULTILINE},
        {"logo_svg": "<svg>\n<g/>\n</svg>"},
        ["instance.logo_svg"],
        True,
        ["instance.logo_svg"],
    ),
    (
        "an unchanged custom_scripts list resent verbatim is not a change",
        "instance",
        {"custom_scripts": [SCRIPT_LIVE]},
        {"custom_scripts": [SCRIPT_LIVE]},
        [],
        False,
        [],
    ),
    (
        "a newline that un-comments a script needs the dialog",
        "instance",
        {"custom_scripts": [SCRIPT_COMMENTED]},
        {"custom_scripts": [SCRIPT_LIVE]},
        ["instance.custom_scripts"],
        True,
        ["instance.custom_scripts"],
    ),
    (
        "a new custom script needs the dialog",
        "instance",
        {},
        {"custom_scripts": [{"name": "a", "html": "1"}]},
        ["instance.custom_scripts"],
        True,
        ["instance.custom_scripts"],
    ),
    ("a plain rename is not a danger save", "instance", {"name": "Old"}, {"name": "New"}, [], False, ["instance.name"]),
    ("the auth section always needs the dialog", "auth", {}, {}, [], True, []),
    ("an ordinary section does not", "data_source", {}, {"type": "keboola"}, [], False, ["data_source.type"]),
]

#: (id, what the input's value reads, the stored value, what the page must send)
KEEP_MULTILINE_CASES = [
    ("an untouched multi-line field reads back flattened: the stored text is sent", FLATTENED, MULTILINE, MULTILINE),
    (
        "an edited field is sent as edited",
        "<svg>  <g/><script>1</script></svg>",
        MULTILINE,
        "<svg>  <g/><script>1</script></svg>",
    ),
    ("a field the operator emptied is sent empty", "", MULTILINE, ""),
    ("a stored value of one line is sent as typed", "abc", "abc", "abc"),
    ("no stored value: as typed", "abc", None, "abc"),
    ("a stored value that is not a string is left alone", "5", 5, "5"),
    ("a CRLF-stored value comes back with its CRLF", "ab", "a\r\nb", "a\r\nb"),
]


def _between(text: str, start: str, end: str) -> str:
    a = text.index(start)
    return text[a : text.index(end, a)]


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def _run_cases() -> dict:
    node = _node()
    page = TEMPLATE.read_text(encoding="utf-8")
    constants = _between(page, "let DANGER_SECTIONS = ", "// ── Banner")
    functions = _between(page, "function diffPreview(section, patch) {", "function confirmDanger(section, patch) {")
    cases = [{"id": c[0], "section": c[1], "stored": c[2], "patch": c[3]} for c in CASES]
    keep = [{"id": c[0], "raw": c[1], "stored": c[2]} for c in KEEP_MULTILINE_CASES]
    script = (
        "let original = {};\n"
        + constants
        + "\n"
        + functions
        + "\nconst out = { cases: [], keep: [] };\n"
        + f"for (const c of {json.dumps(cases)}) {{\n"
        + "  original = { sections: { [c.section]: c.stored } };\n"
        + "  out.cases.push({ id: c.id, touched: dangerFieldsTouched(c.section, c.patch),"
        + " danger: isDangerSave(c.section, c.patch),"
        + " rows: diffPreview(c.section, c.patch).map((r) => r.path) });\n"
        + "}\n"
        + f"for (const c of {json.dumps(keep)}) {{\n"
        + "  out.keep.push({ id: c.id, sent: keepMultiline(c.raw, c.stored) });\n"
        + "}\n"
        + "process.stdout.write(JSON.stringify(out));\n"
    )
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def results() -> dict:
    return _run_cases()


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_the_page_asks_for_the_dialog_exactly_when_the_server_would_ask_for_confirmation(case, results):
    case_id, _section, _stored, _patch, touched, danger, rows = case
    got = {r["id"]: r for r in results["cases"]}[case_id]
    assert got["touched"] == touched
    assert got["danger"] is danger
    assert got["rows"] == rows


@pytest.mark.parametrize("case", KEEP_MULTILINE_CASES, ids=[c[0] for c in KEEP_MULTILINE_CASES])
def test_the_page_sends_back_the_stored_text_of_a_multiline_field_it_did_not_touch(case, results):
    case_id, _raw, _stored, expected = case
    assert {r["id"]: r for r in results["keep"]}[case_id]["sent"] == expected


def test_the_form_remembers_a_multiline_value_and_sends_it_through_keepMultiline():
    """`keepMultiline` only helps if the form uses it: `renderLeafInput` records the stored text of a multi-line
    field and `collectSection` sends it through the function. Without this the form is back to flattening."""
    page = TEMPLATE.read_text(encoding="utf-8")
    render = _between(page, "function renderLeafInput(", "// Cast a string raw value")
    assert re.search(r"multilineOriginals\.set\(fieldId,\s*v\)", render)
    assert re.search(r"multilineOriginals\.delete\(fieldId\)", render)
    collect = _between(page, "function collectSection(section) {", "function diffPreview(section, patch) {")
    assert "keepMultiline(el.value, multilineOriginals.get(el.id))" in collect
