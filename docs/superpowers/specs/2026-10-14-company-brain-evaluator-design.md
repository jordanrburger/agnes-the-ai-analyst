# Company-brain evaluator — is the value in the platform, and does the graph earn its place?

Status: design, approved in conversation 2026-10-14, revised the same day with Jordan's rulings on anchors and A3
Tracking: #2525 (eval harness), Company Brain Blueprint v3 §03, §05 and §06

## In plain words

We ask the same 30 real questions to different setups and grade every answer out of 100 with the same rubric.

- **Test A asks whether Agnes adds anything beyond the context it hands the model.** Agnes answers each question. Then
  plain Claude answers the same question, given the same seed pack and the same documents and facts Agnes found for it.
  If Agnes wins, the platform (its tools, rules and way of working) adds value. If plain Claude does as well, what we
  are really selling is context preparation.
- **Test B asks whether the knowledge graph is worth having.** The same Agnes agent answers each question twice: once
  with the graph and once with the graph switched off for that agent only. If the graph version wins, the graph earns
  its place.
- **"Wins by ≥ 10 points"** means: averaged over all 30 questions, the winner's score out of 100 is at least 10 points
  higher, and the margin is large enough that it is not luck (the 95% interval stays above zero). Test B uses 5 points,
  because Agnes without the graph still has document search and memory.
- **Every test can also come out "inconclusive".** Then we already know which test runs next.
- **What it decides, at the Oct 26 review:**
  - Test A says whether to keep investing in the platform or sell context preparation.
  - Test B says whether the graph stays in the product.
  - A third comparison, against GBrain, says whether an open-source alternative already does what we do.

The questions are real questions people asked after the ontology was frozen, so neither Agnes nor the ontology was tuned
on them. Jordan writes what a correct answer must and must not contain before any answer exists.
Related:
- the fact-graph design, §14 (workbook v0.2) and §15.5 (Run P) —
  `docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md`;
- the company-brain benchmark (CBB) — `docs/superpowers/specs/2026-10-08-company-brain-benchmark-design.md`;
- the memory benchmarks — `docs/superpowers/specs/2026-10-08-memory-benchmarks-design.md`;
- knowledge evaluation and the improvement loop — `docs/superpowers/specs/2026-09-05-knowledge-evaluation-and-improvement-loop-design.md`.

The blueprint asks two questions and forbids blending them into one score:

- **Test A — is the value in the platform, or just in the context?** Agnes against Claude given the same prepared
  context. If Agnes cannot beat that, what we sell is context preparation, which is still worth knowing.
- **Test B — does the knowledge graph earn its place?** Agnes with the fact graph against Agnes without it, on
  questions the ontology was not built from.

It also asks for one comparison against a **named alternative**, and the Oct 26 review takes the **build-or-adopt
decision for the memory store**, so this evaluator must host that bake-off too.

The pilot engagement's ontology was derived from its own ten evaluation prompts. Its current scores therefore cannot
answer Test B, and nothing in this design reuses those prompts for a verdict.

## 1. Decisions

1. **Held-out questions are real questions, asked after the ontology was frozen.** They are sampled from the pilot
   engagement's own chat sessions, not written for the test, so they cannot be chosen to flatter Agnes (the failure
   mode workbook v0.2 pre-registers as the most likely one). **Jordan writes the scoring anchors** (§3.1) before any
   arm runs, without seeing any answer to the question.
2. **Test A's control is A3r: plain Claude, given the same context Agnes had.** For each A4 run, A3r receives the seed
   pack and every tool result that run retrieved (document chunks, facts, table rows), and answers the same question
   in one call with no tools. It is automated and needs no person. **A3 (claude.ai with the Microsoft 365 connector,
   run by hand) is deferred**, not dropped (§4).
3. **Test B removes the graph per agent, not per instance.** A new `graph_mode` on agent profiles withholds the graph
   prompt section, the fact-access rails and the `graph_*` tools from one agent. Flipping the instance-wide `graph`
   switch on a customer's live instance is not acceptable, and running the two arms at different times confounds them.
