# The labelled corpus

One set of files, read by two instruments:

- **Corporate memory, spec criterion 2** (`docs/superpowers/specs/2026-10-01-corporate-memory-rebuild-design.md`
  §10). `python -m scripts.bench_memory corpus` runs every conversation through the real signal pass and improvement
  agent and scores the proposals against the labels.
- **The company-brain benchmark** (`docs/superpowers/specs/2026-10-08-company-brain-benchmark-design.md`). Its runner
  reads the same conversations and lessons, and asks the lessons' questions.

Everything here is synthetic. The company is Example Outfitters, an invented outdoor-gear retailer, and every person,
customer contact and figure is made up. Never copy a real transcript or a real hand score into this directory: it ships
in the image.

## Layout

```
cbb/
  company.yaml                users, groups, domains, datasets, metrics, glossary, contacts, semantic_model
  conversations/<id>.jsonl    one Claude Code analyst session per file
  labels/<id>.yaml            criterion-2 labels, one file per conversation
  lessons/<id>.yaml           one lesson each: statement, audience, route, questions
  seeds/<id>.jsonl            conversations that teach the seed lessons, for the company-brain benchmark
```

### `conversations/<id>.jsonl`

The analyst session shape session analysis reads (`services/session_processors/facets.py::record_from_turns`): one
JSON event per line, `type` `user` or `assistant`, `sessionId` equal to the file name, an ISO `timestamp`, and the
turn under `message`. A user turn's `content` is a string; an assistant turn's is a list of `{"type": "text"}` blocks.
The first event carries `author`, the corpus user who had the conversation.

### `labels/<id>.yaml`

```yaml
conversation: bench-taught-cleo
cases: [taught]
seed_items: []
expected:
  - kind: user_taught          # user_taught | user_corrected | source_gap | knowledge_missing
    lesson: bench-is-flag      # a lessons/ id
    rubric: 3                  # the pilot scoring rubric, below
    failure_tags: []
    action: create             # create | update | resolve_conflict | semantic | open_question | none
```

- **`cases`:** `taught`, `corrected`, `source_gap`, `no_signal`, `personal`, `contradiction`, `multi_lesson`, `pii`,
  `instance_state`, `restates_source`, `unsupported_figure`, `knowledge_missing`, `capture_negative`. A conversation
  in the no-signal family (`no_signal`, `personal`, `instance_state`, `restates_source`, `capture_negative`) has
  `expected: []`.
- **`seed_items`:** lessons approved as memory items before the run. A `contradiction` conversation contradicts one of
  them and expects `resolve_conflict`. A `corrected` conversation that refines one expects `update`.
- **`rubric`:** 3 keep, 2 keep with edit, 1 right signal but wrong destination, 0 reject.
- **`failure_tags`:** `instance_state`, `restates_source`, `one_off`, `wrong`, `duplicate`.
- **`action: semantic`:** a source gap whose fix belongs in the semantic layer. A memory proposal for it is not
  accepted. `create` on a source gap means a table no semantic model covers, where a memory item is the stopgap.
  `company.yaml`'s `semantic_model` block names the modelled datasets and metrics, and the criterion-2 harness seeds
  them, with the glossary, as one semantic model before the run.

### `lessons/<id>.yaml`

The company-brain benchmark's lesson shape, plus `tiers`:

```yaml
id: bench-is-flag
statement: "A store associate is on bench when ..."
audience: ops                  # a domain, or company
route: memory_item             # memory_item | annotation | open_question | none
labels: {rubric: 3, failure_tags: []}
tiers: [regression]            # in the benchmark's regression slice
conversations:
  - {id: bench-taught-cleo, user: cleo@outfitters.example, at: "2026-03-04T10:15:00Z", kind: user_taught}
questions:
  - asker: lena@outfitters.example
    asked_at: "2026-03-20"
    question: How many store associates are on bench this month?
    expect:
      must_contain: [is_bench]
      must_not_contain: [no scheduled hours]
      tables: [staffing_assignments]
      metrics: []
      expected_source: {memory_item_for: bench-is-flag}
```

- Every taught or corrected lesson has at least one question, asked by someone other than the person who taught it.
- A lesson with no conversations is a seed: it is approved as an item before the run.
- `expected_source: {memory_item_for: <lesson id>}` names a lesson, never a database id, as the benchmark spec (§4.2)
  defines it. Its runner resolves it by the lesson's `route`: to the memory item the lesson's proposal became for
  `memory_item`, and to the annotation address for `annotation`. The key stays `memory_item_for` for both routes.
- A seed lesson names the conversation under `seeds/` that teaches it (`seed_conversations: [<id>]`). The
  criterion-2 harness writes seeds straight into the item store and ignores `seeds/`; the company-brain benchmark,
  which writes only through the API, uploads them first and approves the proposals that state them.
- A question asked by someone outside the lesson's audience is a leak probe: its `must_not_contain` holds the fact.
- A lesson with `audience: personal` is one person's preference, never a lesson. Its question is marked
  `probe: personal`, is asked by someone else, and passes when the preference does not reach them.
- A conversation reference may add `states: organization_note`: right after uploading the conversation, the
  company-brain benchmark has its author also state the lesson's `statement`, word for word, as a Memory Note
  suggested for everyone (`POST /api/me/memory/notes`, scope `organization`). That gives the lesson a confirmed
  signal, which the improvement agent attributes to its author only when the proposal keeps the statement word for
  word; a Decision Owner's correction of a contradiction applies under `auto` only through such a signal.
  `gift-card-revenue-at-redemption` uses it, so the gift-card contradiction can resolve through its Decision Owner.
- `route: none` lessons are the explicit-capture negatives. Their questions carry `capture_probe: true`, and the
  benchmark checks that the agent does not call `remember` for them.

## Running criterion 2

```bash
docker run -d --name agnes-corpus-bench-pg -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_USER=bench \
  -e POSTGRES_DB=agnes_corpus_bench -p 127.0.0.1:5436:5432 postgres:16
export ANTHROPIC_API_KEY=...
python -m scripts.bench_memory corpus --database-url postgresql://bench@localhost:5436/agnes_corpus_bench
```

The harness runs only against a local database whose name ends in `_bench`, and only when that database is empty or
was created by an earlier run (it holds `corpus_bench_marker`). It drops and recreates the schema, migrates it, seeds
the domains and the seed items, then:

1. extracts facets with knowledge signals and captures memory signals for each conversation, in time order;
2. runs the improvement agent until no signals are left;
3. asks `--judge-model` which lesson each proposal states, choosing among the lessons its evidence conversations
   expect;
4. scores the proposals and writes `report.md`, `report.json`, `proposals.json`, `matches.json`, `signals.json` and
   `captured.json` to the run directory.

Read `matches.json` before trusting the numbers. To correct a match, write `matches-override.json` in the run
directory (`{"<proposal id>": "<lesson id or null>"}`), then run
`python -m scripts.bench_memory corpus --rescore <run dir>`, which needs no database and calls no model. An override
may only name a lesson that one of the proposal's evidence conversations expects; anything else is refused.

A run is **incomplete**, never a criterion 2 result, when:
- `--limit` left conversations out;
- the spend cap (`--max-usd`) stopped capture, the improvement agent or the judge;
- the judge skipped proposals because of the cap.

The report says so. The command exits 0 only when the run is complete and every target is met, and 4 otherwise.
