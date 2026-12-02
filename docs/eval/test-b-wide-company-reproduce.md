# Reproducing Test B on the wide company

The stack this run used (`scripts/bench_memory/stack.sh` and `stub_stack.sh`, answering through the Kai chat engine)
was removed together with that engine, so the stack commands below record how the run was made and no longer run as
written. The build, load and scoring steps still apply against an instance whose chat runs on the docker provider.

This page lists every step of the November 2026 Test B run on the generated wide company (`outfitters_wide`), in order, so
someone else can repeat it or extend it. The ground rules, the scorer and each command's options are in the
[evaluator runbook](company-brain-evaluator-runbook.md).

## What it measured

Four arms answered the same cases, once each, with `claude-sonnet-5-5` and a $6 limit per answer.

| Arm | Agent | Graph | Medium correct | Wide correct | Confident, wrong | Cost per correct |
|---|---|---|---:|---:|---:|---:|
| A | graph off | none | 8 of 15 | 6 of 15 | 2 of 30 | $6.67 |
| B | graph on, today's tools | the real build | 6 of 15 | 3 of 15 | 8 of 40 | $2.27 |
| C | B plus `graph_aggregate` | the real build | 9 of 15 | 4 of 15 | 12 of 40 | $1.05 |
| D | C's agent and tools | a perfect graph from the truth tables | 15 of 15 | 13 of 15 | 1 of 38 | $0.62 |

The real build found 94% of facts and filed 865 entities under more than one id. D, on a graph with neither problem,
answered 93% of the medium and wide cases. So the gap between C and D is the graph's data, not the agent or the tools.
Each case was answered once, so a rerun moves several answers per arm. The C-against-A gap, −3 points with a likely
range of −23 to +17, can flip; D's lead over C is large enough to hold.

## What you need

- Read access to this repository and to keboola/ui. The engine image builds from keboola/ui at the commit
  `scripts/bench_memory/stack.sh` pins.
- Docker Desktop, `uv`, and an Anthropic API key in the checkout's `.env`. The stack reads it
  from a file you pass, and writes it to two local files while it runs.
- The results archive, `test-b-results-2026-11-10.tar.gz`, attached to Linear TEAG-1540. It holds both builds, every arm's
  answers and scores, the per-case coverage script and the run notes.
- About $180 for a full rerun of the answers, or nothing to re-score or inspect what already ran.

## 1. The company and the builds

The documents and truth tables are generated from a fixed seed into `tests/fixtures/eval/outfitters_wide/generated/`,
which git ignores. Generate them, then check them against the tracked `protocol.lock`:

```bash
.venv/bin/python -m scripts.eval.wide_company generate
```

```bash
.venv/bin/python -m scripts.eval.wide_company check --lock tests/fixtures/eval/outfitters_wide/protocol.lock
```

The builds also live in a git-ignored folder, `tests/fixtures/eval/outfitters_wide/builds/`. Two tracked locks pin them
by hash: `protocol.stage1r.lock` pins the real build, and `protocol.stage1d.lock` pins the perfect one. Extract them from
the archive:

```bash
tar xzf test-b-results-2026-11-10.tar.gz test-b/builds/stage1r test-b/builds/stage1d
```

```bash
mkdir -p tests/fixtures/eval/outfitters_wide/builds && mv test-b/builds/stage1r test-b/builds/stage1d tests/fixtures/eval/outfitters_wide/builds/
```

Both locks verify only if the builds match their hashes, so an edited or partly copied build is refused.

**To make your own real build** instead, run it on the free stub stack. It cost $3.46 with the $12 cap. A model doesn't
extract the same way twice, so expect a slightly different recall and a new lock:

```bash
env -u ANTHROPIC_BASE_URL bash scripts/bench_memory/stub_stack.sh up --agnes-port 8785 --pg-port 5455 --engine-port 3025
```

```bash
.venv/bin/python -m scripts.eval.run_eval build-company --lock tests/fixtures/eval/outfitters_wide/protocol.lock --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd 12 --base-url http://127.0.0.1:8785 --instance-dir .bench-runs/stub/instance --cache-dir <results>/stage1r-cache --out <results>/stage1r-build
```

