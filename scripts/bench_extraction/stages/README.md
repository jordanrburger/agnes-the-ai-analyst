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

| | P | R | edge F1 | node F1 |
|---|---:|---:|---:|---:|
| Haiku alone | 0.317 | 0.464 | 0.377 | 0.440 |
| + gate (`supported ≥ 0.5`, fixed in advance), as recorded | 0.429 | 0.429 | 0.429 | 0.440 |
| + gate, per citation — what the adapter computes | 0.414 | 0.429 | **0.421** | 0.440 |
| + adjudicate, single linkage (fixed in advance) | 0.364 | 0.429 | 0.393 | 0.391 |
| + adjudicate, complete linkage (chosen after the above) | 0.333 | 0.429 | 0.375 | 0.426 |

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
- **Adjudication cannot currently be scored.** The bench matches ids exactly,
  so it penalises the planted trap's *correct* merge, and a correct merge only
  earns edge credit if its surviving id happens to be spelled the way the answer
  key spells it. With that spelling, complete linkage reaches edge F1 0.469 and
  is the only lever measured that raises recall (0.464 → 0.536). See
  **#2957** — until that lands, don't read adjudication numbers as quality.
- In the live run, adjudication also moved attributes (`price_usd` accuracy
  1.0 → 0.0), consistent with an ambiguous id landing on the wrong engagement.
  The CLI keeps scores, not raw arm output, so that could not be confirmed.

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
