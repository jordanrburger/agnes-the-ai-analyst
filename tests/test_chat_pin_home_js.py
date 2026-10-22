from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE_URL = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "chat_pin_home.js").as_uri()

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


def test_titles_prefer_a_readable_alias_then_the_question():
    out = _run(
        """
console.log(JSON.stringify([
  tileTitle("total_revenue", "q"),
  tileTitle("count_star()", "How many orders last week?"),
  tileTitle("count", ""),
  tileTitle("n", "x".repeat(200)).length,
]))
"""
    )
    assert out == ["Total revenue", "How many orders last week?", "", 70]


def test_a_candidate_needs_a_query_and_a_single_number():
    out = _run(
        """
const unwrap = (r) => (typeof r === "string" ? JSON.parse(r) : r);
const ok = pinCandidate({tool:"mcp__agnes__query", args:{sql:"SELECT 1 AS orders"}, result: JSON.stringify({columns:["orders"], rows:[[1]]}), question:"q", unwrap});
const many = pinCandidate({tool:"query", args:{sql:"SELECT 1"}, result:{columns:["n"], rows:[[1],[2]]}, question:"q", unwrap});
const other = pinCandidate({tool:"describe", args:{sql:"SELECT 1"}, result:{columns:["n"], rows:[[1]]}, question:"q", unwrap});
console.log(JSON.stringify([ok, many, other]));
"""
    )
    assert out == [{"sql": "SELECT 1 AS orders", "title": "Orders"}, None, None]


def test_pinning_posts_the_statement_and_reports_reuse_and_refusals():
    out = _run(
        """
const calls = [];
const make = (status, body) => async (url, init) => { calls.push([url, init.method, JSON.parse(init.body)]); return { ok: status < 400, status, json: async () => body }; };
const created = await pinToHome({sql:"SELECT 1", title:"T"}, make(201, {}));
const reused = await pinToHome({sql:"SELECT 1", title:"T"}, make(200, {}));
const full = await pinToHome({sql:"SELECT 1"}, make(409, {detail:{error:"pin_limit"}}));
const offline = await pinToHome({sql:"SELECT 1"}, async () => { throw new Error("x"); });
console.log(JSON.stringify({calls, created, reused, full, offline, copy: pinFailureCopy("pin_limit")}));
"""
    )
    assert out["calls"][0] == ["/api/me/home/pins/from-query", "POST", {"sql": "SELECT 1", "title": "T"}]
    assert out["created"] == {"ok": True, "reused": False}
    assert out["reused"] == {"ok": True, "reused": True}
    assert out["full"] == {"ok": False, "error": "pin_limit"}
    assert out["offline"] == {"ok": False, "error": "network"}
    assert "full" in out["copy"]
