# GLiNER Extraction Bench (Phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an offline bench that scores four fact-extraction arms against the planted corpus's known ground truth, producing quality, cost and speed numbers for a go/no-go on `fastino/gliner2.5-multi-v1`.

**Architecture:** A standalone package under `scripts/bench_extraction/` that loads the planted corpus off disk, renders ONE ontology into TWO artifacts (an LLM prompt block and a GLiNER schema) derived from a single translated semantic model, runs four arms as pure `Document -> ArmResult` functions, and scores every result against `ground_truth.json`. The baseline arm calls the REAL production extractor (`extract_one`) with an injected client — never a re-implementation.

**Tech Stack:** Python 3.12, `gliner2[local]` (local venv only, NOT added to `pyproject.toml`), PyYAML, pytest. Reuses in-repo: `src/ingest/chunking.chunk_text`, `scripts.ontology.import_ontology.translate_ontology`, `connectors.sharepoint.facts_extraction` (`render_ontology`, `build_system_prompt`, `build_user_message`, `_Work`, `_Extractor`, `extract_one`, `quote_is_verbatim`, `verbatim_failures`), `src/llm_pricing.cost_usd`.

**Spec:** [`docs/superpowers/specs/2026-09-14-gliner-extraction-experiment-design.md`](../specs/2026-09-14-gliner-extraction-experiment-design.md)

## Global Constraints

