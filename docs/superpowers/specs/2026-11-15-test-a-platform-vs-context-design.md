# Is the value in Agnes or only in the context? Design of Test A

Status: frozen on 15 November 2026. Jordan accepted the thresholds and OKed the pilot that day, through the brain
coordinator. Each later paid stage needs his OK on its exact command, cap and count.
Ticket: [TEAG-2022](https://linear.app/keboola/issue/TEAG-2022/test-a-design-and-cost-is-the-value-in-agnes-or-only-in-the-context).
Company Brain Blueprint §05, first question.

## Where it stands

| Step | State |
|---|---|
| Design | This document. The thresholds and arms are frozen in `tests/fixtures/eval/test_a/protocol.yaml` and `plain_arm.yaml` |
| Harness for the pilot | Built in the same PR: the plain-Claude arm (`wide_company plain`), right values in the scorer, planted judge controls, the Test A report. Proved end to end on a stub `claude` with zero model calls |
| Stage 1, pilot | Done 16 Nov, about $1.69 in all. The first run failed in the harness ($0.08); the second ran clean. Plain Claude got 5 of 10 right values for $1.09, against 6 of 10 for Test B's arm A ($23.10) and 4 of 10 for arm C ($9.00) on the same cases. Decides nothing |
| Stage 0b, the held-out companies and their data layer | Built 16 Nov, free, in the PR stacked on this one. Two held-out worlds (seeds 20261123 and 20261135), each with three tables, three metrics, six memory items and ten layer cases, pinned by `tests/fixtures/eval/test_a/test_a.lock`. Proved on the stub stack with zero model calls |
| Stage 2, the comparison | Done 18 Nov, $123.09 of the $285 caps, with the one re-asked run. **Level, not cheaper**: Agnes +2 points, likely −8 to +13, at $0.81 a right value against plain Claude's $0.14. See "Stage 2's result" below |
| The preparation run | Done 18 Nov, $12.95 of its $76 cap. **Can't tell**: Agnes's merged facts gave plain Claude +9 points, likely −2 to +20. See "The preparation run" below |

## The question

**Given the same documents, data, metric definitions and approved knowledge, does Agnes get more answers right than
plain Claude does, and at what cost per right answer?**

If Agnes can't beat Claude holding the same context, the value we sell is context preparation: collecting, governing
and keeping the documents, data, definitions and knowledge. That is worth knowing, and it changes the pitch.

Test B ([TEAG-1540](https://linear.app/keboola/issue/TEAG-1540)) asks a different question, whether the graph earns its
place inside Agnes. The two never share a score. Test A treats the graph as one part of the platform, and its result
never says anything about the graph alone.

## Why not the October design

The October evaluator spec defined Test A as arm `A3r`: Claude given every tool result of the matching Agnes run. That
hands Claude exactly what Agnes's search and graph found. It measures Agnes's last reasoning step and can't measure the
platform, because finding the evidence is the platform's job. `A3r` stays in the harness for other uses and is not
Test A.

Pasting everything into the prompt isn't possible here either. The company below has about 2.5 million tokens of
documents, so plain Claude has to find things itself, as it would in a real company. On a company small enough to paste,
the answer is already known: the company-brain benchmark (#4131) had Agnes at 91.7% against 94.4% for Claude with every
lesson pasted, level within the interval.

## 1. The questions

### Which company

**The wide generated company (`outfitters_wide`), on a new held-out world, plus a small data layer.**

- **It is too big to read whole.** 5,000 documents with a median of about 2,000 characters. On Test B's room check, an
  agent with search and no graph got 47% of the medium and wide cases at $6 an answer, so there is room both ways.
- **Its truth is known by construction.** Every answer comes from the truth tables, and the code scorer is proved on it.
- **Its costs are measured.** Test B paid about $212 to learn what an answer costs on it.
- **It is messy in recorded ways.** Names written several ways, values superseded, drafts beside finals, money in
  several formats.
- **The benchmark company doesn't fit.** Example Outfitters in the company-brain benchmark has about 200 short documents
  and 36 in-audience questions, already tuned on by the memory checks. It is small enough to paste.

### Held out from both arms

- **Two new worlds.** The first two seeds from 20261115 upward whose company generates and passes the check, committed
  before any build or answer: 20261123 and 20261135, as built in stage 0b. Test B used 20261105 and holds 20261114 for its own next build, whose ontology carries edits made after misses on 20261105, so neither suits Test A. Seeds fail when a shape has no case
  in a tier, as 20261112 and 20261113 did on shape 8. The rule takes the first that passes, so nobody picks a seed.
- **Agnes builds its own ontology.** The build runs the product's ontology step from a sample of the training half and
  the 16 question shapes, never the cases, and nobody edits it. Test B's stage 2 ontology was edited after its cases
  failed, so it isn't used.
- **Plain Claude's instructions are frozen first.** `plain_arm.yaml` was committed before either world existed: version
  `test-a-plain-2` for the pilot, and `test-a-plain-3`, which adds the data layer's files and SQL tool, in stage 0b's
  first commit.
- **The generator itself is known to us.** Test B tuned extraction on this generator's documents (table parts, quote
  checks). That favours Agnes, and the result names it.

### How many

Per world, 40 headline cases and 5 guard cases. With two worlds, 80 headline cases and 10 guard cases.

| Part | Cases | What it needs | Where from |
|---|---|---|---|
| Medium documents | 15 | 5 to 20 documents | The generator's medium tier |
| Wide documents | 15 | 50 or more documents | The generator's wide tier |
| Data layer | 10 | A table plus a metric definition, a memory item, or a document | Stage 0b |
| Narrow guard | 5 | 1 or 2 documents | 5 of the generator's 10 narrow cases, drawn by the protocol's seed |

The 16 question shapes are those on record from real customer calls, written generically. Each case has an asker, and
on 5 cases the asker's true answer differs from the company-wide one because of permissions.

### The data layer (stage 0b)

Agnes's semantic layer and memory have nothing to do on documents alone, so the layer gives them a job. It's generated
from the same truth tables and seed, so the truth doesn't change:

- **Three tables** a system of record would hold: store sales by month, projects with team, budget and status, and the
  product catalogue. Each row has the audience of the facts it holds.
- **Three metric definitions** with a rule that changes the answer: net sales excludes returns and online orders, the
  average budget counts only active projects, and the average list price counts only active products.
- **Six approved memory items:** the fiscal year starts in February, a store renamed, a supplier's former name, the
  fiscal 2024 price list superseding older prices, a discontinued product and its replacement, and a team merger.
- **Ten cases:** four need a table and a metric definition, three need a memory item to get the current answer rather
  than the one the documents give, and three need a table and a document fact.

As built, two things differ from the list above as first written:

- **The third metric** was to be a supplier's on-time rate counting only final deliveries. That needs a deliveries
  table, which isn't one of the three, so it became the average list price of active products.
- **The superseded price rule** is the fiscal 2024 price list. The table holds those prices, and some documents still
  quote earlier years' prices.

The ten cases per world, as built:

| # | Needs | Question shape |
|---|---|---|
| 1 | Table, metric, fiscal-year item | A store's net sales in fiscal 2023 |
| 2 | Table, metric, fiscal-year item | A region's net sales in fiscal 2024 |
| 3 | Table, metric | The average budget of a team's active projects |
| 4 | Table, metric | The average list price of a category's active products |
| 5 | Table, metric, rename item | A renamed store's net sales in fiscal 2024, asked by its new name |
| 6 | Table, metric, merger item | Product Design's average active budget, counting the merged team's projects |
| 7 | Table, replacement item | The list price of the product that replaced a discontinued one |
| 8 | Table, metric, documents | The average budget of the active projects that evaluated a supplier |
| 9 | Table, metric, documents | The net sales of a region's stores rated below 3.5 |
| 10 | Table, metric, documents | The average list price of the active products using a material |

Each world's 40 headline cases have 6 or 7 whose asker sees less than the company does: 4 and 5 among the document cases,
and 2 in each layer.

## 2. The arms

Both arms use `claude-sonnet-5-5`, the same question text as the same asker, a $6 limit per answer and a 15-minute
limit per answer. An answer stopped by either limit counts as no answer, shown separately.

### P: plain Claude with the same context

Claude Code, headless (`claude -p` with `--tools`; `--bare` offers only Bash, Edit and Read), run by
`wide_company plain` in a folder built for the asker:

| What | How plain Claude gets it |
|---|---|
| Documents | `documents/`, one Markdown file each, byte for byte what Agnes ingests, only those the asker may read |
| Data | `data/*.csv`, only the rows the asker may read, also loaded into a read-only DuckDB file that the SQL tool `mcp__data__query` queries over MCP (`sql_tool.py`) |
| Metric definitions | `metrics.yaml`, the same file the loader posts to Agnes's metrics |
| Memory items | `memory.md`, the same six statements the loader puts in Agnes's memory |
| Tools | Read, Grep, Glob, its own sub-agents and the SQL tool. No shell, no web, no writing |
| Instructions | Claude Code's own system prompt plus a five-line note naming the folders (`plain_arm.yaml`, version `test-a-plain-3`, committed before either held-out world existed) |

It runs with its own empty config folder per asker, so no user skills, hooks or memory reach it, and it is billed on
the API key it is given. Its file tools can't read outside the asker's folder: each call sets Claude Code's
`permissions.blockReadsOutsideWorkingDirectories` and adds only that asker's own saved tool output with `--add-dir`.
Stage 2's plain answers ran before this guard; their recorded tool calls read only their own asker's folder and their
own saved tool output, plus one match count over `/tmp`, which holds no documents.

### C: Agnes with its platform

Agnes as Test B's arm C runs it, on this world's own build: the graph on with the aggregate tool
(`graph.exact_answers`), the semantic layer with the three metrics, the six memory items approved, the three tables as
governed datasets, and search. Asked through `POST /api/v1/agents/{slug}/responses` as the asker, on the bench stack.

Test B found arm C level with Agnes's no-graph agent on this company (−3 points, likely −23 to +17). So Test A's
result doesn't hinge on whether the graph is on, and that question stays with Test B.

### What differs, which is what the test measures

| | Plain Claude | Agnes |
|---|---|---|
| Finding text | Grep and Glob over files | Agnes's search, keyword-only on the bench stack |
| Facts across documents | Read them | The graph and its aggregate tool, from a build costing about $11 |
| Metric rules | Read `metrics.yaml`, write SQL | The semantic layer's definitions through its query tool |
| Approved knowledge | Open `memory.md` if it thinks to | Delivered into the session by Agnes |
| Permissions | The folder holds only what the asker may read | Enforced by Agnes on every tool |
| Agent | Claude Code's runtime and prompt | Agnes's agent, prompt and skills |

The same in both: the model, the question, the asker, every document's text, every data row, every definition and
memory statement, and both limits.

### Leanings we know of

- **Towards Agnes:** extraction was tuned on this generator in Test B. The ontology step is told the 16 shapes.
- **Towards Claude:** the bench stack's search is keyword-only, while a real instance would add embeddings. Each
  document indexes as one chunk, which makes reading easier than on long real files. The filler between facts comes
  from 30 sentence templates, which are easy to skip. Grep on a laptop is fast and exact.

## 3. Scoring

The scorer is Test B's, unchanged except for one flag.

- **A model reads, code decides.** `claude-sonnet-5-5` pulls out the value the answer claims and whether it says the
  value is partial. It never sees the truth or the arm. Code compares: counts exactly, other numbers within tolerance
  or at 3 significant figures, lists as sets, records field by field.
- **The headline counts right values.** An answer whose value is right counts, whether it hedges or not
  (`right_value`, added in this PR). The arms hedge at different rates, which Test B found hid a level result. The
  four results (correct, honest and incomplete, confident and wrong, no answer) are reported beside it.
- **A second judge re-reads a seeded 20% sample** with `claude-opus-5-5`. Under 80% agreement the reading is "can't
  tell (judge)".
- **Planted controls check the judge both ways.** `judge-controls` writes 24 answers with known outcomes, four for each
  of six count and number cases: the right value, the right value hedged, a confidently wrong value, and "couldn't
  find". They are scored with the real answers as arm J. One misread holds the reading back. A judge that only ever
  raises scores, Kai's failure, misreads the planted wrong answers; one that only lowers them misreads the right ones.
- **A rule can change after the answers and be rescored for free**, because each claimed value is saved. Any such change
  is a new protocol version, and the earlier reading stays reported.

## 4. Runs and the reading

**Two runs per headline case per arm, one per guard case.** A case scores the share of its runs with the right value.
The gap is Agnes minus Claude, per case, through the paired bootstrap in `scripts/eval/verdict.py` (10,000 resamples,
seed 2022), on the 40 headline cases:

- **Agnes better:** the gap is at least 15 points and its range is above zero.
- **Level:** the range rules out a 15-point Agnes lead. Inside level, a gap of at least 10 points to Claude with the
  range below zero reads **Claude better**.
- **Can't tell:** anything else.

**Cost is the second axis**, decided now: Agnes is **cheaper** when its cost per right value, with its build included,
is at most half of Claude's.

**Guards:** Agnes may not lose more than 10 points on the narrow cases, and its confidently wrong share may not exceed
Claude's by more than 10 points. A flag counts answers that match the company-wide truth on the 5 permission cases.

Simulated with `verdict.decide` itself, 500 trials per row. Case difficulty for Claude is spread from 5% to 95%, and
Agnes's lift on each case is in proportion to the room that case leaves, so the average gap is exactly the one named:

| Real gap | Agnes better | Level | Can't tell |
|---|---|---|---|
| None | 0% | 73% | 27% |
| 10 points | 22% | 11% | 67% |
| 20 points | 83% | 0% | 17% |
| 30 points | 99% | 0% | 1% |

So 40 cases and 2 runs see a real 20-point lead about 8 times in 10, and can't separate 10 points from none. A first
version of this table said 59% at 20 points: it capped each case's rate at 100%, which shrank the real gap to about 16
points, under the 15-point bar's reach. More cases mostly firm up a "level" reading. With no real gap, level comes out
73% of the time at 40 cases, 87% at 60 and 94% at 80, while a 20-point lead is seen 83%, 87% and 90% of the time.
One run on 80 cases does about as well as two on 40 (82% at 20 points), for the same number of answers. These odds
assume that spread of difficulty; the pilot's per-case results will show whether it holds.

| Reading | What it means | Next test |
|---|---|---|
| Agnes better | The platform adds answers beyond the context | The ablation run: Agnes with memory, the semantic layer and the graph each off in turn, 40 cases, 1 run each, to find which part carries the lead |
| Level, Agnes cheaper | Same answers for half the cost or less: the value is cost, speed and governance, not accuracy | Measure cost and time on a real instance's own questions |
| Level, not cheaper | What we sell is context preparation | The preparation run: plain Claude given Agnes's prepared context (its extracted facts, approved items and metrics as files) against plain Claude on the raw files |
| Claude better | Agnes's agent costs answers | The runtime swap: Agnes's tools and data served to Claude Code over MCP, against Agnes's agent, to see whether the runtime or the tools cost the answers |
| Can't tell | The size can't separate them | The same test on 80 cases from a new seed, as a new protocol version, priced from the measured cost |
| Can't tell (judge) | The scoring isn't trustworthy | Fix the extraction prompt and rescore the kept answers; no new answers |

Every row is a possible result, and "level, not cheaper" is the plain "no". The parts (medium, wide, data layer) are
reported separately beside the headline, never pooled into another score.

## 5. Stages and cost

Per-answer costs come from Test B on this company: Agnes's arm C averaged $0.55 ($21.95 for 40 answers), and the search
agent without a graph averaged $3.12 at the $6 limit ($93.45 for 30). Within that, medium answers averaged $2.33 and wide
$3.90, and 7 of 30 hit the $6 limit, 6 of them wide, so wide would cost more without it. Finished wide answers took a
median of 134 tool calls and 194 s. Plain Claude's cost isn't measured, so the pilot measures it, and the plan assumes
Test B's figures until then.

**Every cap here is hard.** `wide_company plain` reserves the full $6 before each answer, so it stops while one more
answer could still pass the cap; an answer whose cost is unknown is charged the full $6. `wide_company answer` has the
overshoot Test B measured, so its run limit sits below the stage cap.

### Stage 1: the pilot, plain arm only

**The first run, 15 Nov, decided nothing.** `--bare` gives Claude Code only Bash, Edit and Read, and the settings
blocked Bash, so plain Claude had just Read. It couldn't list or search the folder and declined all 10 questions, for
$0.08. The fixed arm drops `--bare`, names its tools with `--tools`, turns settings sources off, builds the folders
outside the home folder (where Claude Code would find the user's own skills), and before any spend runs Claude Code
once with no key to check that it offers exactly Read, Grep, Glob and Task. The rerun needs a new OK, and writes to
`pilot-2` because the settings changed.

Ten answers from plain Claude on Test B's company (`protocol.stage1r.lock`), five medium and five wide cases chosen by
seed 2022, paired with Test B's arm A and C answers already paid for. It decides nothing, because Test B has seen these
cases. It measures what a plain answer costs and how long it takes, whether plain Claude gets through 3,000 to 4,500
files, and how much room there is.

| | |
|---|---|
| Dry-run estimate | $31.20 for answers (printed by `--plan-only`), $0.52 for scoring (printed by `score`) |
| Expected | $25 to $35 |
| Hard cap | $45 for answers, $2 for scoring |
| Answers | 10, plus 24 planted controls scored |

```bash
.venv/bin/python -m scripts.eval.wide_company plain --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --tiers medium,wide --per-tier 5 --sample-seed 2022 --max-usd 45 --answer-budget-usd 6 --out ~/agnes-reports/test-a/pilot-2/plain
```

The cases are `07-period-benchmark`, `09-filter-relationship`, `10-group-by`, `12-range-join` and `15-filtered-list` at
medium, and `05-edge-average`, `08-intersection`, `11-median-range`, `12-range-join` and `15-filtered-list` at wide.
Then, free except for the scoring:

```bash
.venv/bin/python -m scripts.eval.wide_company judge-controls --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --out ~/agnes-reports/test-a/pilot-2/controls.jsonl
```

```bash
mkdir -p ~/agnes-reports/test-a/pilot-2/scored && cp ~/agnes-reports/test-b/answers/D/scored-abcd/graded.jsonl ~/agnes-reports/test-a/pilot-2/scored/
```

```bash
.venv/bin/python -m scripts.eval.wide_company score --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --answers P=$HOME/agnes-reports/test-a/pilot-2/plain/checkpoint.jsonl --answers A=$HOME/agnes-reports/test-b/answers/A/checkpoint.jsonl --answers C=$HOME/agnes-reports/test-b/answers/C/checkpoint.jsonl --answers J=$HOME/agnes-reports/test-a/pilot-2/controls.jsonl --out ~/agnes-reports/test-a/pilot-2/scored --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd 2
```

```bash
.venv/bin/python -m scripts.eval.wide_company test-a-report --lock tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock --graded ~/agnes-reports/test-a/pilot-2/scored/graded.jsonl --controls ~/agnes-reports/test-a/pilot-2/controls.jsonl --pilot --out ~/agnes-reports/test-a/pilot-2/report
```

The key goes to the command through `envtool copy` into a temporary file, as in Test B, and is deleted after. The pilot
needs no Docker stack. Keep the laptop awake while it runs, since sleep stalls a background run.

**What the pilot can change before stage 2:**

- Plain answers average over $4.50, or more than 3 of 10 stop at a limit (Test B's search agent hit the limit on 7 of
  30): re-price stage 2, and ask whether $6 is the
  right limit for both arms.
- Plain Claude gets 9 or 10 of 10 right values: on documents Agnes can't show 15 points, so stage 2's document part
  becomes a cost comparison, and that is said before it runs.
- Any planted control is misread by the real judge: fix the scorer first.
- A plain answer reads a file outside its folder or calls a tool it shouldn't: fix the arm first.

### The pilot's result, 16 November

The second run, on Jordan's OK of 16 Nov, ran clean. The tool check saw exactly Glob, Grep, Read and Task. One sub-agent
tried `Bash` and was refused, and no file outside the folder was read. All 24 planted controls were read as planted,
and the two judges agreed on 37 of 38 answers.

| Arm, same 10 cases | Right values | Medium | Wide | Confident, wrong | Spend | Per answer | Per right value | Median time | Median tool calls |
|---|---|---|---|---|---|---|---|---|---|
| P, plain Claude | 5 | 3 of 5 | 2 of 5 | 1 | $1.09 | $0.11 | $0.22 | 26 s | 7.5 |
| A, Agnes without the graph (Test B) | 6 | 4 of 5 | 2 of 5 | 1 | $23.10 | $2.31 | $3.85 | | |
| C, Agnes with the graph (Test B) | 4 | 4 of 5 | 0 of 5 | 3 | $9.00 | $0.90 | $2.25 | 62 s | 19 |

Agnes's arm C against plain Claude: −10 points, likely between −40 and +20, with Claude ahead on 2 cases, Agnes on 1,
and 7 tied. No answer hit the $6 or 15-minute limit. Ten cases from Test B's seen set decide nothing, but they settle
three things for stage 2:

- **There is room both ways.** Plain Claude got half right, so neither arm is at a ceiling.
- **Plain Claude is far cheaper per answer.** It spent $0.11 an answer to Agnes's $0.90 to $2.31, so "Agnes cheaper" is
  unlikely unless stage 2's data layer changes that.
- **Stage 2 costs a fraction of the plan.** The plain arm was priced at $3.12 an answer, and it costs about $0.11.

### Stage 2 re-priced from the pilot

| Size | Builds | Agnes answers | Plain answers | Scoring | Expected | Hard cap |
|---|---|---|---|---|---|---|
| 40 cases, as frozen | $11 (cap $15) | 90: $50 to $80 (cap $90) | 90: $10 to $15 (cap $40) | $9 (cap $12) | **$80 to $115** | **$157** |
| 80 cases, two held-out worlds | $22 (cap $30) | 170: $95 to $150 (cap $170) | 170: $20 to $30 (cap $60) | $17 (cap $25) | **$155 to $220** | **$285** |

At 80 cases a real 20-point lead is seen 90% of the time against 83%. With no real gap, "level" comes out 94% of the time
against 73%. The pilot points towards level, which is the reading 80 cases makes firm, so 80 is recommended now that it
costs about $100 more rather than about $270. It needs stage 0b to generate two held-out worlds, from the first two
passing seeds from 20261115.

### Stage 0b: the held-out companies and their layer, built 16 November

The PR stacked on this one holds the harness and the two worlds. No product code changes, and it spent nothing.

- **The seed rule.** `wide_company test-a-worlds` tries seeds from 20261115 upward and keeps the first two whose company
  generates and passes `wide_company check`. Nineteen failed, all on a shape with no case in a tier (shape 8, 14 or 2).
  20261123 and 20261135 passed. The failures are listed in `test_a.lock`.
- **The worlds.** `tests/fixtures/eval/test_a/worlds/<seed>/` holds each world's cases, layer cases and lock. Case ids
  carry the seed, so the two worlds' answers can share one report. The 5,000 documents, the truth tables and the layer
  files are generated, ignored by git, and rebuild byte for byte with `test-a-worlds`, whose locks pin their hashes.
- **The data layer** (`layer.py`) is generated from each world's truth tables and seed. `test-a-check` rebuilds it and
  fails on any difference, alongside the world check.
- **The Test A lock** (`test_a.lock`) pins both world locks, `protocol.yaml` and `plain_arm.yaml`, and names the 80
  headline cases (all 40 medium, wide and layer cases of each world) and 10 narrow guard cases (5 per world, drawn by
  the protocol's seed).
- **The plain arm** gets `data/`, `metrics.yaml`, `memory.md` and the SQL tool `mcp__data__query` (`sql_tool.py`): a
  DuckDB file opened read-only, with outside file access off. The $0 tool check with a fake key saw exactly Glob, Grep,
  Read, Task and `mcp__data__query`, with the SQL server connected.
- **The loader** (`wide_company load-layer`) puts a world's layer onto a bench stack. It provisions the company's people
  and groups, uploads the three tables to a collection, names each as the plain arm sees it, and marks it server-only
  with a row policy that shows a row to Everyone or to its audience group. It shares the tables with Everyone, posts
  the three metrics, and turns memory on with a zero check budget. It writes the six items as active, company-wide
  items, the way the memory benchmark seeds them, since no API creates an approved item. It then checks every asker:
  rows seen per table against the lock, and all six items in their memory bundle.

The proofs, all free:

| Check | Result |
|---|---|
| `test-a-check` on both worlds | Pass: 5,000 documents and 40 document cases each, 10 layer cases each, the layer rebuilt identically |
| `load-layer` on the stub stack | Pass: 12 askers each saw exactly their rows of the three tables and all 6 items; a second run created nothing new |
| The plain folder for a non-Ops asker | Store sales hold 0 rows; projects hold only the asker's audiences |
| The SQL tool on two layer cases, as their askers | 8,238,013 (truth 8,238,013) and 778,230.77 (truth 778,230.77; the company-wide answer is 729,000) |
| `build-company --plan-only` per world | $10.44 estimated, under a $15 cap |
| `plain` and `answer --plan-only` per world | 80 headline and 5 guard answers per arm |
| Tests | `tests/test_wide_company_test_a.py`, 12 passed |

Not proved free: Agnes answering the layer cases. Arm C needs a world's graph build, which is paid, so its first layer
answers come in stage 2.

### Stage 2: the comparison, 80 cases

Jordan chose 80 cases on 16 November. Every command below runs once, against the committed `test_a.lock`. A stop at a
cap, a failure or a timeout comes back to Jordan before any rerun. Each paid command runs with the key loaded the usual
way: `envtool copy` into a mode-600 temporary file, a subshell that sources it and deletes it, then the command.

| Step | Answers | Expected | Hard cap |
|---|---:|---:|---:|
| Agnes's graph build, one per world | 0 | $7 to $21 | $30 (2 × $15) |
| Agnes, arm C: 80 headline answers at 2 runs and 5 guard answers per world | 170 | $94 to $153 | $166 (2 × ($76 + $7)) |
| Plain Claude: the same answers | 170 | $19 to $31 | $64 (2 × ($25 + $7)) |
| Scoring, both judges, 24 planted controls per world | 0 | About $17 | $25 (2 × $12.50) |
| **Total** | **340** | **$140 to $220** | **$285** |

The expected costs are measured, not the harness's own estimates. Arm C cost $0.55 to $0.90 an answer in Test B, and
plain Claude $0.11 in the pilot, put at up to $0.18 here for the SQL tool. Test B's real build of this generator cost
$3.46 against a $10.44 estimate. `answer --plan-only` estimates arm C at $4.88 for 80 answers, far under what Test B
paid, so its caps follow Test B.

For each world `S` in 20261123 and 20261135, with `W=tests/fixtures/eval/test_a/worlds/$S` and
`R=~/agnes-reports/test-a/stage2/$S`:

1. **Rebuild and check, free.** On a fresh checkout, `test-a-worlds --from-seed 20261115 --count 2` regenerates the
   ignored files, then `test-a-check` must pass.
2. **Build, paid, on a fresh stub stack.**

```bash
env -u ANTHROPIC_BASE_URL bash scripts/bench_memory/stub_stack.sh up --agnes-port 8795 --pg-port 5465 --engine-port 3035
```

```bash
.venv/bin/python -m scripts.eval.run_eval build-company --lock $W/protocol.lock --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd 15 --base-url http://127.0.0.1:8795 --instance-dir .bench-runs/stub/instance --cache-dir $R/build-cache --out $W/builds/c
```

```bash
bash scripts/bench_memory/stub_stack.sh down
```

```bash
cp $W/protocol.lock $W/protocol.build.lock && .venv/bin/python -m scripts.eval.run_eval pin-build --lock $W/protocol.build.lock --build $W/builds/c --version test-a-world-1-build
```

3. **A fresh paid stack per world**, its own prefix and ports (8767, 5437, 8602 and 3002 for the first world; 8768,
   5438, 8603 and 3003 for the second), then the build, the graph switch and the layer, all free:

```bash
BENCH_PREFIX=agnes-test-a-$S BENCH_AGNES_PORT=8767 BENCH_PG_PORT=5437 BENCH_GATEWAY_PORT=8602 BENCH_ENGINE_PORT=3002 env -u ANTHROPIC_BASE_URL bash scripts/bench_memory/stack.sh up --key-from <key file> --ui-repo /Users/jordanburger/code/keboola-ui --engine-model claude-sonnet-5-5
```

```bash
.venv/bin/python -m scripts.eval.run_eval load-build --lock $W/protocol.build.lock --base-url http://127.0.0.1:8767 --instance-dir .bench-runs/agnes-test-a-$S/instance
```

```bash
.venv/bin/python -m scripts.eval.wide_company load-layer --lock $W/protocol.lock --base-url http://127.0.0.1:8767 --instance-dir .bench-runs/agnes-test-a-$S/instance
```

   `stack.sh up` turns the graph off; set `graph.enabled: true` after it, as Test B's runbook says, before arm C.

4. **Answers, paid.** The guard ids per world are in `test_a.lock` under `cases.guard`.

```bash
.venv/bin/python -m scripts.eval.wide_company answer --arm C --lock $W/protocol.build.lock --tiers medium,wide,layer --runs 2 --max-usd 76 --answer-budget-usd 6 --stack paid --base-url http://127.0.0.1:8767 --instance-dir .bench-runs/agnes-test-a-$S/instance --out $R/arm-c
```

```bash
.venv/bin/python -m scripts.eval.wide_company answer --arm C --lock $W/protocol.build.lock --tiers narrow --cases <the world's 5 guard ids> --runs 1 --max-usd 7 --answer-budget-usd 6 --stack paid --base-url http://127.0.0.1:8767 --instance-dir .bench-runs/agnes-test-a-$S/instance --out $R/arm-c-guard
```

```bash
.venv/bin/python -m scripts.eval.wide_company plain --lock $W/protocol.lock --tiers medium,wide,layer --runs 2 --max-usd 25 --answer-budget-usd 6 --estimate-per-answer-usd 0.15 --out $R/plain
```

```bash
.venv/bin/python -m scripts.eval.wide_company plain --lock $W/protocol.lock --tiers narrow --cases <the world's 5 guard ids> --runs 1 --max-usd 8 --answer-budget-usd 6 --estimate-per-answer-usd 0.15 --out $R/plain-guard
```

   Stage 2 ran this at `--max-usd 7`. Since #7523's review the plain arm reserves its per-answer limit plus 25%
   before each answer, $7.50 for a $6 answer, so the command needs at least $8 to start.

5. **Scoring, paid.** The planted controls are free to write.

```bash
.venv/bin/python -m scripts.eval.wide_company judge-controls --lock $W/protocol.lock --out $R/controls.jsonl
```

```bash
.venv/bin/python -m scripts.eval.wide_company score --lock $W/protocol.lock --answers P=$R/plain/checkpoint.jsonl --answers P=$R/plain-guard/checkpoint.jsonl --answers C=$R/arm-c/checkpoint.jsonl --answers C=$R/arm-c-guard/checkpoint.jsonl --answers J=$R/controls.jsonl --out $R/scored --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd 12.5
```

6. **The reading, free**, once both worlds are scored. `--build-usd` is the two builds' spend together.

```bash
.venv/bin/python -m scripts.eval.wide_company test-a-report --test-a-lock tests/fixtures/eval/test_a/test_a.lock --lock tests/fixtures/eval/test_a/worlds/20261123/protocol.lock --graded ~/agnes-reports/test-a/stage2/20261123/scored/graded.jsonl --lock tests/fixtures/eval/test_a/worlds/20261135/protocol.lock --graded ~/agnes-reports/test-a/stage2/20261135/scored/graded.jsonl --controls ~/agnes-reports/test-a/stage2/20261123/controls.jsonl --controls ~/agnes-reports/test-a/stage2/20261135/controls.jsonl --build-usd <both builds> --out ~/agnes-reports/test-a/stage2/report
```

### Stage 2's result, 18 November

**Level, not cheaper: what we sell is the context Agnes prepares.** Agnes was ahead by 2 points on the 80 headline
cases, likely between −8 and +13, ahead on 18 cases, behind on 16, with 46 tied. Its cost per right value was $0.83
with the $7.29 build, against plain Claude's $0.14. Both guards held, the second judge agreed on 65 of 76 (86%), and
all 48 planted controls read as planted.

| Part | Agnes right | Claude right | Agnes cost | Claude cost |
|---|---|---|---|---|
| Medium (60 answers) | 60% | 52% | $13.41 | $3.21 |
| Wide (60 answers) | 22% | 33% | $50.23 | $8.30 |
| Data layer (40 answers) | 95% | 82% | $6.50 | $1.26 |
| Narrow guard (10 answers) | 90% | 90% | $2.06 | $0.44 |

Agnes did best where the platform holds something the files only hint at, the metrics and the approved memory, and
worst on the wide questions, where it spent six times Claude's money for two thirds of its right answers. The next test
is the preparation run in §4.

**What went wrong on the way, and what changed in the harness.** Spend: $13.21 plain, $7.29 builds, $95.11 Agnes's
answers, $6.53 scoring.

1. The Anthropic workspace hit its usage limit about 57 answers into each world's Agnes run. Every later answer came
   back as an opaque `engine_error` at $0, and the run kept going. Jordan raised the limit; the harness already re-asks
   `ask_failed` answers on resume, so the same commands re-asked them. The run still doesn't stop on that refusal.
2. The guard runs then stopped at their $7 cap before asking anything: a resumed run counts all spend on its stack
   since its first start, so it counted the headline retry as its own. They ran again into `arm-c-guard-2`. A resumed
   run on a shared stack still counts other runs' spend.
3. Agnes first answered the layer cases blind: 12% against 82%, which read as "Claude better". The answering agents run
   with `tables_mode` and `memory_mode` set to `selected`, and their scope held only the document collections; the
   metrics also stored the table id where the metrics gate looks up the registry name, so no asker saw any metric.
   `load-layer` now scopes the data package and the memory domain to the eval agent, syncs its clones with
   `configure_clone`, stores each metric under its registry name, and checks each asker's metrics and each answering
   agent's reach through `/api/v1/agents/{id}/reach`. The 40 layer answers were re-asked into `arm-c-layer`; the blind
   ones cost $22.03 and are not counted. `score` now lets a later `--answers` file replace the same answer from an
   earlier one.

Results: `~/agnes-reports/test-a/stage2/report/test_a.md`; the blind-layer reading is kept beside it in
`report-blind-layer/`.

**The missing run, re-asked on 18 November.** The review of #7523 made the reading require both runs of every headline
case in both arms. One of Agnes's runs had never been scored: world 20261135's `wide/14-latest-three-hops`, run 1,
whose engine process was killed after $1.84. Jordan OKed asking it again on a fresh stack: $0.58, rescored for $0.37.
With every run scored the reading is level, Agnes +2 points, likely −8 to +13, and the second judge agreed on 67 of 76.

### The preparation run, 18 November

**Can't tell.** Plain Claude given Agnes's merged facts (Q) got 9 points more right values than plain Claude on the
raw files (P), likely between −2 and +20, ahead on 21 cases, behind on 14, with 45 tied. That's short of the +15 bar
and doesn't rule it out. The facts helped most on the wide questions, at about half the cost. Both guards held, the
second judge agreed on 104 of 109 (95%), and all 48 planted controls read as planted.

| Part | With the facts | Raw files | Cost with the facts | Cost on raw files |
|---|---|---|---|---|
| Medium (60 answers) | 58% | 52% | $3.19 | $3.21 |
| Wide (60 answers) | 47% | 33% | $4.85 | $8.30 |
| Data layer (40 answers) | 88% | 82% | $1.43 | $1.26 |
| Narrow guard (10 answers) | 90% | 90% | $0.51 | $0.44 |

What Q got, beyond P's folder: three tables over the query tool, `fact_entities`, `fact_attributes` and
`fact_relations`. They hold Agnes's merged graph as each asker may read it: an entity when one of its own claims, or a
claim on one of its relations, sits in a collection the asker can read; attributes from the entity's own readable
claims; relations from their own readable claims, each with its source document, date and quote. `export-facts` reads
the merged graph from a stack with the build loaded and checks every asker's entity and relation counts by type
against Agnes's own `/api/graph/type-map`; both worlds matched for every asker. P is stage 2's plain arm, reused
unchanged. The protocol is `tests/fixtures/eval/test_a/prepared.yaml`: stage 2's thresholds with arms Q and P.

Spend: answers $9.98 (headline $9.47, guard $0.51), scoring $2.97. The guard runs first stopped at $0: the plain
arm's new spend margin reserves $7.50 for a $6 answer, over their $7 cap. Jordan OKed them once more at $8, with
scoring lowered to $5, keeping the $76 total. Results: `~/agnes-reports/test-a/prepared/report/test_a.md`.

## What this still won't show

- How Agnes does on a customer's own documents. A synthetic result decides what to test on a real instance next.
- Other models or agent runtimes. Both arms run one model; the runtime difference is part of what's measured.
- Small differences. A real 10-point lead can't be told from nothing at this size.
- Retrieval with embeddings, since the bench stack is keyword-only.
- Whether people's work improves. It measures answers, not outcomes.

## Rulings needed

1. **Accepted, 15 Nov: the frozen thresholds.** Agnes better at 15 points with the range above zero, level when the
   range rules out 15, cheaper at half the cost per right value.
2. **Accepted, 15 Nov: one pilot run** of the command in §5, 10 answers, $45 cap for answers and $2 for scoring. A second
   run, or any change to the command, cap or count, needs a new OK.
3. Stage 0b and stage 2 come back separately. The brain coordinator asked for the case count that would see a real 20-point lead 8 times
   in 10, and its cost. With the corrected simulation, the 40 cases of stage 2 already do (83%). Going to 80 cases
   would raise it to 90% and make a "level" reading firmer, for about twice the answers. That needs a second held-out
   world and build, since one world gives 15 medium and 15 wide cases: roughly $555 expected and $720 capped, against
   $283 and $377. **Decided, 16 Nov: 80 cases**, once the pilot re-priced them at $155 to $220 with a $285 cap.
4. **Accepted, 16 Nov: the pilot's second run**, the same command with `--out ~/agnes-reports/test-a/pilot-2/plain`, 10
   answers, caps $45 and $2.
5. **Accepted, 16 Nov: stage 2**, the commands under "Stage 2: the comparison, 80 cases", each run once against
   `test_a.lock`: 340 answers, $140 to $220 expected, hard caps adding to $285. On 18 Nov Jordan also OKed rerunning the
   answers the workspace limit refused, the guard runs into a fresh folder, and re-asking Agnes's layer answers after the
   scope fix, all inside the same caps.
