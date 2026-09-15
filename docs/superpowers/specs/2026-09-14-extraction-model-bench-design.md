# A reusable bench for extraction models

**Status:** design, approved for implementation. Supersedes the single-model
experiment in [2026-09-14-gliner-extraction-experiment-design.md](2026-09-14-gliner-extraction-experiment-design.md),
whose results motivate it.

**Goal:** make "how does model X do at fact extraction on our ontology?" a
config entry and one command, instead of a project.

**Scope:** a thin vertical slice — enough harness to run three models
end-to-end over real documents against a human-verified gold set. Fine-tuning
is explicitly out of scope and gets its own spec (§8).

---

## 1. Why this exists

The first experiment answered one question about one model, and the answer was
negative: Haiku beat `fastino/gliner2.5-multi-v1` on every quality dimension,
and all four proposed adoption shapes missed pre-registered bars. That result
is useful. What was expensive was that answering it took a bespoke build.

Two things from that build are worth keeping. The `Arm` protocol
(`run(doc) -> ArmResult`) is already a model-adapter contract, and the scorer
already measures exact/relaxed node F1, edge F1, per-attribute accuracy,
evidence validity against the real production gate, entity-resolution collapse
and a fabrication trap. What it lacked was a way to declare a model rather
than write one, and a corpus worth measuring on.

Three findings shape this design:

- **Document scale dominates.** The planted corpus averages 218 characters per
  document; the real documents average **29,200** — 134x larger, ~9 chunks
  each. Cost, speed and chunked extraction are all unmeasurable at the small
  scale, and every quality number from it should be treated as provisional.
- **The ontology is not a variable.** The real `ontology.yaml` and the eval
  fixture carry the same 10 node types and the same edge types. A caveat the
  first spec carried about ontology divergence is retired.
- **Harness defects are silent and biased.** Nineteen were found in the first
  build, essentially all of which would have reported a believable wrong number
  rather than failing, and nearly all of which penalised the challenger. The
  incumbent inherits production's real code paths for free; the challenger
  gets whatever the harness remembered to give it. Design accordingly.

## 2. What is being built

| | |
|---|---|
| **In** | model registry, two generalised adapters, a document-directory loader, gold bootstrap + verify, per-document scoring |
| **Out** | fine-tuning, training-data generation, web UI, corpora we do not have |

## 3. Where things live

All harness code stays in this repo under `scripts/bench_extraction/`,
parameterised by `--corpus PATH` and `--gold PATH`.

**Real documents and their gold labels never enter this repo.** It is the
public source-available distribution; nothing customer-specific belongs in
code, config, fixtures, or commit messages. This is also the right factoring —
a benchmark should not know whose documents it is reading.

A contract test asserts no default corpus path escapes the repo, so a
convenience default cannot quietly become a leak.

## 4. The model registry

Models are declared, not written:

```yaml
models:
  haiku:    { adapter: llm,  provider: anthropic, model: claude-haiku-4-5-20251001 }
  sonnet:   { adapter: llm,  provider: anthropic, model: claude-sonnet-5 }
  gliner25: { adapter: span, checkpoint: fastino/gliner2.5-multi-v1,
              entity_confidence: 0.5, attr_confidence: 0.5 }
  nuner:    { adapter: span, checkpoint: numind/NuNER_Zero }
```

Two adapters sit behind the **existing** `Arm` protocol:

- **`SpanAdapter`** generalises today's `GlinerArm`: a checkpoint id, a small
  loader registry (gliner2 today, extensible), chunk-by-chunk feeding, quotes
  sliced from character offsets, ontology-typed endpoint validation on every
  edge, and confidence floors.
- **`LlmAdapter`** generalises today's `ClaudeArm`: a provider and a model, the
  ontology-derived system prompt, NODES/EDGES parsing, and the real production
  verbatim gate including deterministic quote repair.

Adding a model is a config entry. Adding a *category* of model is one adapter.

Two properties carry over from the first build and are non-negotiable, because
each was a measured defect there:

- **Every adapter receives the same ontology, with descriptions.** The span
  adapter must be handed the name→description mapping, not bare type names.
  Giving one arm a richer ontology than another means they are not being asked
  the same question, which voids the comparison — and the type-name coverage
  check cannot detect it.
- **Every LLM adapter uses the same caching posture.** A cached baseline
  against an uncached challenger is a cost comparison of the harness.

## 5. The corpus loader

```python
load_document_corpus(docs_dir: Path, gold: Path | None) -> (list[Document], dict | None)
```

Reads a directory of converted markdown, deriving `doc_id` with the same
`sha256(content)[:16]` rule the existing loader uses, so ids stay stable and
line up with an existing crawl manifest.

