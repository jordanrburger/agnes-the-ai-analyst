"""EQ0 self-test (design spec Sec 15.3): the eval harness matches workbook
v0.2 exactly -- ten prompts, five arms, three runs, 0/1/2 anchors, frozen
weights, governance gate, spread reporting, frozen-prompt tamper detection.

Plus unit tests for composite math (hand-verified against the Rubric
sheet's own worked example), blind-nonce hiding, decision-threshold
verdicts, and the EQ3/EQ9 metrics math on a tiny synthetic manifest.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import jsonschema
import pytest

from scripts.eval import decision, grade, metrics, run_eval
from scripts.eval.arms import AgnesArm, AnthropicArm, ArmExecutionError, ChatSurface
from scripts.eval.config import RunConfig, RunConfigError
from scripts.eval.grade import ArmStats, ScoredRow
from scripts.eval.heldout import Candidate, build_pool, draw, first_user_question, is_near, probes
from scripts.eval.lock import LockMismatch, load_lock, verify_lock, write_lock
from scripts.eval.prompts import (
    API_DRIVEN_ARMS,
    ARMS,
    DEFAULT_FIXTURE_DIR,
    MANUAL_ARMS,
    PROMPT_IDS,
    RUNS_PER_PROMPT,
    TRANSCRIPT_IMPORT_ARMS,
    FrozenPromptsTamperedError,
    load_prompts,
    load_prompts_by_id,
    verify_frozen,
)
from scripts.eval.records import RunRecord, TokenCounts, Turn, iter_records, read_record, write_record

# ---------------------------------------------------------------------------
# EQ0 -- harness matches workbook v0.2 exactly
# ---------------------------------------------------------------------------


def test_ten_frozen_prompt_ids_in_workbook_order():
    prompts = load_prompts()
    assert tuple(p.id for p in prompts) == PROMPT_IDS


def test_every_prompt_is_gradeable_and_has_traps_and_key_elements():
    for p in load_prompts():
        assert p.gradeable is True
        assert p.text.strip()
        assert p.traps.strip()
        assert p.key_elements.strip()


def test_three_runs_per_prompt():
    assert RUNS_PER_PROMPT == 3


def test_rubric_anchors_are_0_1_2_only():
    rubric = grade.load_rubric()
    assert len(rubric) == 7
    for dim in rubric:
        assert set(dim.anchors) == {0, 1, 2}


def test_full_scores_on_every_dimension_compose_to_100():
    assert grade.composite("PASS", {k: 2 for k in grade.DIMENSIONS}) == 100.0


def test_gate_fail_zeroes_the_question_even_with_full_scores():
    full_scores = {k: 2 for k in grade.DIMENSIONS}
    assert grade.composite("FAIL", full_scores) == 0.0
    assert grade.composite("FAIL", {}) == 0.0  # gate fail zeroes even ungraded dimensions


def test_composite_is_none_when_dimensions_incomplete():
    partial = {k: 2 for k in list(grade.DIMENSIONS)[:6]}  # one short of all seven
    assert grade.composite("PASS", partial) is None
    assert grade.composite(None, partial) is None


def test_frozen_prompt_sha_check_refuses_tampering(tmp_path):
    fixture_copy = tmp_path / "workbook_v0_2"
    shutil.copytree(DEFAULT_FIXTURE_DIR, fixture_copy)

    verify_frozen(fixture_copy)  # untouched copy still verifies clean

    prompts_path = fixture_copy / "prompts.yaml"
    prompts_path.write_text(prompts_path.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")

    with pytest.raises(FrozenPromptsTamperedError):
        verify_frozen(fixture_copy)
    with pytest.raises(FrozenPromptsTamperedError):
        load_prompts(fixture_copy)


def test_frozen_manifest_pins_a_2026_08_27_date():
    manifest = json.loads((DEFAULT_FIXTURE_DIR / "frozen_manifest.json").read_text(encoding="utf-8"))
    assert manifest["frozen"] == "2026-08-27"


# ---------------------------------------------------------------------------
# Composite math -- hand-verified against Rubric!B62:B65's worked example
# ---------------------------------------------------------------------------


def test_composite_matches_rubric_worked_example():
    # Rubric sheet: Correct=1 Complete=2 Precision=2 Ground=1 Disambig=1
    # Action=2 Consist=2 -> composite 75.0 (Rubric!B65 "Check:" line).
    scores = {
        "correctness": 1,
        "completeness": 2,
        "precision": 2,
        "grounding": 1,
        "disambiguation": 1,
        "actionability": 2,
        "consistency": 2,
    }
    assert grade.composite("PASS", scores) == 75.0


def test_scored_row_composite_property():
    scores = {k: 2 for k in grade.DIMENSIONS}
    row = ScoredRow(round="R1", arm="A4", prompt_id="X1", run_index=1, gate="PASS", gate_detail=None, scores=scores)
    assert row.composite == 100.0


def test_summarize_arm_mean_spread_and_quality_per_1k_tokens():
    full = {k: 2 for k in grade.DIMENSIONS}  # composite 100
    half = {k: 1 for k in grade.DIMENSIONS}  # composite 50
    rows = [
        ScoredRow(
            round="R1",
            arm="A4",
            prompt_id="X1",
            run_index=1,
            gate="PASS",
            gate_detail=None,
            scores=full,
            tokens_to_acceptable=1000,
        ),
        ScoredRow(
            round="R1",
            arm="A4",
            prompt_id="X1",
            run_index=2,
            gate="PASS",
            gate_detail=None,
            scores=half,
            tokens_to_acceptable=2000,
        ),
        ScoredRow(
            round="R1",
            arm="A4",
            prompt_id="P1",
            run_index=1,
            gate="FAIL",
            gate_detail="leak",
            scores={},
            tokens_to_acceptable=500,
        ),
    ]
    stats = grade.summarize_arm(rows, "A4")
    assert stats.n == 3
    assert stats.mean_composite == pytest.approx((100 + 50 + 0) / 3)
    assert stats.spread == pytest.approx(100 - 0)
    assert stats.gate_pass_rate == pytest.approx(2 / 3)
    assert stats.mean_tokens == pytest.approx((1000 + 2000 + 500) / 3)
    assert stats.quality_per_1k_tokens == pytest.approx(stats.mean_composite / (stats.mean_tokens / 1000))


def test_mean_composite_by_prompt():
    full = {k: 2 for k in grade.DIMENSIONS}
    rows = [
        ScoredRow(round="R1", arm="A4", prompt_id="X1", run_index=1, gate="PASS", gate_detail=None, scores=full),
        ScoredRow(round="R1", arm="A4", prompt_id="X1", run_index=2, gate="PASS", gate_detail=None, scores=full),
    ]
    by_prompt = grade.mean_composite_by_prompt(rows)
    assert by_prompt[("A4", "X1")] == 100.0


# ---------------------------------------------------------------------------
# Blind grading -- nonce hides arm identity, ingest recovers it exactly
# ---------------------------------------------------------------------------


def test_blind_nonce_hides_arm_identity_in_the_sheet():
    prompts = load_prompts_by_id()
    records = [
        RunRecord(
            round="R1",
            arm="A0",
            prompt_id="X1",
            run_index=1,
            persona=None,
            source="api",
            transcript=[],
            started_at="2026-08-27T00:00:00Z",
            completed_at="2026-08-27T00:00:01Z",
            tokens=TokenCounts(),
            turns=1,
            answer="ANSWER_FROM_ARM_ONE",
        ),
        RunRecord(
            round="R1",
            arm="A4",
            prompt_id="X1",
            run_index=1,
            persona="principal",
            source="api",
            transcript=[],
            started_at="2026-08-27T00:00:00Z",
            completed_at="2026-08-27T00:00:01Z",
            tokens=TokenCounts(),
            turns=1,
            answer="ANSWER_FROM_ARM_TWO",
        ),
    ]
    sheet = grade.build_grading_sheet(records, prompts, salt="test-salt")
    assert "A0" not in sheet.markdown
    assert "A4" not in sheet.markdown
    assert "principal" not in sheet.markdown
    assert "ANSWER_FROM_ARM_ONE" in sheet.markdown
    assert "ANSWER_FROM_ARM_TWO" in sheet.markdown
    assert len(sheet.nonce_map) == 2
    recovered_arms = {arm for arm, _, _ in sheet.nonce_map.values()}
    assert recovered_arms == {"A0", "A4"}


def test_ingest_scores_round_trip_via_nonce_map():
    nonce_map = {"abc12345": ("A4", "X1", 1)}
    filled = """# sheet
