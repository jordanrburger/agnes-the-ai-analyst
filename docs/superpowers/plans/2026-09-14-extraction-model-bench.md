# Extraction Model Bench Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make "how does model X do at fact extraction on our ontology?" a config entry and one command.

**Architecture:** A declarative model registry instantiates adapters behind the existing `Arm` protocol (`run(doc) -> ArmResult`). Two adapters — span and LLM — wrap the already-tested `GlinerArm` and `ClaudeArm` rather than duplicating them. A second corpus loader reads a plain directory of converted markdown and pairs it with a gold file in the same shape the existing scorer already consumes, so one scorer serves both corpora.

**Tech Stack:** Python 3.12, PyYAML, `gliner2[local]` (venv only, never `pyproject.toml`), the Anthropic SDK, pytest. Reuses in-repo: `scripts/bench_extraction/{corpus,ontology,score}.py`, `arms/{base,gliner,claude}.py`, and `connectors.sharepoint.facts_extraction`'s production gate.

**Spec:** [`docs/superpowers/specs/2026-09-14-extraction-model-bench-design.md`](../specs/2026-09-14-extraction-model-bench-design.md)

## Global Constraints

- **Real documents and gold labels NEVER enter this repo.** It is the public source-available distribution. The corpus is addressed by `--corpus PATH` / the `BENCH_CORPUS` env var. A contract test asserts no default corpus path escapes the repo.
- **Every adapter receives the ontology WITH per-type descriptions** — the span adapter gets the name→description mapping, never bare type names. Giving one model a poorer ontology than another voids the comparison, and a type-name coverage check cannot detect it. (Measured defect in the prior build.)
- **Every LLM adapter uses the same caching posture** — `system` as a block list carrying `cache_control: {"type": "ephemeral"}`, and cache token counts recorded. A cached baseline against an uncached challenger measures the harness. (Measured defect in the prior build.)
- **One gold shape, one scorer.** The gold file matches `ground_truth.json`'s `{"nodes": [...], "edges": [...]}` with `evidence: [{doc_id, quote}]`. No second scoring path.
- `doc_id` is always `f"document:{sha256(content).hexdigest()[:16]}"` — the same derivation everywhere, so ids line up with an existing crawl manifest.
- **Import production logic, never re-implement it** — the verbatim gate, quote repair, chunking and pricing all come from the real modules.
- Do NOT add any dependency to `pyproject.toml`. No CHANGELOG fragment (a `scripts/` tool, no user-visible behavior change).
- Vendor-agnostic: no customer names, hostnames, project ids, or absolute local paths in code, comments, tests, or commit messages.
- Tests flat in `tests/` as `tests/test_bench_*.py`. Run `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q` before each commit.
- **Fine-tuning is out of scope.** No training code, no data generation.

**File structure**

```
scripts/bench_extraction/
  documents.py        # NEW  load_document_corpus — a plain directory + optional gold
  registry.py         # NEW  declarative model config -> instantiated adapters
  adapters/
    __init__.py       # NEW
    span.py           # NEW  wraps GlinerArm, parameterised by checkpoint
    llm.py            # NEW  wraps ClaudeArm, parameterised by provider+model
  gold.py             # NEW  bootstrap (merge model output) + verify (review loop)
  report.py           # MOD  per-document breakdown
  __main__.py         # MOD  `run` / `gold bootstrap` / `gold verify` subcommands
```

---

### Task 1: Document-directory corpus loader

**Files:**
- Create: `scripts/bench_extraction/documents.py`
- Test: `tests/test_bench_documents.py`

**Interfaces:**
- Consumes: `Document` and the `doc_id` rule from `scripts/bench_extraction/corpus.py`.
- Produces: `load_document_corpus(docs_dir: Path, gold: Path | None = None) -> tuple[list[Document], dict[str, Any] | None]`.

**Why this is first:** the previous build measured everything on 218-character documents and discovered only at the end that real ones average 29,200 — 134× larger, ~9 chunks each. Building the real-document path first means every later task is exercised at real scale from its first run.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_documents.py
import hashlib
import json
from pathlib import Path

import pytest

from scripts.bench_extraction.documents import load_document_corpus


@pytest.fixture
def corpus(tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "a.md").write_text("# Heading\n\nAcme Corp is the client.\n", encoding="utf-8")
    (d / "b.md").write_text("Mo Diaz led delivery.\n", encoding="utf-8")
    # A byte-identical duplicate at a second path — real crawls produce these.
    (d / "a-copy.md").write_text("# Heading\n\nAcme Corp is the client.\n", encoding="utf-8")
    return d


def test_doc_id_uses_the_same_derivation_as_the_planted_loader(corpus):
    docs, gold = load_document_corpus(corpus)
    assert gold is None
    raw = (corpus / "b.md").read_bytes()
    expected = f"document:{hashlib.sha256(raw).hexdigest()[:16]}"
    assert expected in {d.doc_id for d in docs}


def test_byte_identical_files_collapse_to_one_document(corpus):
    """doc_id is a content hash, so two paths with identical bytes are ONE
    document. Returning both breaks every dict[doc_id, Document] lookup
    downstream, including the scorer's own evidence check."""
    docs, _ = load_document_corpus(corpus)
    ids = [d.doc_id for d in docs]
    assert len(ids) == len(set(ids))
    assert len(docs) == 2


