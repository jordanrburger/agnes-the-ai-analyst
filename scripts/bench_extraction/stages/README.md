# Bench stages — judges behind an extractor

A **stage** cannot extract. It rules on candidates a base arm already produced,
and reaches the bench through an adapter that wraps that base arm, so the
stage satisfies the same `Arm` protocol and is scored by the unchanged
`score()`.

## Jev (`stages/jev.py`, `adapters/jev.py`)

[Jev](https://typesafe.ai) (TypeSafe AI) is a "System One" model: it returns
typed, calibrated judgments — a probability, a choice, a score — rather than
text. It has two roles here:

| stage | where it runs | what it does |
|---|---|---|
| `gate` | `run()`, per document | drops an edge the document it was cited from does not **state** |
| `adjudicate` | `finalize()`, once per corpus | merges entity ids that name the same real-world entity |

Adjudication needs the whole corpus, because one entity is usually mentioned in
several documents, so it uses the runner's optional `finalize(results, docs)`
hook. The merge map is computed corpus-wide and applied to every per-document
result, so the per-document breakdown agrees with the aggregate.

```bash
uv pip install '.[jev]'          # the SDK is an optional extra, not in `dev`
export TYPESAFE_API_KEY=...
python -m scripts.bench_extraction run \
  --corpus tests/fixtures/eval/planted_corpus_small \
  --gold tests/fixtures/eval/planted_corpus_small/ground_truth.json \
  --models haiku,haiku+jev-gate,haiku+jev --out /tmp/jev-bench
```

Listing `haiku` beside its stages costs **one** Haiku pass: within a run, each
declared extractor is built once and memoised per document, so every stage is
scored on exactly the base output it judged. That is what makes the comparison
paired — see *Results*.

Each model's `cost_usd` and wall-clock `seconds` are what that model costs run
**alone**, including its base — the figure to compare models by. They are not a
breakdown of one run: rows sharing a base must not be summed.

The scoreboard's `cost_usd` covers the base arm only. Jev isn't in
`src/llm_pricing`, and folding its tokens in would price them at the base
model's rate; its token usage is printed to stderr.

## Results

All on the planted corpus (`tests/fixtures/eval/planted_corpus_small`: 23
synthetic documents, 28 truth edges), `jev-1.13.0`, Haiku 4.5 as the base.

**Recorded run** — frozen in `tests/fixtures/eval/jev_replay/` and pinned by
`tests/test_bench_jev_replay.py`:

| | P | R | edge F1 | node F1 | ER |
|---|---:|---:|---:|---:|---:|
| Haiku alone | 0.317 | 0.464 | 0.377 | 0.417 | 0.000 |
| + gate (`supported ≥ 0.5`, fixed in advance), as recorded | 0.429 | 0.429 | 0.429 | 0.417 | 0.000 |
| + gate, per citation — what the adapter computes | 0.414 | 0.429 | **0.421** | 0.417 | 0.000 |
| + adjudicate, single linkage (fixed in advance) | 0.364 | 0.429 | 0.393 | 0.400 | 0.917 |
| + adjudicate, complete linkage (chosen after the above) | 0.333 | 0.429 | 0.375 | 0.435 | 1.000 |

Node F1 is the relaxed `(type, name)` match; ER is the two-sided entity-resolution
score described under *Scoring merges* below. The second table predates it.

**A second, live run through this CLI**, with a fresh Haiku sample:

| | P | R | edge F1 | node F1 |
|---|---:|---:|---:|---:|
| Haiku alone | 0.389 | 0.500 | 0.438 | 0.400 |
| + gate | 0.433 | 0.464 | 0.448 | 0.400 |
| + gate + adjudicate (complete) | 0.433 | 0.464 | 0.448 | 0.375 |

The recorded run gated the corpus-merged result, judging each edge only
against its *first* cited document; four of its 41 edges cite more than one.
The adapter gates per document, so every citation is judged against its own —
the per-citation row, which the replay test also pins (the six citations never
judged in the recording are frozen beside it). The difference is one edge a
later document states and the first does not.

Cost is negligible: under a cent of Jev per corpus pass at TypeSafe's stated
price, at ~0.27 s p50 per call.

### What that shows

- **The gate reliably raises precision** (+0.097 and +0.044 across the two
  samples, per citation); the F1 gain depends on the sample (+0.044, +0.010)
  because it sometimes costs a true edge. It catches the right errors — "two names in one
  sentence" misattributions — and its probabilities rank edges well: precision
  rises monotonically with the threshold.
- **The base model's own variance is larger than the gate's effect.** Haiku's
  edge F1 on this same corpus has measured 0.492, 0.377 and 0.438 across runs.
  A stage compared against a *different* sample of its base measures that
  noise — which is why stages share their base (above).
- **Adjudication's pairwise judgments are good, but its clustering decides the
  outcome.** It resolves the corpus's planted entity-resolution trap and refuses
  to merge two clients' identically named engagements — but under **single**
  linkage one ambiguous id judged the same as both chains them into a single
  entity. **Complete** linkage prevents that, and must be declared explicitly.
- **Adjudication is now scored for the planted trap, not for every merge.**
  The scorer resolves the trap through the manifest, so the expected merge no
  longer costs node F1 and no longer depends on which spelling survives; and
  the ER score separates a stage that left the trap unresolved (Haiku alone,
  0.000) from one that resolved it and collapsed two clients' engagements
  (single linkage, 0.917) from one that did neither (complete linkage, 1.000).
  A correct merge *outside* the trap manifest still scores by exact id — the
  complete-linkage run merges the Osprey engagement into
  `engagement:ai-value-backlog-osprey`, correct but not the answer key's
  spelling — because the scorer only reads the stage's merges for ER, not for
  node and edge matching.
- In the live run, adjudication also moved attributes (`price_usd` accuracy
  1.0 → 0.0), consistent with an ambiguous id landing on the wrong engagement.
  The CLI keeps scores, not raw arm output, so that could not be confirmed.

## Scoring merges

`score()` never aliases the ground truth. It canonicalises ids on both the
predicted and the truth side through the trap manifest
(`planted_elements.traps.entity_resolution`: each `variant_id` maps to its
`canonical_id`) before matching, so resolving the trap — in either spelling —
is neutral for node, edge and attribute scores, and leaving it unresolved is
neutral too. Relaxed node matching maps the variant's name through the same
manifest.

Entity resolution is reported separately, because exact ids cannot see it:

| field | meaning |
|---|---|
| `er_under_merge` | the trap's variant and canonical are both present and no predicted entity holds both (1.0) |
| `er_over_merge` | share of predicted entities that hold rows of two different truth entities, including two entities that share a name |
| `er_collapse` | `(1 - under) * (1 - over)`; 1.0 only when the trap is resolved and nothing was over-merged |
| `er_purity`, `er_conflict_rate_per_1000_docs`, `er_orphan_rate` | EQ9 from `scripts/eval/metrics.py`, computed over the predicted entities |

A predicted row is tied to a truth entity by its name, narrowed by the
documents it cites when several truth entities share a name. When that still
leaves more than one candidate, or the row has no usable name, the `merged_from`
id `apply_merges` stamps on every node it rewrites decides (when it is a truth
id), then the row's own id. A row none of these identifies is not scored for
ER. A name match backed by the row's cited documents wins over `merged_from`,
so a merge that corrects a misidentified row does not count as an over-merge;
when no name match shares a document with the row but the `merged_from` entity
does, `merged_from` wins, so a wrong merge of a misnamed row is still seen. `er_purity` assigns each
predicted entity to the one truth entity most of its rows belong to (ties go
to the smaller id; a trap variant counts as its canonical), so a cluster that
holds two truth entities earns credit for only one.

## Two decisions made in `models.yaml`, not as defaults

- **Stated, not inferable.** The gate asks whether the cited document *states*
  the relationship. The planted answer key sometimes credits a relationship that
  is only inferable (an engagement named after its client), and the gate drops
  those. Which bar you want is a product decision.
- **Linkage.** An `adjudicate` stage is refused unless it declares `linkage`.

## Caveats

- **Scale.** Planted documents average ~220 characters. Real documents are two
  orders of magnitude longer, and TypeSafe documents accuracy degrading as
  irrelevant state grows, so a real-document run would need windowing and may
  not reproduce these numbers.
- **Small N.** 28 truth edges: one edge moves F1 by ~0.015–0.03.
- **Circularity.** If Jev ever decides what enters a gold set, every later run
  measures agreement with Jev, not accuracy. It may *sort* a review queue — with
  its scores hidden from the reviewer — but a human signs the gold.