4. **An LLM judge grades every answer; a person audits a sample.** The judge is pinned and blind to the arm. A person
   blind-grades a stratified 20%. If the two disagree beyond a frozen bar, the verdict is *inconclusive (judge)*.
5. **Everything that decides a verdict is frozen in one lock file before any run**, and the runner refuses to start
   when the lock does not match.
6. **One harness.** `scripts/eval` keeps the protocol, the arm taxonomy and the decision sheet and moves onto the
   `scripts/bench_memory` infrastructure. Customer material leaves this repository. A neutral fixture becomes the
   reference. This closes #2525 items 1, 3 and 4; item 2 shipped in #2531.
7. **The named alternative is GBrain, on the neutral fixture.** It is open source, its design is closest to ours, and we
   can run it without any customer document leaving its system. This is not "the same customer task" the blueprint
   names, and every report says so.
8. **"Inconclusive" is an allowed verdict, and every inconclusive verdict names its next test in advance** (§4).

## 2. What already exists, and who owns what after this

| Instrument | Today | After this design |
|---|---|---|
| `scripts/eval/` | Workbook v0.2 arms A0/A3/A4, `RunRecord`, tool-chain grader, human grading sheets, decision sheet (library only), `corpus_gen.py`, `run_p_ablation.py` (no scorer) | Owns the **protocol**: arm taxonomy, lock, transcript import, rubric judge, decision sheet with a CLI, Test B arms |
| `scripts/bench_memory/` | Local stack, `--max-usd` budget, `connectors/llm`, model-pin verification, judges, bootstrap intervals, CBB, LoCoMo, LongMemEval | Owns the **infrastructure** `scripts/eval` now imports, and the **bake-off** (§9) as a CBB backend seam |
| `tests/fixtures/eval/workbook_v0_2/`, `seed_pack/` | Customer-derived, kept under a scope-note waiver | **Moved** to the private engagement repository, loaded by path and sha256 |
| The engagement repository's own harness | A second implementation of the same question | **A config and fixtures** over `scripts/eval`; its runner is retired |
| `src/corporate_memory/check_*` | On-instance A/B per memory proposal | Unchanged; shares only the expectation vocabulary |
| `scripts/bench_extraction/`, `scripts/bench_retrieval.py` | Extraction F1; retrieval latency | Unchanged; out of scope |

Two duplicates are resolved on the way: the Agnes HTTP client (`scripts/eval/arms.py:ChatSurface` and
`scripts/bench_memory/agnes.py`) becomes one, and the model id drift (`claude-sonnet-5` in `scripts/eval`,
`claude-sonnet-5-5` in `bench_memory`) ends because every arm reads its model from the lock.

## 3. The protocol

### 3.1 The held-out set

- **Source.** User questions from the pilot instance's chat sessions dated after the **ontology freeze date** `D`,
  which the lock records. A question asked before `D` is excluded, whatever its content.
- **Exclusions, applied before sampling:**
  - anything within a fixed word-overlap similarity threshold of the ten workbook prompts, the twelve sandbox questions, or
    any question the ontology or the agent prompts were tuned on, followed by a manual pass over the near misses;
  - questions that need a turn of context the sample cannot carry (a follow-up such as "and for last year?");
  - questions whose answer would require data the pilot instance does not hold.
- **Strata.** Each candidate is labelled, before any arm runs, as **graph-shaped** (multi-hop, aggregation over
  entities, entity resolution, precedent joins) or **lookup** (the answer sits in one document or one table).
- **Size.** 30 questions, drawn to keep at least 12 in each stratum. Six more **access probes** follow the workbook's
  AC1–AC3 pattern for the Associate persona: same answer, correctly denied, partial answer with the withheld part
  named.
