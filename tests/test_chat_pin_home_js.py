from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE_URL = (
    Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "chat_answer_trail.js"
).as_uri()

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _run(body: str):
    script = (
        f'import {{ singleNumber, queryStatement, tileTitle, pinCandidate, pinToHome, pinFailureCopy }} from "{MODULE_URL}";\n'
        + body
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_only_one_row_with_one_number_counts():
    out = _run(
        """
console.log(JSON.stringify([
  singleNumber({columns:["n"], rows:[[42]]}),
  singleNumber({columns:["n"], rows:[[0]]}),
  singleNumber({columns:["n"], rows:[[1.5]]}),
  singleNumber({columns:["n"], rows:[[1],[2]]}),
  singleNumber({columns:["a","b"], rows:[[1,2]]}),
  singleNumber({columns:["n"], rows:[["42"]]}),
  singleNumber({columns:["n"], rows:[[true]]}),
  singleNumber({columns:["n"], rows:[[null]]}),
  singleNumber({columns:["n"], rows:[[1]], truncated:true}),
  singleNumber({columns:["n"], rows:[]}),
  singleNumber("42"),
]))
"""
    )
    assert out == [42, 0, 1.5, None, None, None, None, None, None, None, None]


def test_the_statement_comes_from_a_query_tool_or_a_plain_agnes_query():
    out = _run(
        r"""
console.log(JSON.stringify([
  queryStatement("mcp__agnes__query", {sql: " SELECT 1 "}),
  queryStatement("query", {sql: "SELECT 2"}),
  queryStatement("Bash", {command: 'agnes query "SELECT COUNT(*) FROM t" --json'}),
  queryStatement("Bash", {command: "agnes query 'SELECT 3' --json"}),
  queryStatement("Bash", {command: 'agnes query "SELECT 1" && rm -rf x'}),
  queryStatement("Bash", {command: "ls"}),
  queryStatement("artifact_create", {sql: "SELECT 1"}),
]))
"""
    )
    assert out == ["SELECT 1", "SELECT 2", "SELECT COUNT(*) FROM t", "SELECT 3", "", "", ""]
