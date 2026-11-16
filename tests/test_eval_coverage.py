from __future__ import annotations

import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.eval.coverage.design import TAKE_ALL, TakeAllRule, build_frame, draw, proportional
from scripts.eval.coverage.estimators import PhaseTwoDoc, clopper_pearson_upper, ratio_estimate, two_phase
from scripts.eval.coverage.label import (
    LabelDoc,
    LabelRefused,
    build_requests,
    collect_batch,
    label_cost,
    label_parts,
    merge_parts,
    read_labels,
    row_census,
    submit_batch,
    write_requests,
)
from scripts.eval.coverage.production import label_facts
from scripts.eval.coverage.units import build_units


def _table(rows: int) -> str:
    body = "\n".join(f"| Item {i} | {i}.00 |" for i in range(rows))
    return f"# Price list\n\nPrices for the year.\n\n| Product | List price |\n|---|---|\n{body}\n"


def test_stratified_ratio_estimate_takes_long_tables_whole_and_covers_the_truth():
    documents = [(f"note-{i:03d}", "Plain prose.", 1) for i in range(200)] + [
        (f"list-{i}", _table(40), 1) for i in range(5)
    ]
    frame = build_frame(documents, lambda doc: doc.split("-")[0], TakeAllRule(min_table_rows=10))
    assert sorted(frame) == ["note", TAKE_ALL]
    allocation = proportional(frame, 40)
    assert allocation == {"note": 40, TAKE_ALL: 5}
    rng = np.random.default_rng(3)
    found = {doc: (4.0 if i % 5 else 2.0) for i, (doc, _, _) in enumerate(documents)}
    found |= {f"list-{i}": 10.0 for i in range(5)}
    stated = {doc: (4.0 if doc.startswith("note") else 40.0) for doc, _, _ in documents}
    truth = sum(found.values()) / sum(stated.values())
    population = {s: len(d) for s, d in frame.items()}
    covered = 0
    for _ in range(200):
        sample = draw(frame, allocation, rng)
        estimate = ratio_estimate(
            {s: np.array([found[d] for d in docs]) for s, docs in sample.items()},
            {s: np.array([stated[d] for d in docs]) for s, docs in sample.items()},
            population,
        )
        assert estimate is not None
        covered += estimate.covers(truth)
    assert covered >= 180


def test_clopper_pearson_upper_bound_matches_the_closed_form_and_tables():
    assert clopper_pearson_upper(0, 600) == pytest.approx(1 - 0.05 ** (1 / 600), rel=1e-6)
    assert clopper_pearson_upper(5, 600) == pytest.approx(0.0174, abs=1e-4)
    assert clopper_pearson_upper(3, 3) == 1.0


def test_two_phase_correction_undoes_a_labeller_that_misses_what_the_extractor_missed():
    docs = []
    for i in range(40):
        second = {"found": (9.0, 0.0, 0.0), "missed": (1.0, 0.0, 1.0)} if i % 4 == 0 else None
        docs.append(PhaseTwoDoc("all", a_found=9.0, a_missed=1.0, joint=second))
    result = two_phase(docs, {"all": 400}, np.random.default_rng(1), replicates=50)
    assert result is not None
    assert result.naive == pytest.approx(0.9)
    assert result.corrected == pytest.approx(9 / 11)
    assert result.capture_missed == pytest.approx(0.5)


def test_label_requests_split_long_tables_and_never_submit_over_the_cap(tmp_path: Path):
    doc = LabelDoc("fy24-price-list", "fy24-price-list.md", _table(300), expected_facts=300, expected_entities=300)
    parts = label_parts(doc)
    assert [p.part for p in parts] == [0, 1, 2]
    assert all("| Product | List price |" in p.text for p in parts)
    assert sum(p.text.count("| Item ") for p in parts) == 300
    requests = build_requests(parts, "node_types: {}", "claude-opus-5-5", 1500)
    cost = label_cost(parts, "node_types: {}", "claude-opus-5-5", 1500, batch=True)
    write_requests(tmp_path, requests, {"model": "claude-opus-5-5"})
    created: list[list[dict]] = []

    def create(requests: list[dict]) -> SimpleNamespace:
        created.append(requests)
        return SimpleNamespace(id="b1")

    counted = {"tokens": 10}
    client = SimpleNamespace(
        messages=SimpleNamespace(
            batches=SimpleNamespace(create=create),
            count_tokens=lambda **_: SimpleNamespace(input_tokens=counted["tokens"]),
        )
    )
    with pytest.raises(LabelRefused, match="over the cap"):
        submit_batch(client, tmp_path, cost, max_usd=cost.worst_usd / 2)
    counted["tokens"] = 10_000_000
    with pytest.raises(LabelRefused, match="counted input tokens"):
        submit_batch(client, tmp_path, cost, max_usd=math.ceil(cost.worst_usd))
    assert created == []
    counted["tokens"] = 10
    assert submit_batch(client, tmp_path, cost, max_usd=math.ceil(cost.worst_usd)) == "b1"
    assert [r["custom_id"] for r in created[0]] == ["part-00000", "part-00001", "part-00002"]