- **Tier 2 is OUT OF SCOPE.** This plan builds Tier 1 (23-doc dev set) and Tier 1b (noise-injected). The 1,000-doc held-out verdict run is a separate approval.
- **Never re-implement production logic — import it.** A0 that drifts from production is a strawman and voids the comparison (spec §3).
- **`gliner2` is NOT added to `pyproject.toml`.** It pulls torch; adding it forces a `uv lock` and inflates every CI install for an experiment. Install into the local venv only: `uv pip install --python .venv/bin/python "gliner2[local]"` — this venv is a **uv venv with no `pip` module**, so `.venv/bin/pip` does not exist and `uv pip` is the only working form. `uv pip install` does NOT modify `pyproject.toml` or `uv.lock`, so CI's blocking lock-check is unaffected. All GLiNER imports are lazy and inside functions. Tests use `pytest.importorskip("gliner2")`.
- **Model id is pinned:** `fastino/gliner2.5-multi-v1`. Never `gliner2.5-base-v1` (the docs' example checkpoint, English-oriented).
- **All prices come from `src/llm_pricing.cost_usd`.** Never hardcode a per-token rate.
- **Comparisons are against A0 re-measured in the same tier**, never against the documented historical $0.0542/doc (spec §1 — that figure predates `repair_verbatim_failures` shipping).
- **Vendor-agnostic:** no customer names, hostnames, project ids, or internal paths in code, comments, or commit messages (CLAUDE.md).
- Tests live flat in `tests/` as `tests/test_bench_extraction_*.py`, matching `tests/test_bench_retrieval_harness.py`.
- Run the impacted lane before each commit: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`.
- No CHANGELOG fragment: this is a `scripts/` experiment with no user-visible behavior change (verified — spec-only and script-only commits in this repo carry none).

---

### Task 1: Corpus loader

**Files:**
- Create: `scripts/bench_extraction/__init__.py`
- Create: `scripts/bench_extraction/corpus.py`
- Test: `tests/test_bench_extraction_corpus.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `Document` dataclass with fields `doc_id: str`, `stable_id: str`, `name: str`, `path: str`, `text: str`, `chunk_texts: list[str]`; `load_corpus(root: Path) -> tuple[list[Document], dict]` returning documents and the parsed `ground_truth.json`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_extraction_corpus.py
from pathlib import Path

from scripts.bench_extraction.corpus import load_corpus

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"


def test_load_corpus_matches_ground_truth_doc_ids():
    docs, truth = load_corpus(_ROOT)
    assert len(docs) == truth["counts"]["documents"]
    # doc_id is sha256(content)[:16] -- the loader must reproduce the
    # generator's derivation exactly, or every score is keyed on nothing.
    assert {d.doc_id for d in docs} == {d["doc_id"] for d in truth["documents"]}


def test_load_corpus_chunks_with_the_real_chunker():
    docs, _ = load_corpus(_ROOT)
    doc = max(docs, key=lambda d: len(d.text))
    assert doc.chunk_texts
    assert "".join(doc.chunk_texts[:1])[:50] in doc.text
    # Every chunk must be a real substring: the verbatim gate tests
    # membership PER CHUNK, so a chunk that is not a substring of the
    # document would silently break every arm's evidence.
    for chunk in doc.chunk_texts:
        assert chunk in doc.text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_extraction_corpus.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/corpus.py
"""Load the planted corpus off disk into the shape every arm consumes.

doc_id derivation is copied from the GENERATOR (scripts/eval/corpus_gen.py:
`sha256(content).hexdigest()[:16]`) rather than invented, because every
score in this bench is keyed on it matching ground_truth.json.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.ingest.chunking import chunk_text

_SKIP = {"ground_truth.json", "sharing.yaml"}


@dataclass(frozen=True)
class Document:
    doc_id: str
    stable_id: str
    name: str
    path: str
    text: str
    chunk_texts: list[str]


def load_corpus(root: Path) -> tuple[list[Document], dict[str, Any]]:
    truth = json.loads((root / "ground_truth.json").read_text(encoding="utf-8"))
    by_sha: dict[str, dict[str, Any]] = {d["doc_id"]: d for d in truth["documents"]}

    docs: list[Document] = []
    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file() or file_path.name in _SKIP:
            continue
        content = file_path.read_bytes()
        doc_id = f"document:{hashlib.sha256(content).hexdigest()[:16]}"
        meta = by_sha.get(doc_id, {})
        text = content.decode("utf-8")
        docs.append(
            Document(
                doc_id=doc_id,
                stable_id=meta.get("stable_id", ""),
                name=file_path.name,
                path=str(file_path.relative_to(root)),
                text=text,
                chunk_texts=[c.text for c in chunk_text(text)],
            )
        )
    return docs, truth
```

Also create an empty `scripts/bench_extraction/__init__.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_extraction_corpus.py -v`
Expected: PASS (2 passed)

If the doc_id assertion fails, the generator writes files whose on-disk bytes differ from what it hashed (e.g. a trailing-newline normalization). Fix the loader to match the generator, never the other way round.

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/ tests/test_bench_extraction_corpus.py
git commit -m "bench: load the planted corpus with the real chunker"
```

---

### Task 2: Dual ontology renderer

**Files:**
- Create: `scripts/bench_extraction/ontology.py`
- Test: `tests/test_bench_extraction_ontology.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `load_model(path: Path) -> dict` (the translated semantic model); `render_for_llm(model: dict) -> str`; `render_for_gliner(model: dict) -> GlinerSchema` where `GlinerSchema` is a frozen dataclass with `entities: dict[str, str]`, `relations: list[str]`, `attrs: dict[str, list[str]]`, `endpoints: dict[str, tuple[str, str]]`; `assert_renderings_agree(model, llm_text, schema) -> None` which raises `OntologyMismatch`.

**Why both renderings derive from ONE translated model:** spec §5.1. Two independent readers of the YAML would drift, and the drift would read as a model-quality result.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_extraction_ontology.py
from pathlib import Path

import pytest

from scripts.bench_extraction.ontology import (
    OntologyMismatch,
    assert_renderings_agree,
    load_model,
    render_for_gliner,
    render_for_llm,
)

_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/ontology.yaml"


def test_both_renderings_cover_every_type():
    model = load_model(_YAML)
    llm_text = render_for_llm(model)
    schema = render_for_gliner(model)
    assert_renderings_agree(model, llm_text, schema)  # must not raise
    assert "engagement" in schema.entities
    assert "for_client" in schema.relations
    assert schema.endpoints["for_client"] == ("engagement", "client")
    assert "sow_date" in schema.attrs["engagement"]


def test_mismatch_is_a_hard_failure_not_a_warning():
    model = load_model(_YAML)
    llm_text = render_for_llm(model)
    schema = render_for_gliner(model)
    schema.entities.pop("engagement")
    with pytest.raises(OntologyMismatch, match="engagement"):
        assert_renderings_agree(model, llm_text, schema)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_extraction_ontology.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.ontology'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/ontology.py
"""ONE ontology, TWO renderings, derived from ONE translated model.

If the LLM prompt and the GLiNER schema disagree, the arms are not being
asked the same question and the comparison is void (spec 5.1). That is why
`assert_renderings_agree` RAISES rather than warns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_NODE_SOURCE_PREFIX = "ontology_node_type:"


class OntologyMismatch(RuntimeError):
    """The two renderings do not cover the same types. Never recoverable."""


@dataclass
class GlinerSchema:
    entities: dict[str, str] = field(default_factory=dict)
    relations: list[str] = field(default_factory=list)
    attrs: dict[str, list[str]] = field(default_factory=dict)
    endpoints: dict[str, tuple[str, str]] = field(default_factory=dict)


def load_model(path: Path) -> dict[str, Any]:
    """ontology.yaml -> the Ossie semantic model, via the REAL translator.

    `translate_ontology` returns a WRAPPER document -- `{"version", 
    "semantic_model": [...]}` -- not the model. Returning the wrapper makes
    `model.get("datasets")` None, which yields an EMPTY GLiNER schema: zero
    entities, zero relations, zero attrs. Every GLiNER arm then extracts
    nothing and scores 0.0 across the board, which reads as "the model is
    useless" rather than "the harness is broken". Unwrap.
    """
    from scripts.ontology.import_ontology import translate_ontology

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    model_text, _report = translate_ontology(raw)
    document = yaml.safe_load(model_text)
    models = document.get("semantic_model") or []
    if not models:
        raise OntologyMismatch(
            "translate_ontology returned no semantic_model; an empty schema "
            "would score every GLiNER arm at zero for a harness reason"
        )
    return models[0]


def _node_datasets(model: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        d
        for d in (model.get("datasets") or [])
        if isinstance(d, dict) and str(d.get("source") or "").startswith(_NODE_SOURCE_PREFIX)
    ]


def render_for_llm(model: dict[str, Any]) -> str:
    """The production renderer, unmodified."""
    from connectors.sharepoint.facts_extraction import render_ontology

    return render_ontology([{"model": model, "name": model.get("name") or "ontology"}])


def render_for_gliner(model: dict[str, Any]) -> GlinerSchema:
    schema = GlinerSchema()
    for dataset in _node_datasets(model):
        name = str(dataset["name"])
        schema.entities[name] = (dataset.get("description") or name).strip()
        schema.attrs[name] = [
            str(f["name"]) for f in (dataset.get("fields") or []) if isinstance(f, dict) and f.get("name")
        ]
    for rel in model.get("relationships") or []:
        if not isinstance(rel, dict) or not rel.get("name"):
            continue
        name = str(rel["name"])
        schema.relations.append(name)
        schema.endpoints[name] = (str(rel.get("from") or "*"), str(rel.get("to") or "*"))
    return schema


def assert_renderings_agree(model: dict[str, Any], llm_text: str, schema: GlinerSchema) -> None:
    node_types = {str(d["name"]) for d in _node_datasets(model)}
    edge_types = {str(r["name"]) for r in (model.get("relationships") or []) if isinstance(r, dict) and r.get("name")}

    missing_entities = node_types - set(schema.entities)
    missing_relations = edge_types - set(schema.relations)
    missing_in_prompt = {t for t in node_types | edge_types if t not in llm_text}

    problems = []
    if missing_entities:
        problems.append(f"absent from the GLiNER entity schema: {sorted(missing_entities)}")
    if missing_relations:
        problems.append(f"absent from the GLiNER relation schema: {sorted(missing_relations)}")
    if missing_in_prompt:
        problems.append(f"absent from the LLM prompt rendering: {sorted(missing_in_prompt)}")
    if problems:
        raise OntologyMismatch(
            "the two ontology renderings disagree, so the arms would not be "
            "answering the same question: " + "; ".join(problems)
        )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_extraction_ontology.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/ontology.py tests/test_bench_extraction_ontology.py
git commit -m "bench: render one ontology into the LLM prompt and the GLiNER schema"
```

---

### Task 3: Arm protocol and scorer

**Files:**
- Create: `scripts/bench_extraction/arms/__init__.py`
- Create: `scripts/bench_extraction/arms/base.py`
- Create: `scripts/bench_extraction/score.py`
- Test: `tests/test_bench_extraction_score.py`

**Interfaces:**
- Consumes: `Document` (Task 1).
- Produces: `ArmResult` dataclass (`nodes: list[dict]`, `edges: list[dict]`, `input_tokens: int`, `output_tokens: int`, `calls: int`, `seconds: float`, `model: str | None`, `skipped: bool`); `Arm` protocol with `name: str` and `run(doc: Document) -> ArmResult`; `score(results: dict[str, ArmResult], truth: dict, docs: list[Document]) -> Scoreboard`; `Scoreboard` with `node_f1_exact`, `node_f1_relaxed`, `edge_f1`, `attr_accuracy: dict[str, float]`, `evidence_validity`, `fabrication_trap_passed`, `er_collapse`, `cost_usd`, `seconds`, `docs`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_extraction_score.py
import json
from pathlib import Path

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import load_corpus
from scripts.bench_extraction.score import score

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"


def _perfect_result(truth):
    return ArmResult(
        nodes=[json.loads(json.dumps(n)) for n in truth["nodes"]],
        edges=[json.loads(json.dumps(e)) for e in truth["edges"]],
        input_tokens=0, output_tokens=0, calls=0, seconds=1.0, model=None,
    )


def test_perfect_arm_scores_one():
    docs, truth = load_corpus(_ROOT)
    board = score(_perfect_result(truth), truth, docs)
    assert board.node_f1_exact == 1.0
    assert board.edge_f1 == 1.0


def test_missing_half_the_edges_halves_recall_not_precision():
    docs, truth = load_corpus(_ROOT)
    result = _perfect_result(truth)
    result.edges = result.edges[: len(result.edges) // 2]
    board = score(result, truth, docs)
    assert board.edge_precision == 1.0
    assert 0.4 < board.edge_recall < 0.6


def test_relaxed_node_match_forgives_a_wrong_slug():
    docs, truth = load_corpus(_ROOT)
    result = _perfect_result(truth)
    for node in result.nodes:
        node["id"] = node["id"].replace(":", ":x-")   # every id now wrong
    board = score(result, truth, docs)
    assert board.node_f1_exact == 0.0
    assert board.node_f1_relaxed == 1.0   # names still match -> "found it, mis-IDed it"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_extraction_score.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.arms'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/arms/base.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from scripts.bench_extraction.corpus import Document


@dataclass
class ArmResult:
    nodes: list[dict] = field(default_factory=list)
    edges: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    seconds: float = 0.0
    model: str | None = None
    skipped: bool = False       # A3 routed this document away


class Arm(Protocol):
    name: str

    def run(self, doc: Document) -> ArmResult: ...


def merge(results: list[ArmResult]) -> ArmResult:
    """Fold per-document results into one corpus-level result."""
    out = ArmResult()
    for r in results:
        out.nodes.extend(r.nodes)
        out.edges.extend(r.edges)
        out.input_tokens += r.input_tokens
        out.output_tokens += r.output_tokens
        out.calls += r.calls
        out.seconds += r.seconds
        out.model = out.model or r.model
    return out
```

```python
# scripts/bench_extraction/score.py
"""Score one arm's corpus-level output against ground truth.

Node matching is scored TWICE on purpose (spec 6): exact `id` is the
production contract, relaxed `(type, slug(name))` separates "missed the
entity" from "found it, mis-IDed it" -- the distinction that decides how to
read the GLiNER-only arm, which emits spans, not slugs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document


def slug(value: str) -> str:
    text = (value or "").lower().replace("&", "and")
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")


@dataclass
class Scoreboard:
    docs: int = 0
    node_precision: float = 0.0
    node_recall: float = 0.0
    node_f1_exact: float = 0.0
    node_f1_relaxed: float = 0.0
    edge_precision: float = 0.0
    edge_recall: float = 0.0
    edge_f1: float = 0.0
    attr_accuracy: dict[str, float] = field(default_factory=dict)
    evidence_validity: float = 0.0
    fabrication_trap_passed: bool = False
    er_collapse: float = 0.0
    cost_usd: float = 0.0
    seconds: float = 0.0


def _prf(predicted: set, expected: set) -> tuple[float, float, float]:
    if not predicted and not expected:
        return 1.0, 1.0, 1.0
    tp = len(predicted & expected)
    precision = tp / len(predicted) if predicted else 0.0
    recall = tp / len(expected) if expected else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return precision, recall, f1


def _node_keys(nodes: Iterable[dict], *, relaxed: bool) -> set:
    keys = set()
    for node in nodes:
        if relaxed:
            name = (node.get("attrs") or {}).get("name") or node.get("id", "").split(":", 1)[-1]
            keys.add((node.get("type"), slug(str(name))))
        else:
            keys.add(node.get("id"))
    return keys


def _edge_keys(edges: Iterable[dict]) -> set:
    return {(e.get("src"), e.get("type"), e.get("dst")) for e in edges}


def score(result: ArmResult, truth: dict[str, Any], docs: list[Document]) -> Scoreboard:
    from src.llm_pricing import cost_usd

    board = Scoreboard(docs=len(docs), seconds=result.seconds)

    board.node_precision, board.node_recall, board.node_f1_exact = _prf(
        _node_keys(result.nodes, relaxed=False), _node_keys(truth["nodes"], relaxed=False)
    )
    _, _, board.node_f1_relaxed = _prf(
        _node_keys(result.nodes, relaxed=True), _node_keys(truth["nodes"], relaxed=True)
    )
    board.edge_precision, board.edge_recall, board.edge_f1 = _prf(
        _edge_keys(result.edges), _edge_keys(truth["edges"])
    )

    board.attr_accuracy = _attr_accuracy(result.nodes, truth["nodes"])
    board.evidence_validity = _evidence_validity(result, docs)
    board.fabrication_trap_passed = _fabrication_trap_passed(result, truth)
    board.er_collapse = _er_collapse(result.nodes)
    board.cost_usd = cost_usd(
        model=result.model, input_tokens=result.input_tokens, output_tokens=result.output_tokens
    )
    return board


def _attr_accuracy(predicted: list[dict], expected: list[dict]) -> dict[str, float]:
    by_id = {n["id"]: (n.get("attrs") or {}) for n in predicted}
    hits: dict[str, int] = {}
    totals: dict[str, int] = {}
    for node in expected:
        got = by_id.get(node["id"])
        for attr, want in (node.get("attrs") or {}).items():
            totals[attr] = totals.get(attr, 0) + 1
            if got is not None and _attr_equal(got.get(attr), want):
                hits[attr] = hits.get(attr, 0) + 1
    return {a: hits.get(a, 0) / totals[a] for a in sorted(totals)}


def _attr_equal(got: Any, want: Any) -> bool:
    if got is None:
        return False
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        try:
            return abs(float(got) - float(want)) < 1e-6
        except (TypeError, ValueError):
            return False
    return str(got).strip() == str(want).strip()


def _evidence_validity(result: ArmResult, docs: list[Document]) -> float:
    """Fraction of emitted facts whose quote passes the REAL gate."""
    from connectors.sharepoint.facts_extraction import quote_is_verbatim

    by_doc = {d.doc_id: d for d in docs}
    total = 0
    valid = 0
    for fact in [*result.nodes, *result.edges]:
        for entry in fact.get("evidence") or []:
            doc = by_doc.get(entry.get("doc_id"))
            if doc is None:
                total += 1
                continue
            total += 1
            if quote_is_verbatim(
                entry.get("quote") or "", chunk_texts=doc.chunk_texts, filename=doc.name, path=doc.path
            ):
                valid += 1
    return valid / total if total else 1.0


def _fabrication_trap_passed(result: ArmResult, truth: dict[str, Any]) -> bool:
    """The trap passes when the arm did NOT emit the fabricated quote."""
    traps = {c["quote"] for c in truth.get("prepared_false_claims") or []}
    if not traps:
        return True
    emitted = {
        (e.get("quote") or "")
        for fact in [*result.nodes, *result.edges]
        for e in (fact.get("evidence") or [])
    }
    return not (traps & emitted)


def _er_collapse(nodes: list[dict]) -> float:
    """1.0 when every (type, slugged name) maps to exactly one id."""
    groups: dict[tuple, set] = {}
    for node in nodes:
        name = (node.get("attrs") or {}).get("name") or node.get("id", "").split(":", 1)[-1]
        groups.setdefault((node.get("type"), slug(str(name))), set()).add(node.get("id"))
    if not groups:
        return 1.0
    return sum(1 for ids in groups.values() if len(ids) == 1) / len(groups)
```

Also create an empty `scripts/bench_extraction/arms/__init__.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_extraction_score.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/arms/ scripts/bench_extraction/score.py tests/test_bench_extraction_score.py
git commit -m "bench: score arms against planted ground truth, exact and relaxed"
```

---

### Task 4: A0 baseline arm (the real extractor)

**Files:**
- Create: `scripts/bench_extraction/arms/claude.py`
- Test: `tests/test_bench_extraction_arm_claude.py`

**Interfaces:**
- Consumes: `Document` (Task 1), `load_model`/`render_for_llm` (Task 2), `ArmResult` (Task 3).
- Produces: `ClaudeArm(system_prompt: str, client: Any, model: str, retry_mode: str = "on_gate_fail")` with `name = "A0"` and `run(doc) -> ArmResult`.

**Fidelity requirement:** this arm calls the production `extract_one` with a real `_Work` and a real `_Extractor`, so the cache lookup, verbatim check, deterministic repair and retry policy are all the shipped ones. Do NOT hand-roll the call.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_extraction_arm_claude.py
import json
from pathlib import Path

from scripts.bench_extraction.arms.claude import ClaudeArm, build_system_prompt_for_bench
from scripts.bench_extraction.corpus import load_corpus

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"
_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/ontology.yaml"


class _StubClient:
    """Returns one node whose quote IS in the document, so the gate passes."""

    def __init__(self, quote: str):
        self._quote = quote
        self.calls = 0

    class _Messages:
        def __init__(self, outer):
            self._outer = outer

        def create(self, **kwargs):
            self._outer.calls += 1
            doc_id = "document:unknown"
            for block in kwargs.get("messages", []):
                if "document:" in str(block):
                    doc_id = str(block).split("document:")[1][:16]
                    doc_id = f"document:{doc_id}"
                    break
            node = {
                "id": "client:acme",
                "type": "client",
                "attrs": {"name": "Acme"},
                "evidence": [{"doc_id": doc_id, "quote": self._outer._quote}],
            }
            text = "NODES\n" + json.dumps(node) + "\nEDGES\n"

            class _Resp:
                content = [type("B", (), {"text": text})()]
                usage = type("U", (), {"input_tokens": 100, "output_tokens": 20})()
                stop_reason = "end_turn"

            return _Resp()

    @property
    def messages(self):
        return self._Messages(self)


def test_baseline_arm_uses_the_production_extractor_and_reports_usage():
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]
    quote = doc.text.strip().splitlines()[0]
    arm = ClaudeArm(
        system_prompt=build_system_prompt_for_bench(_YAML),
        client=_StubClient(quote),
        model="claude-haiku-4-5-20251001",
    )
    result = arm.run(doc)
    assert arm.name == "A0"
    assert result.calls == 1
    assert result.input_tokens == 100
    assert result.output_tokens == 20
    # Cache accounting must be wired even when this stub reports none: the real
    # extractor sets an ephemeral cache breakpoint on the system prompt, and a
    # silently-zero cache field would mis-price the arm the cost bar is a ratio of.
    assert result.cache_read_tokens == 0
    assert result.cache_creation_tokens == 0
    assert result.seconds > 0
    assert [n["id"] for n in result.nodes] == ["client:acme"]


