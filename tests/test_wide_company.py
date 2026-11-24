from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scripts.eval.company_build import BuildRequest, _collection_files, build_company
from scripts.eval.extraction_score import score_extraction
from scripts.eval.lock import load_lock, write_lock
from scripts.eval.wide_company.check import WideCompanyProblem, run_checks
from scripts.eval.wide_company.collisions import KINDS, PAIRS_PER_KIND
from scripts.eval.wide_company.false_merges import SHIPPED_RESOLVER, score_lock
from scripts.eval.wide_company.generate import write_fixture
from scripts.eval.wide_company.registry_namesakes import core_collisions
from scripts.eval.wide_company.registry_namesakes import score_lock as score_registry

COMMITTED_LOCK = Path(__file__).parent / "fixtures" / "eval" / "outfitters_wide" / "protocol.lock"
ADVERSARIAL_LOCK = Path(__file__).parent / "fixtures" / "eval" / "outfitters_wide_adversarial" / "protocol.lock"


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


@pytest.fixture(scope="module")
def adversarial_lock(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_fixture(tmp_path_factory.mktemp("wide-adversarial"), adversarial=True).path


def test_adversarial_variant_rebuilds_its_lock_and_each_rule_merges_the_pairs_it_targets(
    adversarial_lock: Path,
) -> None:
    built = load_lock(adversarial_lock)
    assert built.raw["files"] == load_lock(ADVERSARIAL_LOCK).raw["files"]
    assert run_checks(built)["documents"] == 5000
    report = score_lock(built.path)
    assert report["planted_pairs"] == 3 * len(KINDS)
    rows = {row["rule"]: row for row in report["truth"]["rules"]}
    expected = {
        "strict_name": {"legal_form_only", "reused_former_name"},
        "initials": {"initial_surname_one_by_initial_only"},
        "initials_unguarded": {"initial_surname", "initial_surname_one_by_initial_only"},
        "sku_digits": {"sku_digits"},
        "word_order_material": {"material_permutation"},
        "word_order_rotation": {"reused_former_name", "rotated_product_name_other_sku", "rotated_organisation_name"},
        "alias supplier.former_name": {"reused_former_name"},
        "identifier product.sku": set(),
        SHIPPED_RESOLVER: {
            "initial_surname_one_by_initial_only",
            "legal_form_only",
            "reused_former_name",
            "rotated_organisation_name",
        },
    }
    for rule, kinds in expected.items():
        merged = {kind for kind, hit in rows[rule]["planted"].items() if not hit.startswith("0 ")}
        assert merged == kinds, rule
    assert all(row["unplanted"] == 0 for row in rows.values())


def test_registry_first_links_namesakes_the_list_shares_a_core_with_and_reviews_two_rows(
    adversarial_lock: Path,
) -> None:
    report = score_registry(adversarial_lock)

    def linked(kind: str) -> set[str]:
        return {
            row["collision"]
            for row in report["kinds"][kind]["examples_after"]
            if any("by list" in how and "namesake" in how for how in row["forms"].values())
        }

    plain = report["kinds"]["plain"]
    assert plain["pairs"] == 2 * PAIRS_PER_KIND * (len(KINDS) - 1)
    assert plain["after"]["linked_by_list"] > 0
    assert report["kinds"]["same_exact_core"]["after"]["false_merges"] == report["kinds"]["same_exact_core"]["pairs"]
    two = report["kinds"]["two_namesakes"]
    assert two["before"]["false_merges"] == 0
    assert linked("two_namesakes") == {"reused_former_name"}
    assert two["after"]["sent_to_review"] > 0
    rules = {row["transformation"]: row for row in report["rules"]}
    assert rules["group_or_holdings_added"]["list_links_on_a_one_row_list"].startswith("20 ")
    assert rules["group_or_holdings_added"]["name_rules_collapse"].startswith("0 ")
    assert rules["core_under_4_chars"]["list_links_on_a_one_row_list"].startswith("0 ")
    assert core_collisions([("1", "Acme Ltd"), ("2", "Acme Inc"), ("3", "Beta Co"), ("4", "Xy Ltd")]) == {
        "rows": 4,
        "too_short_to_index": 1,
        "distinct_cores": 2,
        "cores_with_two_or_more_rows": 1,
        "names_sharing_a_core": 2,
    }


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


@pytest.mark.parametrize(
    ("relative", "pattern", "replacement", "message"),
    [
        ("cases.yaml", r"question: .*", "question: How many tents are there?", "its parameters ask"),
        ("generated/facts.jsonl", r'"value": \d+', '"value": 987654321', "the truth tables say"),
    ],
)
def test_check_fails_when_a_pinned_row_disagrees_with_the_truth_tables(
    fixture_dir: Path, relative: str, pattern: str, replacement: str, message: str
) -> None:
    target = fixture_dir / relative
    original = target.read_text(encoding="utf-8")
    target.write_text(re.sub(pattern, replacement, original, count=1), encoding="utf-8")
    spec = yaml.safe_load((fixture_dir / "protocol.lock").read_text())
    try:
        with pytest.raises(WideCompanyProblem, match=message):
            run_checks(write_lock(spec, fixture_dir / "tampered.lock"))
    finally:
        target.write_text(original, encoding="utf-8")


def test_plan_only_reports_a_plan_over_the_cap(fixture_dir: Path) -> None:
    request = BuildRequest(
        lock=fixture_dir / "protocol.lock",
        max_usd=0,
        provider="anthropic",
        plan_only=True,
        base_url="http://127.0.0.1:9",
    )
    plan = build_company(request, log=lambda _: None)
    assert plan["over_cap"] is True
    assert plan["ontology_input_documents"] < 250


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
                "edges": [
                    {"src": "supplier:ash-textiles", "type": "supplies", "dst": "m:x", "attrs": {"cost": "$1234.5k"}}
                ],
            },
            True,
        ),
        ({"doc_id": "d1", "nodes": [_node("contract:c1", "$1,234,500", "Ash Textiles charges $1,234,500")]}, True),
        ({"doc_id": "d1", "nodes": [_node("supplier:ash-textiles", "$11,234,500")]}, False),
        ({"doc_id": "d1", "nodes": [_node("supplier:other", "$1,234,500", "Other charges $1,234,500")]}, False),
        ({"doc_id": "d3", "nodes": [_node("supplier:ash-textiles", "$1,234,500")]}, False),
        (
            {
                "doc_id": "d1",
                "nodes": [
                    {
                        "id": "contract:c1",
                        "type": "contract",
                        "attrs": {"name": "Ash Textiles Ltd", "cost": "$1,234,500"},
                        "evidence": [{"quote": "Birch Mills charges $1,234,500"}],
                    }
                ],
            },
            False,
        ),
        ({"doc_id": "d1", "nodes": [_node("contract:c1", "$1,234,500", "Flash Textiles charges $1,234,500")]}, False),
    ],
)
def test_scorer_reads_this_fixtures_facts(row: dict[str, Any], found: bool) -> None:
    assert score_extraction([COST_FACT], [row])["facts_found"] == int(found)


