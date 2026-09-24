"""The danger-zone dialog's trigger, run for real.

`/admin/server-config` decides in the browser whether a save needs the confirmation dialog. The server is still the
gate (`tests/test_admin_server_config.py`), but a client that disagrees with it shows a bare 400 instead of the dialog,
or a dialog on a plain rename. Until now nothing ran this logic: a test asserting that the page's source mentions
`original.danger_fields` passes when `isDangerSave` is changed to never prompt.

The functions are sliced out of the shipped template and executed under node, the way the other page-script tests
in this suite do it (skipped where node is not installed). The slice starts at `diffPreview`, so the rows the dialog
lists are exercised too.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "admin_server_config.html"

#: A raw-markup leaf stored the way `config/instance.yaml.example` writes it (a `|` block scalar), and what the
#: editor's `<input type="text">` hands back for it: the same text without its line breaks.
MULTILINE = "<svg>\n  <g/>\n</svg>\n"
FLATTENED = "<svg>  <g/></svg>"

#: A script whose second statement is commented out until a newline ends the comment.
SCRIPT_COMMENTED = {"name": "a", "html": "<script>a(); // b();</script>"}
SCRIPT_LIVE = {"name": "a", "html": "<script>a(); //\nb();</script>"}

#: (id, section, stored section, patch, expected touched leaves, expected "needs the dialog", expected diff rows)
CASES = [
    (
        "a multi-line leaf resent flattened is not a change",
        "instance",
        {"logo_svg": MULTILINE},
        {"logo_svg": FLATTENED},
        [],
        False,
        [],
    ),
    (
        "a flattened resend does not show up in the dialog's rows either",
        "instance",
        {"logo_svg": MULTILINE, "name": "Old"},
        {"logo_svg": FLATTENED, "name": "New"},
        [],
        False,
        ["instance.name"],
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
        "a flattened leaf that ALSO changed needs the dialog",
        "instance",
        {"logo_svg": MULTILINE},
        {"logo_svg": "<svg>  <g/><script>1</script></svg>"},
        ["instance.logo_svg"],
        True,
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


def _between(text: str, start: str, end: str) -> str:
    a = text.index(start)
    return text[a : text.index(end, a)]


def _run_cases() -> list[dict]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    page = TEMPLATE.read_text(encoding="utf-8")
    constants = _between(page, "let DANGER_SECTIONS = ", "// ── Banner")
    functions = _between(page, "function diffPreview(section, patch) {", "function confirmDanger(section, patch) {")
    cases = [{"id": c[0], "section": c[1], "stored": c[2], "patch": c[3]} for c in CASES]
    script = (
        "let original = {};\n"
        + constants
        + "\n"
        + functions
        + "\nconst out = [];\n"
        + f"for (const c of {json.dumps(cases)}) {{\n"
        + "  original = { sections: { [c.section]: c.stored } };\n"
        + "  out.push({ id: c.id, touched: dangerFieldsTouched(c.section, c.patch),"
        + " danger: isDangerSave(c.section, c.patch),"
        + " rows: diffPreview(c.section, c.patch).map((r) => r.path) });\n"
        + "}\n"
        + "process.stdout.write(JSON.stringify(out));\n"
    )
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def results() -> dict[str, dict]:
    return {r["id"]: r for r in _run_cases()}


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_the_page_asks_for_the_dialog_exactly_when_the_server_would_ask_for_confirmation(case, results):
    case_id, _section, _stored, _patch, touched, danger, rows = case
    assert results[case_id]["touched"] == touched
    assert results[case_id]["danger"] is danger
    assert results[case_id]["rows"] == rows