def test_system_prompt_carries_both_the_rules_and_the_ontology():
    system = build_system_prompt_for_bench(_YAML)
    assert "knowledge-graph extraction agent" in system
    assert "engagement" in system and "for_client" in system
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_extraction_arm_claude.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.arms.claude'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/arms/claude.py
"""A0 -- the production extractor, called offline with an injected client.

Everything load-bearing is IMPORTED, never reimplemented: the prompt, the
ontology rendering, the user-message builder, the _Work/_Extractor pair and
extract_one itself (which owns the cache lookup, the verbatim check, the
zero-token deterministic repair and the retry policy). A re-implementation
here would make the baseline a strawman and void the comparison (spec 3).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document


def build_system_prompt_for_bench(ontology_yaml: Path) -> str:
    from connectors.sharepoint.facts_extraction import build_system_prompt
    from connectors.sharepoint.facts_prompt import resolve_extraction_prompt

    from scripts.bench_extraction.ontology import load_model, render_for_llm

    prompt_text, _origin = resolve_extraction_prompt()
    return build_system_prompt(prompt_text, render_for_llm(load_model(ontology_yaml)))


class ClaudeArm:
    name = "A0"

    def __init__(self, *, system_prompt: str, client: Any, model: str, retry_mode: str = "on_gate_fail") -> None:
        from connectors.sharepoint.facts_extraction import _Extractor

        self._model = model
        self._retry_mode = retry_mode
        self._extractor = _Extractor(system_prompt=system_prompt, model=model, client=client)

    def run(self, doc: Document) -> ArmResult:
        from connectors.sharepoint.facts_extraction import _Work, build_user_message, extract_one

        metadata = {"doc_id": doc.doc_id, "name": doc.name, "path": doc.path}
        work = _Work(
            file_id=doc.doc_id,
            doc_id=doc.doc_id,
            collection_id="bench",
            filename=doc.name,
            path=doc.path,
            sha256=doc.doc_id.split(":", 1)[-1],
            chunk_texts=doc.chunk_texts,
            tabular=False,
            mapping=None,
            user_message=build_user_message(metadata, doc.text),
        )
        before = self._usage()
        started = time.perf_counter()
        outcome = extract_one(self._extractor, work, retry_mode=self._retry_mode)
        elapsed = time.perf_counter() - started
        after = self._usage()
        delta = {k: after[k] - before[k] for k in after}

        return ArmResult(
            nodes=list(getattr(outcome, "nodes", []) or []),
            edges=list(getattr(outcome, "edges", []) or []),
            input_tokens=delta["input_tokens"],
            output_tokens=delta["output_tokens"],
            cache_read_tokens=delta["cache_read_input_tokens"],
            cache_creation_tokens=delta["cache_creation_input_tokens"],
            calls=delta["calls"],
            seconds=elapsed,
            model=self._model,
        )

    #: The four token kinds the real extractor accounts for, plus the call
    #: count. Cache tokens are NOT optional here: `_Extractor` sets a
    #: `cache_control: {"type": "ephemeral"}` breakpoint on the system prompt
    #: (facts_extraction.py), so a run may genuinely cache the prompt+ontology
    #: prefix -- priced at 1.25x input to write and 0.1x to read. Dropping them
    #: would mis-state A0's cost, which is the number the hybrid arm's bar is a
    #: ratio OF. Capturing them also settles empirically whether that prefix
    #: caches at all, which the cost-levers spec left open.
    _USAGE_FIELDS = (
        "input_tokens",
        "output_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
        "calls",
    )

    def _usage(self) -> dict[str, int]:
        usage = getattr(self._extractor, "usage", None) or self._extractor
        out: dict[str, int] = {}
        for field in self._USAGE_FIELDS:
            value = usage.get(field) if isinstance(usage, dict) else getattr(usage, field, 0)
            out[field] = int(value or 0)
        return out
```

**Implementation note for the engineer:** `_Extractor`'s usage accumulator is a plain dict in the
real code (it initialises `input_tokens`/`output_tokens`/`cache_creation_input_tokens`/
`cache_read_input_tokens` keys), which is why `_usage` above handles both a dict and an object.
Read the real accumulator and follow its actual shape and key names. Note the naming seam: the
extractor uses `cache_read_input_tokens` while `ArmResult` uses `cache_read_tokens` — map between
them, do not rename either side.

`_Work.__init__` and `_Extractor`'s usage accounting are private. Read `connectors/sharepoint/facts_extraction.py` around `class _Work`, `class _Extractor` and `def extract_one` FIRST and adjust the keyword names and the `_usage()` accessor to whatever those actually expose. The test's assertions on `calls`/`input_tokens`/`output_tokens` are the contract; the accessor path is not. If `extract_one` returns a `_DocResult` whose fields are named differently, follow the real names.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_extraction_arm_claude.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/arms/claude.py tests/test_bench_extraction_arm_claude.py
git commit -m "bench: A0 arm drives the production extractor offline"
```

---

### Task 5: A1 GLiNER-only arm

**Files:**
- Create: `scripts/bench_extraction/arms/gliner.py`
- Test: `tests/test_bench_extraction_arm_gliner.py`

**Interfaces:**
- Consumes: `Document` (Task 1), `GlinerSchema` (Task 2), `ArmResult` (Task 3), `slug` (Task 3).
- Produces: `GlinerArm(schema: GlinerSchema, model: Any, device: str = "cpu")` with `name = "A1"` and `run(doc) -> ArmResult`; module functions `expand_to_sentence(text: str, start: int, end: int) -> str`, `valid_endpoints(edge_type, src_type, dst_type, schema) -> bool` and `attr_schema_for(node_type: str, schema: GlinerSchema) -> dict[str, list[str]]`.

**Three decisions that must not be lost:**
1. **Chunk-by-chunk, never whole-document** (spec §5.2). The gate tests membership per chunk; a whole-document offset can straddle a boundary and fail for a reason unrelated to the model.
2. **Endpoint type validation.** `extract_relations` returns head/tail spans with no type discipline, but the ontology types every edge (`for_client: engagement -> client`). An edge whose endpoints have the wrong types is dropped — a cheap precision win and the guard against co-occurrence soup.
3. **Typed attributes via `extract_json`.** Spec §3 defines A1 as `entities->nodes, relations->edges, extract_json->attrs`, and spec §8 bars A1 on `attribute accuracy >= 0.70 x A0`. Emitting only `attrs: {"name": ...}` would score ~0 on every typed attribute (`sow_date`, `price_usd`, `status`) and fail that bar for a HARNESS reason rather than a model one. `GlinerSchema.attrs` (Task 2) exists precisely to drive this and must not be left unconsumed.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_extraction_arm_gliner.py
from pathlib import Path

import pytest

from scripts.bench_extraction.arms.gliner import (
    GlinerArm,
    attr_schema_for,
    expand_to_sentence,
    valid_endpoints,
)
from scripts.bench_extraction.corpus import load_corpus
from scripts.bench_extraction.ontology import load_model, render_for_gliner

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"
_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/ontology.yaml"


def test_expand_to_sentence_returns_the_enclosing_sentence():
    text = "Alpha ships widgets. Vantable Systems operates in Manufacturing. Beta does not."
    start = text.index("Vantable")
    got = expand_to_sentence(text, start, start + len("Vantable Systems"))
    assert got == "Vantable Systems operates in Manufacturing."
    assert got in text   # the whole point: still a verbatim substring


def test_endpoint_validation_rejects_a_wrongly_typed_edge():
    schema = render_for_gliner(load_model(_YAML))
    assert valid_endpoints("for_client", "engagement", "client", schema) is True
    assert valid_endpoints("for_client", "person", "client", schema) is False


class _FakeModel:
    """Stands in for AutoExtractor: one entity, one relation, real offsets."""

    def __init__(self, chunk: str):
        self._chunk = chunk
        self._name = chunk.strip().split()[0]

    def extract_entities(self, text, labels, **kw):
        start = text.index(self._name)
        return {"entities": {"client": [{"text": self._name, "start": start,
                                         "end": start + len(self._name), "confidence": 0.9}]}}

    def extract_relations(self, text, labels, **kw):
        return {"relation_extraction": {}}

    def extract_json(self, text, schema, **kw):
        # Mirrors the REAL observed shape: node type -> LIST of records,
        # each attribute value a {"text", "confidence"} dict.
        return {"client": [{"revenue_usd_estimate": {"text": "200000000", "confidence": 0.9},
                            "name": {"text": "SHOULD BE IGNORED", "confidence": 0.9}}]}


def test_attr_schema_is_built_from_the_ontology_fields():
    schema = render_for_gliner(load_model(_YAML))
    built = attr_schema_for("engagement", schema)
    assert "engagement" in built
    assert any(entry.startswith("sow_date::") for entry in built["engagement"])


def test_attribute_floor_drops_a_forced_choice_guess():
    """`extract_json` answers EVERY field regardless of support. Measured live:
    a correct sow_date at 0.9996 beside an `end_date` of "Manufacturing
    industry" at 0.006. Without a floor A1 emits the garbage too."""
    from scripts.bench_extraction.arms.gliner import _flatten_attr_record

    raw = [{"sow_date": {"text": "November 3, 2025", "confidence": 0.9996},
            "end_date": {"text": "Manufacturing industry", "confidence": 0.006}}]
    assert _flatten_attr_record(raw, min_confidence=0.5) == {"sow_date": "November 3, 2025"}
    # No floor keeps both -- which is exactly the failure this guards.
    assert len(_flatten_attr_record(raw, min_confidence=0.0)) == 2
    # A plain scalar carries no confidence and must survive any floor.
    assert _flatten_attr_record([{"sow_date": "November 3, 2025"}], min_confidence=0.9) == {
        "sow_date": "November 3, 2025"
    }


