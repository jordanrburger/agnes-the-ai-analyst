from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.remote.codex._driver import CodexRun
from tests.remote.codex._probe import decode, first_cell, mcp_probe, probe_results

NODE = shutil.which("node")
TOOL_RESULTS = {
    "structured": {"content": [], "structuredContent": {"result": {"scope": "local", "rows": [[200]]}}},
    "text": {"content": [{"type": "text", "text": json.dumps({"tables": [{"id": "t_granted"}]})}]},
    "refused": {"content": [{"type": "text", "text": "403 forbidden for t_private"}], "isError": True},
    "plain": "just text with t_granted",
}


def _run_probe(step: dict, tool_key: str | None) -> str:
    behaviour = (
        "async () => { throw new Error('tool exploded'); }"
        if tool_key is None
        else f"async (args) => ({json.dumps(TOOL_RESULTS[tool_key])})"
    )
    program = (
        "const out = [];\n"
        "const text = (s) => out.push(s);\n"
        f"const tools = {{ mcp__agnes_server__catalog: {behaviour} }};\n"
        f"(async () => {{\n{step['input']}\n}})().then(() => process.stdout.write(out.join('')));\n"
    )
    done = subprocess.run([NODE, "-e", program], capture_output=True, text=True, timeout=30, check=True)
    return json.dumps(json.dumps(done.stdout))


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize(
    ("tool_key", "error", "found", "picked"),
    [
        ("structured", False, {"t_granted": False}, {"scope": "local", "rows": [[200]]}),
        ("text", False, {"t_granted": True}, {"scope": None, "rows": None}),
        ("refused", True, {"t_granted": False}, {"scope": None, "rows": None}),
        ("plain", False, {"t_granted": True}, {"scope": None, "rows": None}),
        (None, True, {"t_granted": False}, {"scope": None, "rows": None}),
    ],
)
def test_probe_decodes_every_tool_result_shape(tool_key, error, found, picked):
    step = mcp_probe("agnes_server", "catalog", {"x": "it's"}, needles=("t_granted",), pick=("scope", "rows"))
    result = decode(_run_probe(step, tool_key))
    assert result is not None
    assert result.error is error
    assert result.found == found
    assert result.picked == picked
    assert (result.message is not None) is error


def test_probe_results_requires_every_step_to_report():
    good = "AGNES-PROBE:" + "%7B%22error%22%3Afalse%7D" + ":END"
    run = CodexRun(0, "t", "", [good, "Script failed"], [])
    with pytest.raises(AssertionError, match="undecodable steps"):
        probe_results(run, 2)
    assert probe_results(CodexRun(0, "t", "", [good], []), 1)[0].error is False


def test_first_cell_reads_list_and_dict_rows():
    assert first_cell([[200]]) == 200
    assert first_cell([{"n": 40}]) == 40
    assert first_cell([]) is None
    assert first_cell(None) is None
