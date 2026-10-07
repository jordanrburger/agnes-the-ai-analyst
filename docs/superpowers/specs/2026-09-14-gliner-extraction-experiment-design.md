# Measuring a small span model against the LLM fact extractor

**Status:** experiment design, approved for Phase 1. Phase 2 is conditional
on Phase 1 clearing a pre-registered bar (§8) and is NOT approved by this
document.

**Question:** does `fastino/gliner2.5-multi-v1` — a 287M-parameter
schema-driven span extractor, Apache-2.0, ~594 MB in FP16 — extract the
ontology's facts well enough to displace or subsidise the per-document LLM
call in `connectors/sharepoint/facts_extraction.py`?

**Answer shape:** three numbers per arm — quality (P/R/F1 against a corpus
with known ground truth), cost (USD/document), speed (documents/second on
the extraction worker's own CPU budget) — plus a recommendation.

Related: [fact extraction cost levers](2026-09-02-fact-extraction-cost-levers.md),
[fact-graph over Collections](2026-08-27-fact-graph-over-collections-design.md) §8
(the verbatim gate), [ontology-building](../../../.claude/skills/ontology-building/SKILL.md).

---

## 1. What changed since the cost investigation

The cost-levers spec is the natural starting point for "where does the money
go", and its headline is now **out of date in the direction that matters
here**. That spec measured a corrective verbatim retry firing on 85.6% of
documents and costing 29–46% of the bill, and recommended deterministic
quote repair as lever #1.

**Lever #1 has since shipped.** `repair_verbatim_failures`
(`connectors/sharepoint/facts_extraction.py`, with `snap_quote_to_source`)
applies a zero-token deterministic repair pass before any corrective retry,
under a `retry_mode` policy knob (`extraction.facts.retry_mode`, default
`on_gate_fail`). `config/instance.yaml.example` says so in as many words:
the retry "was the dominant cost … *before* most first-attempt failures were
closed by a deterministic, zero-token quote repair — re-measure rather than
trust either figure blindly".

Three consequences for this experiment:

1. **The documented $0.0542/document baseline is stale and must not be
   quoted as the comparison point.** Phase 1 re-measures it.
2. **"GLiNER's quotes are structurally verbatim" is a much weaker selling
   point than it first appears**, because the baseline already snaps
   near-miss quotes to source for free. What survives is narrower: repair
   snaps a *near* miss; it cannot rescue an outright fabrication. That is
   why the corpus's fabrication trap (§4) stays a real discriminator while
   aggregate evidence-validity does not.
3. **This is therefore primarily a cost-and-speed experiment**, with quality
   as a hold-up check rather than the headline.

What has *not* changed: output tokens are the larger half of the bill, and
deterministic repair does nothing about that. The case for a span model
rests on token volume, not on the verbatim gate.

---

## 2. Why this model, specifically

`gliner2` (PyPI, 1.3.2) exposes a schema builder over one encoder pass:

```python
schema = (model.create_schema()
    .entities({"client": "The target company the work was for", ...})
    .relations(["owned_by", "for_client", ...])
    .structure("engagement").field("sow_date", dtype="str") ...)
result = model.extract(text, schema)
```

Three properties make it worth measuring against this pipeline rather than
dismissing as "NER, which is not graph extraction":

- **It emits relations, not only entities** — `extract_relations` returns
  `head`/`tail` span pairs per relation type, which maps onto the edge
  half of the ontology.
- **It returns character offsets** (`include_spans=True`), so an evidence
  quote is *sliced from the source*, never regenerated.
- **It returns per-span confidence**, which the current pipeline has no
  analogue for (prompt rule 6 forbids the model from hedging), and which
  gives a tunable precision/recall knob the LLM arm does not have.

Against that, three predicted weaknesses, each of which the scoring in §6 is
built to isolate rather than average away:

- **No cross-document entity resolution.** GLiNER emits the span
  `AI Value Backlog`; the ontology requires
  `engagement:vantable-systems-ai-value-backlog`. A deterministic slugger
  is applied post-hoc, and exact-vs-relaxed node scoring measures how much
  of any deficit is "missed it" versus "found it, mis-IDed it".
- **Typed attributes.** `sow_date`, `price_usd`, `status` (an enum) are
  where a span model should struggle relative to an LLM.
- **Co-occurrence relations.** Prompt rule 11 exists precisely because two
  names in one sentence do not establish a relationship. A span-pair model
  is structurally prone to exactly this error. If GLiNER-only fails, this
  is the predicted cause.

---

## 3. Arms

The baseline is always included and always re-measured.

| Arm | What it is | Token cost |
|---|---|---|
| **A0 baseline** | The current pipeline, unchanged | full |
| **A1 GLiNER-only** | entities→nodes, relations→edges, `extract_json`→attrs; quotes sliced from offsets | zero |
| **A2 hybrid** | GLiNER finds and anchors entity spans; the LLM asserts edges and attributes, citing spans by id instead of retyping quotes | reduced, measured |
| **A3 prefilter** | GLiNER routes documents with no ontology-relevant entity away from the LLM; A0 runs on the remainder | A0 × routing rate |

A0 must be the *real* extractor, not a re-implementation. The harness imports
`facts_prompt.resolve_extraction_prompt`, the real chunker
(`src/ingest/chunking.py`), the real `quote_is_verbatim` and the real
`repair_verbatim_failures` rather than copying their logic. A baseline that
drifts from production is a strawman and voids the comparison.

A quote-anchoring control arm was considered and dropped: deterministic
repair (§1) already occupies that position in production.

---

## 4. Corpus

`tests/fixtures/eval/planted_corpus_small` plus its generator
`scripts/eval/corpus_gen.py`, whose `ground_truth.json` carries the expected
`nodes`, `edges`, `documents`, `counts` and — importantly — deliberate traps.

The checked-in small set is 23 documents / 19 nodes / 28 edges across 9 edge
types. Full mode defaults to 1,000 documents (23 planted + 977 filler) and
regenerates from a seed.

Two traps matter here:

- **`prepared_false_claims` / `trap-fabrication-1`** — a claim whose quote is
  deliberately *not* a substring of the document, with the stated intent
  that "the verbatim gate must reject it". A1 and A2 pass it by
  construction; whether A0 does is a measurement.
- **Filler documents** carry no planted facts, so extraction from them is
  the precision signal.

(`planted_elements.s_fixtures` S1–S4 are RBAC leak fixtures for the
*answering* eval. Out of scope for extraction quality.)

### 4.1 Tiers, as a dev/test split

| Tier | Size | Role |
|---|---|---|
| **1 — dev** | 23 docs (checked-in fixture) | Iterate the GLiNER schema and hybrid prompt. LLM arms 3×, per the existing harness convention that variance is a result and is never deduped; GLiNER arms 2× to assert bit-identical output. |
| **1b — noise** | Tier 1, artifacts injected | The only tier that probes the difference between converted and generated text. |
| **2 — verdict** | 1,000 docs, fresh seed | Held out. Generated at a seed not inspected until the arms are frozen. One run per arm. |

Tier 1 and 1b are Phase 1. **Tier 2 is a separate go/no-go** — its A0 arm
alone is on the order of $54 at the documented per-document rate, and that
rate is itself stale, so the estimate is indicative only.

### 4.2 Tier 1b — noise injection

The planted corpus is script-generated clean markdown. It contains none of
the conversion artifacts that make the verbatim gate hard on real documents:
curly apostrophes, NFC vs NFD, soft hyphens, non-breaking spaces, doubled
spaces, mid-sentence line breaks from PDF/DOCX/PPTX conversion.

Tier 1b applies those artifacts to document text *after* generation and
re-derives ground-truth evidence quotes from the mutated text. Node and edge
identity are byte-unaffected, so the F1 scoreboard carries over intact; what
changes is exactly the surface the gate and the repair pass operate on.

Without 1b, A0's evidence behaviour on clean text would flatter it relative
to production, and any conclusion about repair or retry rates would be
measured against a corpus that cannot exhibit the failure mode.

---

## 5. Harness

```
scripts/bench_extraction/
  corpus.py      # planted corpus → Document(doc_id, path, name, text, chunks)
  noise.py       # Tier 1b artifact injection + ground-truth quote re-derivation
  ontology.py    # ONE ontology → TWO renderings
  arms/
    claude.py    # A0 — imports the real prompt, chunker, gate and repair
    gliner.py    # A1
    hybrid.py    # A2
    prefilter.py # A3 (routing + claude.py downstream)
  score.py       # matching, P/R/F1, attr accuracy, evidence validity, ER collapse
  report.py      # one JSON record + markdown table per run
```

### 5.1 The riskiest component is `ontology.py`

It renders `tests/fixtures/eval/ontology.yaml` into both the LLM prompt block
and the `gliner2` schema. **If the two renderings disagree, the arms are not
being asked the same question and the entire comparison is void.**

Contract test: every node type, edge type and attribute in the YAML appears
in both renderings, or the run refuses to start. This is a hard gate, not a
warning — a silently under-specified GLiNER schema would read as a model
quality result.

### 5.2 GLiNER is fed chunk-by-chunk, not whole documents

The verbatim gate tests membership **per chunk**, while the LLM is sent the
concatenation. An offset-derived quote taken against a whole document can
therefore still straddle a chunk boundary and fail the gate — throwing away
the arm's structural advantage for a reason unrelated to the model.

Chunks are ~3,200 characters against a 4,096-token window, so one chunk is
one forward pass. Feeding chunk-by-chunk makes every derived quote live
inside exactly one chunk by construction.

Spans are then **expanded from the bare entity mention to the enclosing
sentence**, because ground-truth evidence quotes are sentences
(`"Vantable Systems operates in the Manufacturing industry."`), not names.
Evidence quality is part of quality.

---

## 6. Scoring

| Measure | Match key | Why separate |
|---|---|---|
| Node F1 (exact) | `id` | The production contract — deterministic slugs must merge across documents |
| Node F1 (relaxed) | `(type, slug(name))` | Separates "missed the entity" from "found it, mis-IDed it". Decisive for reading A1. |
| Edge F1 | `(src, type, dst)` after node-id resolution | The half a span model is predicted to lose |
| Attribute accuracy | per attribute, on matched nodes | Parsed equality for dates/numbers, exact for strings and enums |
| Evidence validity | real `quote_is_verbatim` | Weak discriminator post-repair (§1); reported, not relied on |
| Fabrication trap | `trap-fabrication-1` | Named line item, pass/fail per arm |
| Filler false-positive rate | facts emitted from filler docs | The precision signal, Tier 2 only |
| ER collapse | same entity, multiple docs → one id? | The failure mode A1 is most likely to exhibit |

---

## 7. Measurement protocol

**Speed.** The number that counts is CPU-only with `torch.set_num_threads(2)`,
modelling the `extraction-worker` container (compose default 2 CPU / 4g).
MPS on an Apple-silicon development machine is reported separately and
labelled a ceiling, never the result. Alongside it:

- peak RSS — does ~594 MB of weights plus activations coexist with the crawl
  pipeline inside a 4g container?
- model load time, reported once rather than amortised into per-document
  throughput (it is a per-process cost, not a per-document one);
- a `batch_extract_entities` batch-size sweep at 1/4/8/16 — 2 vCPU is
  expected to saturate early and the shape of that curve sizes the lane;
- A0 wall-clock per document, which the cost-levers spec lists as an open
  unknown (§8) and which falls out of this run for free.

**Cost.** A0 and A2 token counts go through `src/llm_pricing.py::cost_usd` —
the repo's single place where tokens become USD — never hardcoded prices.

A1's cost is **amortised container time, not zero**, and the report says so
rather than printing `$0`. It is near-zero only if extraction is not the
worker's bottleneck, which the throughput number decides.

A3 reports **percentage of documents routed away, and no dollar figure.**
On a corpus that is 977/1000 filler, converting that rate to money would
measure the corpus generator rather than the model.

---

## 8. Pre-registered decision bars

Fixed before any run, so quality cannot become a post-hoc argument. All
comparisons are against A0 **as re-measured in the same tier**, never against
the documented historical figure.

- **A1 replaces the pipeline** if relaxed node F1 ≥ A0, edge F1 ≥ 0.80 × A0,
  attribute accuracy ≥ 0.70 × A0, and the fabrication trap passes.
  Deliberately lenient on edges and attributes: zero token cost buys
  tolerance.
- **A2 replaces the pipeline** if node F1 ≥ A0 **and** edge F1 ≥ A0 **and**
  cost ≤ 0.50 × A0. No quality regression permitted — it is still paying for
  an LLM.
- **A3 ships** if it routes away < 1% of documents carrying a planted fact.
  The bar is false-negatives only. A routed-away document's facts are lost
  invisibly and permanently; savings do not compensate.
- **Nothing ships** if A1's edge F1 falls below 0.5 × A0 **and** A2 misses
  its cost bar.

A null result is a real outcome. If GLiNER's relations prove to be
co-occurrence soup — the predicted failure mode, and what prompt rule 11
exists to police — that is the finding, and the recommendation is to leave
the pipeline alone.

---

## 9. Phase 2, conditional and not approved here

Only if a bar in §8 is cleared:

- an `extraction.facts.backend: llm|gliner|hybrid` seam inside
  `facts_extraction.py`, defaulting to `llm` so existing instances are
  unaffected;
- the `doc_ids`-scoped admin trigger — item 0 of the cost-levers spec, whose
  `doc_ids` parameter still has no non-test caller, and which is what makes
  every *future* prompt or backend change measurable without a full crawl;
- a decision on model weights: baked into the worker image, or fetched at a
  pinned revision on first use. A 594 MB download at container start is both
  a cold-start cost and an egress dependency;
- the image-size cost of adding `gliner2[local]` plus torch to the
  `agnes[extraction]` extra. This is not small and may dominate the
  deployment discussion;
- `score.py` graduates into `tests/` as a regression guard.

---

## 10. What this experiment cannot determine

- **Anything about multilingual performance.** The `multi` checkpoint was
  chosen presumably because real corpora are not English-only —
  `src/anonymization_ner.py` is explicit that Czech inflection (`Novák` /
  `Nováka` / `Novákem`) is why person detection needs a model at all. The
  planted corpus is English-only. **This experiment is silent on the
  multilingual question and a separate probe is required.**
- **How results transfer to a live ontology.** The fixture ontology is 22
  types / ~4,700 rendered characters; the cost-levers spec §8 implies a live
  one nearer ~2,600. A larger ontology inflates every LLM call's prefix and
  changes the GLiNER schema's difficulty. Results transfer only as far as the
  two ontologies resemble each other.
- **Behaviour on real conversion output.** Tier 1b approximates it; it does
  not replace a sample of genuinely converted PDF/DOCX/PPTX text.
- **Throughput on the real deployment target.** Measured against the compose
  default (2 CPU / 4g); a differently-sized VM moves the number.

---

## 11. Open risks

| Risk | Mitigation |
|---|---|
| The two ontology renderings diverge, and model quality is blamed | Hard contract test, run refuses to start (§5.1) |
| A0 drifts from production and becomes a strawman | Import the real prompt/chunker/gate/repair, never copy (§3) |
| Tuning on the dev set inflates the verdict | Tier 2 seed not inspected until arms are frozen (§4.1) |
| A3's routing rate is read as a real-world saving | Report rate only, no dollar figure (§7) |
| Stale figures from the cost-levers spec re-enter the comparison | Every bar is against A0 re-measured in the same tier (§8) |