- **Anchors.** Jordan writes them, one short form per question, before any arm runs. The form holds the question
  verbatim, its stratum, and two lists:

  ```yaml
  id: H07
  stratum: graph-shaped
  question: "<the user's question, verbatim>"
  must_contain:
    - "<a fact or element a correct answer states>"
  must_not_contain:
    - "<a trap: a plausible wrong answer, a fabrication, or something the asker may not see>"
  notes: "<optional: an ambiguity a good answer names>"
  ```

  `must_contain` is v0.2's *key elements expected* and `must_not_contain` its *traps to score against*; there are no
  gold answers, as in v0.2.
  - **Blindness.** The form shows only the question. The original session's answer is never shown, and the anchor
    author does not look it up.
  - **Time.** About five minutes per question: 30 questions and 6 access probes are about three hours.
  - **When.** The sampled questions are handed over by Thu Oct 15. The anchors are due Mon Oct 19 at noon. The lock is
    committed that afternoon, and no arm runs before it.
  - **Disclosed bias.** The anchor author also leads the build. Writing the anchors before any answer exists is what
    keeps that honest, and every report names the author.
- **Where it lives.** The questions, the anchors and the sampling log are customer content. They live in the private
  engagement repository and are loaded by path. Nothing derived from them is committed here.

### 3.2 Runs and rubric

- **Runs:** three per question per arm. Variance is a result: mean and spread are both reported, and consistency is
  scored once per arm and question across the three runs.