def test_chunks_are_real_substrings(corpus):
    docs, _ = load_document_corpus(corpus)
    for doc in docs:
        for chunk in doc.chunk_texts:
            assert chunk in doc.text


def test_gold_is_loaded_when_given(corpus, tmp_path):
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(json.dumps({"nodes": [], "edges": []}), encoding="utf-8")
    _, gold = load_document_corpus(corpus, gold_path)
    assert gold == {"nodes": [], "edges": []}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_documents.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.documents'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/documents.py
"""Load a plain directory of converted documents, with an optional gold file.

The planted-corpus loader in `corpus.py` expects a generator's own layout.
This one takes what a real crawl leaves behind: a directory of converted
markdown. `doc_id` uses the SAME sha256-prefix rule so ids line up with an
existing crawl manifest and with the other loader.

The gold file, when given, is the same shape as the planted corpus's
`ground_truth.json`, so ONE scorer serves both corpora.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from src.ingest.chunking import chunk_text
from src.ingest.text_extract import UnsupportedDocument, extract_text

from scripts.bench_extraction.corpus import Document

_MARKDOWN = {".md", ".markdown", ".txt"}


def load_document_corpus(
    docs_dir: Path, gold: Path | None = None
) -> tuple[list[Document], dict[str, Any] | None]:
    by_id: dict[str, Document] = {}
    for path in sorted(docs_dir.rglob("*")):
        if not path.is_file():
            continue
        content = path.read_bytes()
        doc_id = f"document:{hashlib.sha256(content).hexdigest()[:16]}"
        if doc_id in by_id:
            # Byte-identical file at a second path: ONE document. Returning
            # both would break every dict[doc_id, Document] lookup downstream.
            continue
        text = _document_text(path, content)
        by_id[doc_id] = Document(
            doc_id=doc_id,
            stable_id=str(path.relative_to(docs_dir)),
            name=path.name,
            path=str(path.relative_to(docs_dir)),
            text=text,
            chunk_texts=[c.text for c in chunk_text(text)] if text else [],
        )

    truth = json.loads(gold.read_text(encoding="utf-8")) if gold else None
    return list(by_id.values()), truth


def _document_text(path: Path, content: bytes) -> str:
    """Markdown decodes directly; anything else goes through the PRODUCTION
    extractor, and yields empty text when it has no text layer. Never a
    raw-byte decode — that turns a scan into thousands of characters of
    binary noise and hands it to every model as a document."""
    if path.suffix.lower() in _MARKDOWN:
        return content.decode("utf-8", errors="strict")
    try:
        return extract_text(str(path)).full_text or ""
    except UnsupportedDocument:
        return ""
```

**Implementation note:** verify `extract_text`'s real signature and its result attribute (`full_text`) in `src/ingest/text_extract.py`, and the real exception name, before relying on the sketch above. Follow the real code and note any divergence in your report.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_documents.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/documents.py tests/test_bench_documents.py
git commit -m "bench: load a plain document directory with an optional gold file"
```

---

### Task 2: Model registry and the span adapter

**Files:**
- Create: `scripts/bench_extraction/registry.py`
- Create: `scripts/bench_extraction/adapters/__init__.py`
- Create: `scripts/bench_extraction/adapters/span.py`
- Test: `tests/test_bench_registry.py`

**Interfaces:**
- Consumes: `GlinerSchema` from `ontology.py`; `GlinerArm(*, schema, model, device="cpu", entity_confidence, attr_confidence, model_name)` from `arms/gliner.py`; the `Arm` protocol from `arms/base.py`.
- Produces: `ModelSpec` dataclass (`key: str`, `adapter: str`, `config: dict`); `load_registry(path: Path) -> dict[str, ModelSpec]`; `build_arm(spec: ModelSpec, *, schema: GlinerSchema, ontology_yaml: Path) -> Arm`; `SpanAdapter`.

**The point of this task:** today arms are hand-constructed in `__main__._build_arms`. After it, a model is a config entry.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_registry.py
from pathlib import Path

import pytest
import yaml

from scripts.bench_extraction.ontology import load_model, render_for_gliner
from scripts.bench_extraction.registry import build_arm, load_registry

_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/ontology.yaml"


@pytest.fixture
def registry_file(tmp_path):
    p = tmp_path / "models.yaml"
    p.write_text(yaml.safe_dump({
        "models": {
            "spanmodel": {"adapter": "span", "checkpoint": "some/checkpoint",
                          "entity_confidence": 0.4, "attr_confidence": 0.6},
        }
    }), encoding="utf-8")
    return p


def test_registry_parses_declared_models(registry_file):
    reg = load_registry(registry_file)
    assert set(reg) == {"spanmodel"}
    assert reg["spanmodel"].adapter == "span"
    assert reg["spanmodel"].config["checkpoint"] == "some/checkpoint"


def test_span_adapter_passes_descriptions_not_bare_type_names(registry_file):
    """Giving one model bare type names while another gets the full ontology
    means they are not being asked the same question — and the type-name
    coverage check cannot detect it."""
    schema = render_for_gliner(load_model(_YAML))
    seen = {}

    class _FakeModel:
        def extract_entities(self, text, labels, **kw):
            seen["labels"] = labels
            return {"entities": {}}

        def extract_relations(self, text, labels, **kw):
            return {"relation_extraction": {}}

        def extract_json(self, text, spec, **kw):
            return {}

    from scripts.bench_extraction.adapters.span import SpanAdapter
    from scripts.bench_extraction.corpus import Document

    arm = SpanAdapter(schema=schema, model=_FakeModel(), checkpoint="x",
                      entity_confidence=0.4, attr_confidence=0.6)
    arm.run(Document(doc_id="document:aa", stable_id="", name="n.md", path="n.md",
                     text="Acme ships widgets.", chunk_texts=["Acme ships widgets."]))
    assert isinstance(seen["labels"], dict), "must pass name->description, not a list"
    assert seen["labels"] == dict(schema.entities)


def test_span_adapter_carries_its_confidence_floors(registry_file):
    schema = render_for_gliner(load_model(_YAML))
    from scripts.bench_extraction.adapters.span import SpanAdapter

    arm = SpanAdapter(schema=schema, model=object(), checkpoint="x",
                      entity_confidence=0.4, attr_confidence=0.6)
    assert arm.entity_confidence == 0.4
    assert arm.attr_confidence == 0.6


def test_unknown_adapter_fails_loudly(tmp_path):
    p = tmp_path / "models.yaml"
    p.write_text(yaml.safe_dump({"models": {"x": {"adapter": "telepathy"}}}), encoding="utf-8")
    reg = load_registry(p)
    schema = render_for_gliner(load_model(_YAML))
    with pytest.raises(ValueError, match="telepathy"):
        build_arm(reg["x"], schema=schema, ontology_yaml=_YAML)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_registry.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.registry'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/adapters/span.py
"""Span-model adapter — one checkpoint, the existing GLiNER arm's behaviour.