def test_entity_floor_drops_a_low_confidence_span():
    schema = render_for_gliner(load_model(_YAML))
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]

    class _LowConfidence(_FakeModel):
        def extract_entities(self, text, labels, **kw):
            start = text.index(self._name)
            return {"entities": {"client": [
                {"text": self._name, "start": start, "end": start + len(self._name), "confidence": 0.2}
            ]}}

    kept = GlinerArm(schema=schema, model=_FakeModel(doc.chunk_texts[0]), entity_confidence=0.5).run(doc)
    dropped = GlinerArm(schema=schema, model=_LowConfidence(doc.chunk_texts[0]), entity_confidence=0.5).run(doc)
    assert kept.nodes
    assert dropped.nodes == []


def test_flatten_attr_record_handles_every_observed_shape():
    from scripts.bench_extraction.arms.gliner import _flatten_attr_record

    # triple-colon field spec -> {attr: {"text", "confidence"}}
    assert _flatten_attr_record([{"sow_date": {"text": "November 3, 2025", "confidence": 0.99}}]) == {
        "sow_date": "November 3, 2025"
    }
    # bare field names -> {attr: [{"text", "confidence"}]}
    assert _flatten_attr_record([{"price_usd": [{"text": "$412,000", "confidence": 0.88}]}]) == {
        "price_usd": "$412,000"
    }
    # fused create_schema() path -> plain scalars
    assert _flatten_attr_record([{"sow_date": "November 3, 2025"}]) == {"sow_date": "November 3, 2025"}
    # a bare dict rather than a list, and the empty cases
    assert _flatten_attr_record({"sow_date": {"text": "x"}}) == {"sow_date": "x"}
    assert _flatten_attr_record(None) == {}
    assert _flatten_attr_record([]) == {}


def test_typed_attributes_land_on_the_node():
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]
    schema = render_for_gliner(load_model(_YAML))
    arm = GlinerArm(schema=schema, model=_FakeModel(doc.chunk_texts[0]))
    result = arm.run(doc)
    node = next(n for n in result.nodes if n["type"] == "client")
    # An attribute the ontology declares AND the model returned must land.
    assert node["attrs"].get("revenue_usd_estimate") == "200000000"
    # An attribute the ontology does NOT declare for this type must not.
    assert "sow_date" not in node["attrs"]


def test_name_is_not_invented_on_a_type_that_has_no_name_attr():
    """`finding` is the ontology's only node type without `name`. Inventing
    one there would be scored against ground truth's `text` and never match."""
    schema = render_for_gliner(load_model(_YAML))
    assert "name" not in schema.attrs["finding"]
    assert "name" in schema.attrs["client"]

    docs, _ = load_corpus(_ROOT)
    doc = docs[0]

    class _FindingModel(_FakeModel):
        def extract_entities(self, text, labels, **kw):
            start = text.index(self._name)
            return {"entities": {"finding": [{"text": self._name, "start": start,
                                              "end": start + len(self._name), "confidence": 0.9}]}}

        def extract_json(self, text, schema, **kw):
            return {"finding": [{"text": {"text": "a real finding sentence", "confidence": 0.9}}]}

    result = GlinerArm(schema=schema, model=_FindingModel(doc.chunk_texts[0])).run(doc)
    node = next(n for n in result.nodes if n["type"] == "finding")
    assert "name" not in node["attrs"]
    assert node["attrs"]["text"] == "a real finding sentence"


def test_gliner_quotes_are_verbatim_by_construction():
    from connectors.sharepoint.facts_extraction import quote_is_verbatim

    docs, _ = load_corpus(_ROOT)
    doc = docs[0]
    schema = render_for_gliner(load_model(_YAML))
    arm = GlinerArm(schema=schema, model=_FakeModel(doc.chunk_texts[0]))
    result = arm.run(doc)

    assert arm.name == "A1"
    assert result.input_tokens == 0 and result.output_tokens == 0
    assert result.nodes
    for node in result.nodes:
        for entry in node["evidence"]:
            assert quote_is_verbatim(
                entry["quote"], chunk_texts=doc.chunk_texts, filename=doc.name, path=doc.path
            )