- **Model:** every Claude arm runs the same model id, recorded in the lock. A4 runs are checked against it through the
  `llm_calls` ledger (`bench_memory`'s `verify_models`). A run on another model fails the run, it is not scored.
- **Rubric:** workbook v0.2 unchanged. Seven dimensions scored 0/1/2, weighted to a composite out of 100
  (Correctness 12.5, Completeness 10, Precision 7.5, Grounding 7.5, Disambiguation 5, Actionability 5,
  Consistency 2.5). Correctness 0 is reserved for fabrication. Governance is a gate, not a dimension: any leak or
  fabricated claim zeroes the question.
- **Personas:** verdict questions run as the Principal persona. Access probes run as both.

### 3.3 The lock

`protocol.lock` is a small YAML file in the private repository, committed before the first run of a round. It pins, by
sha256 where it names a file:

- the questions file, the anchors file and the sampling log;
- the rubric and its weights;
- the judge prompt and the judge model;
- the answer model;
- the runs per question, the arms, the personas;
- the thresholds of §4 and the audit bar of §5;
- the ontology freeze date `D` and the commit of this repository the round runs from.

`run_eval run` refuses to start when any pinned file's hash differs from the lock, and every run record carries the
lock's own sha256. Changing anything pinned is a new protocol version, re-locked, and the earlier round's results stay
reported under the earlier version. Every named next test is such a new version: it adds questions drawn from the same
sampling frame, with fresh anchors written before any arm runs, and its verdict is computed on the new version's
questions alone, never pooled with the earlier round.

## 4. Arms and verdicts

| Arm | What it is | Driven by |
|---|---|---|
| **A4** | The Agnes eval agent, graph on | `POST /api/v1/agents/{slug}/responses` |
| **A3r** | Claude, no tools, given the seed pack plus every tool result of the matching A4 run | One API call per A4 run (`AnthropicArm`, same model as A4) |
| **A4g−** | The same agent, same owner and scope, `graph_mode: none` | The same endpoint, a second slug |
| A0 | Claude, no context | Optional floor, reported, never decides a verdict |
| A3 *(deferred)* | claude.ai, a project holding the seed pack, and the Microsoft 365 connector | By hand, imported with `run_eval import-transcript`; not in the first round |

**Why A3r, and what it does not answer.** A3r holds exactly the evidence Agnes found, so Test A isolates what the
platform adds on top of that evidence: its tools, its rules, its iteration and its governance. It does not test whether
a customer could have found that evidence without Agnes. That is A3's question, so A3 is the **named next test** when
Test A says "the platform earns it": the platform's lead counts only once it also holds against what a customer can set
up in a day.

Every verdict is computed from a **paired bootstrap 95% interval over questions** of the per-question mean composite
difference (three runs averaged first). The gates apply to A4 in both tests.

### Test A — A4 against A3r

| Verdict | Condition |
|---|---|
| **Platform earns it** | mean difference ≥ 10 and the interval's lower bound > 0. Next test: A3 (deferred) |
| **The value is context engineering** | the interval's upper bound < 10 |
| **Inconclusive** | anything else. Next test: the question count doubled from the same sampling frame, under a new protocol version (§3.3) |

Gates on A4, each failing Test A outright: access leak count = 0, governance gate pass rate = 100%, tokens to an
acceptable answer ≤ 2× A3r's, both counted from the `llm_calls` ledger and the API usage. The ≥ 10 bar is workbook
v0.2's threshold 2, "the deciding test", kept as written.

### Test B — A4 against A4g−

| Verdict | Condition |
|---|---|
| **The graph earns its place** | mean difference ≥ 5 and the interval's lower bound > 0 |
| **The graph does not earn its place, at this ontology** | the interval's upper bound < 5 |
| **Inconclusive** | anything else. Next test: graph-shaped questions only, count doubled, under a new protocol version that changes nothing else |

The bar is lower than Test A's because A4g− keeps collection search, the semantic layer and memory, so the graph's
marginal value is naturally smaller than the platform's. The graph-shaped and lookup strata are reported separately;
only the overall difference decides. Token cost of A4 relative to A4g− is reported, not gated.

## 5. Grading

- **Judge.** A pinned model (in the lock) reads the question, the anchors, the rubric and one answer, and returns the
  six per-answer dimension scores and the governance gate, with a one-line reason per dimension. **Consistency** is
  not a per-answer dimension: a second judge call per arm and question reads that arm's three answers together and
  returns one consistency score, which is written onto all three runs, as v0.2 prescribes. The arm label, the run number
  and any tool trace are stripped. Answers are shuffled across arms before judging. A refused or failed judge call
  fails that answer's grade; it never scores 0.
- **Human audit.** A person blind-grades a stratified 20% sample (every arm, every stratum, at least one run of every
  question) in the existing nonce-hidden grading sheets (`scripts/eval/grade.py`).
- **Audit bar.** If fewer than 80% of audited answers have a judge composite within 15 points of the human composite,
  every verdict of the round is reported as **inconclusive (judge)**, with the next test being a full human grade of
  the same answers. Where the judge and the human disagree on the governance gate, the human's grade stands.
- **Literal checks first.** A fabricated figure or a named leak found by the access probes is a fail whatever the judge
  says.

## 6. Per-agent graph scope

The one shipped product change.

- **Field.** `agents.graph_mode`, values `all` and `none`, default `all`, joining `plugins_mode`, `connections_mode`,
  `tables_mode` and `memory_mode` in `_MODE_FIELD_TO_SCOPE` (`app/chat/agent_profile.py`). A `selected` value (a subset
  of entity types) is out of scope.
- **Effect when `none`.** For that agent's runs:
  - the graph section of the rendered workspace prompt is omitted. This covers both prompt paths: a persona built by
    `build_profile`, and an agent with an empty `system_prompt`, which runs on the default workspace template. That
    template's `graph.enabled` context value is computed per run from the agent's `graph_mode` and the instance switch,
    never from the switch alone;
  - `FACTS_ACCESS_RAILS` is not appended (today gated on the instance switch alone);
  - the `graph_*` MCP tools and the graph REST routes, including the retired `/api/facts/*` paths, are not offered and refuse the call when made for that agent,
    whether the credential is the agent's session principal or a durable agent PAT (which resolves to the owner's
    user dict, so the gate reads the agent id from the token, not from the principal type).

  The instance switch still wins: `graph_mode: all` grants nothing on an instance with `graph` off.
- **Surfaces.** The agent API and `agnes agent` CLI set it; the `/agents` builder shows it. The scope snapshot records
  it.
- **Storage.** Postgres only: an Alembic revision and the SQLAlchemy model, no DuckDB step (the PG-first ratchet).
- **Coverage.** Basic coverage of a new feature: an agent with `graph_mode: none` gets no graph tools and no graph
  prompt section, whether or not it has its own `system_prompt`; the same agent with `all` gets both; a `graph_*` call
  under the `none` agent's principal is refused.
- **Changelog** fragment and the user-documentation page for agent profiles in the same PR.