Wraps `GlinerArm` rather than duplicating it: chunk-by-chunk feeding, quotes
sliced from character offsets, ontology-typed endpoint validation and the
confidence floors are all already tested there. This adds the parameterisation
the registry needs, and nothing else.
"""

from __future__ import annotations

from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.gliner import GlinerArm
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.ontology import GlinerSchema


class SpanAdapter:
    def __init__(
        self,
        *,
        schema: GlinerSchema,
        model: Any,
        checkpoint: str,
        entity_confidence: float,
        attr_confidence: float,
        device: str = "cpu",
        name: str = "span",
    ) -> None:
        self.name = name
        self.entity_confidence = float(entity_confidence)
        self.attr_confidence = float(attr_confidence)
        self._arm = GlinerArm(
            schema=schema,
            model=model,
            device=device,
            entity_confidence=self.entity_confidence,
            attr_confidence=self.attr_confidence,
            model_name=checkpoint,
        )

    def run(self, doc: Document) -> ArmResult:
        return self._arm.run(doc)


def load_span_model(checkpoint: str, *, device: str = "cpu") -> Any:
    """Resolve a checkpoint id to a loaded model. One place to extend when a
    second span-model library appears; lazy so the fast tests never import it."""
    from gliner2 import AutoExtractor

    return AutoExtractor.from_pretrained(checkpoint)
```

```python
# scripts/bench_extraction/registry.py
"""Models are declared, not written.

    models:
      gliner25: { adapter: span, checkpoint: fastino/gliner2.5-multi-v1,
                  entity_confidence: 0.5, attr_confidence: 0.5 }

Adding a model is a config entry. Adding a CATEGORY of model is one adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from scripts.bench_extraction.ontology import GlinerSchema


@dataclass(frozen=True)
class ModelSpec:
    key: str
    adapter: str
    config: dict[str, Any]


def load_registry(path: Path) -> dict[str, ModelSpec]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: dict[str, ModelSpec] = {}
    for key, entry in (raw.get("models") or {}).items():
        entry = dict(entry or {})
        adapter = str(entry.pop("adapter", "")).strip()
        out[key] = ModelSpec(key=key, adapter=adapter, config=entry)
    return out


def build_arm(spec: ModelSpec, *, schema: GlinerSchema, ontology_yaml: Path) -> Any:
    if spec.adapter == "span":
        from scripts.bench_extraction.adapters.span import SpanAdapter, load_span_model

        checkpoint = spec.config["checkpoint"]
        return SpanAdapter(
            schema=schema,
            model=load_span_model(checkpoint, device=spec.config.get("device", "cpu")),
            checkpoint=checkpoint,
            entity_confidence=spec.config.get("entity_confidence", 0.5),
            attr_confidence=spec.config.get("attr_confidence", 0.5),
            device=spec.config.get("device", "cpu"),
            name=spec.key,
        )
    raise ValueError(
        f"unknown adapter {spec.adapter!r} for model {spec.key!r}; "
        "known adapters: span"
    )
