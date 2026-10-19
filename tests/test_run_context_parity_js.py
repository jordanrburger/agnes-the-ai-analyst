from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPLITTER = ROOT / "app" / "web" / "static" / "js" / "grounded_selection.js"


def _node(script: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run(
        [node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=True
    )
    return json.loads(out.stdout)


def test_the_client_run_reference_parser_agrees_with_the_server():
    from app.chat import run_context

    run = {"id": "run_1", "status": "succeeded", "summary": "S", "headline": "Up 4%", "report_kind": "findings"}
    cases = [run_context.compose(run, ["a.xlsx"], "Why?\nSecond"), "plain", "About a scheduled run — but no fence"]
    script = (
        "global.window = global;\n"
        + SPLITTER.read_text()
        + f"\nconst cases = {json.dumps(cases)};\n"
        "console.log(JSON.stringify(cases.map((c) => window.GroundedSelection.splitRunContext(c))));"
    )
    client = _node(script)
    for text, got in zip(cases, client, strict=True):
        server = run_context.split(text)
        if server is None:
            assert got is None
        else:
            assert got == {"run": server[0], "question": server[1]}
