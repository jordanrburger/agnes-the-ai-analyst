from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

DRAWER = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "package_drawer.js"


def _function_source(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    i = src.index("{", start)
    depth = 0
    quote = None
    while i < len(src):
        c = src[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[start : i + 1]
        i += 1
    raise AssertionError(f"unbalanced braces in {name}")


def _run(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _summary_after_paint(grants: dict[str, str]) -> str:
    return _run_paint(grants, "paintGrantRows();")["text"]


def _run_paint(grants: dict[str, str], steps: str) -> dict:
    src = DRAWER.read_text(encoding="utf-8")
    paint = _function_source(src, "paintGrantRows")
    summary = _function_source(src, "syncAccessSummary")
    script = (
        r"""
function groupRow(id, name) {
  const box = { checked: false };
  const nameEl = { textContent: '  ' + name + '  ' };
  const buttons = ['available', 'required'].map((tier) => ({
    dataset: { tier },
    classList: { toggle() {} },
    setAttribute() {},
  }));
  return {
    getAttribute: (k) => (k === 'data-group-id' ? id : null),
    querySelector: (sel) => (sel === 'input[type="checkbox"]' ? box : sel === '.pdw-pick__name' ? nameEl : null),
    querySelectorAll: (sel) => (sel === '.fbar-seg__btn' ? buttons : []),
  };
}
const loadedRows = [groupRow('g-sales', 'Sales'), groupRow('g-finance', 'Finance')];
let rows = loadedRows;
const summaryEl = { textContent: 'Nobody until you add a group.' };
const els = {
  groups: { querySelectorAll: (sel) => (sel === '[data-group-id]' ? rows : []) },
  root: { querySelector: (sel) => (sel === '#pdw-access-sum' ? summaryEl : null) },
};
const seen = [];
const granted = """
        + json.dumps(grants)
        + r""";
const st = {
  grantsLoaded: true,
  grantsOriginal: new Map(Object.entries(granted).map(([id, requirement]) => [id, { id: 'x', requirement }])),
};
"""
        + summary
        + "\n"
        + paint
        + "\n"
        + steps
        + r"""
process.stdout.write(JSON.stringify({ text: summaryEl.textContent, seen }));
"""
    )
    return _run(script)


def test_summary_names_the_groups_ticked_from_loaded_grants() -> None:
    assert _summary_after_paint({"g-sales": "available", "g-finance": "required"}) == "Sales, Finance"


def test_summary_names_a_single_granted_group() -> None:
    assert _summary_after_paint({"g-finance": "required"}) == "Finance"


def test_summary_stays_nobody_when_no_grants_exist() -> None:
    assert _summary_after_paint({}) == "Nobody until you add a group."


@pytest.mark.parametrize(
    ("steps", "before_last_fetch"),
    [
        (
            "st.grantsLoaded = false; paintGrantRows(); seen.push(summaryEl.textContent); st.grantsLoaded = true; paintGrantRows();",
            "Nobody until you add a group.",
        ),
        (
            "rows = []; paintGrantRows(); seen.push(summaryEl.textContent); rows = loadedRows; paintGrantRows();",
            "Nobody until you add a group.",
        ),
    ],
    ids=["groups-land-first", "grants-land-first"],
)
def test_summary_is_right_whichever_fetch_lands_last(steps: str, before_last_fetch: str) -> None:
    result = _run_paint({"g-sales": "available", "g-finance": "required"}, steps)
    assert result["seen"] == [before_last_fetch]
    assert result["text"] == "Sales, Finance"