The gold file uses the same nodes/edges/evidence shape as the planted corpus's
`ground_truth.json`, so **one scorer serves both corpora**. There is no second
scoring path to keep honest.

Two behaviours are inherited deliberately: a non-markdown file routes through
the production text extractor and yields empty text when it has no text layer
(never a raw-byte decode), and documents sharing a `doc_id` — byte-identical
files at two paths, which real crawls produce — resolve to one entry.

## 6. The gold set

```
bench gold bootstrap --corpus PATH --models haiku,gliner25 --out gold.json
bench gold verify --corpus PATH --gold gold.json
```

**Bootstrap** runs the configured models and merges their output into candidate
facts, each tagged with its agreement level (both / one / other). The review
file is ordered **disagreement first**: unanimous facts are usually right and
can be skimmed, so human attention goes where it is worth most.

**Verify** requires the corpus as well as the gold file: every accepted quote is checked
against the production gate, which needs the documents themselves. It is a terminal
accept/reject/edit loop. For ~8 documents and ~150
facts that is cheap to build and cheap to run; an HTML reviewer is not yet
worth it.

**Every accepted fact's quote is checked against the production verbatim gate
on save.** A gold set cannot contain evidence production would reject. This is
exactly the defect that gave the planted corpus a 0.957 evidence ceiling; here
it is caught at authoring time instead of mid-experiment.

### 6.1 Growability is a requirement

Eight documents proves the loop and is too thin for confident F1 — several
ontology types will have one or two instances. The corpus must grow before any
fine-tuning result means anything, so:

- bootstrap is **incremental** — a reviewed fact is never re-proposed or
  overwritten, so re-running over a grown corpus only surfaces what is new;
- adding document nine costs one bootstrap run and one review pass.

(An earlier draft required gold to be stored one file per document "so files
merge without conflict". That rationale does not hold: the gold file lives
outside this repo and is never in git, so there are no merge conflicts to
avoid. A single file plus an incremental merge gives the same growability
without the extra machinery.)

## 7. Scoring

The existing `score()` works unchanged against a matching gold shape:
node F1 exact and relaxed, edge F1, per-attribute accuracy, evidence validity
against the production gate with its citation count, entity-resolution
collapse, and the fabrication trap where the corpus carries one.

One addition: a **per-document breakdown**. With 8 documents an aggregate hides
everything, and the documents range 4k–71k characters — the largest is 17x the
smallest, so a single hard document can dominate a mean.

**Error handling.** A model failing on one document is counted and the run
continues, matching production's posture that one bad document must not cost a
corpus its pass. A model failing on *every* document fails the run loudly: a
silent zero is indistinguishable from "extracted nothing", which is the failure
mode this project keeps encountering.

**Testing.** Adapters get fake-model tests mirroring the real API response
shapes — the pattern that caught four defects in the first build, where a fake
mirroring a convenient contract rather than the real one was itself the bug.
The registry gets a test asserting every declared model instantiates. The gold
format gets a round-trip test. The loader keeps the doc_id-stability test that
caught a duplicate-file defect.

## 8. Fine-tuning — deliberately deferred

The ambition is a fine-tuned span model close enough to Haiku on node and edge
F1 to win on cost and speed: **within 10–15% of Haiku's F1, at zero token cost
and roughly 10x throughput**. That is a plausible distillation target on a
narrow fixed schema, and the economics flip decisively at 100k documents.

It is deferred, not dismissed, for two reasons. Evaluating a fine-tune requires
the gold set and the registry this spec builds — without them a training run is
unmeasurable. And measuring two or three off-the-shelf models first may move
the target: if a larger off-the-shelf checkpoint already closes most of the
gap, the fine-tuning case changes shape before anything is spent on it.

When written, that spec covers teacher-labelled training data over many
documents (large and noisy), evaluation against this small human-verified gold
set (the two artifacts have different quality bars), the training loop, and a
pre-registered bar in the same form as the first experiment's.

## 9. What this design cannot tell you

- **Statistical confidence.** Eight documents is a loop-proving corpus, not a
  significance test. Treat differences under roughly 10% as noise until the
  corpus grows.
- **Multilingual behaviour.** Untested, and still untested after this. The real
  corpus contains some diacritics; whether it contains genuine non-English
  prose is unknown, and the model chosen for the first experiment was the
  multilingual checkpoint for a reason nobody has yet verified matters.
- **Anything about production throughput.** Wall clock is measured on a
  development machine with threads pinned to approximate a worker container.
  That is an estimate, not a deployment measurement.