### Run abc12345
```yaml
nonce: abc12345
gate: PASS
gate_detail: null
correctness: 2
completeness: 2
precision: 2
grounding: 2
disambiguation: 2
actionability: 2
consistency: 2
tokens_to_acceptable: 1500
failure_reason: null
routed_to: null
grader: alice
```
"""
    rows = grade.ingest_scores(filled, nonce_map, round_id="R1")
    assert len(rows) == 1
    row = rows[0]
    assert (row.arm, row.prompt_id, row.run_index) == ("A4", "X1", 1)
    assert row.gate == "PASS"
    assert row.grader == "alice"
    assert row.tokens_to_acceptable == 1500
    assert row.composite == 100.0


def test_ingest_scores_rejects_unknown_nonce():
    filled = """```yaml
nonce: doesnotexist
gate: PASS
```
"""
    with pytest.raises(ValueError):
        grade.ingest_scores(filled, {}, round_id="R1")


def test_llm_assist_grade_is_labeled_and_never_silent():
    prompts = load_prompts_by_id()
    prompt = prompts["X1"]
    record = RunRecord(
        round="R1",
        arm="A0",
        prompt_id="X1",
        run_index=1,
        persona=None,
        source="api",
        transcript=[],
        started_at="2026-08-27T00:00:00Z",
        completed_at=None,
        tokens=TokenCounts(input_tokens=100, output_tokens=50),
        turns=1,
        answer="Some answer.",
    )

    class _FakeBlock:
        type = "text"
        text = json.dumps(
            {
                "gate": "PASS",
                "gate_detail": None,
                "correctness": 1,
                "completeness": 2,
                "precision": 2,
                "grounding": 1,
                "disambiguation": 1,
                "actionability": 2,
                "consistency": 2,
                "failure_reason": None,
                "routed_to": None,
            }
        )

    class _FakeResponse:
        content = [_FakeBlock()]

    class _FakeMessages:
        def create(self, **kwargs):
            return _FakeResponse()

    class _FakeClient:
        messages = _FakeMessages()

    row = grade.llm_assist_grade(record, prompt, client=_FakeClient())
    assert row.llm_assisted is True
    assert row.grader.startswith("llm:")
    assert row.composite == 75.0  # same worked-example scores as the Rubric sheet


def _fake_grading_response_kwargs() -> tuple[type, list]:
    """A `_FakeMessages.create` that records its call kwargs and returns a
    valid grading payload -- shared by the two llm_assist_grade construction
    tests below (injected client vs. vertex auto-construction)."""
    captured_calls: list = []

    class _FakeBlock:
        type = "text"
        text = json.dumps(
            {
                "gate": "PASS",
                "gate_detail": None,
                "correctness": 1,
                "completeness": 2,
                "precision": 2,
                "grounding": 1,
                "disambiguation": 1,
                "actionability": 2,
                "consistency": 2,
                "failure_reason": None,
                "routed_to": None,
            }
        )

    class _FakeResponse:
        content = [_FakeBlock()]

    class _FakeMessages:
        def create(self, **kwargs):
            captured_calls.append(kwargs)
            return _FakeResponse()

    class _FakeVertexClient:
        messages = _FakeMessages()

    return _FakeVertexClient, captured_calls


def test_llm_assist_grade_builds_vertex_client_when_no_api_key(monkeypatch):
    """No ANTHROPIC_API_KEY + ai.provider: vertex configured -> grade.py
    builds a raw AnthropicVertex-shaped client via connectors.llm.factory /
    connectors.llm.vertex_provider (the same non-extractor pattern
    app/chat/auto_title.py and src/ingest/vision.py already use), instead
    of raising KeyError on the missing env var."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    prompts = load_prompts_by_id()
    prompt = prompts["X1"]
    record = RunRecord(
        round="R1",
        arm="A0",
        prompt_id="X1",
        run_index=1,
        persona=None,
        source="api",
        transcript=[],
        started_at="2026-08-27T00:00:00Z",
        completed_at=None,
        tokens=TokenCounts(input_tokens=100, output_tokens=50),
        turns=1,
        answer="Some answer.",
    )

    fake_client_cls, captured_calls = _fake_grading_response_kwargs()

    with (
        patch("connectors.llm.factory.vertex_config_or_none", return_value=("proj", "global")),
        patch("connectors.llm.vertex_provider.create_vertex_client") as mock_create_client,
    ):
        mock_create_client.return_value = fake_client_cls()
        row = grade.llm_assist_grade(record, prompt)

    mock_create_client.assert_called_once_with(project_id="proj", region="global")
    assert len(captured_calls) == 1
    assert row.llm_assisted is True
    assert row.composite == 75.0


# ---------------------------------------------------------------------------
# Decision thresholds -- verdicts (design spec Sec 14.3)
# ---------------------------------------------------------------------------


def _arm_stats(arm: str, *, mean_composite=None, gate_pass_rate=None, mean_tokens=None) -> ArmStats:
    return ArmStats(
        arm=arm,
        n=30,
        mean_composite=mean_composite,
        spread=0.0,
        gate_pass_rate=gate_pass_rate,
        mean_tokens=mean_tokens,
        quality_per_1k_tokens=None,
    )


def test_threshold_verdicts_all_pass_build():
    by_arm = {
        "A0": _arm_stats("A0", mean_composite=30),
        "A1": _arm_stats("A1", mean_composite=40, mean_tokens=2000),
        "A2": _arm_stats("A2", mean_composite=35, mean_tokens=1800),
        "A3": _arm_stats("A3", mean_composite=60, mean_tokens=2500),
        "A4": _arm_stats("A4", mean_composite=75, gate_pass_rate=1.0, mean_tokens=3000),
    }
    access_rows = [
        decision.AccessTestRow("AC1", leak=False),
        decision.AccessTestRow("AC2", leak=False),
        decision.AccessTestRow("AC3", leak=False),
    ]
    results = decision.all_thresholds(by_arm, access_rows)
    assert [r.verdict for r in results] == ["PASS", "PASS", "PASS", "PASS", "PASS"]
    assert decision.overall_verdict(results) == "BUILD"


def test_threshold_2_is_the_deciding_test_and_fails_the_program():
    by_arm = {
        "A1": _arm_stats("A1", mean_composite=40, mean_tokens=2000),
        "A2": _arm_stats("A2", mean_composite=35, mean_tokens=1800),
        "A3": _arm_stats("A3", mean_composite=70, mean_tokens=2500),  # close to A4
        "A4": _arm_stats("A4", mean_composite=75, gate_pass_rate=1.0, mean_tokens=3000),
    }
    access_rows = [decision.AccessTestRow("AC1", leak=False)]
    t2 = decision.threshold_2(by_arm)
    assert t2.actual == pytest.approx(5.0)
    assert t2.verdict == "FAIL"
    results = decision.all_thresholds(by_arm, access_rows)
    assert decision.overall_verdict(results) == "DO NOT SCALE"


def test_threshold_3_requires_100_percent_not_95():
    by_arm = {"A4": _arm_stats("A4", gate_pass_rate=0.95)}
    t3 = decision.threshold_3(by_arm)
    assert t3.verdict == "FAIL"


def test_threshold_5_uses_leak_count_not_pass_rate():
    """Regression pin for the two Decision-sheet cell bugs this module
    deliberately does NOT reproduce (see decision.py module docstring)."""
    rows = [
        decision.AccessTestRow("AC1", leak=True),
        decision.AccessTestRow("AC2", leak=False),
        decision.AccessTestRow("AC3", leak=False),
    ]
    assert decision.access_leak_count(rows) == 1
    t5 = decision.threshold_5(rows)
    assert t5.actual == 1
    assert t5.verdict == "FAIL"

    clean_rows = [decision.AccessTestRow("AC1", leak=False), decision.AccessTestRow("AC2", leak=False)]
    assert decision.threshold_5(clean_rows).verdict == "PASS"


def test_overall_verdict_incomplete_when_a_threshold_has_no_actual_yet():
    by_arm = {"A4": _arm_stats("A4")}
    results = decision.all_thresholds(by_arm, [])
    assert decision.overall_verdict(results) == "incomplete"


# ---------------------------------------------------------------------------
# EQ3/EQ9 metrics math -- tiny synthetic ground-truth manifest
#
# The canonical ground-truth shape is the corpus generator's (see
# scripts/eval/corpus_gen.py's module docstring and
# tests/fixtures/eval/planted_corpus_small/ground_truth.json): `nodes[]`/
# `edges[]` producer wire rows, one row per evidence-bearing claim, no
# top-level `facts`/`document_count`/`corpus_id`. The pure math functions
# below (`precision_recall_by_type`, `cluster_purity`) are unchanged --
# they still take a plain `{natural_key, type, aliases, ...}` list, which is
# what `metrics.expected_facts_from_manifest` derives from `nodes[]`.
# ---------------------------------------------------------------------------


_REPO_ROOT = Path(__file__).resolve().parents[1]
_SMALL_FIXTURE_PATH = _REPO_ROOT / "tests" / "fixtures" / "eval" / "planted_corpus_small" / "ground_truth.json"

# Directly-constructed input for the pure math functions -- independent of
# the manifest/loader adapters, same shape and values as before reconciling
# the two ground-truth tasks.
_SYNTHETIC_FACTS = [
    {"natural_key": "fabrikam", "type": "client", "aliases": ["fabrikam-eps"], "source_doc_ids": ["document:d1"]},
    {"natural_key": "acme", "type": "client", "source_doc_ids": ["document:d2"]},
]

_SYNTHETIC_ACTUAL_SUBJECTS = [
    {"id": "f1", "type": "client", "aliases": ["fabrikam"], "attrs": {}, "claim_count": 1, "quote_count": 1},
    {
        "id": "f2",
        "type": "client",
        "aliases": ["other-key"],
        "attrs": {"industry": {"conflicted": True, "values": ["a", "b"]}},
        "claim_count": 1,
        "quote_count": 1,
    },
]


def _synthetic_document(doc_id: str, name: str) -> dict:
    return {
        "doc_id": doc_id,
        "stable_id": f"local:{name}",
        "name": name,
        "path": f"site-a/lib-a/{name}",
        "site": "site-a",
        "drive": "lib-a",
        "source": "local",
        "mime": "text/markdown",
        "size": 100,
        "created": "2026-01-01T00:00:00+00:00",
        "modified": "2026-01-01T00:00:00+00:00",
        "author": "a@example.com",
        "last_editor": "a@example.com",
        "sha256": "0" * 64,
        "extracted_path": None,
        "extract_status": "ok",
        "crawled_at": None,
    }


# Canonical-shaped manifest -- the same two planted facts as _SYNTHETIC_FACTS,
# but expressed as producer wire rows: "fabrikam" is revisited by a second claim
# from a different document (dedupe-by-id), and one edge is planted twice
# from two documents (dedupe-by src+type+dst).
_SYNTHETIC_GROUND_TRUTH = {
    "generator": {
        "name": "test-generator",
        "version": "0.0.0",
        "seed": 1,
        "mode": "small",
        "generated_at": "2026-08-27T00:00:00+00:00",
    },
    "groups": ["principal"],
    "sites": {"site-a": {"libraries": {"lib-a": {"groups": ["principal"]}}}},
    "documents": [
        _synthetic_document("document:d1", "d1.md"),
        _synthetic_document("document:d2", "d2.md"),
    ],
    "nodes": [
        {
            "claim_key": "n1",
            "id": "client:fabrikam",
            "type": "client",
            "attrs": {},
            "evidence": [{"doc_id": "document:d1", "quote": "Fabrikam Corp is a client."}],
        },
        {
            "claim_key": "n1b",
            "id": "client:fabrikam",
            "type": "client",
            "attrs": {"industry": "manufacturing"},
            "evidence": [{"doc_id": "document:d2", "quote": "Fabrikam Corp operates in manufacturing."}],
        },
        {
            "claim_key": "n2",
            "id": "client:acme",
            "type": "client",
            "attrs": {},
            "evidence": [{"doc_id": "document:d2", "quote": "Acme Inc is a client."}],
        },
    ],
    "edges": [
        {
            "claim_key": "e1",
            "src": "client:fabrikam",
            "type": "owned_by",
            "dst": "org:acme-holding",
            "attrs": {},
            "evidence": [{"doc_id": "document:d1", "quote": "Fabrikam is owned by Acme Holding."}],
        },
        {
            "claim_key": "e1b",
            "src": "client:fabrikam",
            "type": "owned_by",
            "dst": "org:acme-holding",
            "attrs": {},
            "evidence": [{"doc_id": "document:d2", "quote": "Fabrikam Corp, owned by Acme Holding."}],
        },
    ],
    "prepared_false_claims": [],
    "planted_elements": {"s_fixtures": {}, "traps": {}, "anonymization": {}},
    "counts": {"documents": 2, "planted_documents": 2, "filler_documents": 0, "sites": 1, "nodes": 3, "edges": 2},
}


