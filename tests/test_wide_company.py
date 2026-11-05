from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scripts.eval.company_build import _collection_files
from scripts.eval.extraction_score import score_extraction
from scripts.eval.lock import load_lock, write_lock
from scripts.eval.wide_company.check import WideCompanyProblem, run_checks
from scripts.eval.wide_company.generate import write_fixture

COMMITTED_LOCK = Path(__file__).parent / "fixtures" / "eval" / "outfitters_wide" / "protocol.lock"


@pytest.fixture(scope="module")
def fixture_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("wide")
    write_fixture(out)
    return out


def test_generator_rebuilds_the_committed_hashes_and_passes_its_check(fixture_dir: Path) -> None:
    built = load_lock(fixture_dir / "protocol.lock")
    committed = load_lock(COMMITTED_LOCK)
    assert built.raw["files"] == committed.raw["files"]
    report = run_checks(built)
    assert report["documents"] == 5000
    assert report["cases_by_tier"] == {"narrow": 10, "medium": 15, "wide": 15}


def test_check_fails_when_a_source_document_stops_stating_a_fact(fixture_dir: Path) -> None:
    document = fixture_dir / "generated" / "documents"
    target = next(p for p in sorted(document.iterdir()) if p.name.startswith("spec-sheet-"))
    original = target.read_text(encoding="utf-8")
    target.write_text(re.sub(r"(?m)^\| .* \| .* \|$", "| removed | removed |", original), encoding="utf-8")
    lock_path = fixture_dir / "protocol.lock"
    spec = yaml.safe_load(lock_path.read_text())
    try:
        with pytest.raises(WideCompanyProblem, match="does not state"):
            run_checks(write_lock(spec, fixture_dir / "tampered.lock"))
    finally:
        target.write_text(original, encoding="utf-8")


def test_collection_files_reads_every_page() -> None:
    rows = [{"filename": f"{i}.md"} for i in range(450)]

    def call(_method: str, _path: str, *, params: dict[str, Any]) -> dict[str, Any]:
        page = rows[params["offset"] : params["offset"] + min(params["limit"], 200)]
        return {"files": page, "total": len(rows)}

    assert _collection_files(SimpleNamespace(call=call), "c") == rows  # type: ignore[arg-type]


COST_FACT = {
    "id": "yearly_cost/a",
    "relation": "yearly_cost",
    "subject": "supplier:ash-textiles",
    "subject_name": "Ash Textiles Ltd",
    "subject_aliases": ["Ash Textiles Ltd", "Ash Textiles", "Ash Textiles Limited"],
    "object": "value:1234500",
    "object_name": "$1,234,500",
    "value": 1234500,
    "value_forms": ["$1,234,500", "USD 1,234,500", "$1.2345M"],
    "doc": "d1",
    "docs": ["d1", "d2"],
    "period": "2023",
}


def _node(node_id: str, value: str, quote: str = "") -> dict[str, Any]:
    return {"id": node_id, "type": "t", "attrs": {"cost": value}, "evidence": [{"quote": quote}]}


@pytest.mark.parametrize(
    ("row", "found"),
    [
        ({"doc_id": "d2", "nodes": [_node("supplier:ash-textiles-limited", "USD 1.2345 million")]}, True),
        ({"doc_id": "d1", "nodes": [_node("supplier:ash-textiles", "1234500")]}, True),
        (
            {
                "doc_id": "d1",
                "edges": [{"src": "supplier:ash-textiles", "type": "supplies", "dst": "m:x", "attrs": {"cost": "$1234.5k"}}],
            },
            True,
        ),
        ({"doc_id": "d1", "nodes": [_node("contract:c1", "$1,234,500", "Ash Textiles charges $1,234,500")]}, True),
        ({"doc_id": "d1", "nodes": [_node("supplier:ash-textiles", "$11,234,500")]}, False),
        ({"doc_id": "d1", "nodes": [_node("supplier:other", "$1,234,500", "Other charges $1,234,500")]}, False),
        ({"doc_id": "d3", "nodes": [_node("supplier:ash-textiles", "$1,234,500")]}, False),
    ],
)
def test_scorer_reads_this_fixtures_facts(row: dict[str, Any], found: bool) -> None:
    assert score_extraction([COST_FACT], [row])["facts_found"] == int(found)