Pin it as a new lock version with `run_eval pin-build`, on a copy of `protocol.lock`. The archive's `builds/stage1r-cache`
is not included, so a rebuild is always paid.

Score a build's extraction, which is free:

```bash
.venv/bin/python -m scripts.eval.run_eval score-build --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --out <results>/stage1r-score
```

The score includes case completeness, by tier and per case. A case is complete when the build yields every fact its
answer needs, and unsplit when none of those facts' entities appears under more than one id. Stranded facts are needed
facts that don't sit on the node holding most of their entity's needed facts, so a case complete on one node can be
answered from one node per entity. On the 30 medium and wide cases the real build has 16 complete, 3 complete on one
node and 0 unsplit; the perfect build has all 30 on every count.

To score a graph after it's loaded, for example after entity resolution merged nodes, name a variable holding the
stack's Postgres DSN. The graph is read only, and the score adds a `graph` section counted over its live nodes, with
the resolver's merges and any node that holds the names of two different known entities:

```bash
GRAPH_DSN=postgresql+psycopg://postgres@127.0.0.1:5455/agnes_bench .venv/bin/python -m scripts.eval.run_eval score-build --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --graph-dsn-env GRAPH_DSN --out <results>/stage1r-graph-score
```

`load-build` checks the loaded graph against the build. When the resolver merged nodes during the load
(`graph_auto_reconcile`), it reads the merge log, so `graph_merge_tools` must be on. Each type must then hold exactly
the build's count less the nodes merged away, and no asker may see more than the build.

### The next round: stage2 and a held-out company

- **Stage2** (`protocol.stage2.lock`) is `protocol.lock` plus a pinned ontology, `ontology.stage2.yaml`. That's stage 1's
  ontology with store sales and rating added, each with its fiscal year. A lock that pins an ontology builds with it
  and makes no ontology call. Stage2 also pins `extraction_table_relationships: true`, so its build extracts with the
  table-row relationships rule. The harness passes that to the product's `build_system_prompt`, because a build
  doesn't read the server's switches. On a checkout without the rule the build refuses, and `--plan-only` prints
  `table_relationships=on` and the rules' fingerprint. With the rule it estimates $10.61. Stage 1r stays as it is,
  so its numbers stay comparable.
- **The held-out company** (`tests/fixtures/eval/outfitters_wide_heldout/`) is the same generator and settings with
  seed 20261114, version `outfitters-wide-2-seed20261114`. Like the first company, its documents are git-ignored, so
  generate them before using its lock:

```bash
.venv/bin/python -m scripts.eval.wide_company generate --out tests/fixtures/eval/outfitters_wide_heldout --seed 20261114
```

Seeds 20261112 and 20261113 stop with "no case fits shape 8 in tier medium": the generator found no medium
intersection case for them. 20261114 is the first seed after them that fits every case.

Its `protocol.stage2.lock` pins the same ontology (a copy, `ontology.stage2.yaml`) and table-row relationships, so
the two stage2 builds differ only in the company. Run each build on its own stack from its own worktree, because
`load-build` adds to a graph and a stub stack's files live in the worktree.

## 2. The paid stack for arms A, B and C

Load the key into a temporary file with `envtool copy`, start the stack, and delete the file once `up` returns:

```bash
env -u ANTHROPIC_BASE_URL bash scripts/bench_memory/stack.sh up --key-from <key file> --ui-repo <keboola/ui checkout> --engine-model claude-sonnet-5-5
```

```bash
.venv/bin/python -m scripts.eval.run_eval load-build --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock
```

Loading takes a while and is free. It adds to whatever graph the stack already holds and never replaces it. So load a
build only onto a stack whose database is fresh, and never use `stack.sh reset`, which drops a database other runs may
share.

A verified load writes `graph_load.json` into the stack's instance folder: the build it loaded, the resolver's merges,
the names joined as written and the graph's counts. A graph arm accepts a graph with fewer nodes than the build only
when that report is for the same build and the counts still match it, so load a resolved graph through `load-build`
and leave it unchanged.