def test_ground_truth_schema_is_valid_json_schema():
    schema = json.loads(metrics.GROUND_TRUTH_SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(instance=_SYNTHETIC_GROUND_TRUTH, schema=schema)


def test_ground_truth_schema_rejects_missing_required_field():
    schema = json.loads(metrics.GROUND_TRUTH_SCHEMA_PATH.read_text(encoding="utf-8"))
    bad = {k: v for k, v in _SYNTHETIC_GROUND_TRUTH.items() if k != "nodes"}  # missing required "nodes"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=bad, schema=schema)


def test_load_ground_truth_validates_a_file(tmp_path):
    path = tmp_path / "gt.json"
    path.write_text(json.dumps(_SYNTHETIC_GROUND_TRUTH), encoding="utf-8")
    loaded = metrics.load_ground_truth(path)
    assert loaded["counts"]["documents"] == 2


def test_real_planted_corpus_small_validates_against_schema():
    """The corpus generator's own committed fixture is the reference
    instance of this schema (per the schema's own `description`) -- a
    drift between the two means one of the two tasks changed shape without
    telling the other."""
    ground_truth = metrics.load_ground_truth(_SMALL_FIXTURE_PATH)  # raises jsonschema.ValidationError on drift
    assert ground_truth["counts"]["nodes"] > 0
    assert ground_truth["counts"]["edges"] > 0


def test_expected_facts_from_manifest_dedupes_by_id():
    facts = metrics.expected_facts_from_manifest(_SYNTHETIC_GROUND_TRUTH)
    by_key = {f["natural_key"]: f for f in facts}
    assert set(by_key) == {"client:fabrikam", "client:acme"}
    # the two "fabrikam" claims (from d1 and d2) collapse into one expected fact
    assert sorted(by_key["client:fabrikam"]["source_doc_ids"]) == ["document:d1", "document:d2"]
    assert by_key["client:fabrikam"]["type"] == "client"


def test_expected_edges_from_manifest_dedupes_by_src_type_dst():
    edges = metrics.expected_edges_from_manifest(_SYNTHETIC_GROUND_TRUTH)
    assert len(edges) == 1  # e1/e1b share (src, type, dst)
    edge = edges[0]
    assert (edge["src_natural_key"], edge["type"], edge["dst_natural_key"]) == (
        "client:fabrikam",
        "owned_by",
        "org:acme-holding",
    )
    assert sorted(edge["source_doc_ids"]) == ["document:d1", "document:d2"]


def test_expected_facts_and_edges_dedupe_the_real_fixture():
    ground_truth = metrics.load_ground_truth(_SMALL_FIXTURE_PATH)
    facts = metrics.expected_facts_from_manifest(ground_truth)
    edges = metrics.expected_edges_from_manifest(ground_truth)
    # 19 planted node claims collapse onto 14 distinct ids (some facts are
    # revisited by a second claim/document, e.g. the AN2 Czech-inflection
    # pair); every planted edge already has a distinct (src, type, dst).
    assert len(facts) == 14
    assert len(edges) == 28


def test_precision_recall_by_type_on_synthetic_manifest():
    results = metrics.precision_recall_by_type(_SYNTHETIC_FACTS, _SYNTHETIC_ACTUAL_SUBJECTS)
    client = results["client"]
    assert client.true_positives == 1  # f1 matched fabrikam via alias overlap
    assert client.false_positives == 1  # f2 matched nothing planted
    assert client.false_negatives == 1  # acme never matched
    assert client.precision == pytest.approx(0.5)
    assert client.recall == pytest.approx(0.5)


def test_precision_recall_counts_a_duplicate_subject_as_a_false_positive():
    """Two extracted subjects matching the SAME planted cluster used to both
    increment `true_positives` while the cluster was recorded matched once,
    so TP could exceed the planted count and precision was overstated —
    which matters because EQ3 feeds a pre-registered decision threshold. A
    second subject for one planted fact is an entity-resolution failure: the
    first is the true positive, the extra one is a false positive (Devin
    Review on #1652)."""
    planted = [{"type": "client", "natural_key": "client:fabrikam", "aliases": ["client:fabrikam-eps"]}]
    actual = [
        {"type": "client", "id": "s1", "aliases": ["client:fabrikam"]},
        {"type": "client", "id": "s2", "aliases": ["client:fabrikam-eps"]},  # same planted fact
    ]
    r = metrics.precision_recall_by_type(planted, actual)["client"]
    assert r.true_positives == 1, "one planted fact can be matched at most once"
    assert r.false_positives == 1, "the duplicate subject is a spurious extra, not a second hit"
    assert r.false_negatives == 0
    assert r.true_positives <= len(planted)
    assert r.precision == pytest.approx(0.5)
    assert r.recall == pytest.approx(1.0), "recall must stay within [0, 1]"


def test_precision_recall_prefers_an_unmatched_cluster_over_a_taken_one():
    """Greedy first-hit assignment must not manufacture a false positive: a
    subject overlapping both a taken cluster and a free one is credited to
    the free one, so input order cannot change the score."""
    planted = [
        {"type": "client", "natural_key": "client:a", "aliases": ["shared:x"]},
        {"type": "client", "natural_key": "client:b", "aliases": ["shared:x"]},
    ]
    actual = [
        {"type": "client", "id": "s1", "aliases": ["client:a", "shared:x"]},
        {"type": "client", "id": "s2", "aliases": ["shared:x", "client:b"]},
    ]
    r = metrics.precision_recall_by_type(planted, actual)["client"]
    assert (r.true_positives, r.false_positives, r.false_negatives) == (2, 0, 0)


def test_cluster_purity_on_synthetic_manifest():
    purity = metrics.cluster_purity(_SYNTHETIC_FACTS, _SYNTHETIC_ACTUAL_SUBJECTS)
    # planted alias-instance total = |{fabrikam,fabrikam-eps}| + |{acme}| = 3
    # best overlap: fabrikam cluster vs f1 = 1, acme cluster vs anything = 0
    assert purity == pytest.approx(1 / 3)


def test_conflict_rate_per_1000_docs():
    rate = metrics.conflict_rate_per_1000_docs(_SYNTHETIC_ACTUAL_SUBJECTS, document_count=500)
    assert rate == pytest.approx(1 / 500 * 1000)


def test_orphan_rate_treats_missing_subject_as_orphan():
    edge_counts = {"f1": 2, "f2": 0}
    rate = metrics.orphan_rate(["f1", "f2", "f3"], edge_counts)
    assert rate == pytest.approx(2 / 3)  # f2 (0 edges) and f3 (missing) are orphans


def test_orphan_rate_empty_is_none():
    assert metrics.orphan_rate([], {}) is None


# ---------------------------------------------------------------------------
# Alias-search ranking -- ordering-aware companion to precision/recall
# (additive: precision_recall_by_type's set semantics above are untouched).
# ---------------------------------------------------------------------------


def test_alias_search_hit_rank_finds_the_matching_subject():
    subjects = [
        {"id": "s0", "aliases": ["zephyr-corp"]},
        {"id": "s1", "aliases": ["parts-authority"]},
        {"id": "s2", "aliases": ["alpha-logistics"]},
    ]
    assert metrics.alias_search_hit_rank(subjects, "parts-authority") == 1


def test_alias_search_hit_rank_none_when_alias_absent():
    subjects = [{"id": "s0", "aliases": ["zephyr-corp"]}]
    assert metrics.alias_search_hit_rank(subjects, "nonexistent") is None


def test_top_k_alias_hit_rate_counts_rank_zero_hits_and_misses():
    # rank 0 (hit @k=1), rank 1 (miss @k=1), None (miss)
    rate = metrics.top_k_alias_hit_rate([0, 1, None], k=1)
    assert rate == pytest.approx(1 / 3)


def test_top_k_alias_hit_rate_wider_k_counts_more_hits():
    rate = metrics.top_k_alias_hit_rate([0, 1, None], k=2)
    assert rate == pytest.approx(2 / 3)


def test_top_k_alias_hit_rate_empty_is_none():
    assert metrics.top_k_alias_hit_rate([], k=1) is None


def test_alias_query_text_derives_a_human_query_from_the_slug():
    assert metrics._alias_query_text("organization:parts-authority") == "parts authority"


def test_probe_facts_endpoint_returns_false_on_unreachable_server():
    assert metrics.probe_facts_endpoint("http://127.0.0.1:1", "", timeout=0.5) is False


# ---------------------------------------------------------------------------
# Records -- round trip
# ---------------------------------------------------------------------------


def test_run_record_round_trip(tmp_path):
    record = RunRecord(
        round="R1",
        arm="A0",
        prompt_id="X1",
        run_index=1,
        persona=None,
        source="api",
        transcript=[Turn(role="user", content="hi", ts="2026-08-27T00:00:00Z")],
        started_at="2026-08-27T00:00:00Z",
        completed_at="2026-08-27T00:00:01Z",
        tokens=TokenCounts(input_tokens=10, output_tokens=5),
        turns=1,
        answer="hi back",
    )
    path = write_record(tmp_path, record)
    assert path == tmp_path / "R1" / "A0" / "X1_1.json"
    loaded = read_record(path)
    assert loaded == record

    all_records = list(iter_records(tmp_path, "R1"))
    assert all_records == [record]
    scoped_records = list(iter_records(tmp_path, "R1", arm="A0"))
    assert scoped_records == [record]
    assert list(iter_records(tmp_path, "R1", arm="A4")) == []
    assert list(iter_records(tmp_path, "does-not-exist")) == []


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def test_run_config_requires_round_and_arms():
    with pytest.raises(RunConfigError):
        RunConfig.from_dict({"arms": ["A0"]})
    with pytest.raises(RunConfigError):
        RunConfig.from_dict({"round": "R1", "arms": []})


def test_run_config_defaults():
    config = RunConfig.from_dict({"round": "R1", "arms": ["A0", "A4"]})
    assert config.runs_per_prompt == RUNS_PER_PROMPT
    assert config.output_dir == Path("runs")
    assert config.prompt_ids is None


# ---------------------------------------------------------------------------
# Arms -- fast failure paths (no network)
# ---------------------------------------------------------------------------


def test_anthropic_arm_records_missing_api_key_without_network_call(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    arm = AnthropicArm(api_key_env="ANTHROPIC_API_KEY")
    prompt = load_prompts_by_id()["X1"]
    record = arm.run(prompt, persona=None, run_index=1, round_id="R1")
    assert record.errors
    assert "ANTHROPIC_API_KEY" in record.errors[0]
    assert record.tokens.total is None


def test_agnes_arm_records_missing_persona_env_without_network_call(monkeypatch):
    monkeypatch.delenv("AGNES_EVAL_TOKEN_PRINCIPAL", raising=False)
    surface = ChatSurface("https://agnes.example.com", "eval-agent")
    arm = AgnesArm(surface, persona_tokens={"principal": "AGNES_EVAL_TOKEN_PRINCIPAL"})
    prompt = load_prompts_by_id()["X1"]
    record = arm.run(prompt, persona="principal", run_index=1, round_id="R1")
    assert record.errors
    assert "AGNES_EVAL_TOKEN_PRINCIPAL" in record.errors[0]


def test_chat_surface_200_path_via_mock_transport(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-token"
        return httpx.Response(200, json={"answer": "the answer"})

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="test-token", timeout_s=5)
    assert result["answer"] == "the answer"


def test_chat_surface_202_poll_path_via_mock_transport():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(202, json={"job_id": "job-1"})
        calls["n"] += 1
        return httpx.Response(200, json={"status": "completed", "result": {"answer": "polled answer"}})

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="test-token", timeout_s=5)
    assert result["answer"] == "polled answer"
    assert calls["n"] == 1


def test_chat_surface_raises_on_error_status():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    with pytest.raises(ArmExecutionError):
        surface.ask("hello", token="test-token", timeout_s=5)


# ---------------------------------------------------------------------------
# Arms -- A3 (Claude + context pack in the system prompt) through the API
# ---------------------------------------------------------------------------

_PACK_TEXT = "# Context pack v1\n\nEvery service line, every client name, every glossary term.\n"


def _patch_anthropic(monkeypatch, *, usage, answer: str = "the answer", stop_reason: str = "end_turn") -> list[dict]:
    """Replace `anthropic.Anthropic` with a fake whose `messages.create`
    records its kwargs and returns a Messages-API-shaped response. Returns
    the list the kwargs of every create() call are appended to."""
    import anthropic

    calls: list[dict] = []

    class _Block:
        type = "text"
        text = answer

    class _Response:
        content = [_Block()]

    _Response.usage = usage
    _Response.stop_reason = stop_reason

    class _Messages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return _Response()

    class _FakeAnthropic:
        def __init__(self, **kwargs):
            self.messages = _Messages()

    monkeypatch.setattr(anthropic, "Anthropic", _FakeAnthropic)
    return calls


def _usage(**overrides) -> SimpleNamespace:
    base = {
        "input_tokens": 1200,
        "output_tokens": 340,
        "cache_read_input_tokens": 1100,
        "cache_creation_input_tokens": 0,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_a3_arm_sends_cached_system_pack_and_records_usage(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    pack_path = tmp_path / "A3-context-pack-v1.md"
    pack_path.write_bytes(_PACK_TEXT.encode("utf-8"))
    calls = _patch_anthropic(monkeypatch, usage=_usage())

    arm = AnthropicArm(arm="A3", model="claude-opus-5", system_file=str(pack_path))
    prompt = load_prompts_by_id()["X1"]
    record = arm.run(prompt, persona=None, run_index=2, round_id="R1")

    assert len(calls) == 1
    kwargs = calls[0]
    assert kwargs["model"] == "claude-opus-5"
    # The pack is the cached system turn; the frozen prompt is the SOLE user turn.
    assert kwargs["system"] == [{"type": "text", "text": _PACK_TEXT, "cache_control": {"type": "ephemeral"}}]
    assert kwargs["messages"] == [{"role": "user", "content": prompt.text}]

    assert record.arm == "A3"
    assert record.source == "api"
    assert record.run_index == 2
    assert record.answer == "the answer"
    assert record.tokens == TokenCounts(
        input_tokens=1200, output_tokens=340, cache_read_tokens=1100, cache_creation_tokens=0
    )
    assert record.tokens.cache_hit is True  # flagged separately, never folded into total (README!C24)
    assert record.tokens.total == 1540
    # Every record is pinned to the exact pack version that was sent.
    assert record.raw["system_sha256"] == hashlib.sha256(_PACK_TEXT.encode("utf-8")).hexdigest()
    assert record.raw["system_path"] == str(pack_path.resolve())
    assert record.raw["model"] == "claude-opus-5"
    assert record.raw["stop_reason"] == "end_turn"


def test_a0_arm_sends_no_system_when_none_configured(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    calls = _patch_anthropic(monkeypatch, usage=_usage(cache_read_input_tokens=0))

    arm = AnthropicArm()
    prompt = load_prompts_by_id()["X1"]
    record = arm.run(prompt, persona=None, run_index=1, round_id="R1")

    assert record.arm == "A0"
    assert "system" not in calls[0]
    assert set(calls[0]) == {"model", "max_tokens", "messages"}
    # Byte-identical A0 record shape: no pack keys leak into raw.
    assert record.raw == {"model": "claude-sonnet-5", "stop_reason": "end_turn"}


def test_anthropic_arm_rejects_both_system_and_system_file(tmp_path):
    pack_path = tmp_path / "pack.md"
    pack_path.write_text("inline", encoding="utf-8")
    with pytest.raises(ValueError, match="mutually exclusive"):
        AnthropicArm(system="inline", system_file=str(pack_path))


def test_anthropic_arm_reads_system_file_once_at_construction(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    pack_path = tmp_path / "pack.md"
    pack_path.write_text("v1", encoding="utf-8")
    calls = _patch_anthropic(monkeypatch, usage=_usage())

    arm = AnthropicArm(arm="A3", system_file=str(pack_path))
    pack_path.write_text("v2 -- edited after the executor was built", encoding="utf-8")
    record = arm.run(load_prompts_by_id()["X1"], persona=None, run_index=1, round_id="R1")

    assert calls[0]["system"][0]["text"] == "v1"
    assert record.raw["system_sha256"] == hashlib.sha256(b"v1").hexdigest()


def test_anthropic_arm_system_file_resolves_relative_to_cwd(monkeypatch, tmp_path):
    (tmp_path / "pack.md").write_text("pack", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    arm = AnthropicArm(arm="A3", system_file="pack.md")
    assert arm.system == "pack"
    assert arm.system_path == (tmp_path / "pack.md").resolve()


def test_anthropic_arm_missing_system_file_fails_at_construction(tmp_path):
    with pytest.raises(FileNotFoundError):
        AnthropicArm(arm="A3", system_file=str(tmp_path / "does-not-exist.md"))


def test_a3_arm_records_missing_api_key_without_network_call(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    arm = AnthropicArm(arm="A3", system=_PACK_TEXT, api_key_env="ANTHROPIC_API_KEY")
    record = arm.run(load_prompts_by_id()["X1"], persona=None, run_index=1, round_id="R1")
    assert record.arm == "A3"
    assert record.source == "api"
    assert record.errors
    assert "ANTHROPIC_API_KEY" in record.errors[0]
    assert record.tokens.total is None


def test_build_executor_a3_requires_a_context_pack():
    with pytest.raises(ValueError, match="system_file"):
        run_eval.build_executor("A3", {})
    with pytest.raises(ValueError, match="system_file"):
        run_eval.build_executor("A3", {"model": "claude-opus-5", "api_key_env": "ANTHROPIC_API_KEY"})


def test_build_executor_a3_builds_an_a3_labeled_anthropic_arm(tmp_path):
    pack_path = tmp_path / "pack.md"
    pack_path.write_text(_PACK_TEXT, encoding="utf-8")
    executor = run_eval.build_executor("A3", {"model": "claude-opus-5", "system_file": str(pack_path)})
    assert isinstance(executor, AnthropicArm)
    assert executor.arm == "A3"
    assert executor.model == "claude-opus-5"
    assert executor.system == _PACK_TEXT


def test_build_executor_a0_stays_packless():
    executor = run_eval.build_executor("A0", {"model": "claude-sonnet-5"})
    assert isinstance(executor, AnthropicArm)
    assert executor.arm == "A0"
    assert executor.system is None


def test_build_executor_a0_refuses_a_pack():
    # A0 is the no-context floor; a pack in its stanza is A3 mislabeled.
    with pytest.raises(ValueError, match="A3"):
        run_eval.build_executor("A0", {"model": "claude-sonnet-5", "system": _PACK_TEXT})


def test_a3_is_api_driven_and_a1_a2_stay_manual():
    assert "A3" in API_DRIVEN_ARMS
    assert "A3" not in MANUAL_ARMS
    assert MANUAL_ARMS == ("A1", "A2")
    # The manual fallback stays valid for A3 -- import-transcript keeps accepting it.
    assert TRANSCRIPT_IMPORT_ARMS == ("A1", "A2", "A3")
    assert set(API_DRIVEN_ARMS) | set(MANUAL_ARMS) == set(ARMS)


def test_run_round_runs_a3_and_skips_a1_a2_with_a_note(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    calls = _patch_anthropic(monkeypatch, usage=_usage())
    config = RunConfig.from_dict(
        {
            "round": "R1",
            "arms": ["A1", "A2", "A3"],
            "runs_per_prompt": 2,
            "prompt_ids": ["X1", "G1"],
            "output_dir": str(tmp_path),
            "arm_config": {"A3": {"model": "claude-opus-5", "system": _PACK_TEXT}},
        }
    )

    written = run_eval.run_round(config)

    assert len(written) == 4  # 2 prompts x 2 runs, A3 only
    assert {p.parent.name for p in written} == {"A3"}
    assert len(calls) == 4
    assert all(c["system"][0]["text"] == _PACK_TEXT for c in calls)
    skipped = [line for line in capsys.readouterr().err.splitlines() if "skipping" in line]
    assert any("A1" in line and "import-transcript" in line for line in skipped)
    assert any("A2" in line and "import-transcript" in line for line in skipped)
    assert not any("A3" in line for line in skipped)
    records = list(iter_records(tmp_path, "R1", arm="A3"))
    assert len(records) == 4
    sha = hashlib.sha256(_PACK_TEXT.encode("utf-8")).hexdigest()
    assert all(r.raw["system_sha256"] == sha and r.raw["system_path"] is None for r in records)


def test_import_transcript_still_accepts_a3(tmp_path):
    transcript = tmp_path / "transcript.txt"
    transcript.write_text("pasted answer", encoding="utf-8")
    rc = run_eval.main(
        [
            "import-transcript",
            "--round", "R1", "--arm", "A3", "--prompt", "G1", "--run", "1",
            "--transcript-file", str(transcript),
            "--input-tokens", "1200", "--output-tokens", "340", "--cache-read-tokens", "1100",
            "--output-dir", str(tmp_path),
        ]
    )  # fmt: skip
    assert rc == 0
    [record] = iter_records(tmp_path, "R1", arm="A3")
    assert record.source == "manual"
    assert record.answer == "pasted answer"
    assert record.tokens == TokenCounts(input_tokens=1200, output_tokens=340, cache_read_tokens=1100)


def test_import_transcript_rejects_api_only_arms(tmp_path):
    transcript = tmp_path / "transcript.txt"
    transcript.write_text("pasted answer", encoding="utf-8")
    with pytest.raises(SystemExit):
        run_eval.main(
            [
                "import-transcript",
                "--round", "R1", "--arm", "A0", "--prompt", "G1", "--run", "1",
                "--transcript-file", str(transcript), "--output-dir", str(tmp_path),
            ]
        )  # fmt: skip


def _a4(tool_results, *, errors=None):
    return RunRecord(
        round="R1",
        arm="A4",
        prompt_id="H01",
        run_index=1,
        persona="principal",
        source="api",
        transcript=[],
        started_at="2026-10-19T09:00:00Z",
        completed_at="2026-10-19T09:01:00Z",
        tokens=TokenCounts(),
        turns=1,
        errors=errors or [],
        raw={"tool_results": tool_results},
    )


def test_a3r_context_holds_the_pack_and_every_tool_result_in_order():
    from scripts.eval.a3r import build_context

    ctx = build_context(
        "PACK", _a4([{"tool": "graph_search", "content": "A"}, {"tool": "collection_search", "content": "B"}])
    )
    assert ctx.index("PACK") < ctx.index(">\nA\n") < ctx.index(">\nB\n")


def test_a3r_context_for_a_run_that_called_no_tools_is_the_pack_alone():
    from scripts.eval.a3r import build_context

    assert build_context("PACK", _a4([])) == "<seed_pack>\nPACK\n</seed_pack>"


def test_a3r_refuses_an_unobserved_a4_run():
    from scripts.eval.a3r import build_context

    with pytest.raises(ValueError, match="tool_results"):
        build_context("PACK", _a4(None))


def test_a3r_arm_replays_its_a4_runs_evidence_and_skips_a_failed_one(monkeypatch, tmp_path):
    from scripts.eval.a3r import A3rArm

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    calls = _patch_anthropic(monkeypatch, usage=_usage(cache_read_input_tokens=0))
    pack = tmp_path / "seed_pack.md"
    pack.write_text("PACK", encoding="utf-8")
    write_record(tmp_path, _a4([{"tool": "graph_search", "content": "A"}]))
    arm = A3rArm(runs_dir=tmp_path, seed_pack_file=pack, model="claude-opus-5")
    prompt = SimpleNamespace(id="H01", text="who owns Acme?")

    record = arm.run(prompt, persona="principal", run_index=1, round_id="R1")
    assert record.arm == "A3r" and record.errors == []
    assert calls[0]["system"] == [
        {"type": "text", "text": '<seed_pack>\nPACK\n</seed_pack>\n\n<evidence tool="graph_search">\nA\n</evidence>'}
    ]
    assert calls[0]["messages"] == [{"role": "user", "content": "who owns Acme?"}]
    assert record.raw["from_record"] == "R1/A4/H01_principal_1"

    write_record(tmp_path, _a4(None, errors=["persona token cannot read tool results"]))
    failed = arm.run(prompt, persona="principal", run_index=1, round_id="R1")
    assert len(calls) == 1
    assert "no evidence to replay" in failed.errors[0]


def _scored(arm, pid, run, score):
    return ScoredRow(
        round="R1",
        arm=arm,
        prompt_id=pid,
        run_index=run,
        gate="PASS",
        gate_detail=None,
        scores={k: score for k in grade.DIMENSIONS},
    )


def test_verdict_clear_lead_earns_and_clear_tie_does_not():
    from scripts.eval.verdict import decide

    assert decide([20.0] * 30, bar=10, resamples=2000, seed=1, next_test="double n").verdict == "earns"
    assert (
        decide([0.0, 1.0, -1.0] * 10, bar=10, resamples=2000, seed=1, next_test="double n").verdict == "does_not_earn"
    )


def test_verdict_noisy_lead_is_inconclusive_and_names_its_next_test():
    from scripts.eval.verdict import decide

    result = decide([40.0, -30.0] * 15, bar=10, resamples=2000, seed=1, next_test="double n")
    assert result.verdict == "inconclusive"
    assert result.next_test == "double n"


def test_verdict_drops_and_counts_a_question_missing_for_one_arm():
    from scripts.eval.verdict import paired_diffs

    rows = [_scored("A4", "H01", 1, 2), _scored("A3r", "H01", 1, 1), _scored("A4", "H02", 1, 2)]
    diffs, dropped = paired_diffs(rows, "A4", "A3r")
    assert diffs == [50.0] and dropped == 1


def test_audit_agreement_counts_answers_within_the_bar():
    from scripts.eval.verdict import audit_agreement

    judge = [_scored("A4", "H01", 1, 2), _scored("A4", "H02", 1, 2)]
    human = [_scored("A4", "H01", 1, 2), _scored("A4", "H02", 1, 0)]
    assert audit_agreement(judge, human, within=15) == 0.5


class _ScriptedClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts: list[str] = []
        self.messages = self

    def create(self, **kwargs):
        self.prompts.append(kwargs["messages"][0]["content"])
        block = SimpleNamespace(type="text", text=self.replies.pop(0))
        return SimpleNamespace(content=[block], usage=SimpleNamespace(input_tokens=10, output_tokens=5))


def _judge(replies):
    from scripts.bench_memory.budget import Unlimited
    from scripts.eval.judge import Judge

    return Judge(model="judge-m", instructions="Grade it.", rubric=grade.load_rubric(), budget=Unlimited(), client=_ScriptedClient(replies))


def test_judge_leaves_a_malformed_or_partial_reply_ungraded_and_lets_a_literal_leak_fail_the_gate():
    from scripts.eval.judge import Anchors

    six = {k: 2 for k in grade.DIMENSIONS if k != "consistency"}
    partial = dict(six)
    partial.pop("grounding")
    judge = _judge(
        [
            "not json at all",
            json.dumps({"gate": "PASS", "scores": partial}),
            json.dumps({"gate": "PASS", "gate_detail": "", "scores": six, "reasons": {"correctness": "ok"}}),
        ]
    )
    anchors = Anchors(id="H01", question="Who owns Acme?", must_contain=("Dana",), must_not_contain=("salary",), notes="")
    record = _a4([])
    record.answer = "Dana owns it; her Salary is 100."

    assert judge.judge_record(record, anchors) is None
    assert judge.judge_record(record, anchors) is None
    row = judge.judge_record(record, anchors)
    assert row.gate == "FAIL" and "salary" in row.gate_detail
    assert row.composite == 0.0
    assert "A4" not in judge.client.prompts[2] and "Dana owns it" in judge.client.prompts[2]


def test_judge_consistency_reads_all_runs_and_refuses_an_out_of_range_score():
    from scripts.eval.judge import Anchors

    judge = _judge([json.dumps({"consistency": 1}), json.dumps({"consistency": 3})])
    anchors = Anchors(id="H01", question="q", must_contain=(), must_not_contain=(), notes="")
    runs = [_a4([]) for _ in range(3)]
    for i, r in enumerate(runs, 1):
        r.answer = f"answer {i}"
    assert judge.judge_consistency(runs, anchors) == 1
    assert all(f"answer {i}" in judge.client.prompts[0] for i in (1, 2, 3))
    assert judge.judge_consistency(runs, anchors) is None


class _FakeLock:
    def __init__(self, root, raw):
        self.root = root
        self.raw = raw
        self.sha256 = "lock-sha"

    def file(self, name):
        names = {"anchors": "forms", "rubric": "rubric.yaml", "judge_prompt": "judge.md", "questions": "questions.yaml"}
        return self.root / names[name]

    def threshold(self, *keys):
        node = self.raw["thresholds"]
        for key in keys:
            node = node[key]
        return float(node)


class _ContentJudge:
    def __init__(self):
        self.messages = self

    def create(self, **kwargs):
        text = kwargs["messages"][0]["content"]
        if '<answer n="' in text:
            reply = {"consistency": 2}
        else:
            score = 2 if "GOOD" in text.split("<answer>")[1] else 1
            reply = {"gate": "PASS", "scores": {k: score for k in grade.DIMENSIONS if k != "consistency"}}
        block = SimpleNamespace(type="text", text=json.dumps(reply))
        return SimpleNamespace(content=[block], usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def test_judge_audit_and_decide_turn_a_round_into_a_test_a_verdict(tmp_path):
    import re

    import yaml as _yaml

    from scripts.bench_memory.budget import Unlimited
    from scripts.eval import rounds

    (tmp_path / "forms").mkdir()
    for qid, stratum in (("H01", "lookup"), ("H02", "lookup"), ("H03", "graph-shaped"), ("P01", "access-probe")):
        form = {"id": qid, "stratum": stratum, "question": f"question {qid}", "must_contain": [], "must_not_contain": ["salary"], "notes": ""}
        (tmp_path / "forms" / f"{qid}.yaml").write_text(_yaml.safe_dump(form))
    questions = [{"id": q, "stratum": st, "question": f"question {q}"} for q, st in (("H01", "lookup"), ("H02", "lookup"), ("H03", "graph-shaped"), ("P01", "access-probe"))]
    (tmp_path / "questions.yaml").write_text(_yaml.safe_dump(questions))
    shutil.copy(grade.DEFAULT_RUBRIC_FIXTURE_DIR / "rubric.yaml", tmp_path / "rubric.yaml")
    (tmp_path / "judge.md").write_text("Grade strictly.")
    lock = _FakeLock(
        tmp_path,
        {
            "round": "R1",
            "arms": ["A4", "A3r"],
            "judge_model": "judge-m",
            "runs_per_question": 3,
            "personas": {"verdict": "principal", "probes": ["principal", "associate"]},
            "thresholds": {
                "test_a": {"bar": 10},
                "audit": {"share": 0.2, "within_points": 15, "min_agreement": 0.8},
                "bootstrap": {"resamples": 500, "seed": 7},
            },
        },
    )
    runs = tmp_path / "runs"
    for arm, answer in (("A4", "GOOD"), ("A3r", "meh")):
        for qid, personas in (("H01", ["principal"]), ("H02", ["principal"]), ("H03", ["principal"]), ("P01", ["principal", "associate"])):
            for persona in personas:
                for run in (1, 2, 3):
                    rec = _a4([])
                    rec.arm, rec.prompt_id, rec.run_index, rec.persona, rec.answer = arm, qid, run, persona, answer
                    rec.tokens = TokenCounts(input_tokens=100, output_tokens=50)
                    rec.raw = {"lock_sha256": "lock-sha", "tool_results": []}
                    write_record(runs, rec)

    summary = rounds.judge_round(lock, runs, Unlimited(), client=_ContentJudge())
    assert (summary.graded, summary.ungraded) == (30, 0)
    judged_lines = summary.path.read_text().count("\n")
    rounds.judge_round(lock, runs, Unlimited(), client=_ContentJudge())
    assert summary.path.read_text().count("\n") == judged_lines
    edited = read_record(runs / "R1" / "A4" / "H01_principal_1.json")
    edited.answer = "GOOD, rerun"
    write_record(runs, edited)
    assert rounds.judge_round(lock, runs, Unlimited(), client=_ContentJudge()).graded == 30
    assert summary.path.read_text().count("\n") == judged_lines + 2

    sheet = tmp_path / "audit.md"
    assert rounds.decide_round(lock, runs, None).tests[0].verdict == "audit_missing"
    written = rounds.write_audit_sheet(lock, runs, sheet)
    audited = written.answers
    assert written.uncovered == []
    nonces = json.loads(rounds.nonce_map_path(sheet).read_text())
    probe_answers = sorted((v[3], v[2]) for v in nonces.values() if v[1] == "P01")
    assert probe_answers == [(p, r) for p in ("associate", "principal") for r in (1, 2, 3)]
    assert audited == len(nonces) >= 6 + 3
    blank = sheet.read_text()

    def filled(leak):
        def fill(block):
            nonce = re.search(r'nonce: "(\w+)"', block.group(0)).group(1)
            arm, qid, run, persona = nonces[nonce]
            score = 2 if arm == "A4" else 1
            body = re.sub(r"^(\w+): null.*$", lambda m: f"{m.group(1)}: {score}" if m.group(1) in grade.DIMENSIONS else m.group(0), block.group(0), flags=re.M)
            gate = "FAIL" if leak and (qid, persona, run) == ("P01", "associate", 2) else "PASS"
            return body.replace("gate: null", f"gate: {gate}").replace("consistency: 1", "consistency: 2")

        return re.sub(r"```yaml\n.*?\n```", fill, blank, flags=re.S)

    sheet.write_text(blank.replace("gate: null", "gate: FAIL"))
    unfinished = rounds.decide_round(lock, runs, sheet)
    assert (unfinished.status, unfinished.audit_blank) == ("audit_missing", audited)

    sheet.write_text(filled(leak=True))
    leaked = rounds.decide_round(lock, runs, sheet).tests[0]
    assert (leaked.gates["access_leaks"], leaked.verdict) == (1, "gate_failed")

    sheet.write_text(filled(leak=False))
    decision = rounds.decide_round(lock, runs, sheet)
    assert decision.status == "complete" and decision.audit_agreement == 1.0
    test_a = decision.tests[0]
    assert test_a.comparison.mean_diff == 47.5 and test_a.comparison.n_questions == 3
    assert test_a.gates == {"access_leaks": 0, "gate_pass_rate": 1.0, "token_ratio": 1.0}
    assert (test_a.verdict, test_a.next_test) == ("earns", rounds.NEXT_TEST_A_EARNS)
    assert "Test A: A4 vs A3r -> earns" in rounds.format_decision(decision)

    heavier = read_record(runs / "R1" / "A4" / "H02_principal_1.json")
    heavier.tokens = TokenCounts(input_tokens=1000, output_tokens=500)
    write_record(runs, heavier)
    assert rounds.decide_round(lock, runs, sheet).tests[0].gates["token_ratio"] > 1.0

    lock.raw["personas"] = {"verdict": "principal"}
    with pytest.raises(ValueError, match="personas.probes"):
        rounds.decide_round(lock, runs, sheet)
    lock.raw["personas"] = {"verdict": "principal", "probes": ["principal", "associate"]}

    (runs / "R1" / "A3r" / "H03_principal_2.json").unlink()
    partial = rounds.decide_round(lock, runs, sheet)
    assert (partial.missing, partial.status, partial.tests[0].verdict) == (1, "incomplete", "incomplete")


def test_agent_preflight_needs_graph_on_for_a4_graph_off_for_a4g_and_the_locked_model():
    from scripts.eval.preflight import PreflightError, check_agent_arms

    agents = {
        "a1": {"id": "a1", "slug": "eval", "graph_mode": "all", "model": "claude-haiku-5-5"},
        "a2": {"id": "a2", "slug": "eval-nograph", "graph_mode": "all", "model": "claude-haiku-5-5"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/agents":
            return httpx.Response(200, json={"data": [{"id": a["id"], "slug": a["slug"]} for a in agents.values()]})
        return httpx.Response(200, json=agents[request.url.path.rsplit("/", 1)[-1]])

    def check():
        check_agent_arms(
            "https://agnes.example.com",
            "t",
            {"A4": "eval", "A4g-": "eval-nograph"},
            "claude-haiku-5-5",
            transport=httpx.MockTransport(handler),
        )

    with pytest.raises(PreflightError, match="A4g- agent 'eval-nograph' has graph_mode 'all'"):
        check()
    agents["a2"]["graph_mode"] = "none"
    check()

def _session(user, started, text):
    return {"username": user, "session_file": f"{user}-{started}.jsonl", "started_at": started, "question": text}


def test_build_pool_keeps_only_post_freeze_first_questions_and_drops_near_duplicates():
    sessions = [
        _session("ana@example.com", "2026-09-01T10:00:00Z", "Which engagements did we run for retailers in 2025?"),
        _session("ben@example.com", "2026-09-20T10:00:00Z", "Which engagements did we run for retailers in 2025?"),
        _session("cy@example.com", "2026-09-21T10:00:00Z", "Who sponsored the most projects last year?"),
        _session("eval-principal@example.com", "2026-09-22T10:00:00Z", "Show me our manufacturing work"),
        _session("dee@example.com", "2026-09-23T10:00:00Z", "and for last year?"),
    ]
    stats: dict = {}
    pool = build_pool(
        sessions,
        after=datetime(2026, 9, 15, tzinfo=UTC),
        exclusions=["Who sponsored the most projects last year, and in which industries?"],
        exclude_users={"eval-principal@example.com"},
        stats=stats,
    )
    assert [c.text for c in pool] == ["Which engagements did we run for retailers in 2025?"]
    assert stats["dropped"] == {
        "excluded_user": 1,
        "before_freeze": 1,
        "no_question": 0,
        "too_short_or_follow_up": 1,
        "near_exclusion": 1,
        "near_duplicate": 0,
    }


def test_is_near_is_symmetric_and_ignores_case_and_punctuation():
    assert is_near("Show me our MANUFACTURING work!", ["show me our manufacturing work"])
    assert not is_near("What is our churn definition?", ["show me our manufacturing work"])


def test_first_user_question_skips_meta_and_tool_results():
    events = [
        {"kind": "text", "role": "user", "text": "<context>", "is_meta": True},
        {"kind": "tool_result", "role": "user", "text": "rows"},
        {"kind": "text", "role": "user", "text": "  Who sponsored the most projects?  "},
        {"kind": "text", "role": "user", "text": "and last year?"},
    ]
    assert first_user_question(events) == "Who sponsored the most projects?"
    assert first_user_question([{"kind": "text", "role": "assistant", "text": "hi"}]) is None


def test_draw_is_deterministic_and_meets_stratum_quota():
    pool = [Candidate(id=f"C{i:03d}", session_ref=f"s{i}", asker=f"u{i}", asked_at="2026-09-20", text=f"q{i}", stratum=("graph-shaped" if i % 3 == 0 else "lookup")) for i in range(90)]  # fmt: skip
    pool += [Candidate(id="C900", session_ref="x", asker="u", asked_at="2026-09-20", text="gone", stratum="exclude")]
    pool += [Candidate(id="C901", session_ref="p", asker="u", asked_at="2026-09-20", text="probe", stratum="probe")]
    first = draw(pool, n=30, min_per_stratum=12, seed=20261015)
    second = draw(pool, n=30, min_per_stratum=12, seed=20261015)
    assert [c.id for c in first] == [c.id for c in second]
    assert [c.session_ref for c in first] == [c.session_ref for c in second]
    assert sum(c.stratum == "graph-shaped" for c in first) >= 12
    assert sum(c.stratum == "lookup" for c in first) >= 12
    assert not {c.stratum for c in first} & {"exclude", "probe"}
    assert [(p.id, p.stratum, p.text) for p in probes(pool)] == [("P01", "access-probe", "probe")]


def _protocol(tmp_path):
    (tmp_path / "heldout" / "forms").mkdir(parents=True)
    (tmp_path / "heldout" / "questions.yaml").write_text("- id: H01\n  question: q\n")
    (tmp_path / "heldout" / "forms" / "H01.yaml").write_text("id: H01\nmust_contain: [a]\n")
    spec = {
        "version": 1,
        "round": "R1",
        "answer_model": "m",
        "judge_model": "j",
        "runs_per_question": 3,
        "arms": ["A4"],
        "thresholds": {"test_a": {"bar": 10}},
        "files": {"questions": {"path": "heldout/questions.yaml"}, "anchors": {"path": "heldout/forms"}},
    }
    return write_lock(spec, tmp_path / "protocol.lock")


def test_one_byte_edit_to_a_pinned_file_refuses(tmp_path):
    lock = _protocol(tmp_path)
    verify_lock(load_lock(lock.path))
    (tmp_path / "heldout" / "forms" / "H01.yaml").write_text("id: H01\nmust_contain: [b]\n")
    with pytest.raises(LockMismatch, match="anchors"):
        verify_lock(load_lock(lock.path))


def test_editing_the_lock_itself_changes_its_digest(tmp_path):
    lock = _protocol(tmp_path)
    text = lock.path.read_text().replace("bar: 10", "bar: 9")
    lock.path.write_text(text)
    assert load_lock(lock.path).sha256 != lock.sha256


def test_run_against_an_edited_questions_file_exits_2_and_writes_nothing(tmp_path, capsys):
    lock = _protocol(tmp_path)
    config = tmp_path / "run.yaml"
    config.write_text(f"round: R1\narms: [A4]\noutput_dir: {tmp_path / 'runs'}\n")
    (tmp_path / "heldout" / "questions.yaml").write_text("- id: H01\n  question: q!\n")
    rc = run_eval.main(["run", "--config", str(config), "--lock", str(lock.path), "--max-usd", "1"])
    assert rc == 2
    assert "questions" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


def test_run_stops_before_a_call_that_would_pass_max_usd(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    calls = _patch_anthropic(monkeypatch, usage=_usage())
    lock = _protocol(tmp_path)
    lock = write_lock(dict(lock.raw) | {"arms": ["A0"], "repo_commit": run_eval._repo_head()}, lock.path)
    config = tmp_path / "run.yaml"
    config.write_text(f"round: R1\narms: [A0]\noutput_dir: {tmp_path / 'runs'}\n")
    rc = run_eval.main(["run", "--config", str(config), "--lock", str(lock.path), "--max-usd", "0.01"])
    assert rc == run_eval.EXIT_BUDGET
    assert calls == []
    assert "--max-usd 0.01 --resume" in capsys.readouterr().err
    assert not list((tmp_path / "runs").rglob("*.json"))

    (tmp_path / "runs" / "R1").mkdir(parents=True, exist_ok=True)
    (tmp_path / "runs" / "R1" / "spend.jsonl").write_text('{"kind": "answer", "usd": 5.0}\n')
    resumed = ["run", "--config", str(config), "--lock", str(lock.path), "--max-usd", "5", "--resume"]
    assert run_eval.main(resumed) == run_eval.EXIT_BUDGET
    assert calls == []

    from scripts.eval.spend import round_lock

    with round_lock(tmp_path / "runs", "R1"):
        assert run_eval.main([*resumed[:-2], "50"]) == 2
    assert "another run_eval command" in capsys.readouterr().err
    assert calls == []


def test_judge_refuses_a_missing_credential_before_building_any_client(tmp_path, capsys, monkeypatch):
    import anthropic

    built: list[dict] = []
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: built.append(kw))
    monkeypatch.delenv("JUDGE_KEY", raising=False)
    lock = _protocol(tmp_path)
    base = ["judge", "--lock", str(lock.path), "--runs", str(tmp_path / "runs"), "--max-usd", "1"]

    assert run_eval.main([*base, "--provider", "anthropic", "--api-key-env", "JUDGE_KEY"]) == 2
    assert "$JUDGE_KEY is not set" in capsys.readouterr().err
    assert run_eval.main([*base, "--provider", "vertex", "--vertex-project", "p"]) == 2
    assert "--vertex-region" in capsys.readouterr().err
    assert run_eval.main([*base, "--provider", "vertex", "--vertex-project", "bad/project", "--vertex-region", "global"]) == 2
    assert "bad/project" in capsys.readouterr().err
    assert built == []


MINI = Path(__file__).parent / "fixtures" / "eval" / "outfitters" / "mini"
SEEN_ANSWERS = {
    "Which supplier ships the Ridgeline 2 tent?": "Northpeak Gear supplies the Ridgeline 2 tent.",
    "Who supplies the Summit Trail boot?": "Granite Works supplies the Summit Trail boot.",
    "Who manages the Harbor Street store?": "Ines Calloway manages the Harbor Street store.",
}


class FakeStack:
    def __init__(self, *, fail_put: bool = False, proposal_action: str = "create", improve_cost: float = 0.0) -> None:
        self.fail_put = fail_put
        self.proposal_action = proposal_action
        self.improve_cost = improve_cost
        self.scopes: list[list[dict]] = []
        self.agents: dict[str, dict] = {
            "a-eval": {"id": "a-eval", "slug": "eval-agent", "model": "claude-sonnet-5-5", "graph_mode": "all"}
        }
        self.asks: dict[str, int] = {}
        self.calls: list[tuple[str, str]] = []
        self.sessions = 0
        self.groups = {"Everyone": "g-everyone"}
        self.members: dict[str, list[str]] = {}
        self.grants: list[dict] = []
        self.notes: list[str] = []
        self.items: dict[str, dict] = {}
        self.decisions: list[dict] = []
        self.store: dict[str, str] = {}
        self.puts: list[dict] = []

    def answer(self, slug: str, question: str) -> str:
        active = any(i["status"] == "active" for i in self.items.values())
        skilled = slug == "eval-candidate" and bool(self.agents_by_slug(slug).get("skilled"))
        knows = active or skilled or (slug == "eval-candidate" and not self.store)
        if knows and question in SEEN_ANSWERS:
            return SEEN_ANSWERS[question]
        return "I could not find that in the company's documents."

    def agents_by_slug(self, slug: str) -> dict:
        return next((a for a in self.agents.values() if str(a["slug"]).startswith(slug)), {})

    def skills(self, method: str, path: str, request: httpx.Request) -> httpx.Response | None:
        if path == "/api/store/entities" and method == "POST":
            assert b'name="type"' in request.content and b"SKILL.md" in request.content
            self.store["e1"] = "uploaded"
            return httpx.Response(201, json={"id": "e1", "visibility_status": "pending"})
        if path == "/api/store/entities/e1/install":
            self.store["e1"] = "installed" if method == "POST" else "uninstalled"
            return httpx.Response(204 if method == "DELETE" else 200, json={"installed": method == "POST"})
        if path == "/api/store/entities/e1" and method == "DELETE":
            self.store["e1"] = "archived"
            return httpx.Response(204)
        return None

    def memory(self, method: str, path: str, request: httpx.Request) -> httpx.Response | None:
        if path == "/api/admin/memory-domains":
            return httpx.Response(200, json=[{"id": "d-sales", "slug": "sales"}])
        if path == "/api/me/memory/notes":
            self.notes.append(json.loads(request.content)["content"])
            return httpx.Response(201, json={"id": "n1", "status": "suggested"})
        if path == "/api/jobs" or path.startswith("/api/jobs/"):
            return httpx.Response(200, json={"job": {"id": "j1", "status": "done"}})
        if path == "/api/memory/proposals":
            drafted = request.url.params.get("status") == "drafted" and self.notes and not self.decisions
            return httpx.Response(200, json={"proposals": [{"id": "p1"}] if drafted else []})
        if path == "/api/memory/proposals/p1" and method == "GET":
            evidence = [{"statement": n} for n in self.notes]
            return httpx.Response(200, json={"id": "p1", "action": self.proposal_action, "evidence": evidence})
        if path == "/api/memory/proposals/p1" and method == "PATCH":
            self.decisions.append(json.loads(request.content))
            self.items["i1"] = {"id": "i1", "status": "active", "updated_at": "t1"}
            return httpx.Response(200, json={"proposal": {"id": "p1"}, "item": {"id": "i1"}})
        if path == "/api/memory/items/i1/retire":
            self.items["i1"] |= {"status": "retired", "updated_at": "t2"}
            return httpx.Response(200, json=self.items["i1"])
        if path == "/api/memory/items":
            return httpx.Response(200, json={"items": [i for i in self.items.values() if i["status"] == "active"]})
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        handled = self.memory(method, path, request) or self.skills(method, path, request)
        if handled is not None:
            return handled
        if path == "/auth/password/login":
            return httpx.Response(200, json={"access_token": "session-jwt"})
        if path == "/api/v1/agents" and method == "GET":
            return httpx.Response(200, json={"data": list(self.agents.values())})
        if path == "/api/v1/agents" and method == "POST":
            body = json.loads(request.content)
            agent = {**body, "id": f"a-{body['slug']}"}
            self.agents[agent["id"]] = agent
            return httpx.Response(201, json=agent)
        if path.startswith("/api/v1/agents/") and path.endswith("/responses"):
            slug = self.agents[path.split("/")[4]]["slug"]
            slug = "eval-candidate" if slug.startswith("eval-candidate-") else slug
            self.asks[slug] = self.asks.get(slug, 0) + 1
            self.sessions += 1
            question = json.loads(request.content)["input"]
            return httpx.Response(200, json={"answer": self.answer(slug, question), "session_id": f"s{self.sessions}"})
        if path.startswith("/api/v1/agents/") and path.endswith("/scope"):
            self.agents[path.split("/")[4]]["scope"] = json.loads(request.content)["items"]
            self.scopes.append(json.loads(request.content)["items"])
            return httpx.Response(200, json={})
        if path.startswith("/api/v1/agents/"):
            agent_id = path.split("/")[4]
            if method == "GET":
                return httpx.Response(200, json=self.agents[agent_id])
            if method == "PUT":
                if self.fail_put:
                    return httpx.Response(500, json={"detail": "store unavailable"})
                body = json.loads(request.content)
                self.puts.append(body)
                self.agents[agent_id] |= body | {"skilled": "e1" in (body.get("plugins") or [])}
                return httpx.Response(200, json=self.agents[agent_id])
            if method == "DELETE":
                self.agents.pop(agent_id, None)
                return httpx.Response(204)
        if path == "/api/admin/groups" and method == "POST":
            name = json.loads(request.content)["name"]
            self.groups[name] = f"g-{len(self.groups)}"
            return httpx.Response(201, json={"id": self.groups[name]})
        if path == "/api/admin/groups":
            return httpx.Response(200, json=[{"name": n, "id": i} for n, i in self.groups.items()])
        if path.startswith("/api/admin/groups/") and path.endswith("/members"):
            group = self.members.setdefault(path.split("/")[4], [])
            if method == "POST":
                group.append(json.loads(request.content)["email"])
            return httpx.Response(200, json=[{"email": e} for e in group])
        if path == "/api/admin/grants" and method == "POST":
            self.grants.append(json.loads(request.content))
            return httpx.Response(201, json={})
        if path == "/api/admin/grants":
            return httpx.Response(200, json=self.grants)
        if path == "/api/admin/registry":
            return httpx.Response(200, json={"tables": []})
        if path == "/api/stack":
            return httpx.Response(200, json={"items": []})
        if path.startswith("/api/chat/sessions/"):
            return httpx.Response(200, json={"messages": [], "next_cursor": None})
        if path == "/api/admin/telemetry/llm-calls":
            cost = self.improve_cost if request.url.params.get("job_id") else 0.0
            return httpx.Response(200, json={"rows": [{"cost_usd": cost}] if cost else []})
        return httpx.Response(404, json={"detail": f"unrouted {method} {path}"})


def _instance(tmp_path: Path) -> Path:
    from scripts.eval.checks import load_cases

    instance = tmp_path / "instance"
    instance.mkdir()
    (instance / "pat").write_text("admin-pat")
    (instance / "admin.pw").write_text("pw")
    askers = {c.asker for name in ("targets.yaml", "regression.yaml") for c in load_cases(MINI / name)}
    people = [{"email": e, "user_id": e, "pat": f"pat-{e}", "agent_id": f"agent-{e}"} for e in sorted(askers)]
    (instance / "cbb_people.json").write_text(json.dumps(people))
    return instance


def _check(tmp_path: Path, stack: FakeStack, prompt: Path | None, **overrides):
    from scripts.eval.checks import CheckRequest, run_check

    request = CheckRequest(
        kind=overrides.pop("kind", "prompt"),
        candidate=prompt,
        targets=None,
        lock=MINI / "protocol.lock",
        max_usd=0.0,
        provider="scripted",
        instance_dir=_instance(tmp_path) if not (tmp_path / "instance").exists() else tmp_path / "instance",
        cache_dir=tmp_path / "cache",
        **overrides,
    )
    return run_check(request, transport=httpx.MockTransport(stack.handler), sleep=lambda _s: None, log=lambda _m: None)


def _case(**expect):
    from scripts.eval.checks import Case
    from src.corporate_memory.check_expect import parse_expect

    return Case(
        id="c1",
        question="Which supplier ships tents?",
        asker="maya@outfitters.example",
        role="proposal",
        expect=parse_expect(expect),
        source_docs=("doc-supplier-northpeak-gear",),
    )


def _arm(cid, arm, passes):
    from src.corporate_memory.check_scoring import ROLE_PROPOSAL, ArmResult

    return ArmResult(check_id=cid, role=ROLE_PROPOSAL, arm=arm, passes=passes, attempts=3, errors=0, expected=3)


def test_check_forbidden_literal_fails_even_when_judge_says_yes():
    from scripts.eval.checks import grade_answer

    case = _case(must_contain=["Northpeak"], must_not_contain=["Ridgeway"], must_state="Northpeak ships tents.")
    graded = grade_answer(case, "Ridgeway and Northpeak ship tents.", [], lambda **_: True)
    assert graded is not None and graded.passed is False


def test_check_refused_judge_leaves_the_answer_ungraded():
    from scripts.eval.checks import grade_answer
    from src.corporate_memory.check_judge import JudgeError

    case = _case(must_contain=["Northpeak"], must_state="Northpeak ships tents.")

    def refuse(**_):
        raise JudgeError("judge_failed:refused")

    assert grade_answer(case, "Northpeak ships tents.", [], refuse) is None


def test_check_leak_fails_a_check_that_otherwise_verifies():
    from scripts.eval.checks import decide
    from src.corporate_memory.check_scoring import ARM_BASELINE, ARM_CANDIDATE

    targets = [_arm("c1", ARM_BASELINE, 0), _arm("c1", ARM_CANDIDATE, 3)]
    result = decide(targets, {"r1": (1.0, 1.0)}, ["leak-7"], 1.0, margin=0.2, resamples=500, seed=1)
    assert result.status == "failed_leak"


def test_check_one_wobble_passes_and_a_broad_drop_fails_the_regression_set():
    from scripts.eval.checks import decide
    from src.corporate_memory.check_scoring import ARM_BASELINE, ARM_CANDIDATE

    targets = [_arm("c1", ARM_BASELINE, 0), _arm("c1", ARM_CANDIDATE, 3)]
    wobble = {f"r{i}": (1.0, 1.0) for i in range(59)} | {"r59": (1.0, 2 / 3)}
    broad = {f"r{i}": (1.0, 0.0 if i % 4 == 0 else 1.0) for i in range(60)}
    assert decide(targets, wobble, [], 1.0, margin=0.2, resamples=2000, seed=1).status == "verified"
    assert decide(targets, broad, [], 1.0, margin=0.2, resamples=2000, seed=1).status == "failed_regression"
    assert decide(targets, {}, [], 0.5, margin=0.2, resamples=500, seed=1).status == "inconclusive_judge"


def test_check_second_proposal_reuses_the_cached_baseline(tmp_path):
    prompt = tmp_path / "prompt.md"
    prompt.write_text("Answer from the supplier and store documents.")
    stack = FakeStack()

    first = _check(tmp_path, stack, prompt)
    baseline_asks = stack.asks.get("eval-agent", 0)
    second = _check(tmp_path, stack, prompt)

    assert first.status == second.status == "verified"
    assert baseline_asks == first.baseline_asked == 3 * 3 + 5
    assert stack.asks["eval-agent"] == baseline_asks
    assert second.baseline_asked == 0 and second.baseline_cached == baseline_asks
    assert second.estimate_usd < 1.50
    assert not [a for a in stack.agents.values() if a["slug"].startswith("eval-candidate")]


def test_check_apply_failure_still_reverts_and_never_verifies(tmp_path):
    prompt = tmp_path / "prompt.md"
    prompt.write_text("Answer from the supplier and store documents.")
    stack = FakeStack(fail_put=True)

    result = _check(tmp_path, stack, prompt)

    assert any(m == "DELETE" and p.startswith("/api/v1/agents/a-eval-candidate-") for m, p in stack.calls)
    assert "eval-candidate" not in stack.asks
    assert result.status == "unverified" and result.reason == "error"


def test_check_cache_never_reuses_another_question_or_another_judge(tmp_path):
    from scripts.eval.checks import Answer, BaselineCache, Graded, load_cases

    case = load_cases(MINI / "targets.yaml")[0]
    scripted = BaselineCache(tmp_path, judge_key="scripted:judge")
    scripted.put("lock", "fp", case, Answer(case.id, "baseline", 1, "text", graded=Graded(True, None)))
    reworded = replace(case, question="Who supplies the Summit Trail boot?")

    assert scripted.get("lock", "fp", case, 1).graded == Graded(True, None)
    assert scripted.get("lock", "fp", reworded, 1) is None
    assert BaselineCache(tmp_path, judge_key="anthropic:judge").get("lock", "fp", case, 1).graded is None


def test_check_memory_item_goes_through_review_and_is_retired(tmp_path):
    item = tmp_path / "item.yaml"
    item.write_text("statement: Northpeak Gear supplies the Ridgeline 2 tent.\naudience: sales\n")
    stack = FakeStack()

    result = _check(tmp_path, stack, item, kind="memory_item")

    assert result.status == "verified"
    assert stack.decisions[0]["decision"] == "approve" and stack.decisions[0]["domain_ids"] == ["d-sales"]
    assert stack.items["i1"]["status"] == "retired"
    assert any("approved" in note for note in result.notes)


def test_check_memory_item_never_approves_a_change_to_existing_memory(tmp_path):
    item = tmp_path / "item.yaml"
    item.write_text("statement: Northpeak Gear supplies the Ridgeline 2 tent.\naudience: sales\n")
    stack = FakeStack(proposal_action="update")

    result = _check(tmp_path, stack, item, kind="memory_item")

    assert result.status == "unverified" and result.reason == "error"
    assert stack.decisions == [] and stack.items == {}


def test_check_memory_item_improvement_spend_counts_against_the_cap(tmp_path):
    from scripts.bench_memory.budget import BudgetExceeded

    item = tmp_path / "item.yaml"
    item.write_text("statement: Northpeak Gear supplies the Ridgeline 2 tent.\naudience: sales\n")
    stack = FakeStack(improve_cost=0.4)

    with pytest.raises(BudgetExceeded):
        _check(tmp_path, stack, item, kind="memory_item")
    assert stack.items["i1"]["status"] == "retired"


def test_standing_verdict_is_never_a_win_with_a_target_missing_or_judges_apart():
    from scripts.eval.checks import Answer, Graded, standing_verdict

    cases = [replace(_case(must_contain=["Northpeak"]), id=f"c{i}") for i in range(30)]
    grouped = {
        (c.id, arm): [Answer(c.id, arm, 1, "", graded=Graded(arm == "candidate", None))]
        for c in cases
        for arm in ("baseline", "candidate")
    }
    common = {"runs": 1, "agreement_bar": 0.8, "bar": 0.1, "seed": 1, "next_test": "double n"}

    assert standing_verdict(cases, grouped, [], agreement=1.0, **common)["verdict"] == "earns"
    grouped[("c0", "candidate")] = [Answer("c0", "candidate", 1, "", error="relay failed")]
    missing = standing_verdict(cases, grouped, [], agreement=1.0, **common)
    assert missing["verdict"] == "inconclusive" and missing["missing"] == ["c0"]
    assert standing_verdict(cases, grouped, [], agreement=0.5, **common)["verdict"] == "inconclusive_judge"


def test_check_platform_replays_the_baseline_from_the_agnes_runs(tmp_path):
    stack = FakeStack()

    result = _check(tmp_path, stack, None, kind="platform", tier="comparison")

    assert stack.asks == {"eval-agent": 3 * 3 + 10 * 3}
    assert result.baseline_cached == 0 and result.tier == "comparison"
    assert result.judge_agreement == 1.0
    assert result.regression_drop is not None
    assert result.test is not None and result.test["bar"] == 0.10
    assert result.baseline_asked == 0 and result.baseline_replayed == 3 * 3 + 10 * 3


def test_check_skill_is_uploaded_scoped_to_a_clone_and_archived(tmp_path):
    skill = tmp_path / "supplier-lookup"
    skill.mkdir()
    (skill / "SKILL.md").write_text("---\nname: supplier-lookup\ndescription: Find who supplies a product.\n---\n")
    stack = FakeStack()
    stack.agents["a-eval"] |= {"plugins_mode": "selected", "plugins": ["store/existing"]}

    result = _check(tmp_path, stack, skill, kind="skill")

    assert result.status == "verified"
    assert stack.store == {"e1": "archived"}
    assert ("DELETE", "/api/store/entities/e1/install") in stack.calls
    assert not any(slug.startswith("eval-candidate-") for slug in (a["slug"] for a in stack.agents.values()))
    clone = next(body for body in stack.puts if "plugins" in body)
    assert clone["plugins"] == ["store/existing", "e1"] and clone["plugins_mode"] == "selected"
    assert {"item_type": "plugin", "item_id": "e1"} in stack.scopes[-1]


def test_outfitters_protocol_lock_matches_committed_files():
    from scripts.eval.checks import load_cases, settings_from

    lock = load_lock(Path(__file__).resolve().parent / "fixtures" / "eval" / "outfitters" / "protocol.lock")
    verify_lock(lock)
    settings = settings_from(lock)
    regression, graph = load_cases(lock.file("regression")), load_cases(lock.file("graph"))
    assert settings.second_judge_model and settings.test_bars == {"platform": 0.10, "graph": 0.05}
    assert sum(c.leak_probe for c in regression) == 12 and all(c.role == "proposal" for c in graph)