@pytest.mark.parametrize(
    ("form", "attribute", "value", "found"),
    [
        ("Tier 3", "tier", 3, True),
        ("Tier 3", "tier", "Tier 3", True),
        ("Tier 3", "tier", 2, False),
        ("Tier 3", "tier", 33, False),
        ("Tier 3", "priority", 3, False),
        ("Q3 2024", "tier", 3, False),
        ("$3,000", "tier", 3, False),
        ("3 days", "tier", 3, False),
    ],
)
def test_a_bare_number_matches_only_its_own_attribute_and_one_word_and_that_number(
    form: str, attribute: str, value: Any, found: bool
) -> None:
    fact = {
        "id": "tier|supplier:ash-textiles",
        "relation": "tier",
        "subject": "supplier:ash-textiles",
        "subject_name": "Ash Textiles",
        "subject_aliases": ["Ash Textiles"],
        "object": f"value:{form}",
        "object_name": form,
        "object_aliases": [],
        "doc": "d1",
        "docs": ["d1"],
        "period": None,
        "qualifier": None,
        "value": form,
        "value_forms": [form],
    }
    node = {
        "id": "supplier:ash-textiles",
        "type": "supplier",
        "attrs": {attribute: value},
        "evidence": [{"quote": "q"}],
    }
    assert score_extraction([fact], [{"doc_id": "d1", "nodes": [node]}])["facts_found"] == int(found)