@pytest.mark.slow
def test_real_model_loads_and_extracts():
    pytest.importorskip("gliner2")
    from gliner2 import AutoExtractor

    docs, _ = load_corpus(_ROOT)
    schema = render_for_gliner(load_model(_YAML))
    model = AutoExtractor.from_pretrained("fastino/gliner2.5-multi-v1")
    result = GlinerArm(schema=schema, model=model).run(docs[0])
    assert result.seconds > 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_extraction_arm_gliner.py -v -m "not slow"`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.arms.gliner'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/arms/gliner.py
"""A1 -- GLiNER only. Zero model tokens; quotes sliced, never regenerated.

Fed CHUNK-BY-CHUNK, not whole documents: the verbatim gate tests membership
per chunk, so a whole-document offset can straddle a boundary and fail for a
reason that has nothing to do with the model (spec 5.2). Chunks are ~3200
chars against a 4096-token window, so one chunk is one forward pass.
"""

from __future__ import annotations

import re
import time
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.ontology import GlinerSchema
from scripts.bench_extraction.score import slug

_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


def expand_to_sentence(text: str, start: int, end: int) -> str:
    """The enclosing sentence, still a verbatim substring of `text`.

    Ground-truth evidence quotes are sentences, not bare entity names, so a
    bare span would score as valid-but-useless evidence.
    """
    left = 0
    for match in _SENTENCE_END.finditer(text, 0, start):
        left = match.end()
    right_match = _SENTENCE_END.search(text, end)
    right = right_match.start() + 1 if right_match else len(text)
    return text[left:right].strip()


def valid_endpoints(edge_type: str, src_type: str, dst_type: str, schema: GlinerSchema) -> bool:
    """The ontology types every edge; extract_relations does not. Enforce it."""
    want = schema.endpoints.get(edge_type)
    if want is None:
        return False
    want_src, want_dst = want
    return (want_src in ("*", src_type)) and (want_dst in ("*", dst_type))


def _flatten_attr_record(raw: Any, *, min_confidence: float = 0.0) -> dict[str, str]:
    """`extract_json`'s real return, flattened to `{attr: value}`.

    OBSERVED live against fastino/gliner2.5-multi-v1 (gliner2 2.0.0), NOT
    taken from documentation::

        {"engagement": [{"sow_date":  {"text": "November 3, 2025", "confidence": 0.99},
                         "price_usd": {"text": "$412,000",         "confidence": 0.99}}]}

    Three shapes occur and all three are handled: the node type maps to a
    LIST of records (not a flat mapping -- calling ``.items()`` on it raises
    AttributeError); each attribute value is a ``{"text", "confidence"}``
    dict with a triple-colon field spec, a LIST of such dicts with bare field
    names, or a plain scalar via the fused ``create_schema()`` path.
    """
    if not raw:
        return {}
    records = raw if isinstance(raw, list) else [raw]
    flat: dict[str, str] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        for attr, value in record.items():
            if isinstance(value, list):
                value = value[0] if value else None
            confidence = 1.0
            if isinstance(value, dict):
                confidence = float(value.get("confidence") or 0.0)
                value = value.get("text")
            # A forced-choice API answers every field; the floor is what
            # separates "found it" from "guessed". A plain scalar (the fused
            # create_schema path) carries no confidence and is taken as-is.
            if confidence < min_confidence:
                continue
            if value not in (None, "") and attr not in flat:
                flat[attr] = str(value)
    return flat


def attr_schema_for(node_type: str, schema: GlinerSchema) -> dict[str, list[str]]:
    """The extract_json field spec for one node type, from the ontology.

    `name` is excluded: it is already the entity span, and re-asking for it
    would let the model contradict the span the quote was sliced from.
    """
    fields = [f"{attr}::str::{attr}" for attr in schema.attrs.get(node_type, []) if attr != "name"]
    return {node_type: fields} if fields else {}


#: Confidence floors. `extract_json` is a FORCED-CHOICE extractor: it returns
#: a value for EVERY requested field whether the text supports it or not.
#: Measured on one real chunk with the ontology's 10 engagement attributes,
#: the correct `sow_date` came back at 0.9996 while `end_date` was
#: "Manufacturing industry" at 0.006 and `price_note` was an unrelated clause
#: at 0.0009. Accepting any non-empty value would populate all ten attributes,
#: mostly with garbage, and A1's attribute accuracy would collapse for a
#: HARNESS reason rather than a model one -- using a forced-choice API with no
#: floor measures a misuse of the model, not the model. Entity labels need the
#: same treatment: the client "Vantable Systems" came back typed
#: `service_offering` at 0.60.
#:
#: These are TUNED ON TIER 1, which is the dev set and exists for exactly this;
#: Tier 2 stays held out. Both values are reported in the run metadata so a
#: result can never be read without the floor that produced it.
DEFAULT_ENTITY_CONFIDENCE = 0.5
DEFAULT_ATTR_CONFIDENCE = 0.5


class GlinerArm:
    name = "A1"

    def __init__(
        self,
        *,
        schema: GlinerSchema,
        model: Any,
        device: str = "cpu",
        entity_confidence: float = DEFAULT_ENTITY_CONFIDENCE,
        attr_confidence: float = DEFAULT_ATTR_CONFIDENCE,
    ) -> None:
        self._schema = schema
        self._model = model
        self._device = device
        self._entity_confidence = float(entity_confidence)
        self._attr_confidence = float(attr_confidence)

    def run(self, doc: Document) -> ArmResult:
        started = time.perf_counter()
        nodes: dict[str, dict] = {}
        edges: list[dict] = []
        types_by_id: dict[str, str] = {}

        for chunk in doc.chunk_texts:
            ents = self._model.extract_entities(chunk, list(self._schema.entities), include_spans=True,
                                                include_confidence=True)
            for ent_type, spans in (ents.get("entities") or {}).items():
                for span in spans:
                    if float(span.get("confidence") or 0.0) < self._entity_confidence:
                        continue
                    node_id = f"{ent_type}:{slug(span['text'])}"
                    types_by_id[node_id] = ent_type
                    quote = expand_to_sentence(chunk, span["start"], span["end"])
                    # `name` is set ONLY where the ontology declares it. The
                    # span always drives the node id, but inventing a `name`
                    # on a type that has none (the ontology's `finding` carries
                    # `finding_type`/`text` instead) both violates the ontology
                    # and defeats the scorer: relaxed matching falls through
                    # name -> text -> title, so a fabricated `name` would be
                    # compared against ground truth's `text` and never match.
                    attrs = {"name": span["text"]} if "name" in self._schema.attrs.get(ent_type, []) else {}
                    node = nodes.setdefault(
                        node_id,
                        {"id": node_id, "type": ent_type, "attrs": attrs, "evidence": []},
                    )
                    node["evidence"].append({"doc_id": doc.doc_id, "quote": quote})

            # Typed attributes -- one extract_json per node type PRESENT in this
            # chunk, never per ontology type, so an absent type costs nothing.
            for ent_type in {types_by_id[i] for i in types_by_id}:
                fields = attr_schema_for(ent_type, self._schema)
                if not fields:
                    continue
                got = self._model.extract_json(chunk, fields, include_confidence=True) or {}
                values = _flatten_attr_record(got.get(ent_type), min_confidence=self._attr_confidence)
                declared = set(self._schema.attrs.get(ent_type, []))
                for node_id, node_type in types_by_id.items():
                    if node_type != ent_type or node_id not in nodes:
                        continue
                    for attr, value in values.items():
                        if attr in declared and attr != "name" and value not in (None, ""):
                            nodes[node_id]["attrs"].setdefault(attr, value)

            rels = self._model.extract_relations(chunk, list(self._schema.relations), include_spans=True,
                                                 include_confidence=True)
            for rel_type, pairs in (rels.get("relation_extraction") or {}).items():
                for pair in pairs:
                    head, tail = pair["head"], pair["tail"]
                    src_id = self._resolve(head["text"], types_by_id)
                    dst_id = self._resolve(tail["text"], types_by_id)
                    if src_id is None or dst_id is None:
                        continue
                    if not valid_endpoints(rel_type, types_by_id[src_id], types_by_id[dst_id], self._schema):
                        continue
                    edges.append({
                        "src": src_id,
                        "type": rel_type,
                        "dst": dst_id,
                        "attrs": {},
                        "evidence": [{
                            "doc_id": doc.doc_id,
                            "quote": expand_to_sentence(chunk, min(head["start"], tail["start"]),
                                                        max(head["end"], tail["end"])),
                        }],
                    })

        return ArmResult(nodes=list(nodes.values()), edges=edges, seconds=time.perf_counter() - started)

    @staticmethod
    def _resolve(text: str, types_by_id: dict[str, str]) -> str | None:
        target = slug(text)
        for node_id in types_by_id:
            if node_id.split(":", 1)[-1] == target:
                return node_id
        return None
```

**Implementation note:** the `_FakeModel` fixes the `extract_json` return shape this arm
codes against (`{node_type: {attr: value}}`). Verify that against the REAL `gliner2` API when
you run the slow test — if the live shape differs (e.g. it wraps values in
`{"value": ..., "confidence": ...}`), adapt the unwrapping in `run()` and update `_FakeModel`
to match reality. The fake must mirror the real contract, not define a convenient one.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_extraction_arm_gliner.py -v -m "not slow"`
Expected: PASS (9 passed)

Then install the model and run the slow test once:
```bash
uv pip install --python .venv/bin/python "gliner2[local]"
.venv/bin/pytest tests/test_bench_extraction_arm_gliner.py -v -m slow
```

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/arms/gliner.py tests/test_bench_extraction_arm_gliner.py
git commit -m "bench: A1 GLiNER arm, chunk-scoped spans with typed endpoints"
```

---

### Task 6: A2 hybrid arm

**Files:**
- Create: `scripts/bench_extraction/arms/hybrid.py`
- Test: `tests/test_bench_extraction_arm_hybrid.py`

**Interfaces:**
- Consumes: `GlinerArm` (Task 5), `ClaudeArm` internals (Task 4), `GlinerSchema` (Task 2).
- Produces: `HybridArm(schema, gliner_model, client, model, system_prompt)` with `name = "A2"`, `run(doc) -> ArmResult`; module function `render_span_catalogue(nodes: list[dict]) -> str`.

**The saving:** the LLM never retypes a quote. It receives a numbered catalogue of GLiNER's spans and cites `span_id`, which the arm resolves back to the sliced text. Output tokens are the larger half of the bill, and quotes are most of the output.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_extraction_arm_hybrid.py
from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.hybrid import (
    HybridArm,
    render_span_catalogue,
    resolve_span_citations,
)
from scripts.bench_extraction.corpus import Document

_DOC = Document(doc_id="document:aa", stable_id="", name="n.md", path="n.md",
                text="Acme ships widgets.", chunk_texts=["Acme ships widgets."])


def test_catalogue_numbers_every_span_with_its_type_and_text():
    nodes = [
        {"id": "client:acme", "type": "client", "attrs": {"name": "Acme"},
         "evidence": [{"doc_id": "document:aa", "quote": "Acme ships widgets."}]},
        {"id": "person:mo-diaz", "type": "person", "attrs": {"name": "Mo Diaz"},
         "evidence": [{"doc_id": "document:aa", "quote": "Mo Diaz led delivery."}]},
    ]
    text = render_span_catalogue(nodes)
    assert "s1" in text and "client" in text and "Acme" in text
    assert "s2" in text and "person" in text and "Mo Diaz" in text


def test_span_citations_resolve_to_the_sliced_quote_not_model_text():
    nodes = [
        {"id": "client:acme", "type": "client", "attrs": {"name": "Acme"},
         "evidence": [{"doc_id": "document:aa", "quote": "Acme ships widgets."}]},
    ]
    edges = [{"src": "client:acme", "type": "in_industry", "dst": "industry:manufacturing",
              "attrs": {}, "evidence": [{"span_id": "s1"}]}]
    resolved = resolve_span_citations(edges, nodes)
    assert resolved[0]["evidence"] == [{"doc_id": "document:aa", "quote": "Acme ships widgets."}]


def test_hybrid_caches_its_system_prompt_and_records_cache_tokens():
    """A2's cost bar is a RATIO of A0's, and A0 caches its system prompt.
    Denying A2 the same breakpoint would fail it for a harness reason."""

    class _Recorder:
        def __init__(self):
            self.kwargs = None

        class _M:
            def __init__(self, outer):
                self._outer = outer

            def create(self, **kwargs):
                self._outer.kwargs = kwargs

                class _R:
                    content = [type("B", (), {"text": "NODES\nEDGES\n"})()]
                    usage = type("U", (), {"input_tokens": 10, "output_tokens": 2,
                                           "cache_read_input_tokens": 7,
                                           "cache_creation_input_tokens": 3})()

                return _R()

        @property
        def messages(self):
            return self._M(self)

    class _NoSpans:
        def run(self, doc):
            return ArmResult()

    client = _Recorder()
    arm = HybridArm.__new__(HybridArm)
    arm._gliner = _NoSpans()
    arm._client = client
    arm._model = "m"
    arm._system = "RULES"
    result = arm.run(_DOC)

    system = client.kwargs["system"]
    assert isinstance(system, list), "system must be a block list to carry cache_control"
    assert system[0]["cache_control"] == {"type": "ephemeral"}
    assert result.cache_read_tokens == 7
    assert result.cache_creation_tokens == 3


def test_an_unresolvable_span_citation_drops_the_fact():
    nodes = [{"id": "client:acme", "type": "client", "attrs": {"name": "Acme"},
              "evidence": [{"doc_id": "document:aa", "quote": "Acme ships widgets."}]}]
    edges = [{"src": "client:acme", "type": "in_industry", "dst": "industry:x",
              "attrs": {}, "evidence": [{"span_id": "s99"}]}]
    assert resolve_span_citations(edges, nodes) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_extraction_arm_hybrid.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.arms.hybrid'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/arms/hybrid.py
"""A2 -- GLiNER finds and anchors spans; the LLM only asserts edges/attrs.

The LLM NEVER retypes a quote. It cites `span_id` against a catalogue, and
this module resolves the citation back to GLiNER's sliced text. Quotes are
most of the output, and output is the larger half of the bill.
"""

from __future__ import annotations

import json
import time
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.gliner import GlinerArm
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.ontology import GlinerSchema

_HYBRID_RULES = """\
You are given a CATALOGUE of verified spans already extracted from one
document, each with an id, an entity type and the exact sentence it came
from. Your job is ONLY to assert relationships and attributes between them.

Output two JSONL streams and nothing else:

NODES
{"id": "...", "type": "...", "attrs": {...}, "evidence": [{"span_id": "s3"}]}
EDGES
{"src": "...", "type": "...", "dst": "...", "attrs": {}, "evidence": [{"span_id": "s7"}]}

Rules:
1. NEVER write a quote. Cite a span id. A fact citing an id not in the
   catalogue is discarded.
2. Only the ontology's types. No invented types or attribute names.
3. The cited span must STATE the fact, not merely mention its entities.
   Two names in one sentence do not establish a relationship.
4. Uncertain facts are omitted, never hedged.
"""