```

Also create an empty `scripts/bench_extraction/adapters/__init__.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_registry.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/registry.py scripts/bench_extraction/adapters/ tests/test_bench_registry.py
git commit -m "bench: declare span models in config instead of constructing them"
```

---

### Task 3: The LLM adapter

**Files:**
- Create: `scripts/bench_extraction/adapters/llm.py`
- Modify: `scripts/bench_extraction/registry.py` (add the `llm` branch)
- Test: `tests/test_bench_adapter_llm.py`

**Interfaces:**
- Consumes: `ClaudeArm(*, system_prompt, client, model, retry_mode="on_gate_fail")` and `build_system_prompt_for_bench(ontology_yaml: Path) -> str` from `arms/claude.py`; `ModelSpec` from `registry.py`.
- Produces: `LlmAdapter`; `build_arm` now accepts `adapter: llm`.

**The binding constraint:** the baseline arm runs through production's `_Extractor`, which sets `cache_control: {"type": "ephemeral"}` on its system prompt. Any LLM adapter must keep that posture, because a cost comparison between a cached arm and an uncached one measures the harness rather than the models.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_adapter_llm.py
from pathlib import Path

import pytest
import yaml

from scripts.bench_extraction.adapters.llm import LlmAdapter
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.ontology import load_model, render_for_gliner
from scripts.bench_extraction.registry import build_arm, load_registry

_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/ontology.yaml"
_DOC = Document(doc_id="document:aa", stable_id="", name="n.md", path="n.md",
                text="Acme Corp is the client.", chunk_texts=["Acme Corp is the client."])


class _Recorder:
    def __init__(self):
        self.kwargs = None

    class _M:
        def __init__(self, outer):
            self._outer = outer

        def create(self, **kwargs):
            self._outer.kwargs = kwargs

            class _R:
                content = [type("B", (), {"type": "text", "text": "NODES\nEDGES\n"})()]
                usage = type("U", (), {"input_tokens": 10, "output_tokens": 2,
                                       "cache_read_input_tokens": 5,
                                       "cache_creation_input_tokens": 3})()
                stop_reason = "end_turn"

            return _R()

    @property
    def messages(self):
        return self._M(self)


def test_llm_adapter_keeps_the_production_caching_posture():
    client = _Recorder()
    arm = LlmAdapter(ontology_yaml=_YAML, client=client, model="m", name="haiku")
    arm.run(_DOC)
    system = client.kwargs["system"]
    assert isinstance(system, list), "system must be a block list to carry cache_control"
    assert system[0]["cache_control"] == {"type": "ephemeral"}


def test_llm_adapter_records_all_four_token_kinds():
    arm = LlmAdapter(ontology_yaml=_YAML, client=_Recorder(), model="m", name="haiku")
    result = arm.run(_DOC)
    assert result.input_tokens == 10
    assert result.output_tokens == 2
    assert result.cache_read_tokens == 5
    assert result.cache_creation_tokens == 3
    assert result.model == "m"


def test_registry_builds_an_llm_model(tmp_path, monkeypatch):
    p = tmp_path / "models.yaml"
    p.write_text(yaml.safe_dump({
        "models": {"haiku": {"adapter": "llm", "provider": "anthropic", "model": "m"}}
    }), encoding="utf-8")
    monkeypatch.setattr(
        "scripts.bench_extraction.adapters.llm.build_client",
        lambda provider: _Recorder(),
    )
    schema = render_for_gliner(load_model(_YAML))
    arm = build_arm(load_registry(p)["haiku"], schema=schema, ontology_yaml=_YAML)
    assert arm.name == "haiku"


def test_unknown_provider_fails_loudly():
    from scripts.bench_extraction.adapters.llm import build_client

    with pytest.raises(ValueError, match="carrier-pigeon"):
        build_client("carrier-pigeon")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_adapter_llm.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.adapters.llm'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/adapters/llm.py
"""LLM adapter — one provider, one model, the production extraction path.

Wraps `ClaudeArm`, which drives production's own `_Extractor`: the cache
lookup, the verbatim gate, the zero-token deterministic quote repair and the
retry policy are all the shipped ones. That is what keeps an LLM arm from
being a strawman version of what production actually does.

The caching posture comes with it. `_Extractor` sets `cache_control:
{"type": "ephemeral"}` on the system prompt, and every LLM model measured here
inherits that, because a cost comparison between a cached arm and an uncached
one measures the harness rather than the models.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.claude import ClaudeArm, build_system_prompt_for_bench
from scripts.bench_extraction.corpus import Document


def build_client(provider: str) -> Any:
    """One place to add a provider. Lazy import so the fast tests never need
    the SDK installed."""
    if provider == "anthropic":
        from anthropic import Anthropic

        return Anthropic()
    raise ValueError(f"unknown provider {provider!r}; known providers: anthropic")


class LlmAdapter:
    def __init__(
        self,
        *,
        ontology_yaml: Path,
        client: Any,
        model: str,
        name: str = "llm",
        retry_mode: str = "on_gate_fail",
    ) -> None:
        self.name = name
        self._arm = ClaudeArm(
            system_prompt=build_system_prompt_for_bench(ontology_yaml),
            client=client,
            model=model,
            retry_mode=retry_mode,
        )

    def run(self, doc: Document) -> ArmResult:
        return self._arm.run(doc)
```

Then extend `build_arm` in `registry.py`, immediately before the `raise ValueError`:

```python
    if spec.adapter == "llm":
        from scripts.bench_extraction.adapters.llm import LlmAdapter, build_client

        return LlmAdapter(
            ontology_yaml=ontology_yaml,
            client=build_client(spec.config.get("provider", "anthropic")),
            model=spec.config["model"],
            name=spec.key,
        )
```