**`stack.sh up` turns the graph off** every time it runs, while the loaded graph stays in Postgres. `answer` refuses a
graph arm until the graph matches the pinned build again. Set `graph.enabled: true` through the admin config, as
`company_build.enable_graph` does, after every `up`.

## 3. The answers

Every arm uses the same command shape. `--max-usd` stops the run with every answer kept, and rerunning the same command
resumes it. A run asks one case at a time.

| Arm | `--arm` | `--tiers` | Answers | Paid in Nov 2026 | Cap used |
|---|---|---|---:|---:|---:|
| A (room check) | `A` | `medium,wide` | 30 | $93.45 | $194 |
| B | `B` | `narrow,medium,wide` | 40 | $36.40 | $140 |
| C | `C` | `narrow,medium,wide` | 40 | $21.95 | $100 |
| D | `D` | `narrow,medium,wide` | 40 | $22.85 | $30 |

```bash
.venv/bin/python -m scripts.eval.wide_company answer --arm C --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --tiers narrow,medium,wide --max-usd 100 --answer-budget-usd 6 --stack paid --base-url http://127.0.0.1:8765 --instance-dir .bench-runs/instance --out <results>/arm-c
```

- **A** is the graph-off agent and ignores the graph's switches.
- **B** turns `graph.exact_answers` off and **C** turns it on. Each checks the aggregate tool answers accordingly, and
  records the switch in its checkpoint, so neither resumes the other's answers.
- **D** needs `protocol.stage1d.lock` and a stack of its own (step 4). It is the only paid run that accepts the
  scripted build.
- `--answer-budget-usd` sets the test agent's run budget for the run, and puts back the earlier value at the end. An
  answer stopped by it counts as no answer.

## 4. A second stack for arm D

The perfect graph can't share a database with the real one. `stack.sh` keeps its state in the `.bench-runs/` of the
checkout it runs from, so make a second worktree, copy the git-ignored fixture into it, and give the stack its own name
and ports:

```bash
git worktree add --detach <second worktree> HEAD
```

```bash
rsync -a tests/fixtures/eval/outfitters_wide/generated tests/fixtures/eval/outfitters_wide/builds <second worktree>/tests/fixtures/eval/outfitters_wide/
```

In the second worktree, run `uv sync`, then:

```bash
BENCH_PREFIX=agnes-bench-d BENCH_AGNES_PORT=8766 BENCH_PG_PORT=5436 BENCH_GATEWAY_PORT=8601 BENCH_ENGINE_PORT=3001 env -u ANTHROPIC_BASE_URL bash scripts/bench_memory/stack.sh up --key-from <key file> --ui-repo <keboola/ui checkout> --engine-model claude-sonnet-5-5
```

```bash
.venv/bin/python -m scripts.eval.run_eval load-build --lock tests/fixtures/eval/outfitters_wide/protocol.stage1d.lock --base-url http://127.0.0.1:8766
```

To make the perfect graph from scratch instead, run `run_eval build-company --provider scripted --max-usd 0` on that
stack. It calls no model and reads the truth tables. Its largest documents take about 50 s each to load.

Then run arm D from either checkout, with `--base-url http://127.0.0.1:8766` and `--instance-dir <second worktree>/.bench-runs/instance`.

## 5. Scoring

Scoring calls a model to read each answer's claims: about $2.40 for all 150 answers from scratch, and nothing for
answers already graded. It keeps its grades in `graded.jsonl`, so copying an earlier `graded.jsonl` into `--out`
scores only the new answers:

```bash
.venv/bin/python -m scripts.eval.wide_company score --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --answers A=<results>/room-check-limited/checkpoint.jsonl --answers B=<results>/arm-b/checkpoint.jsonl --answers C=<results>/arm-c/checkpoint.jsonl --answers D=<results>/arm-d/checkpoint.jsonl --out <results>/scored --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd 5
```

`report.md` gives the pre-decided reading for each result. Two more readings came from reading the answers by hand:

- **Right values.** A hedged answer with the right value counts as honest-incomplete, not correct. The arms hedge at
  different rates, so the archive's notes also count right values whatever the hedge.