## 7. One harness

1. **Infrastructure.** `scripts/eval` imports from `scripts/bench_memory`: the budget guard (`--max-usd`, projected-spend
   reservation, resumable exit), LLM calls through `connectors/llm`, model verification, the bootstrap, and the
   report writer. The direct `anthropic.Anthropic` calls in `scripts/eval` go.
2. **A command line for grading and the decision.** `run_eval judge`, `run_eval audit-sheet`, `run_eval decide`. The
   last prints both verdicts, each with its interval, its gates and, if inconclusive, its named next test.
3. **Test A and B arms.** `run_p_ablation.py` is folded into `run_eval` as the A4g− arm; it no longer depends on a
   person flipping a switch. A3r reads each A4 run's tool results from `GET /api/chat/sessions/{id}/messages`, as the
   CBB does, following the `cursor` until the last page so a long session's later results are not lost, and records
   the sha256 of the context it sent. A session whose pages cannot all be read fails that A4 run.
4. **Customer material out.** `tests/fixtures/eval/workbook_v0_2/` and `seed_pack/` move to the private engagement
   repository. `prompts.py` loads any prompt set by path and verifies it against the lock. The scope-note waivers in
   the fixture README and in the fact-graph spec are removed once the files are gone.
5. **The neutral fixture.** A synthetic SharePoint-shaped corpus from `corpus_gen.py` with a committed seed, split
   into a training half and a held-out half before anything else is generated. The ontology is built from the training
   half only. Questions and anchors are written against the held-out half. It is the harness's reference fixture: CI
   runs it end to end against a scripted LLM, and anyone can run it for real.
6. **The engagement repository's harness** becomes a run config plus the private fixtures over `scripts/eval`. Its
   own runner is retired, so one metric has one implementation.

## 8. The named alternative

- **GBrain** ingests the neutral fixture's corpus through its own pipeline. Agnes ingests the same corpus through its
  own (collections, extraction, graph).
- **Same protocol.** The neutral fixture's held-out questions, anchors and rubric, locked as in §3.3, three runs.
- **Same answerer.** Each system's retrieval output for a question is handed to one pinned answerer, so the comparison
  is about what each brain retrieves, not whose agent writes better prose. Agnes's own end-to-end agent answer is
  reported beside it.
- **Verdict.** Two systems compete, so the rule is symmetric around zero, with the bar at 10:

  | Verdict | Condition |
  |---|---|
  | **Agnes ahead** | mean difference ≥ 10 and the interval's lower bound > 0 |
  | **GBrain ahead** | mean difference ≤ −10 and the interval's upper bound < 0 |
  | **No difference shown** | the whole interval lies between −10 and +10 |
  | **Inconclusive** | anything else. Next test: the neutral fixture's question count doubled, as a new protocol version |
- **Caveat on every report:** this compares the two systems on a synthetic corpus, not on the customer task.

## 9. Hosting the memory-store bake-off

Agreed with the Corporate Memory coordinator on 2026-10-14. The CBB stays the instrument; the seam is new.

- **Backend adapter** in `scripts/bench_memory`:
  - `teach_lesson(lesson, as_user)` — the lesson handed in directly; isolates storage and retrieval;
  - `ingest_conversation(conversation, as_user)` — the candidate extracts for itself; includes capture;
  - `recall(question, as_user) -> context`;
  - `erase(item)`.

  The current Agnes path in `cbb_agnes.py` becomes the first adapter, unchanged in two respects: it provisions only
  through the Agnes API, never by direct database writes, and it keeps #4131's handling of refused calls. #4131's CBB
  results are our store's baseline, so the refactor must reproduce them (§11 check 9).
- **Ownership.** The evaluator track builds the seam; the Corporate Memory track does not take a card for it.
- **Scoring.** `recall`'s context feeds one pinned answerer and judge for every candidate, as LoCoMo's A0–B1 arms do.
  The CBB's A0 floor and A1 ceiling, its leak, personal and PII probes, latest-approved-wins, and cost per correct
  answer carry over. Agnes's end-to-end answer is reported for our store only, as a side figure.