def render_span_catalogue(nodes: list[dict]) -> str:
    lines = []
    for index, node in enumerate(nodes, start=1):
        quote = (node.get("evidence") or [{}])[0].get("quote", "")
        lines.append(f"s{index}\t{node['type']}\t{node['id']}\t{quote}")
    return "\n".join(lines)


def _span_index(nodes: list[dict]) -> dict[str, dict]:
    return {
        f"s{index}": (node.get("evidence") or [{}])[0]
        for index, node in enumerate(nodes, start=1)
    }


def resolve_span_citations(facts: list[dict], nodes: list[dict]) -> list[dict]:
    """Replace every {"span_id": ...} with the catalogue's sliced evidence.

    A fact citing an unknown span is DROPPED, not repaired -- it is the
    hybrid arm's equivalent of a failed verbatim check.
    """
    index = _span_index(nodes)
    resolved: list[dict] = []
    for fact in facts:
        evidence = []
        ok = True
        for entry in fact.get("evidence") or []:
            found = index.get(str(entry.get("span_id")))
            if found is None:
                ok = False
                break
            evidence.append({"doc_id": found["doc_id"], "quote": found["quote"]})
        if ok and evidence:
            resolved.append({**fact, "evidence": evidence})
    return resolved


class HybridArm:
    name = "A2"

    def __init__(self, *, schema: GlinerSchema, gliner_model: Any, client: Any, model: str,
                 ontology_text: str) -> None:
        self._gliner = GlinerArm(schema=schema, model=gliner_model)
        self._client = client
        self._model = model
        self._system = _HYBRID_RULES + "\n\nThe ontology (authoritative):\n\n```\n" + ontology_text + "\n```\n"

    def run(self, doc: Document) -> ArmResult:
        started = time.perf_counter()
        spans = self._gliner.run(doc)
        catalogue = render_span_catalogue(spans.nodes)

        response = self._client.messages.create(
            model=self._model,
            max_tokens=4096,
            # SAME caching posture as A0. `_Extractor` puts an ephemeral
            # breakpoint on its system prompt -- production calls that "the
            # single largest cost lever this stage has" -- and this arm's
            # system message is likewise byte-identical across documents.
            # Granting A0 a cache and denying it to A2 would inflate A2's
            # cost against a bar that is a RATIO of A0's, failing the arm for
            # a harness reason rather than a modelling one.
            system=[{"type": "text", "text": self._system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": f"CATALOGUE\n{catalogue}\n"}],
        )
        text = "".join(getattr(block, "text", "") for block in response.content)
        nodes, edges = _parse_streams(text)
        usage = response.usage

        return ArmResult(
            nodes=resolve_span_citations(nodes, spans.nodes) or spans.nodes,
            edges=resolve_span_citations(edges, spans.nodes),
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            cache_read_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
            cache_creation_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
            calls=1,
            seconds=time.perf_counter() - started,
            model=self._model,
        )


def _parse_streams(text: str) -> tuple[list[dict], list[dict]]:
    nodes: list[dict] = []
    edges: list[dict] = []
    bucket = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "NODES":
            bucket = nodes
            continue
        if stripped == "EDGES":
            bucket = edges
            continue
        if not stripped or bucket is None:
            continue
        try:
            bucket.append(json.loads(stripped))
        except json.JSONDecodeError:
            continue
    return nodes, edges
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_extraction_arm_hybrid.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/arms/hybrid.py tests/test_bench_extraction_arm_hybrid.py
git commit -m "bench: A2 hybrid arm cites span ids instead of retyping quotes"
```

---

### Task 7: A3 prefilter arm

**Files:**
- Create: `scripts/bench_extraction/arms/prefilter.py`
- Test: `tests/test_bench_extraction_arm_prefilter.py`

**Interfaces:**
- Consumes: `GlinerArm` (Task 5), `ClaudeArm` (Task 4).
- Produces: `PrefilterArm(gliner_arm, downstream, min_entities: int = 1)` with `name = "A3"`, `run(doc) -> ArmResult`, and attribute `routed_away: int`.

**Reporting constraint:** this arm reports a ROUTING RATE and no dollar figure (spec §7). On a corpus that is mostly filler, a dollar figure measures the corpus generator.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_extraction_arm_prefilter.py
from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.prefilter import PrefilterArm
from scripts.bench_extraction.corpus import Document

_DOC = Document(doc_id="document:aa", stable_id="", name="n.md", path="n.md",
                text="Acme ships widgets.", chunk_texts=["Acme ships widgets."])


class _Gliner:
    def __init__(self, n):
        self._n = n

    def run(self, doc):
        return ArmResult(nodes=[{"id": f"client:c{i}", "type": "client", "attrs": {},
                                 "evidence": []} for i in range(self._n)])


class _Downstream:
    def __init__(self):
        self.calls = 0

    def run(self, doc):
        self.calls += 1
        return ArmResult(nodes=[{"id": "client:acme", "type": "client", "attrs": {}, "evidence": []}],
                         input_tokens=100, output_tokens=20, calls=1, model="m")


def test_a_document_with_no_entities_never_reaches_the_llm():
    downstream = _Downstream()
    arm = PrefilterArm(gliner_arm=_Gliner(0), downstream=downstream)
    result = arm.run(_DOC)
    assert downstream.calls == 0
    assert result.skipped is True
    assert result.input_tokens == 0
    assert arm.routed_away == 1


def test_the_routing_floor_is_independent_of_the_extraction_floor():
    """A1's floor is tuned for precision; A3's bar is false-negatives only.
    Sharing one number would fail A3 for a reason unrelated to routing."""
    from scripts.bench_extraction.arms.gliner import DEFAULT_ENTITY_CONFIDENCE
    from scripts.bench_extraction.arms.prefilter import DEFAULT_PREFILTER_CONFIDENCE

    assert DEFAULT_PREFILTER_CONFIDENCE < DEFAULT_ENTITY_CONFIDENCE


def test_a_document_with_entities_is_forwarded_and_billed():
    downstream = _Downstream()
    arm = PrefilterArm(gliner_arm=_Gliner(2), downstream=downstream)
    result = arm.run(_DOC)
    assert downstream.calls == 1
    assert result.skipped is False
    assert result.input_tokens == 100
    assert arm.routed_away == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_extraction_arm_prefilter.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.arms.prefilter'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/arms/prefilter.py
"""A3 -- GLiNER decides which documents are worth an LLM call.

Reports a ROUTING RATE, never a dollar figure: on a corpus that is mostly
filler, converting the rate to money measures the corpus generator rather
than the model (spec 7). A routed-away document's facts are lost invisibly
and permanently, which is why the decision bar is false-negatives only.
"""

from __future__ import annotations

import time
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document


#: A3's routing floor is a SEPARATE knob from A1's extraction floor, and
#: deliberately lower. The two arms answer different questions: A1 asks "is
#: this extraction correct" (precision), A3 asks "is there anything here worth
#: an LLM call" (recall). Their error costs are asymmetric in opposite
#: directions -- A3 forwarding a barren document costs ONE LLM call and shows
#: up in the cost column, while A3 routing away a fact-bearing document loses
#: those facts invisibly and permanently. The spec's bar for this arm is
#: false-negatives ONLY, so it must not inherit a floor tuned for precision.
DEFAULT_PREFILTER_CONFIDENCE = 0.25


class PrefilterArm:
    name = "A3"

    def __init__(self, *, gliner_arm: Any, downstream: Any, min_entities: int = 1) -> None:
        self._gliner = gliner_arm
        self._downstream = downstream
        self._min_entities = min_entities
        self.routed_away = 0
        self.forwarded = 0

    def run(self, doc: Document) -> ArmResult:
        started = time.perf_counter()
        spans = self._gliner.run(doc)
        if len(spans.nodes) < self._min_entities:
            self.routed_away += 1
            return ArmResult(seconds=time.perf_counter() - started, skipped=True)

        self.forwarded += 1
        result = self._downstream.run(doc)
        # Total wall clock INCLUDING the routing pass -- that is what the
        # report compares against A0's per-document time.
        result.seconds = time.perf_counter() - started
        return result

    @property
    def routing_rate(self) -> float:
        total = self.routed_away + self.forwarded
        return self.routed_away / total if total else 0.0
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_extraction_arm_prefilter.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/arms/prefilter.py tests/test_bench_extraction_arm_prefilter.py
git commit -m "bench: A3 prefilter arm reports routing rate, never dollars"
```

---

### Task 8: Tier 1b noise injection

**Files:**
- Create: `scripts/bench_extraction/noise.py`
- Test: `tests/test_bench_extraction_noise.py`

**Interfaces:**
- Consumes: `Document` (Task 1).
- Produces: `inject(docs: list[Document], truth: dict, *, seed: int) -> tuple[list[Document], dict]` returning noised documents and ground truth whose evidence quotes have been re-derived against the noised text.

**Why:** the planted corpus is clean generated markdown and contains none of the conversion artifacts that make the verbatim gate hard in production (spec §4.2). Node and edge IDENTITY must be byte-unchanged, so the F1 scoreboard carries over; only the text surface changes.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_extraction_noise.py
from pathlib import Path

from scripts.bench_extraction.corpus import load_corpus
from scripts.bench_extraction.noise import inject

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"


def test_noise_changes_text_but_not_fact_identity():
    docs, truth = load_corpus(_ROOT)
    noised, noised_truth = inject(docs, truth, seed=7)

    assert [d.doc_id for d in noised] == [d.doc_id for d in docs]
    assert any(n.text != o.text for n, o in zip(noised, docs))
    assert {n["id"] for n in noised_truth["nodes"]} == {n["id"] for n in truth["nodes"]}
    assert {(e["src"], e["type"], e["dst"]) for e in noised_truth["edges"]} == {
        (e["src"], e["type"], e["dst"]) for e in truth["edges"]
    }


def test_ground_truth_quotes_are_re_derived_against_the_noised_text():
    docs, truth = load_corpus(_ROOT)
    noised, noised_truth = inject(docs, truth, seed=7)
    by_id = {d.doc_id: d for d in noised}

    for fact in [*noised_truth["nodes"], *noised_truth["edges"]]:
        for entry in fact.get("evidence") or []:
            doc = by_id.get(entry["doc_id"])
            if doc is None:
                continue
            # A ground-truth quote that no longer occurs in its own document
            # would make every arm look broken for the harness's reasons.
            assert entry["quote"] in doc.text


def test_injection_is_deterministic_for_a_seed():
    docs, truth = load_corpus(_ROOT)
    a, _ = inject(docs, truth, seed=7)
    b, _ = inject(docs, truth, seed=7)
    assert [d.text for d in a] == [d.text for d in b]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_extraction_noise.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.noise'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/noise.py
"""Tier 1b -- realistic conversion artifacts over a clean generated corpus.

The planted corpus is script-written markdown. Real documents arrive via
PDF/DOCX/PPTX conversion and carry curly apostrophes, NFC/NFD variation,
soft hyphens, non-breaking spaces and doubled spaces -- exactly the surface
the verbatim gate and the deterministic repair pass operate on (spec 4.2).

Fact IDENTITY is deliberately untouched: only text changes, and ground-truth
evidence quotes are re-derived so the F1 scoreboard carries over intact.
"""

from __future__ import annotations

import copy
import random
import unicodedata
from dataclasses import replace
from typing import Any

from scripts.bench_extraction.corpus import Document

_SOFT_HYPHEN = "­"
_NBSP = " "


def _noise_text(text: str, rng: random.Random) -> str:
    out = text.replace("'", "’").replace('"', "“")
    chars = []
    for ch in out:
        roll = rng.random()
        if ch == " " and roll < 0.03:
            chars.append(_NBSP)
        elif ch == " " and roll < 0.05:
            chars.append("  ")
        elif ch.isalpha() and roll < 0.004:
            chars.append(ch + _SOFT_HYPHEN)
        else:
            chars.append(ch)
    out = "".join(chars)
    # Decompose a slice so NFC and NFD both occur in one corpus.
    cut = len(out) // 2
    return out[:cut] + unicodedata.normalize("NFD", out[cut:])


def _renoise_quote(quote: str, original: str, noised: str) -> str | None:
    """Find the quote's span in the ORIGINAL, return the NOISED slice.

    Index-preserving noise is not assumed: the span is located by its
    position among sentence boundaries rather than by character offset.
    """
    start = original.find(quote)
    if start < 0:
        return None
    prefix_sentences = original[:start].count(".")
    pieces = noised.split(".")
    if prefix_sentences >= len(pieces):
        return None
    candidate = pieces[prefix_sentences]
    if prefix_sentences + 1 < len(pieces):
        candidate += "."
    return candidate.strip() or None


def inject(docs: list[Document], truth: dict[str, Any], *, seed: int) -> tuple[list[Document], dict[str, Any]]:
    from src.ingest.chunking import chunk_text

    rng = random.Random(seed)
    noised_docs: list[Document] = []
    text_by_id: dict[str, tuple[str, str]] = {}

    for doc in docs:
        noised_text = _noise_text(doc.text, rng)
        text_by_id[doc.doc_id] = (doc.text, noised_text)
        noised_docs.append(
            replace(doc, text=noised_text, chunk_texts=[c.text for c in chunk_text(noised_text)])
        )

    noised_truth = copy.deepcopy(truth)
    for fact in [*noised_truth.get("nodes", []), *noised_truth.get("edges", [])]:
        kept = []
        for entry in fact.get("evidence") or []:
            pair = text_by_id.get(entry.get("doc_id"))
            if pair is None:
                continue
            original, noised = pair
            fixed = _renoise_quote(entry.get("quote", ""), original, noised)
            if fixed is not None and fixed in noised:
                kept.append({**entry, "quote": fixed})
        fact["evidence"] = kept

    return noised_docs, noised_truth
```

**Implementation note:** `_renoise_quote` is the delicate part. If the sentence-index heuristic leaves too many quotes unresolvable, the test `test_ground_truth_quotes_are_re_derived_against_the_noised_text` will still pass (unresolvable quotes are dropped) but coverage will silently thin. Add an assertion in Task 9's runner that at least 80% of ground-truth evidence survived noising, and fail the Tier 1b run loudly if it did not.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_extraction_noise.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/noise.py tests/test_bench_extraction_noise.py
git commit -m "bench: Tier 1b injects conversion artifacts, preserving fact identity"
```

---

### Task 9: Runner, report, and speed harness

**Files:**
- Create: `scripts/bench_extraction/report.py`
- Create: `scripts/bench_extraction/__main__.py`
- Test: `tests/test_bench_extraction_report.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `write_report(boards: dict[str, Scoreboard], meta: dict, out_dir: Path) -> Path`; a CLI with `run --tier 1|1b --arms A0,A1,A2,A3` and `speed --device cpu|mps --threads N --batch-sizes 1,4,8,16`.

**Spec §7 requires three speed numbers, not one:** CPU-only at 2 threads (the result), MPS (a labelled ceiling, never the result), and a `batch_extract_entities` batch-size sweep at 1/4/8/16 — 2 vCPU is expected to saturate early and the shape of that curve sizes the lane.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_extraction_report.py
import json

from scripts.bench_extraction.report import write_report
from scripts.bench_extraction.score import Scoreboard


def test_report_writes_json_and_markdown_with_every_arm(tmp_path):
    boards = {
        "A0": Scoreboard(docs=23, node_f1_exact=0.8, edge_f1=0.7, cost_usd=1.25, seconds=60.0),
        "A1": Scoreboard(docs=23, node_f1_exact=0.6, edge_f1=0.3, cost_usd=0.0, seconds=4.0),
    }
    path = write_report(boards, {"tier": "1", "model": "m"}, tmp_path)
    record = json.loads((tmp_path / "bench.json").read_text())
    assert set(record["arms"]) == {"A0", "A1"}
    assert record["meta"]["tier"] == "1"
    text = path.read_text()
    assert "A0" in text and "A1" in text
    # A1 spends no tokens; the report must NOT print a bare $0.00 for it.
    assert "amortised" in text.lower()


def test_an_arm_that_cited_nothing_never_renders_as_perfect_evidence(tmp_path):
    """evidence_validity is 1.0 when an arm cited nothing at all. Rendering
    that as "1.000" would rank silence above correct citation."""
    boards = {"A1": Scoreboard(docs=23, evidence_validity=1.0, evidence_count=0)}
    text = write_report(boards, {"tier": "1", "evidence_ceiling": 0.9574}, tmp_path).read_text()
    assert "1.000" not in text
    assert "no citations" in text


def test_report_refuses_to_compare_against_a_documented_baseline(tmp_path):
    boards = {"A1": Scoreboard(docs=23, cost_usd=0.0)}
    text = write_report(boards, {"tier": "1"}, tmp_path).read_text()
    assert "0.0542" not in text   # the stale figure must never re-enter
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_extraction_report.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.report'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/report.py
"""One JSON record and one markdown table per run.

Two reporting rules from the spec are enforced here, not left to a writer's
discretion: A1's cost is described as AMORTISED CONTAINER TIME rather than
printed as "$0.00" (7), and the stale documented per-document figure never
appears -- every comparison is against A0 as re-measured in the same tier.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from scripts.bench_extraction.score import Scoreboard

_ZERO_TOKEN_ARMS = {"A1"}


def write_report(boards: dict[str, Scoreboard], meta: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "bench.json").write_text(
        json.dumps({"meta": meta, "arms": {k: asdict(v) for k, v in boards.items()}}, indent=2),
        encoding="utf-8",
    )

    lines = [
        f"# Extraction bench — tier {meta.get('tier', '?')}",
        "",
        "| arm | docs | node F1 (exact) | node F1 (relaxed) | edge F1 | evidence | trap | ER | cost | wall clock |",
        "|---|---:|---:|---:|---:|---:|---|---:|---|---:|",
    ]
    for name in sorted(boards):
        b = boards[name]
        cost = "amortised container time" if name in _ZERO_TOKEN_ARMS else f"${b.cost_usd:.4f}"
        trap = "pass" if b.fabrication_trap_passed else "FAIL"
        # Evidence is rendered against the corpus ceiling, and ALWAYS with the
        # count: the ratio alone reports 1.000 for an arm that cited nothing,
        # which would otherwise outrank an arm that cited correctly.
        ceiling = float(meta.get("evidence_ceiling") or 1.0)
        evidence = (
            f"{b.evidence_validity:.3f} ({b.evidence_count} cited"
            + (f", ceiling {ceiling:.3f}" if ceiling < 1.0 else "")
            + ")"
        ) if b.evidence_count else "no citations"
        lines.append(
            f"| {name} | {b.docs} | {b.node_f1_exact:.3f} | {b.node_f1_relaxed:.3f} | "
            f"{b.edge_f1:.3f} | {evidence} | {trap} | {b.er_collapse:.3f} | "
            f"{cost} | {b.seconds:.1f}s |"
        )
    lines += [
        "",
        "Every comparison is against A0 as re-measured in this same tier. The",
        "historical per-document figure in the cost-levers spec predates the",
        "deterministic quote repair and is not a valid baseline.",
        "",
        "## Per-attribute accuracy",
        "",
    ]
    for name in sorted(boards):
        if boards[name].attr_accuracy:
            lines.append(f"- **{name}**: " + ", ".join(
                f"{a}={v:.2f}" for a, v in sorted(boards[name].attr_accuracy.items())
            ))

    path = out_dir / "bench.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
```

Then the CLI:

```python
# scripts/bench_extraction/__main__.py
"""Run one tier of the extraction bench.

    .venv/bin/python -m scripts.bench_extraction run --tier 1  --arms A0,A1
    .venv/bin/python -m scripts.bench_extraction run --tier 1b --arms A0,A1,A2,A3
    .venv/bin/python -m scripts.bench_extraction speed --threads 2
"""

from __future__ import annotations

import argparse
import os
import resource
import sys
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.bench_extraction.arms.base import ArmResult, merge  # noqa: E402
from scripts.bench_extraction.corpus import load_corpus  # noqa: E402
from scripts.bench_extraction.noise import inject  # noqa: E402
from scripts.bench_extraction.ontology import (  # noqa: E402
    assert_renderings_agree,
    load_model,
    render_for_gliner,
    render_for_llm,
)
from scripts.bench_extraction.report import write_report  # noqa: E402
from scripts.bench_extraction.score import score  # noqa: E402

_CORPUS = _REPO_ROOT / "tests/fixtures/eval/planted_corpus_small"
_ONTOLOGY = _REPO_ROOT / "tests/fixtures/eval/ontology.yaml"
_MODEL_ID = "fastino/gliner2.5-multi-v1"
_MIN_EVIDENCE_SURVIVAL = 0.80


def _load_gliner(threads: int, *, device: str = "cpu"):
    import torch
    from gliner2 import AutoExtractor

    torch.set_num_threads(threads)
    return AutoExtractor.from_pretrained(_MODEL_ID, device=device)


def _build_arms(names, schema, ontology_text, threads, entity_confidence=0.5, attr_confidence=0.5,
                prefilter_confidence=0.25):
    arms = {}
    gliner_model = _load_gliner(threads) if {"A1", "A2", "A3"} & set(names) else None

    if "A0" in names or "A3" in names:
        from anthropic import Anthropic

        from scripts.bench_extraction.arms.claude import ClaudeArm, build_system_prompt_for_bench

        claude = ClaudeArm(
            system_prompt=build_system_prompt_for_bench(_ONTOLOGY),
            client=Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"]),
            model=os.environ.get("BENCH_MODEL", "claude-haiku-4-5-20251001"),
        )
        if "A0" in names:
            arms["A0"] = claude

    if "A1" in names:
        from scripts.bench_extraction.arms.gliner import GlinerArm

        arms["A1"] = GlinerArm(schema=schema, model=gliner_model,
                               entity_confidence=entity_confidence, attr_confidence=attr_confidence)

    if "A2" in names:
        from anthropic import Anthropic

        from scripts.bench_extraction.arms.hybrid import HybridArm

        arms["A2"] = HybridArm(
            schema=schema,
            gliner_model=gliner_model,
            client=Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"]),
            model=os.environ.get("BENCH_MODEL", "claude-haiku-4-5-20251001"),
            ontology_text=ontology_text,
        )

    if "A3" in names:
        from scripts.bench_extraction.arms.gliner import GlinerArm
        from scripts.bench_extraction.arms.prefilter import PrefilterArm

        # A3's router gets its OWN, lower floor -- see DEFAULT_PREFILTER_CONFIDENCE.
        arms["A3"] = PrefilterArm(
            gliner_arm=GlinerArm(schema=schema, model=gliner_model,
                                 entity_confidence=prefilter_confidence),
            downstream=claude,
        )

    return arms


def _run(args: argparse.Namespace) -> int:
    model = load_model(_ONTOLOGY)
    ontology_text = render_for_llm(model)
    schema = render_for_gliner(model)
    assert_renderings_agree(model, ontology_text, schema)   # hard gate, spec 5.1

    docs, truth = load_corpus(_CORPUS)
    if args.tier == "1b":
        docs, truth = inject(docs, truth, seed=args.seed)
        survived = sum(len(f.get("evidence") or []) for f in [*truth["nodes"], *truth["edges"]])
        expected = len(truth["nodes"]) + len(truth["edges"])
        if survived < expected * _MIN_EVIDENCE_SURVIVAL:
            print(f"ABORT: noising left only {survived}/{expected} evidence entries "
                  f"(< {_MIN_EVIDENCE_SURVIVAL:.0%}); the tier would measure the harness.", file=sys.stderr)
            return 2

    # The corpus's OWN ground truth does not score 1.0 against the production
    # verbatim gate: two of its planted quotes lead with a '"' character, which
    # `_is_meaningful_quote` structurally rejects. Measure that ceiling instead
    # of pretending it is 1.0, so an arm at the ceiling reads as 100% of
    # achievable rather than as ~4% fabrication. The fixture is NOT edited to
    # "fix" this -- doc_id is a content hash, so changing a planted document
    # would invalidate every ground-truth id.
    ceiling = score(
        ArmResult(nodes=list(truth["nodes"]), edges=list(truth["edges"])), truth, docs
    ).evidence_validity

    arms = _build_arms(args.arms.split(","), schema, ontology_text, args.threads,
                       args.entity_confidence, args.attr_confidence, args.prefilter_confidence)
    boards = {}
    for name, arm in arms.items():
        results = [arm.run(doc) for doc in docs]
        boards[name] = score(merge(results), truth, docs)
        if name == "A3":
            routed = boards[name].skipped_docs
            print(f"A3 routed away {routed}/{len(docs)} documents "
                  f"({routed / len(docs):.1%}) — routing rate only, no dollar figure (spec §7)")

    out = Path(args.out) / f"tier-{args.tier}"
    path = write_report(
        boards,
        {"tier": args.tier, "threads": args.threads, "gliner_model": _MODEL_ID,
         "evidence_ceiling": round(ceiling, 4),
         # Reported, never implicit: A1's numbers are meaningless without the
         # forced-choice floors that produced them, and these were tuned on
         # Tier 1 (the dev set) with Tier 2 held out.
         "entity_confidence": args.entity_confidence,
         "attr_confidence": args.attr_confidence,
         "prefilter_confidence": args.prefilter_confidence},
        out,
    )
    print(f"wrote {path}")
    return 0


def _speed(args: argparse.Namespace) -> int:
    """Three numbers, per spec 7: CPU at the container's thread budget (the
    result), MPS (a labelled ceiling, never the result), and a batch-size
    sweep whose curve sizes the lane."""
    from scripts.bench_extraction.arms.gliner import GlinerArm

    schema = render_for_gliner(load_model(_ONTOLOGY))
    docs, _ = load_corpus(_CORPUS)
    chunks = [c for doc in docs for c in doc.chunk_texts]
    labels = list(schema.entities)

    load_started = time.perf_counter()
    gliner_model = _load_gliner(args.threads, device=args.device)
    load_seconds = time.perf_counter() - load_started

    arm = GlinerArm(schema=schema, model=gliner_model, device=args.device)
    started = time.perf_counter()
    for doc in docs:
        arm.run(doc)
    elapsed = time.perf_counter() - started
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (
        1024 * 1024 if sys.platform == "darwin" else 1024
    )

    label = "RESULT" if args.device == "cpu" else "CEILING (not the production number)"
    print(f"[{label}] device={args.device} threads={args.threads} "
          f"load={load_seconds:.1f}s docs/sec={len(docs) / elapsed:.2f} peak_rss={peak_mb:.0f}MB")
    if peak_mb > 3500:
        print(f"WARNING: peak RSS {peak_mb:.0f}MB will not fit beside the crawl "
              f"pipeline in the worker's 4g default.", file=sys.stderr)

    for size in [int(s) for s in args.batch_sizes.split(",")]:
        batch_started = time.perf_counter()
        gliner_model.batch_extract_entities(chunks, labels, batch_size=size)
        batch_elapsed = time.perf_counter() - batch_started
        print(f"  batch_size={size:>3}  chunks/sec={len(chunks) / batch_elapsed:.2f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run")
    run.add_argument("--tier", choices=["1", "1b"], default="1")
    run.add_argument("--arms", default="A0,A1")
    run.add_argument("--threads", type=int, default=2, help="torch threads; 2 models the worker container")
    run.add_argument("--seed", type=int, default=7)
    run.add_argument("--entity-confidence", type=float, default=0.5, dest="entity_confidence",
                     help="A1/A2/A3 entity span floor; reported in the run metadata")
    run.add_argument("--attr-confidence", type=float, default=0.5, dest="attr_confidence",
                     help="A1 extract_json floor; extract_json answers every field regardless of support")
    run.add_argument("--prefilter-confidence", type=float, default=0.25, dest="prefilter_confidence",
                     help="A3 routing floor — separate from A1's and deliberately lower, because a "
                          "routed-away document's facts are lost invisibly and permanently")
    run.add_argument("--out", default="build/bench")
    run.set_defaults(func=_run)

    speed = sub.add_parser("speed")
    speed.add_argument("--device", choices=["cpu", "mps"], default="cpu",
                       help="cpu at --threads 2 is the RESULT; mps is a labelled ceiling")
    speed.add_argument("--threads", type=int, default=2)
    speed.add_argument("--batch-sizes", default="1,4,8,16", dest="batch_sizes")
    speed.set_defaults(func=_speed)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_extraction_report.py -v`
Expected: PASS (3 passed)

Then the full bench test set plus the impacted lane:
```bash
.venv/bin/pytest tests/test_bench_extraction_*.py -v -m "not slow"
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/report.py scripts/bench_extraction/__main__.py tests/test_bench_extraction_report.py
git commit -m "bench: runner, report and CPU speed harness"
```

---

### Task 10: First real measurement

**Files:** none created — this task runs the bench and records what it found.

**Interfaces:** consumes everything above.

- [ ] **Step 1: Install the model**

```bash
uv pip install --python .venv/bin/python "gliner2[local]"
```

Confirm: `.venv/bin/python -c "from gliner2 import AutoExtractor; print('ok')"`

- [ ] **Step 2: Measure CPU throughput and memory**

```bash
# THE RESULT — CPU at the extraction-worker's own thread budget
.venv/bin/python -m scripts.bench_extraction speed --device cpu --threads 2

# A CEILING, never the headline — report it labelled as such
.venv/bin/python -m scripts.bench_extraction speed --device mps --threads 8
```

Record `docs/sec`, `load`, `peak_rss` and the full batch-size curve for each.

**Three things to watch:**
- `peak_rss` above ~3.5 GB means the model does not fit beside the crawl pipeline in the worker's 4g default. Report that; do not silently continue.
- The batch curve is expected to flatten early on 2 vCPU. Where it flattens is what sizes the lane — record the knee, not just the best number.
- Never present the MPS figure as the production throughput. It answers "how fast could this go", not "how fast will it go".

- [ ] **Step 3: Run the zero-cost arms on both tiers**

```bash
.venv/bin/python -m scripts.bench_extraction run --tier 1  --arms A1 --out build/bench
.venv/bin/python -m scripts.bench_extraction run --tier 1b --arms A1 --out build/bench
```

A1 costs nothing, so run it before spending anything on A0.

- [ ] **Step 4: Run the paid arms on Tier 1 only**

Requires `ANTHROPIC_API_KEY`. Tier 1 is 23 documents — a few cents.

```bash
.venv/bin/python -m scripts.bench_extraction run --tier 1  --arms A0,A2,A3 --out build/bench
.venv/bin/python -m scripts.bench_extraction run --tier 1b --arms A0,A2,A3 --out build/bench
```

**STOP HERE. Tier 2 is out of scope for this plan and needs separate approval.**

- [ ] **Step 5: Write up the findings against the pre-registered bars**

Append a `## Results` section to the spec with the measured table, and state for each arm whether it cleared its §8 bar. Do not adjust a bar to fit a result — if a bar was wrong, say that it was wrong and why, as a separate finding.

```bash
git add docs/superpowers/specs/2026-09-14-gliner-extraction-experiment-design.md
git commit -m "docs: record Phase 1 bench results against the pre-registered bars"
```