and update the error message's known-adapter list to `span, llm`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_adapter_llm.py tests/test_bench_registry.py -v`
Expected: PASS (8 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/adapters/llm.py scripts/bench_extraction/registry.py tests/test_bench_adapter_llm.py
git commit -m "bench: declare LLM models in config, keeping production's caching posture"
```

---

### Task 4: Gold bootstrap

**Files:**
- Create: `scripts/bench_extraction/gold.py`
- Test: `tests/test_bench_gold_bootstrap.py`

**Interfaces:**
- Consumes: `ArmResult` from `arms/base.py`; `Document` from `corpus.py`.
- Produces: `bootstrap(per_model: dict[str, list[dict]], *, docs: list[Document]) -> dict` returning `{"nodes": [...], "edges": [...]}` where every fact carries `_agreement: list[str]` (the model keys that produced it) and facts are ordered **disagreement first**; `merge_gold(existing: dict, new: dict) -> dict`.

**On storage shape:** the spec's growability requirement is satisfied by
`merge_gold`'s incrementality, not by one file per document. The spec's
original rationale for per-document files — avoiding merge conflicts — does not
apply, because the gold file lives outside this repo and is never in git. One
file plus an incremental merge is the same growability with less machinery.

**Why disagreement-first ordering:** unanimous facts are usually right and can be skimmed; the reviewer's attention is worth most where models disagree. Ordering is the whole ergonomic difference between a review that gets done and one that does not.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_gold_bootstrap.py
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.gold import bootstrap, merge_gold

_DOCS = [Document(doc_id="document:aa", stable_id="", name="a.md", path="a.md",
                  text="Acme Corp is the client.", chunk_texts=["Acme Corp is the client."])]


def _node(nid, quote="Acme Corp is the client."):
    return {"id": nid, "type": "client", "attrs": {"name": "Acme Corp"},
            "evidence": [{"doc_id": "document:aa", "quote": quote}]}


def test_agreement_is_recorded_per_fact():
    got = bootstrap({"haiku": [_node("client:acme")], "span": [_node("client:acme")]}, docs=_DOCS)
    assert got["nodes"][0]["_agreement"] == ["haiku", "span"]


def test_disagreements_are_ordered_first():
    """Unanimous facts are usually right; attention belongs where models differ."""
    got = bootstrap(
        {"haiku": [_node("client:acme"), _node("client:solo")], "span": [_node("client:acme")]},
        docs=_DOCS,
    )
    assert [n["id"] for n in got["nodes"]] == ["client:solo", "client:acme"]
    assert got["nodes"][0]["_agreement"] == ["haiku"]


def test_merge_is_incremental_and_keeps_reviewed_facts():
    """Bootstrap must not re-propose or clobber a document already reviewed —
    the corpus has to grow one document at a time without redoing the rest."""
    existing = {"nodes": [{**_node("client:acme"), "_reviewed": True}], "edges": []}
    new = {"nodes": [_node("client:new")], "edges": []}
    merged = merge_gold(existing, new)
    ids = {n["id"] for n in merged["nodes"]}
    assert ids == {"client:acme", "client:new"}
    kept = next(n for n in merged["nodes"] if n["id"] == "client:acme")
    assert kept["_reviewed"] is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_gold_bootstrap.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.bench_extraction.gold'`

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/bench_extraction/gold.py
"""Build a gold set by bootstrapping from model output, then verifying it.

Labelling ~29,000-character documents cold is expensive; correcting a
candidate set is not. So models propose, a human disposes, and the review is
ordered DISAGREEMENT FIRST — unanimous facts are usually right and can be
skimmed, so attention goes where it is worth most.

Growability is a requirement, not a nicety: the corpus must grow before any
result means much, so bootstrap is incremental (`merge_gold` never clobbers a
reviewed fact) and gold is stored per document so files merge without
conflict.
"""

from __future__ import annotations

from typing import Any

from scripts.bench_extraction.corpus import Document


def _node_key(fact: dict) -> tuple:
    return ("node", fact.get("id"))


def _edge_key(fact: dict) -> tuple:
    return ("edge", fact.get("src"), fact.get("type"), fact.get("dst"))


def bootstrap(per_model: dict[str, list[dict]], *, docs: list[Document]) -> dict[str, Any]:
    """Merge each model's facts into candidates tagged with who proposed them."""
    return {
        "nodes": _merge_candidates(per_model, _node_key, edges=False),
        "edges": _merge_candidates(per_model, _node_key, edges=True),
    }


def _merge_candidates(per_model: dict[str, list[dict]], _key, *, edges: bool) -> list[dict]:
    key_of = _edge_key if edges else _node_key
    merged: dict[tuple, dict] = {}
    for model_key in sorted(per_model):
        for fact in per_model[model_key]:
            k = key_of(fact)
            entry = merged.setdefault(k, {**fact, "_agreement": []})
            if model_key not in entry["_agreement"]:
                entry["_agreement"].append(model_key)
            # Union evidence so a reviewer sees every quote offered for a fact.
            seen = {(e.get("doc_id"), e.get("quote")) for e in entry.get("evidence") or []}
            for ev in fact.get("evidence") or []:
                if (ev.get("doc_id"), ev.get("quote")) not in seen:
                    entry.setdefault("evidence", []).append(ev)
    # Fewest proposers first: that is where review effort pays.
    return sorted(merged.values(), key=lambda f: (len(f["_agreement"]), str(f.get("id") or f.get("src"))))


def merge_gold(existing: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Fold newly bootstrapped candidates into an existing gold file WITHOUT
    disturbing anything already reviewed."""
    out: dict[str, Any] = {"nodes": [], "edges": []}
    for bucket, key_of in (("nodes", _node_key), ("edges", _edge_key)):
        by_key = {key_of(f): f for f in existing.get(bucket) or []}
        for fact in new.get(bucket) or []:
            k = key_of(fact)
            if k in by_key and by_key[k].get("_reviewed"):
                continue  # a reviewed fact is never re-proposed or overwritten
            by_key.setdefault(k, fact)
        out[bucket] = list(by_key.values())
    return out
```

**Implementation note:** `bootstrap` above passes `_node_key` for both buckets and lets `_merge_candidates` pick the real key function from its `edges` flag. That is confusing — clean it up so the key function is passed once and honestly. The tests pin behaviour, not that shape.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_gold_bootstrap.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/gold.py tests/test_bench_gold_bootstrap.py
git commit -m "bench: bootstrap gold candidates from model output, disagreement first"
```

---

### Task 5: Gold verification, gated on save

**Files:**
- Modify: `scripts/bench_extraction/gold.py` (add verification)
- Test: `tests/test_bench_gold_verify.py`

**Interfaces:**
- Consumes: `bootstrap`/`merge_gold` from Task 4; `quote_is_verbatim` from `connectors.sharepoint.facts_extraction`.
- Produces: `accept(fact: dict, *, docs: list[Document]) -> dict` (raises `GoldEvidenceRejected` when the quote fails the production gate); `finalize(gold: dict) -> dict` stripping bookkeeping keys.

**The property this task exists for:** every accepted fact's quote is checked against the REAL production gate at authoring time. A gold set must not contain evidence production would reject — that exact defect gave the previous corpus a 0.957 evidence ceiling, so every arm read as fabricating ~4% of its citations. Catching it here costs nothing; catching it mid-experiment costs the experiment.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_gold_verify.py
import pytest

from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.gold import GoldEvidenceRejected, accept, finalize

_DOCS = [Document(doc_id="document:aa", stable_id="", name="a.md", path="a.md",
                  text="Acme Corp is the client.", chunk_texts=["Acme Corp is the client."])]


def _fact(quote):
    return {"id": "client:acme", "type": "client", "attrs": {"name": "Acme Corp"},
            "evidence": [{"doc_id": "document:aa", "quote": quote}], "_agreement": ["haiku"]}


def test_a_verbatim_quote_is_accepted():
    got = accept(_fact("Acme Corp is the client."), docs=_DOCS)
    assert got["_reviewed"] is True


def test_a_quote_absent_from_the_document_is_refused():
    with pytest.raises(GoldEvidenceRejected, match="verbatim"):
        accept(_fact("Acme Corp is the vendor."), docs=_DOCS)


def test_a_quote_production_would_reject_is_refused_even_though_it_is_a_substring():
    """The gate requires a quote to start with a word character. A gold set
    containing one that does not would make every arm look like it fabricates
    citations it never made."""
    docs = [Document(doc_id="document:aa", stable_id="", name="a.md", path="a.md",
                     text='"Acme delivered." said the sponsor.',
                     chunk_texts=['"Acme delivered." said the sponsor.'])]
    with pytest.raises(GoldEvidenceRejected):
        accept(_fact('"Acme delivered."'), docs=docs)


def test_finalize_strips_bookkeeping_so_the_scorer_sees_a_plain_gold_file():
    gold = {"nodes": [{**_fact("Acme Corp is the client."), "_reviewed": True}], "edges": []}
    out = finalize(gold)
    assert "_agreement" not in out["nodes"][0]
    assert "_reviewed" not in out["nodes"][0]
    assert out["nodes"][0]["evidence"][0]["quote"] == "Acme Corp is the client."
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_gold_verify.py -v`
Expected: FAIL with `ImportError: cannot import name 'GoldEvidenceRejected'`

- [ ] **Step 3: Write minimal implementation**

Append to `scripts/bench_extraction/gold.py`:

```python
class GoldEvidenceRejected(ValueError):
    """An accepted fact carried a quote the production gate would refuse."""


def accept(fact: dict[str, Any], *, docs: list[Document]) -> dict[str, Any]:
    """Mark a fact reviewed, after checking every quote against the REAL gate.

    A gold set containing evidence production would reject makes every arm
    look like it fabricates citations. Cheap to prevent here, expensive to
    discover later.
    """
    from connectors.sharepoint.facts_extraction import quote_is_verbatim

    by_id = {d.doc_id: d for d in docs}
    for entry in fact.get("evidence") or []:
        doc = by_id.get(entry.get("doc_id"))
        if doc is None:
            raise GoldEvidenceRejected(f"evidence cites unknown document {entry.get('doc_id')!r}")
        if not quote_is_verbatim(
            entry.get("quote") or "",
            chunk_texts=doc.chunk_texts,
            filename=doc.name,
            path=doc.path,
        ):
            raise GoldEvidenceRejected(
                f"quote is not verbatim-acceptable to the production gate: {entry.get('quote')!r}"
            )
    return {**fact, "_reviewed": True}


def finalize(gold: dict[str, Any]) -> dict[str, Any]:
    """Strip review bookkeeping, leaving the plain shape the scorer consumes."""
    strip = ("_agreement", "_reviewed")
    return {
        bucket: [{k: v for k, v in f.items() if k not in strip} for f in gold.get(bucket) or []]
        for bucket in ("nodes", "edges")
    }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_gold_verify.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/gold.py tests/test_bench_gold_verify.py
git commit -m "bench: gate gold evidence on the production verbatim check at authoring time"
```

---

### Task 6: Per-document scoring and the report

**Files:**
- Modify: `scripts/bench_extraction/report.py`
- Test: `tests/test_bench_report_per_document.py`

**Interfaces:**
- Consumes: `score` and `Scoreboard` from `score.py`; `ArmResult`/`merge` from `arms/base.py`.
- Produces: `score_per_document(results: dict[str, list[ArmResult]], truth: dict, docs: list[Document]) -> dict[str, dict[str, Scoreboard]]` keyed model → doc_id → board; `write_report` gains a per-document section.

**Why:** with a corpus this small an aggregate hides everything, and the documents range 4k–71k characters — the largest is roughly 17× the smallest, so one hard document can dominate a mean.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_report_per_document.py
from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.report import score_per_document, write_report
from scripts.bench_extraction.score import Scoreboard

_DOCS = [
    Document(doc_id="document:aa", stable_id="", name="a.md", path="a.md",
             text="Acme Corp is the client.", chunk_texts=["Acme Corp is the client."]),
    Document(doc_id="document:bb", stable_id="", name="b.md", path="b.md",
             text="Mo Diaz led delivery.", chunk_texts=["Mo Diaz led delivery."]),
]
_TRUTH = {
    "nodes": [{"id": "client:acme", "type": "client", "attrs": {"name": "Acme Corp"},
               "evidence": [{"doc_id": "document:aa", "quote": "Acme Corp is the client."}]}],
    "edges": [],
}


def test_each_document_is_scored_separately():
    perfect = ArmResult(nodes=[dict(_TRUTH["nodes"][0])])
    boards = score_per_document({"haiku": [perfect, ArmResult()]}, _TRUTH, _DOCS)
    assert set(boards["haiku"]) == {"document:aa", "document:bb"}
    assert boards["haiku"]["document:aa"].node_f1_exact == 1.0


def test_report_renders_a_per_document_section(tmp_path):
    boards = {"haiku": Scoreboard(docs=2, node_f1_exact=0.5)}
    per_doc = {"haiku": {"document:aa": Scoreboard(docs=1, node_f1_exact=1.0),
                         "document:bb": Scoreboard(docs=1, node_f1_exact=0.0)}}
    path = write_report(boards, {"tier": "real"}, tmp_path, per_document=per_doc)
    text = path.read_text()
    assert "document:aa" in text and "document:bb" in text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_report_per_document.py -v`
Expected: FAIL with `ImportError: cannot import name 'score_per_document'`

- [ ] **Step 3: Write minimal implementation**

Add to `scripts/bench_extraction/report.py`:

```python
def score_per_document(
    results: dict[str, list[ArmResult]], truth: dict[str, Any], docs: list[Document]
) -> dict[str, dict[str, Scoreboard]]:
    """One board per (model, document).

    An aggregate over a small corpus hides everything, and these documents
    span roughly 17x in size, so one hard document can dominate a mean.
    """
    out: dict[str, dict[str, Scoreboard]] = {}
    for model, per_doc in results.items():
        out[model] = {}
        for doc, result in zip(docs, per_doc):
            doc_truth = {
                bucket: [
                    f for f in truth.get(bucket) or []
                    if any(e.get("doc_id") == doc.doc_id for e in (f.get("evidence") or []))
                ]
                for bucket in ("nodes", "edges")
            }
            out[model][doc.doc_id] = score(result, doc_truth, [doc])
    return out
```

and extend `write_report`'s signature with `per_document: dict[str, dict[str, Scoreboard]] | None = None`, rendering — when given — one table per model of doc_id, node F1, edge F1 and evidence count.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_report_per_document.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/report.py tests/test_bench_report_per_document.py
git commit -m "bench: score and report per document, not only in aggregate"
```

---

### Task 7: CLI, the corpus-path guard, and the first real run

**Files:**
- **Create**: `scripts/bench_extraction/__main__.py` — it does NOT exist. An earlier plan's
  Task 9 would have created it, but that plan was stopped after Task 8 and never ran it. Build it
  fresh around the three subcommands below rather than looking for something to edit.
- Create: `scripts/bench_extraction/models.yaml`
- Test: `tests/test_bench_cli_contract.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `python -m scripts.bench_extraction run --corpus PATH [--gold PATH] --models a,b,c`; `... gold bootstrap --corpus PATH --models a,b --out PATH`; `... gold verify --corpus PATH --gold PATH`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bench_cli_contract.py
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]


def test_no_default_corpus_path_escapes_the_repo():
    """Real documents never live in this repo — it is the public distribution.
    A convenience default pointing outside it is how a leak starts."""
    source = (_REPO / "scripts/bench_extraction/__main__.py").read_text(encoding="utf-8")
    for marker in ("/Users/", "/home/", "C:\\"):
        assert marker not in source, f"absolute local path {marker!r} in the CLI"


def test_shipped_registry_declares_only_public_model_identifiers():
    reg = yaml.safe_load((_REPO / "scripts/bench_extraction/models.yaml").read_text(encoding="utf-8"))
    for key, entry in (reg.get("models") or {}).items():
        blob = " ".join(str(v) for v in entry.values())
        for marker in ("/Users/", "/home/", "http://", "internal"):
            assert marker not in blob, f"model {key!r} carries a non-public reference"


def test_corpus_argument_is_required_on_every_subcommand():
    """`gold verify` needs the documents too: accept() checks every quote
    against the production gate, which cannot run without them."""
    from scripts.bench_extraction.__main__ import main

    for argv in (
        ["run", "--models", "gliner25"],
        ["gold", "bootstrap", "--models", "gliner25", "--out", "g.json"],
        ["gold", "verify", "--gold", "g.json"],
    ):
        with pytest.raises(SystemExit):
            main(argv)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_cli_contract.py -v`
Expected: FAIL — `models.yaml` does not exist, and `main` does not accept these subcommands

- [ ] **Step 3: Write minimal implementation**

Create `scripts/bench_extraction/models.yaml`:

```yaml
# Declared models. Adding one is a config entry; adding a CATEGORY of model
# is one adapter. Nothing here may reference a private host or local path.
models:
  haiku:
    adapter: llm
    provider: anthropic
    model: claude-haiku-4-5-20251001
  sonnet:
    adapter: llm
    provider: anthropic
    model: claude-sonnet-5
  gliner25:
    adapter: span
    checkpoint: fastino/gliner2.5-multi-v1
    entity_confidence: 0.5
    attr_confidence: 0.5
  nuner:
    adapter: span
    checkpoint: numind/NuNER_Zero
    entity_confidence: 0.5
    attr_confidence: 0.5
```

Write `__main__.py` around three subcommands. `run` loads the corpus via `load_document_corpus` when `--corpus` names a directory of documents, builds each requested model through `build_arm`, runs them, scores with `score` plus `score_per_document`, and writes the report. `gold bootstrap` runs the named models and writes candidates through `merge_gold`. `gold verify` walks unreviewed facts disagreement-first, calling `accept` on each, and writes the file through `finalize` when done. **`gold verify` requires `--corpus` as well as `--gold`**: `accept(fact, *, docs)` checks every quote against the production verbatim gate, which needs the documents themselves — a verify command that could not load them could not perform the one check it exists for.

`--corpus` is **required** on all three subcommands — `run`, `gold bootstrap` and `gold verify` — with no default. `--models` defaults to nothing and must be given. Keep the existing ontology hard gate (`assert_renderings_agree`) before any run starts.

**A model that fails on every document fails the run loudly** — a silent zero is indistinguishable from "extracted nothing", which is the failure this project keeps meeting. A model failing on *some* documents is counted and the run continues.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_cli_contract.py -v`
Expected: PASS (3 passed)

Then the whole bench suite and the impacted lane:
```bash
.venv/bin/pytest tests/test_bench_*.py tests/test_bench_extraction_*.py -v
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_extraction/__main__.py scripts/bench_extraction/models.yaml tests/test_bench_cli_contract.py
git commit -m "bench: run, bootstrap and verify from one CLI over any corpus"
```

---

### Task 8: Build the gold set and take the first real measurement

**Files:** none created — this task runs the bench and records what it found.

**Interfaces:** consumes everything above.

Set `BENCH_CORPUS` to the directory of converted documents and `BENCH_GOLD` to where the gold file should live. **Both are outside this repo.** Do not commit either, and do not paste document contents into the report.

- [ ] **Step 1: Bootstrap gold candidates**

```bash
.venv/bin/python -m scripts.bench_extraction gold bootstrap \
    --corpus "$BENCH_CORPUS" --models haiku,gliner25 --out "$BENCH_GOLD"
```

Record how many candidates each model proposed and how many both agreed on. A very low agreement rate is itself a finding worth reporting.

- [ ] **Step 2: Verify the gold set**

```bash
.venv/bin/python -m scripts.bench_extraction gold verify \
    --corpus "$BENCH_CORPUS" --gold "$BENCH_GOLD"
```

Work disagreement-first. Report how many candidates were accepted, rejected, and edited, and how many were refused by the production gate — that last number is a measurement of the gate, not of the reviewer.

- [ ] **Step 3: Run the models**

```bash
.venv/bin/python -m scripts.bench_extraction run \
    --corpus "$BENCH_CORPUS" --gold "$BENCH_GOLD" --models haiku,gliner25,nuner
```

- [ ] **Step 4: Record what the real-scale corpus changed**

The previous experiment ran on 218-character documents; these average ~29,000 with roughly 9 chunks each. Report explicitly, with numbers:

- cost per document against the small-corpus figure,
- wall clock per document for each model,
- whether the prompt prefix caches at real document length (the small corpus measured `cache_read = 0`),
- whether relations spanning a chunk boundary are lost — a span model with a 2,048-word window and no sliding-window aggregation cannot see them, and a ~9-chunk document has ~8 internal boundaries,
- and the per-document spread, since the largest document is ~17x the smallest.

- [ ] **Step 5: Write up and commit the findings**

Append a `## Results` section to the spec with the measured tables. State plainly for each model whether the numbers support adopting it, and do not adjust a bar to fit a result — if a bar was wrong, say it was wrong and why, as a separate finding.

```bash
git add docs/superpowers/specs/2026-09-14-extraction-model-bench-design.md
git commit -m "docs: record the first real-corpus bench results"
```
