import json

from scripts.eval.company_build import Document
from scripts.eval.extraction_sample import analyse_document, quote_failure_kind, summarise

TEXT = """# Supply contract: Fernhill Mills for Waxed Canvas

This contract records that Fernhill Mills supplies Waxed Canvas to us.

| Supplier | Material | Year | Yearly cost |
|---|---|---|---|
| Fernhill Mills | Waxed Canvas | FY23 | $1,250,000 |
| Fernhill Mills | Waxed Canvas | FY24 | $1,310,000 |
"""

DOCUMENT = Document(
    id="supply-contract-fernhill-mills-for-waxed-canvas",
    name="supply-contract-fernhill-mills-for-waxed-canvas.md",
    audience="Everyone",
    date=None,
    text=TEXT,
    sha256="0" * 64,
)


def _fact(relation: str, obj: str, name: str, period: str | None = None) -> dict:
    return {
        "id": f"{relation}|supplier:fernhill-mills||{period or ''}",
        "relation": relation,
        "subject": "supplier:fernhill-mills",
        "subject_name": "Fernhill Mills",
        "subject_aliases": ["Fernhill Mills"],
        "object": obj,
        "object_name": name,
        "object_aliases": [],
        "doc": DOCUMENT.id,
        "docs": [DOCUMENT.id],
        "period": period,
        "qualifier": None,
    }


FACTS = [
    _fact("supplies", "material:waxed-canvas", "Waxed Canvas"),
    _fact("yearly_cost", "value:1250000", "$1,250,000", "2023"),
    _fact("yearly_cost", "value:1310000", "$1,310,000", "2024"),
]


def _reply(nodes: list[dict], edges: list[dict]) -> str:
    return "NODES\n" + "\n".join(map(json.dumps, nodes)) + "\nEDGES\n" + "\n".join(map(json.dumps, edges)) + "\n"


def test_a_sample_row_says_which_facts_were_dropped_and_which_never_emitted() -> None:
    prose = "This contract records that Fernhill Mills supplies Waxed Canvas to us."
    supplier = {"id": "supplier:fernhill-mills", "type": "supplier", "attrs": {"name": "Fernhill Mills"}}
    material = {"id": "material:waxed-canvas", "type": "material", "attrs": {"name": "Waxed Canvas"}}
    supplies = {"src": supplier["id"], "type": "supplies", "dst": material["id"], "evidence": [{"quote": prose}]}
    cost = {
        "id": supplier["id"],
        "type": "supplier",
        "attrs": {"name": "Fernhill Mills", "yearly_cost": "$1,250,000"},
        "evidence": [{"quote": "| Fernhill Mills | Waxed Canvas | FY23 | $1,250,000 |"}],
    }
    kept_nodes = [dict(supplier, evidence=[{"quote": prose}]), dict(material, evidence=[{"quote": prose}])]
    reply = _reply([*kept_nodes, cost], [supplies])
    kept = {
        "nodes": kept_nodes,
        "edges": [supplies],
        "dropped": 1,
        "repaired": 0,
        "off_ontology_dropped": 0,
        "cost_usd": 0.001,
    }

    row = analyse_document(DOCUMENT, [reply], kept, FACTS)

    assert [(f["kind"], f["type"]) for f in row["attempts"][0]["failures"]] == [("in_text_but_rejected", "supplier")]
    assert [(f["relation"], f["table"], f["outcome"]) for f in row["facts"]] == [
        ("supplies", False, "kept"),
        ("yearly_cost", True, "emitted_then_dropped"),
        ("yearly_cost", True, "not_emitted"),
    ]
    assert summarise([row])["truth_facts"] == {
        "prose:kept": 1,
        "table:emitted_then_dropped": 1,
        "table:not_emitted": 1,
    }


def test_a_failed_quote_is_told_apart_by_how_it_differs_from_the_text() -> None:
    assert quote_failure_kind("$1,250,000", TEXT) == "in_text_but_rejected"
    assert quote_failure_kind("|  Fernhill Mills |   Waxed Canvas |", TEXT) == "spacing_changed"
    assert quote_failure_kind("Fernhill Mills|Waxed Canvas|FY23", TEXT) == "pipes_changed"
    assert quote_failure_kind("Fernhill Mills charges a fair price", TEXT) == "not_in_text"
    assert quote_failure_kind("<edge with no evidence>", TEXT) == "no_quote"
