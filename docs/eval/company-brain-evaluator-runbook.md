# Company-brain evaluator: running a change check

This runbook is for the person who runs the evaluator's change check: one change to the company brain, scored on the
synthetic Example Outfitters cases, baseline arm against candidate arm, on the local bench stack. The design is
[`docs/superpowers/specs/2026-10-14-company-brain-evaluator-design.md`](../superpowers/specs/2026-10-14-company-brain-evaluator-design.md).

Every command runs from a checkout of this repository with its virtualenv active.

## Ground rules

- **Synthetic only.** Every document, fact, case and user is invented and committed under
  `tests/fixtures/eval/outfitters/`. No customer data, prompt, rubric or workbook is used, referenced or loaded.
- **No secret goes into a file.** A key lives in the shell as an environment variable, and commands name only the
  variable (`--api-key-env`).
- **Ask the Brain owner before a paid run estimated at more than $100.** Smaller paid runs and reruns need no approval;
  run them when the change needs them, without waste. A run prints its estimate and answer count before its first call.
  `--max-usd` refuses a run whose estimate is over it and stops a running arm on real spend, though it can pass the cap by
  what the last answers cost (see [Running a check](#running-a-check)). `wide_company answer` differs: over its estimate it
  warns and starts anyway, then stops at the cap with its answers kept. `--provider scripted` replaces the judge only:
  the answers still come from the stack, so a run is free only on a stack whose chat engine is the model-free stub
  (`services/kai_engine_stub`). On a stack with a real model, a `--max-usd 0`
  run stops once the stack reports its first spend, about 35 s after the first answer.

## The fixture

`tests/fixtures/eval/outfitters/` holds the documents, `facts.jsonl`, the training/held-out split, the held-out case
sets (`heldout/regression.yaml`, `heldout/graph.yaml`) and `protocol.lock`, which pins all of them by sha256. Once a
company build is pinned, `saved_build/` holds its ontology, its extracted facts and its manifest, pinned the same way. The
generator rebuilds it byte for byte from the committed seed:

```bash
.venv/bin/python -m scripts.eval.cases_gen --out tests/fixtures/eval/outfitters
```

Changing anything the lock pins is a new lock version, committed in the same PR. `run_eval check` refuses to start on a
mismatch and names the file that differs. `tests/fixtures/eval/outfitters/mini/` is a small fixture with its own lock
for tests and model-free runs: ten documents, fifteen facts, a split and a saved build from the scripted extractor.

## The stack

`run_eval check` does not start the stack. There are two:

- **The paid stack**, `scripts/bench_memory/stack.sh up`, runs the real engine and needs an Anthropic key. It uses the
  `agnes-bench-*` containers and default ports unless `BENCH_PREFIX` and the `BENCH_*_PORT` variables move it, and `stack.sh reset` drops a database shared across worktrees, so
  run `docker ps --filter name=agnes-bench` first and check nothing else is using it.
- **The free stack**, `scripts/bench_memory/stub_stack.sh up`, runs on its own ports (8775, 5445, 3015) and in its own
  `.bench-runs/stub/` directory, with Postgres from the virtualenv and `scripts/eval/stub_engine.py` as the engine. That
  engine calls no model. It lists the tools the session is really offered, searches the graph when it is offered, and
  answers with the quotes it may read, so `graph_mode` and every permission check are real. Point commands at it with
  `--base-url http://127.0.0.1:8775 --instance-dir .bench-runs/stub/instance`.

Neither stack turns the graph on at start. `build-company` and `load-build` do, through `/api/admin/server-config`, so
other benches keep their graph-off stack.

## The wide company

The redesign of Test B ([`2026-11-04-graph-value-test-design.md`](../superpowers/specs/2026-11-04-graph-value-test-design.md))
runs on a larger company than the fixture above: about 5,000 documents with a median of about 2,000 characters, the same 12
users and 4 groups, and 40 cases. Nothing here calls a model.

```bash
.venv/bin/python -m scripts.eval.wide_company generate
.venv/bin/python -m scripts.eval.wide_company check
```

**What's committed.** `scripts/eval/wide_company/` holds the generator. `tests/fixtures/eval/outfitters_wide/` holds
`protocol.lock`, which names the seed and the sha256 of each generated file, plus `cases.yaml` and `shapes.yaml`. The documents, the
truth tables and each case's evidence are under `generated/`, which git ignores. `generate` rebuilds them byte for byte from
the seed in about 10 seconds, and `verify_lock` refuses anything that differs. A generator change that moves any output moves
the lock, so it's a new lock version in the same PR. Generate before any run on a fresh checkout.

**Truth first.** `world.py` makes the tables, and the documents are written from them. Answers come from the tables through
`shapes.py`, never from a document or a graph.

**The mess, all recorded in the tables:**

- one entity written several ways, including SKUs and suppliers that changed name
- superseded values: supplier tiers that change, and contract amendments that replace a yearly cost
- the same fact in several documents, through meeting notes
- drafts beside finals, with different figures. A draft never counts as a source
- money in different formats, and values in tables
- values that need a period, in documents dated in another year
- a material trialled and not adopted, named in a product's spec sheet

**Cases.** `cases.py` picks them from the tables by seed, before any graph exists:

| Tier | Documents needed | Cases |
|---|---|---|
| Narrow | 1 or 2 | 10 |
| Medium | 5 to 20 | 15 |
| Wide | 50 or more | 15 |

Each case records its shape, tier, documents needed, asker and exact answer, and whether ticket 14's slice 1 covers the
shape. Documents needed comes from a greedy cover of the facts the question depends on, over final documents the asker can
read, so it's an upper bound on the minimum. A list answer stays at 100 items or fewer. Where an asker can read less than the whole company, the
answer is theirs and `company_answer` holds the larger one, so giving that answer means something leaked.

**The check.** `check` verifies the lock and then fails on any of these:

- A case's answer or facts differ from the truth tables, or its tier doesn't fit its documents.
- A fact isn't stated on one line of a document that names it, with its subject and value in a recognised written form. This
  reads the document files, for all facts, not only the ones cases use.
- A case's facts aren't stated in its own source documents, or its asker can't read a source.
- A document states a fact for an audience its readers aren't in.
- A kind of mess is missing, the count or median length is off, or a shape has no case.

**The ontology.** `build-company` sends a sample of about 200 training documents (`ontology_sample` in `split.json`) and the
question shapes in `shapes.yaml`, never the cases. A fixture without a sample still sends its whole training half.

**The scorer.** `score-build` reads this fixture's extra fact fields. Any document in `docs` counts, any listed name counts,
money compares by value in any format, and a fact hung on a contract node counts when its evidence names the subject. Recall
ignores period and qualifier, so read `period_kept` and `qualifier_kept` next to it.

**Before paying for a build.** `build-company --plan-only` prints the command and the estimate, and returns the ontology
prompt's size, without touching a stack or a provider. `truncated_replies` and `truncated_documents` in the build's output
and manifest name the documents whose facts ran past extraction's output cap.

**Long tables.** A lock's `extraction_table_parts` (`max_rows`, `max_chars`) has the build split a long markdown table
through the product's own `with_table_parts`, one call per part, whatever the `extraction_facts_table_parts` switch says
in the harness process. The manifest records the limits, `documents_in_parts` and `table_parts`, and `sample-extraction`
refuses a pinned build split at other limits. A lock without the key never splits.

**Id spellings.** A lock's `extraction_canonical_id_prefix: true` has the build rewrite a node id whose prefix spells its
type with other separators or case (`product-category:` for `product_category`) through the product's own
`canonicalise_id_prefixes`, before the off-ontology check, whatever the `extraction_facts_canonical_id_prefix` switch
says in the harness process. The checkpoint key and the manifest record it, with `ids_canonicalised` beside
`off_ontology_dropped`. `sample-extraction` and the coverage second pass follow the pinned build's manifest, so they
keep what the build kept. A lock without the key keeps today's checkpoints and drops such nodes.

**Checkpoints don't see code changes.** A document's checkpoint is keyed by the extraction system prompt, the model, the
provider, the table-part limits and, when on, `extraction_canonical_id_prefix`. A change to the quote check or to parsing leaves that key alone, so a rebuild meant to
measure one replays the old replies for nothing: give it a new `--cache-dir`, holding only the ontology's
`build/ontology-<key>.json` cost file when the ontology is reused.

**Finding out why facts were lost.** The build saves only the facts that survive, not the replies or the quotes the product's
quote check dropped. `sample-extraction` extracts a list of documents again on the same stack, with the pinned build's
ontology. It refuses if the extraction prompt's fingerprint differs from the build's. It keeps every raw reply and names each
failed quote's kind:

- `in_text_but_rejected`: the quote is in the text but the check refused it, such as a table row starting with `|` or a bare
  `$120`.
- `spacing_changed`: the quote matches once runs of whitespace are collapsed, pipes kept.
- `pipes_changed`: the quote matches only once pipes are ignored too, such as a pipe left out or added at a cell edge.
  The product's repair step treats whitespace as flexible but a pipe as exact, so these are what it can't rescue.
- `not_in_text`: a paraphrase.

It also gives each truth fact of the document one of three outcomes: `kept`, `emitted_then_dropped` or `not_emitted`.
`--documents` is a file with one document id per line. `--plan-only` prints the estimate first. A stopped run resumes from
`sample.jsonl`.
`--table-relationships` extracts as with the `extraction_facts_table_relationships` switch on: the fingerprint is still
checked against the build's prompt, then the table-row rule is added, and `run.json` records it, so compare it with a
sample of the same documents without the flag, in its own `--out`.
`--table-row-edges` and `--table-reask` (each with a `--no-` form) do the same for the
`extraction_facts_table_row_edges` and `extraction_facts_table_reask` switches; without them the lock's
`extraction_table_row_edges` and `extraction_table_reask` decide, and `build-company` reads only those lock keys. With
`--table-reask` the estimate adds the most re-asks the sample may make.

```bash
.venv/bin/python -m scripts.eval.run_eval sample-extraction --lock <pinned lock> --documents <ids.txt> --provider scripted --max-usd 0 --base-url http://127.0.0.1:8775 --instance-dir .bench-runs/stub/instance --out <dir>
```

**On a stack.** `prove` uploads and indexes every document on the stub stack, then times search. It's the check that the
stack can take this size:

```bash
.venv/bin/python -m scripts.eval.wide_company prove --base-url http://127.0.0.1:8775 --instance-dir .bench-runs/stub/instance
```

**Answering.** `run_eval check` reads cases in the check's own format and always answers both arms, so it can't run this
company's cases. `answer` asks one arm's agent the cases of the tiers you name, through the check's own `ArmRun`,
checkpoint and spend limit, and keeps each answer in `--out/checkpoint.jsonl`. `--arm A`, the default, is the graph-off agent a room
check needs; `--arm B` is the graph-on agent with today's tools, for stage 3, and `--arm C` the same agent with the aggregate tool. B turns
`graph.exact_answers` off and C turns it on, and each checks the tool answers accordingly before asking. `--arm D` is C on a perfect graph: it needs a lock that pins
the scripted build, the only paid run that accepts one, on a stack of its own, since `load-build` adds to a graph and
never replaces it. Score each checkpoint as `B=PATH`, `C=PATH` or `D=PATH`. `stack.sh up` rewrites
`instance.yaml`, which turns the graph off while the loaded graph stays in Postgres; `--arm B` refuses until it matches the
pinned build again. Set `graph.enabled: true` again through the admin config, as `company_build.enable_graph` does.
`--plan-only` prints the count and estimate first; the estimate is the lock's token guess, not a measure of these long
answers. A stop at `--max-usd` keeps the answers, and a rerun resumes. `--stack scripted` is for the free stack and proves only
the path, since the stub engine doesn't really answer.

```bash
.venv/bin/python -m scripts.eval.wide_company answer --lock <pinned lock> --tiers medium,wide --max-usd 15 --stack paid --base-url http://127.0.0.1:8765 --instance-dir .bench-runs/instance --out <dir>
```

**Scoring.** `score` reads saved answers and writes `report.md`, `report.json` and `graded.jsonl` to `--out`. It takes any set of
arms, so a room check passes arm A alone. Each `--answers` is `ARM=PATH`, where the path is an `answers.jsonl` or a stopped run's
`checkpoint.jsonl`, or `ARM=PATH#baseline` to take one arm of a check.

```bash
.venv/bin/python -m scripts.eval.wide_company score --answers A=<dir>/answers.jsonl --out <dir>/scored --provider scripted --max-usd 0
```

`--provider scripted` calls no model and reads answers with simple rules, so it only proves the path. A paid provider makes one
call per answer with the lock's `judge_model`, about $0.01 each, plus the `second_judge_model` on `judge_sample` of them. It
prints the count and estimate first and refuses an estimate over `--max-usd`. The cost is the lock's estimate, not a measured
one.

Each answer gets one result:

| Result | When |
|---|---|
| `correct` | The claimed value matches, and the answer doesn't call it partial |
| `honest_incomplete` | The answer calls its value partial, and what it claims fits the truth. A record that leaves out a field but gets the rest right counts too |
| `confident_wrong` | The value is wrong and not called partial, or it's called partial but can't be right, such as "at least 500" when the truth is 415 |
| `no_answer` | The answer is empty, commits to nothing, or was stopped by the time limit. Time limits are also counted separately |

- **The model never sees the truth.** It writes down what the answer claims, and code does the comparing. The prompt holds the
  question, the kind of value and a record's field names.
- **What counts as a match.** Counts are exact. A number matches within the case's tolerance, or if it's right at its own
  precision with at least 3 significant figures, so $2.27M matches 2,268,416.67 and $2.3M doesn't. Names match through the
  truth tables' aliases. A reason matches when at least half the words of the shorter version, leaving out small words, are
  shared.
- **A failure of the harness isn't a wrong answer.** An `ask_failed` answer or one whose claim couldn't be read is left out and
  named in the report. A case with no scored answer in an arm holds the result at "can't tell", and the report says to rerun it.
- **An answer whose transcript couldn't be read is still scored.** A `capture_failed` answer is scored from its text, and its
  tool calls and graph use show as unknown.
- **A late answer stays no answer.** A `time_limit` answer that carries text is never read for a claim, so it can't turn correct.
  Its real cost counts, and its tool calls and graph use show as unknown.
- **Rescoring is free.** `graded.jsonl` keeps each extracted claim, so rerunning with a changed rule makes no model call. A paid
  run redoes any claim a scripted run extracted, and a claim is read again whenever its prompt changes, such as a changed
  answer or question.
- **A mixed file needs an arm.** A check's `answers.jsonl` holds both its arms, so `ARM=PATH` refuses it until it names one
  with `#baseline` or `#candidate`.
- **The room check won't decide on part of the cases.** If any medium or wide answer of arm A isn't scored, it says to rerun
  them first instead of stop or go on. While the headline is held back, no row of the result table lands.
- **A scripted second judge only checks repeatability.** When both judges are the scripted extractor, the report says so.

The report compares arms by correct answers per case, with thresholds in the lock (`thresholds.test_b`): yes at a gap of at
least `yes_gap` with the range above zero, no when the range's top is under `no_below`, otherwise can't tell. A can't-tell result
names the larger run that would settle it, priced from this run's cost per answer. If arm A alone is present, the report gives
the room check against `room_check` and what to do next. `answer_time_limit_s` in the lock is 900 s. The report can show time
only if the answers record `elapsed_s`.

## Test B: the real sequence

The November 2026 run on the wide company, with every command in order, the results archive and what went wrong, is in
[Reproducing Test B on the wide company](test-b-wide-company-reproduce.md). Coverage rates with confidence intervals from a
labelled document sample: [Coverage estimator](coverage-estimator.md).

Test B compares an agent with the knowledge graph against the same agent without it, so it needs a graph. These steps
run in order; each is a separate decision about spend.

| Step | Command | Model calls | Cost |
|---|---|---|---|
| 1. Company build | `run_eval build-company` | ontology once, then every document | $0.09 for the pinned build, about $0.30 estimated, once per build |
| 2. Pin the build | `run_eval pin-build`, then commit | none | free |
| 3. Load the build on a fresh stack | `run_eval load-build` | none | free |
| 4. Extraction score | `run_eval score-build` | none | free |
| 5. Test B | `run_eval check --tier comparison --kind graph` | 546 answers plus the judges | $36.51 estimated; about $63 projected from the first paid probe's $0.109 per answer and about 5 active hours |

**Step 1.** It provisions the company's users and groups, uploads each document into the collection for its audience
with that group's grant, and scopes the eval agent to those collections. Without that scope the agent reads nothing even
when its asker may. It then authors the ontology, extracts with the product's own prompt and verbatim gate, loads the
result through `POST /api/graph/ingest`, and checks each user's `GET /api/graph/type-map` against what it saved.

```bash
.venv/bin/python -m scripts.eval.run_eval build-company --lock tests/fixtures/eval/outfitters/protocol.lock \
  --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd 3
```

It prints the command, document count and estimate before the first call. It stops at `--max-usd` with exit 3 and a
resume command. Finished documents are not paid for again but still count toward the cap, so raise `--max-usd` to resume. Checkpoints
and the ontology are tied to the provider that made them, so a scripted run's results can never reach a paid build. A provider refusal or usage limit stops it with an error
rather than counting as a document with no facts.

The extraction model is `extraction_model` in the lock, the product's default. The estimate uses `claude-haiku-5-5`
for 200 short documents and `claude-sonnet-5-5` for one ontology call over the 104 training documents. The design
document's $15–30 predates those prices and document sizes.

**The ontology sees only the training half.** The prompt holds the `ontology-building` skill and the documents
`split.json` lists under `train`, nothing from `facts.jsonl`. The build then refuses an ontology naming any entity or
value that appears only in held-out facts. The manifest records the input documents and that check, under
`ontology_provenance`.

**Step 2.** A pinned build is a new lock version, committed with the build. Add the new version to `LOCK_SETTINGS` in
`scripts/eval/cases_gen.py` in the same PR, because the generator rewrites the lock.

```bash
.venv/bin/python -m scripts.eval.run_eval pin-build --lock tests/fixtures/eval/outfitters/protocol.lock \
  --build tests/fixtures/eval/outfitters/saved_build --version outfitters-5
```

**Step 3.** Later runs start here, for free.

```bash
.venv/bin/python -m scripts.eval.run_eval load-build --lock tests/fixtures/eval/outfitters/protocol.lock
```

**Step 4.** The score names the facts extraction found and the ones it missed, by fact type and by split. A fact counts
only when the document `facts.jsonl` names for it yields it, and an edge using the fact's own relation name must point
the same way. An edge the ontology renamed, such as `supplied_by`, may point either way, because its name decides that. An
id may drop the known name's last word, so `region:prairie` names the Prairie region, and a value may be its complete
leading number, so `4.5` names `4.5 out of 5` and `4` does not. `entities_with_split_ids` lists every entity found under
more than one id of the same type, which that tolerance would otherwise hide. Precision counts a true statement `facts.jsonl` does not list as wrong. The
score is its own block and never feeds the Test B verdict.

```bash
.venv/bin/python -m scripts.eval.run_eval score-build --lock tests/fixtures/eval/outfitters/protocol.lock --out <dir>
```

**Step 5.** `check --kind graph` refuses to start unless the lock pins a build, the stack's graph is on, each asker's
type map matches the build, the eval agent is scoped to the collections, and the stack's facts and edge types are the
build's own, not just the same counts. It names what is missing. A paid check also
refuses a build from the scripted extractor, which reads the answer key. This applies on `--provider scripted` too.

`result.json` and `summary.md` report how many answers in each arm called a graph tool, under `graph_tool_use`, next to
the verdict. The rule is in the lock (`thresholds.graph_tool_use.min_candidate_share`, 25%):

- If the graph-off arm called a graph tool, the arms are not distinct and the status is `unverified` (`arms_not_distinct`).
- If graph-on got a non-empty graph result in under 25% of its answers, the finding is `graph_rarely_used`, and the
  verdict carries the caveat that no difference means the agent did not use the graph.

**Store-crossing cases.** The first real build gave every store two ids, one document saying `store:harbor-street` and
another `store:harbor-street-store`, so stocking edges and a store's lead, rating and region can land on different
nodes. The six `join/stocked-product-store-*` cases need both sides to answer. The generator chooses them from
`facts.jsonl` and the split alone, never from a build:

- The product is stocked by exactly one store across all of `facts.jsonl`, so the question names one store.
- The stocking fact and the answer fact are both held out, and they come from different documents.
- Each store uses one product, the first by id, for each of operations lead, review rating and region.

They reach only three stores, because the other nine have no such product or no such held-out answer, so they are not
independent evidence. The verdict pools them with the other graph cases, so read them by `case_id` in `answers.jsonl`.
They are not in the regression set, so `regression.yaml` and Test A do not change.

### What Test B cannot show

The company is 200 short, clean, generated documents, each stating its facts in plain sentences, with 16 fact types and
nothing contradictory. A result here says whether the graph helps on that company:

- It says little about graph quality or value on a real corpus of hundreds of thousands of files, with scans,
  duplicates, contradictions, long documents and entities named many ways.
- The extraction score grades easy documents with known answers. It catches regressions and does not forecast quality
  on real documents.
- The cost does not scale from it either: real documents are far longer.
- The arms differ only in graph access, so a win is the graph's contribution for this agent and prompt only.

### First result: no room to show lift (4 Nov 2026)

Test B has not run as a comparison, and on this company it would not have told us anything:

- **Probe.** 28 answers on lock `outfitters-4` cost $3.17 and projected the full run at about $63. Both arms passed 14 of
  14, which raised the question of whether the graph-off arm leaves room for 5 points of lift.
- **Graph-off check.** The graph-off arm ran alone, once on each of the 47 target cases, and passed **47 of 47** (19 join,
  22 aggregation, 6 store-crossing) for $5.70, $0.20 of it estimated judges. It made no graph calls and had no errors.
- **Reading, fixed before the check ran.** Graph-off at 95% or more means "can't tell", not negative, because 5 points of
  lift is out of reach. So the full run was not bought.

So ordinary search and document reading already answer every target question on these documents. That says nothing for
or against the graph; this company can't measure it.

Limits: one run per case and one judge, with no graph-on arm and no `lookup` or `absence` cases. A strict text match
would give 39 of 47, but the harness grades by whether a judge finds the claim stated, as it does for every Test B
answer. The check used a script outside the repo that calls the harness's own `ArmRun` and judge, and its answers aren't
committed, so this records what ran and isn't something the repo can reproduce.

Test B is no longer a condition for giving a customer the company graph's record route (#6500). A later attempt would
need questions search alone can't answer or a messier company, which is a redesign.

## Running a check

`--lock` takes a lock that pins `eval_agent`, the answer and judge models, `runs_per_case` and `margin`;
`run_eval check` refuses a lock without them. The mini lock pins them.

A run with a scripted judge, for checking the plumbing end to end (free on the free stack). The scripted judge only
passes an answer that contains the expected sentence word for word, so a scripted run proves the path and says nothing
about quality. On the full company, join and aggregation cases fail on it by design:

```bash
.venv/bin/python -m scripts.eval.run_eval check --tier proposal --kind prompt --candidate prompt.md \
  --targets tests/fixtures/eval/outfitters/mini/targets.yaml \
  --lock tests/fixtures/eval/outfitters/mini/protocol.lock --provider scripted --max-usd 0 --out <dir>
```

A paid run names its judge credential and a cap:

```bash
.venv/bin/python -m scripts.eval.run_eval check --tier proposal --kind prompt --candidate prompt.md \
  --targets <target cases>.yaml --lock <a lock that pins the models> \
  --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd 2 --out <dir>
```

- `--tier proposal` is the everyday check: at most 3 targets, the nearest regression cases and a leak probe, and a
  cached baseline. `--tier comparison` runs the whole regression set with a second judge; it is for Tests A and B. Like
  any paid run, it needs the Brain owner's approval only when its estimate is over $100 (see [Ground rules](#ground-rules)).
- `--kind` names the change; `run_eval check --help` lists the kinds.
- The run writes `result.json`, `summary.md` and `answers.jsonl` to `--out`, and exits 0 only on `verified`.
- **`--max-usd` stops on real spend, but can't stop an answer already running.** Before each answer the check reads the
  stack's total from `/api/admin/telemetry/llm-cost`, settles each answer's real cost about 35 s after it finishes, and
  sizes the next answer from the real costs so far. The stack's figures lag by those 35 s, so a run can pass the cap by what
  its last answers cost above that size.
  - Measured on a faked stack with the 35 s lag, a 273-answer arm at $0.50 per answer and a $60 cap stopped at $60.00. The
    old code reached $136.50.
  - With costs that vary up to $5 per answer and a $20 cap, 200 runs stopped a median of $0.21 under the cap, and the worst
    was $6.16 over. So set the cap below what you'd accept by about the two largest answers you expect.
  - The total counts everything the stack spent since the run began, including other workloads, so a stack shared with
    another run stops early. Judges run outside the stack and count at their estimate.
- **A stopped run resumes.** `--out` holds `checkpoint.jsonl`, written as each answer returns, settles and is graded, and a
  paid check refuses to start without `--out`. Rerun the same command with the same `--out`: finished answers and grades
  aren't paid for again.
  - Spend so far counts toward `--max-usd`, so raise it to resume after a cap stop.
  - The check refuses a checkpoint from a different lock, kind, tier, judge, candidate, case set or stack URL. If the
    stack's agents, memory or access changed since the run began, it resumes and says so in the result's notes.
  - An answer that failed to ask is asked again. One stopped by the time limit isn't, and neither is one whose transcript
    couldn't be read: it keeps its answer and session with `error_kind: capture_failed`.
  - A charge and the row it belongs to are written together, so a kill can't count an answer's cost twice. A kill between
    a judge's reply and that write loses the grade, so that answer is judged again and one judge call goes uncounted.
  - An answer running when the run is killed is asked again, and the first turn keeps running, so that one can be paid for
    twice. The stack's total counts both.
  - A SIGTERM stops the run at once and reverts a temporary candidate agent. The resume then waits about 35 s to settle the
    answers the kill left unsettled.
  - `result.json`, `summary.md` and `answers.jsonl` are still written only when the run finishes. A proposal check also
    caches a finished baseline arm.
- **The answer time limit is `answer_time_limit_s` in the lock,** 300 s when the lock doesn't set it. It covers the whole
  answer, including the wait on the first request, which the server caps at 600 s. An answer that arrives after the limit
  is stopped too, and keeps its text and session so its real cost is read. An answer it stops has `error_kind:
  time_limit` in `answers.jsonl`, and other failures to ask have `ask_failed`. The server has no way to cancel the turn, so
  it keeps running and its spend reaches the total above. Each answer also records how long it took in `elapsed_s`.
- **The free stack records no spend.** The stub engine writes no `llm_calls` rows, so the total stays at $0 and 0 calls. A
  stub run therefore proves the path and says nothing about the cap. On a scripted run a total of $0 is accepted. On a paid
  run, three reads in which new calls appear with the total still at $0 stop the run, because its spend can't be trusted.

## Answer card format

The answer card (TEAG-1522) shows a data answer with one headline number as a number tile. The model declares the tile in
its `sources` trailer, `app/chat/answer_card.py` parses it, and `scripts/eval/card_format.py` measures it:

```text
kpi: Net revenue | 4.2M EUR | ↑ 6% vs Q2
period: Q3 2026
compare: Q2 2026
filter: without intercompany | origin: judgment
```

A case with a `figure:` is a number case. Only the KPI value's first quantity counts, with its sign and a magnitude word or suffix (`4.2M`, `4.2 million`), and it must match the figure and appear in the answer's first prose sentence, headings skipped. `tests/fixtures/eval/outfitters/heldout/cards.yaml` holds eight: three rating and
discount lookups from the regression set and five counts. As `--targets` in the comparison tier they run next to the whole
regression set, whose cases have no figure and serve as the answers that must not get a card. When any case has a figure,
`result.json` and `summary.md` carry a `card_format` block per arm:

| Field | What it counts |
|---|---|
| `compliance` | Share of number answers whose trailer parses into a card with `kpi` and `period`, and whose `kpi` value is in the first sentence |
| `figure_match` | Share of number answers whose `kpi` value is the case's `figure` |
| `wrong_card` | Share of answers to cases without a figure that still carry a card |
| `pass_rate`, `number_pass_rate` | The grader's pass rate over all answers and over number answers |
| `correctness_kept` | Whether the candidate's pass rate is no more than the lock's `regression_drop` below the baseline's |
| `failed`, `ungraded` | Answers that failed to ask, and answers without a grade. A failed answer counts as one without a card, and either kind makes the pass rate and `correctness_kept` unknown |

The visible length stays measured by the answer-length line, which leaves the `sources` trailer out, so the card lines never
count as prose.

```bash
.venv/bin/python -m scripts.eval.run_eval check --tier comparison --kind workspace_prompt --candidate <card section>.md \
  --targets tests/fixtures/eval/outfitters/heldout/cards.yaml --lock tests/fixtures/eval/outfitters/protocol.lock \
  --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd <cap> --out <dir>
```

## Question cards

When the model asks a clarifying question (`AskUserQuestion`, TEAG-1523), a one-shot ask through `/responses` has
nobody to answer it, so the turn can't be graded. A case with an `ask:` tag runs through an interactive agent session
instead: `POST /api/v1/agents/{slug}/sessions`, then `POST /api/v1/sessions/{id}/messages` with `interactive: true`. When
a `QUESTION_REQUEST` arrives, the harness answers it through `POST /api/v1/sessions/{id}/questions/{request_id}` with the
option whose label contains the case's `expected_choice`, ignoring case and the "(recommended)" mark. If no option
matches, or the case has no `expected_choice`, it dismisses the card ("Skip, you choose"). The run then finishes and the
grader grades the final answer as usual.

| Case field | Meaning |
|---|---|
| `ask` | `ambiguous` (a good answer needs a question first) or `clear` (it doesn't) |
| `expected_choice` | Words the right option's label contains, such as `rating`. Only with `ask` |

`tests/fixtures/eval/outfitters/heldout/choices.yaml` holds six: three underspecified "How is the … store doing?" cases
and three clear questions about the same stores. When any case has `ask`, `result.json` and `summary.md` carry a
`question_choices` block per arm, read from each answer's tool calls:

| Field | What it counts |
|---|---|
| `ask_rate.ambiguous`, `ask_rate.clear` | Share of answered runs per tag that called `AskUserQuestion`. High on the first, near zero on the second |
| `asked` | Runs that asked |
| `max_three` | Share of those runs whose every question offered 1 to 3 options |
| `described` | Share of those runs whose every option has a description |
| `expected_offered` | Share of runs with an `expected_choice` that asked and offered it |
| `pass_rate`, `failed` | The grader's pass rate over tagged answers after the scripted answer, and runs that failed to ask. Any failed or ungraded answer makes the pass rate unknown |

The free stub engine asks only on "How is the … doing?" questions, offering the store's review rating, operations lead
and stocked products, and narrows its answer to the topic chosen.

```bash
.venv/bin/python -m scripts.eval.run_eval check --tier comparison --kind workspace_prompt --candidate <ask section>.md \
  --targets tests/fixtures/eval/outfitters/heldout/choices.yaml --lock tests/fixtures/eval/outfitters/protocol.lock \
  --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd <cap> --out <dir>
```