- **Coverage.** `score-build`'s case completeness gives, for each case, how many of its required facts the build is
  missing and how many of its entities have split ids. The 10 Nov notes split the cases into 19 and 11 by at most one
  missing fact; 16 have none missing. The archive's `scripts/case_coverage.py` gives the same counts next to each arm's
  result, with a scored `graded.jsonl` as its argument.

## 6. False merges: the adversarial variant

The default company holds no two different entities whose names collide under any resolution rule, so "0 false
merges" on it proves nothing. The adversarial variant adds 39 pairs of different entities, three of each kind, with
their documents. The kinds are:

- two people with one initial and surname, both written in full;
- the same, but one of the two is only ever written by initial;
- two materials whose names are permutations of each other;
- two products whose SKUs share their digits under different prefixes;
- a supplier and a store with one core name;
- a supplier's former name reused by a different supplier;
- two suppliers whose names differ only by legal form;
- two products that share an acronym, each in its own spec sheet;
- two people whose given name and surname are each other's ("Ellis Morgan" and "Morgan Ellis");
- two suppliers written "Trade of Place" and "Place Trade";
- two stores whose two place words are swapped;
- two products whose names are each other's words turned around, with different SKUs;
- two suppliers whose three-word names are each other's words turned around ("Corrow Union Bank" and "Union Bank
  Corrow"). The word-order key joins them, since no Identifying Attribute tells them apart; they are the planted
  pairs the shipped resolver is expected to get wrong.

The truth tables keep each pair as two entities and list the pairs in `generated/truth/collisions.jsonl`. The default
seed's files stay byte-identical. Generating the variant is free, and `outfitters_wide_adversarial/protocol.lock` pins
it:

```bash
.venv/bin/python -m scripts.eval.wide_company generate --adversarial --out tests/fixtures/eval/outfitters_wide_adversarial
```

Building it is paid, so to measure a rule set for free, `false-merges` lays each rule's keys over every written form in
the truth tables. With `--build`, it also replays the nodes and attributes of a saved build. It reports each rule's
false merges, split into the planted pairs by kind and the other, unplanted pairs. A written form that two entities
share, such as the acronyms, is left out and counted, since the node id itself merges those and no rule can split them.

```bash
.venv/bin/python -m scripts.eval.wide_company false-merges --lock tests/fixtures/eval/outfitters_wide_adversarial/protocol.lock --build tests/fixtures/eval/outfitters_wide/builds/stage1r
```

The strict-name, qualifier-order, initials and Identifying Attribute keys follow the definitions of entity resolution
in [pull request 7212](https://github.com/keboola/agnes-the-ai-analyst/pull/7212). `initials` is the guarded rule, which joins an initial to a full name only when one full name holds it, and
runs with the name-order keys it ships with. `initials_unguarded` joins every pair that shares an initial and surname.
`word_order_rotation` is the shipped word-order key alone, and the last row runs the shipped resolver itself, with the
fixture's Identifying Attributes and every guard, over the same written forms.

`registry-namesakes` asks the same question for registry-first resolution:

- what happens when a list of rows holds one entity and a written form of its namesake is resolved against it;
- what happens when the list holds both entities.

It reports each case kind before and after the list lookup, and how the list's `core_of` compares with the name rules. It calls no
model. Results and method:
[map ticket 05](../superpowers/maps/company-graph/issues/05-entity-resolution-across-sources.md).

```bash
.venv/bin/python -m scripts.eval.wide_company registry-namesakes --lock tests/fixtures/eval/outfitters_wide_adversarial/protocol.lock
```

## When things go wrong

- **Docker Desktop stops.** Both stacks fail with 500s. Relaunch Docker, start the `-pg`, `-gateway` and `-engine`
  containers, and rerun the same `answer` command. Answers that failed are asked again, and answers cut off mid-stream
  show as harness failures, which aren't scored.
- **A graph arm refuses with "the stack's graph is off".** `stack.sh up` ran since the last load; turn the graph back on.
- **An answer passes its limit by one model call.** The engine checks the run budget between calls, so a stopped answer
  can cost a little over `--answer-budget-usd`. The stack meter, read at the start of each run, is what the cap counts.
- **When you stop a stack**, kill its uvicorn, and delete
  `.bench-runs/instance/agnes.env`. It holds the key.