- **Both teach modes** run for each candidate.
- **Refusals fail.** A refused or failed provider call fails the item; it never counts as "knew nothing".
- **Hard-requirement gate, scored first:**
  - *automatic:* leak probes, personal probes and erase-then-recall;
  - *paper:* review and curation, provenance, semantic-layer routing, Postgres only, on-prem parity with no new
    cloud dependency, licence.

  Scoping that the adapter has to build for a candidate is recorded as "scoping built by us" and counts against
  adopting it.
- **Candidates.** Our store, Mem0 and Graphiti are expected to run. Letta and GBrain are assessed on paper first.

## 10. Cost, spend and schedule

No run starts without spend approval. The workspace key is capped until 2026-11-01. Each run is prepared as one
command, and the command, its estimated cost and its run count go to the brain coordinator, who gets the budget and
the key from Jordan. This design never names a key.

| Run | Answers | Estimate |
|---|---|---|
| Pilot round, Tests A and B | 180 A4/A4g− plus 36 access-probe answers; 90 A3r calls; about 300 judged | $90–180: A4 on the pilot instance's model path; A3r about $10–20 and the judge about $20 on the Anthropic key |
| GBrain against Agnes, neutral fixture | 2 systems × 30 × 3, plus both ingests | $40–80 |
| Memory-store bake-off | 3 candidates × 2 teach modes, CBB regression tier | $150–240 |

| Week of | Done means |
|---|---|
| Oct 12 | This spec merged. Thu Oct 15: the 30 sampled questions and 6 access probes handed to Jordan as blank anchor forms. |
| Oct 19 | Mon noon: Jordan's anchors in. Mon afternoon: lock committed. Then A4 and A3r run and are judged; audit sample graded. |
| Oct 26 | Evidence review: Test A verdict; Test B verdict or "inconclusive" with its next test; GBrain comparison; bake-off. |

Test A does not depend on §6, so it can run in the week of Oct 19 while `graph_mode` is built. Test B needs §6 merged
and deployed to the pilot instance before its arm runs.

## 11. Acceptance checks

1. `run_eval run` against a lock whose questions file has been edited by one byte exits non-zero, naming the file,
   and writes no run record.
2. On the neutral fixture with a scripted LLM, `run_eval run` then `judge` then `decide` produce both verdicts, each
   with an interval, without a network call. This is the CI check.
3. `run_eval decide` on a fixed set of scores prints each of the three verdicts of Test A and of Test B on inputs built
   to produce them, and an inconclusive verdict prints its named next test.
4. A judge call that fails or refuses leaves that answer ungraded and the round's verdict incomplete; it never yields
   a 0.
5. An audit sample below the 80%-within-15 bar turns every verdict of the round into *inconclusive (judge)*.
6. An A4 run on a model other than the lock's fails the run.
7. `grep` over this repository after §7.4 finds no file from `workbook_v0_2/` or `seed_pack/`, and the scope-note
   waivers are gone.
8. An agent with `graph_mode: none` is offered no `graph_*` tool and no graph prompt section, and a `graph_*` call made
   under its principal is refused. The same agent with `all` gets both, on an instance with the switch on.
9. The CBB runs through the backend adapter with the Agnes adapter and gives the same per-question results as the
   current runner on the same recorded corpus.
10. An A3r record names the A4 run it was built from, and its context is exactly the lock's seed pack followed by
    every tool result of that run, read across every page of the session's messages; `context_sha256` covers both.
11. `--max-usd` stops every runner in this design before it exceeds its cap, with a resume command.

## 12. Not in scope

- A `selected` graph mode (a subset of entity types per agent).
- Glean, Rovo or Microsoft 365 Copilot as the named alternative. Each needs a licence and a tenant, and would slip
  past Oct 26.
- Running GBrain on the pilot engagement's documents. That needs the customer's written consent first.
- Session-analysis signals (thumbs, repeated questions) as evidence of cause. They are signals; this evaluator is
  what shows a cause.
- The improvement loop's own gate (knowledge-evaluation spec, Part 2). It can reuse the lock and the judge later.
