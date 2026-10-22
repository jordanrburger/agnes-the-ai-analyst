from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULE_URL = (ROOT / "app" / "web" / "static" / "js" / "chat_answer_trail.js").as_uri()
CHAT_JS = ROOT / "app" / "web" / "static" / "js" / "chat.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _run(body: str):
    script = (
        "import { tablesInSql, filtersInSql, trailSteps, derivedClaims, mergeClaims, rowsLabel, stepTitle }"
        f' from "{MODULE_URL}";\n' + body
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_tables_come_from_from_and_join_but_not_ctes_functions_or_literals():
    out = _run(
        r"""
console.log(JSON.stringify([
  tablesInSql("SELECT a.region FROM deals_closed d JOIN accounts a ON a.id = d.id"),
  tablesInSql('WITH t AS (SELECT * FROM kbc."in.c-crm"."opps") SELECT * FROM t'),
  tablesInSql("SELECT EXTRACT(year FROM close_date) FROM deals_closed WHERE note = 'from x' -- from y"),
  tablesInSql("SELECT * FROM read_parquet('x.parquet')"),
  tablesInSql("SELECT * FROM deals_closed JOIN deals_closed d2 ON 1=1"),
  tablesInSql(""),
]))
"""
    )
    assert out == [["deals_closed", "accounts"], ["opps"], ["deals_closed"], [], ["deals_closed"], []]


def test_filters_are_the_where_clause_with_literals_kept():
    out = _run(
        r"""
console.log(JSON.stringify([
  filtersInSql("SELECT * FROM x WHERE status = 'won from y' AND d < DATE '2026-10-01'\nGROUP BY 1"),
  filtersInSql("SELECT * FROM x WHERE (a = 1 OR b = 2) ORDER BY 1"),
  filtersInSql("SELECT * FROM x"),
  filtersInSql("SELECT * FROM (SELECT * FROM x WHERE a = 1) t"),
  filtersInSql("SELECT COUNT(*) FILTER (WHERE c > 1) FROM x WHERE is_customer"),
]))
"""
    )
    assert out == ["status = 'won from y' AND d < DATE '2026-10-01'", "(a = 1 OR b = 2)", "", "", "is_customer"]


PARTS = [
    {
        "type": "tool",
        "tool": "mcp__agnes__metric_get",
        "args": {"metric_id": "revenue/arr"},
        "result": {"content": [{"type": "text", "text": json.dumps({"id": "revenue/arr", "display_name": "ARR"})}]},
        "state": "output-available",
    },
    {
        "type": "tool",
        "tool": "mcp__agnes__query",
        "args": {"sql": "SELECT region FROM deals_closed WHERE status = 'won'"},
        "result": json.dumps({"columns": ["region"], "rows": [["EMEA"], ["APAC"]], "truncated": False}),
        "state": "output-available",
    },
    {
        "type": "tool",
        "tool": "mcp__agnes__collections_search",
        "args": {"query": "discount approval"},
        "result": {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "results": [
                                {"filename": "Discount approval matrix.csv", "corpus_id": "c1", "file_id": "f1"},
                                {"filename": "Discount approval matrix.csv", "corpus_id": "c1", "file_id": "f1"},
                                {"filename": "Pricing playbook v4.pdf", "corpus_id": "c1", "file_id": "f2"},
                            ]
                        }
                    ),
                }
            ]
        },
        "state": "output-available",
    },
    {
        "type": "tool",
        "tool": "mcp__agnes__query",
        "args": {"sql": "SELECT * FROM broken_table"},
        "result": "Catalog Error: Table broken_table does not exist",
        "is_error": True,
        "state": "output-error",
    },
    {"type": "tool", "tool": "Bash", "args": {"command": "ls -la"}, "result": "x", "state": "output-available"},
    {"type": "text", "text": "ARR grew."},
]


def test_steps_are_read_from_the_turns_tool_calls_in_order():
    out = _run(
        f"""
const steps = trailSteps({json.dumps(PARTS)});
console.log(JSON.stringify(steps.map((s) => [s.kind, stepTitle(s), s.kind === "query" ? rowsLabel(s) : null])));
"""
    )
    assert out == [
        ["metric", "Read the ARR definition", None],
        ["query", "Queried deals_closed", "2 rows returned"],
        ["search", "Searched documents for “discount approval”", None],
        ["query", "Queried broken_table", "Didn't run"],
    ]


def test_derived_sources_skip_failed_calls_and_merge_with_declared_ones_once():
    out = _run(
        f"""
const derived = derivedClaims(trailSteps({json.dumps(PARTS)}));
const merged = mergeClaims(
  [{{kind: "table", ref: "DEALS_CLOSED", verified: true}}, {{kind: "assumption", ref: "won only"}}],
  derived,
);
console.log(JSON.stringify({{
  derived: derived.map((c) => [c.kind, c.ref, c.verified, c.derived]),
  merged: merged.map((c) => [c.kind, c.ref, !!c.derived]),
}}));
"""
    )
    assert out["derived"] == [
        ["metric", "revenue/arr", True, True],
        ["table", "deals_closed", True, True],
        ["document", "Discount approval matrix.csv", True, True],
        ["document", "Pricing playbook v4.pdf", True, True],
    ]
    assert out["merged"] == [
        ["table", "DEALS_CLOSED", False],
        ["assumption", "won only", False],
        ["metric", "revenue/arr", True],
        ["document", "Discount approval matrix.csv", True],
        ["document", "Pricing playbook v4.pdf", True],
    ]


def test_a_truncated_result_says_first_n_rows():
    out = _run(
        """
console.log(JSON.stringify([
  rowsLabel({kind: "query", rows: 1000, truncated: true}),
  rowsLabel({kind: "query", rows: 1, truncated: false}),
  rowsLabel({kind: "query", rows: null}),
]))
"""
    )
    assert out == ["First 1,000 rows returned", "1 row returned", ""]


def test_chat_records_live_tool_calls_and_hands_them_to_the_answer():
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js[js.index("function renderToolCallStart") : js.index("function renderToolCallEnd")]
    assert "_turnTrail.set(_toolCallId(frame)" in start
    end = js[js.index("function renderToolCallEnd") : js.index("let _turnPinCandidates")]
    assert "traced.result = frame.result" in end
    finalize = js[js.index("function finalizeAssistantMessage") : js.index("// ---------- Inline tool-call blocks")]
    assert finalize.count("_takeTurnTrail()") == 3
    assert "renderAnswerTrail(tailBubble, m.sources" in js