def test_collect_merges_parts_and_drops_documents_cut_off_or_with_an_unlabelled_table_part(tmp_path: Path):
    docs = [
        *label_parts(LabelDoc("long", "long.md", _table(300), 300, 300)),
        *label_parts(LabelDoc("gap", "gap.md", _table(300), 300, 300)),
        *label_parts(LabelDoc("lost", "lost.md", _table(300), 300, 300)),
        LabelDoc("short", "short.md", "Short note.", 1, 1),
    ]
    requests = build_requests(docs, "{}", "claude-opus-5-5", 0)
    write_requests(tmp_path, requests, {"model": "claude-opus-5-5"})
    (tmp_path / "batch.json").write_text(json.dumps({"batch_id": "b1"}))

    def facts_for(content: str) -> list[dict]:
        cells = [line.split("|")[1].strip() for line in content.splitlines() if line.startswith("| Item ")]
        return [
            {"subject_type": "product", "subject": cell, "relation": "list_price", "value": "1.00", "quote": cell}
            for cell in ["Item 1", *cells]
        ]

    def result(row: dict, stop: str, header_only: bool) -> SimpleNamespace:
        content = row["request"]["params"]["messages"][0]["content"]
        text = json.dumps({"entities": [], "facts": [] if header_only else facts_for(content)})
        usage = SimpleNamespace(input_tokens=100, output_tokens=50)
        message = SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], usage=usage, stop_reason=stop)
        return SimpleNamespace(
            custom_id=row["request"]["custom_id"], result=SimpleNamespace(type="succeeded", message=message)
        )

    results = [
        result(
            row, "max_tokens" if row["doc_id"] == "short" else "end_turn", row["doc_id"] == "gap" and row["part"] == 1
        )
        for row in requests
        if (row["doc_id"], row["part"]) != ("lost", 2)
    ]
    batches = SimpleNamespace(
        retrieve=lambda _: SimpleNamespace(processing_status="ended"), results=lambda _: iter(results)
    )
    summary = collect_batch(SimpleNamespace(messages=SimpleNamespace(batches=batches)), tmp_path, "claude-opus-5-5")
    assert summary["unusable_documents"] == ["gap", "lost", "short"]
    assert row_census(_table(19), {"facts": [{"quote": "| Item 1 | 1.00 |"}]}) == (1, 19)
    labels = read_labels(tmp_path)
    assert list(labels) == ["long"]
    assert len(labels["long"]["facts"]) == 300
    yearly = [
        {"subject": "Ashgrove", "relation": "supplies", "object": "Foam", "attributes": {"cost": c, "year": y}}
        for c, y in (("$1", "FY22"), ("$2", "FY23"))
    ]
    assert len(merge_parts([{"facts": yearly}, {"facts": yearly[:1]}])["facts"]) == 2


def test_label_entities_named_two_ways_become_one_entity_so_their_mentions_stay_countable():
    labels = {
        "brief-a": {
            "entities": [{"type": "project", "name": "Alderton Programme", "aliases": ["P-0133"]}],
            "facts": [{"subject_type": "project", "subject": "Alderton Programme", "relation": "budget", "value": "1"}],
        },
        "brief-b": {
            "entities": [{"type": "project", "name": "Alderton Programme (P-0133)", "aliases": ["P-0133"]}],
            "facts": [
                {
                    "subject_type": "project",
                    "subject": "Alderton Programme (P-0133)",
                    "relation": "budget",
                    "value": "2",
                }
            ],
        },
    }
    facts = label_facts(labels)
    assert {fact["subject"] for fact in facts} == {"project:alderton-programme"}
    rows = [
        {"doc_id": "brief-a", "nodes": [{"id": "project:alderton-programme", "type": "project"}], "edges": []},
        {"doc_id": "brief-b", "nodes": [{"id": "project:p-0133", "type": "project"}], "edges": []},
    ]
    units = build_units(facts, rows, ["brief-a", "brief-b"])
    assert units["brief-a"].counts["split"] == (1.0, 0.5)
    assert units["brief-b"].counts["split"] == (1.0, 0.5)
