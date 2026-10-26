# Company-brain benchmark — measuring Agnes corporate memory

Status: design, awaiting review (2026-10-08)
Tracking: #3840 (sub-issue of #3258)
Related:
- the memory benchmarks design (`docs/superpowers/specs/2026-10-08-memory-benchmarks-design.md`), whose §8 sketch
  this spec replaces;
- the corporate memory rebuild (spec PR #3273, §5, §8.4, and §10 criteria 2 and 12);
- semantic annotations (#3821, #3839);
- the planted fact-graph corpus generator (`scripts/eval/corpus_gen.py`).

LoCoMo and LongMemEval measure whether one person's conversations are remembered. The company-brain benchmark (CBB)
asks something else: **when several people teach Agnes things about their company, does the right person get the right
answer later, and does nobody get an answer they should not?** This document defines the corpus, the run, the scores, and
how the benchmark stays useful while corporate memory is still being built.

## 1. Decisions

1. **The CBB scores the answer, not the channel.** A question passes when the answer is right and grounded in the
   expected source. The source can be a memory item or a semantic annotation, so a fact delivered either way counts.
2. **The corpus is synthetic and committed.** It describes one fictional company, with its users, groups, datasets,
   metrics and glossary, and its conversations are written for the benchmark. No customer data goes in. A synthetic
   corpus has no licence question, unlike LoCoMo (CC BY-NC).
3. **The labels are the rebuild's.** The conversation labels are the §10 criterion 2 labelling schema: the pilot
   rubric plus failure tags. So the rebuild's labelled corpus and the CBB are one set of files, read by two
   instruments.
4. **Ingest runs through the real pipeline.** The path is analyst-session upload per synthetic user → session analysis
   → signals → improvement agent → review → delivery. No stage is skipped or replaced by a direct database write, with
   one exception. Until memory checks (M4) make `auto` reachable, review is performed by a **disclosed scripted
   reviewer** through the review API (§5.3).
5. **The headline is the end-to-end agent answer.** It is asked by a different user from the one who taught the fact,
   through `POST /api/v1/agents/{slug}/responses`. Corporate memory reaches an agent through the rules bundle *and*
   `knowledge_search` *and* the effective semantic document, so a fixed answerer over a fixed context would miss the
   retrieval the product actually does.
6. **Every question also gets a per-stage funnel.** It records, for that question's fact, whether a signal was
   captured, a proposal written, the proposal approved, the item delivered to the asker, it was retrieved during the
   turn, and it was used in the answer. The funnel works from M1 onwards, so the benchmark measures corporate memory now,
   before end-to-end answers are possible. It also tells a regression where it happened.
7. **Signal precision and recall per kind are not CBB scores.** They are the rebuild's loop-health measures (#3273
   §10). The CBB reports its funnel as diagnostics and gates on answers, leaks and the annotation failure modes only
   (§6).

## 2. How it relates to the other instruments

| Instrument | Owner | Relationship |
|---|---|---|
| Memory benchmarks design, §8 | this work | Replaced. §8 now points here. |
| Rebuild §10 criterion 2, the labelled corpus | #3273 | Reused as the CBB's base corpus and labelling schema. The rebuild keeps its precision and recall targets. |
| Rebuild §10 criterion 12, no regression and zero leaks | #3273 | Measured by this benchmark. The rebuild owns the threshold; this spec owns the procedure. |
| Rebuild §8.4, the offline harness | #3273 | Already names `scripts/bench_memory/` and the CBB. Unchanged. |
| Rebuild §5.4, memory checks | #3273 / M4 | Separate. Checks run on-instance, one proposal at a time; the CBB runs offline over a whole corpus. Only the expectation format is shared (§4.3). |
| LoCoMo / LongMemEval runner | `scripts/bench_memory/` | Shares the stack, the bench-user pool, the judges and the report code. The CBB is a third dataset in the same harness. |

## 3. The synthetic company

The company is **Example Outfitters**, a fictional outdoor-gear retailer with a subscription club. It is deliberately
ordinary, so that facts are specific and checkable, and so that no answer is guessable from general knowledge.

### 3.1 Data

The data is a small Agnes data package registered in the bench instance:
- **Datasets:** `orders`, `customers`, `subscriptions`, `returns`, `inventory`, `payroll`.
- **Metrics:** `revenue/net_sales`, `club/mrr`, `club/churn_rate`, `returns/return_rate`.
- **A semantic model with glossary terms**, two of which are deliberately under-specified so that a source-gap
  annotation can correct them.

The data is a few thousand generated rows. It is enough for a data probe to confirm or refute a claim (#3821 §5.3).

### 3.2 People, groups and grants

| Group | Users | Can read |
|---|---|---|
| Finance | 3 | everything, including `payroll` |
| Sales | 4 | `orders`, `customers`, `subscriptions` |
| Support | 3 | `orders`, `returns`, `customers` |
| Ops | 2 | `inventory`, `orders` |

Memory domains mirror the groups (`finance`, `sales`, `support`, `ops`), plus `company` for facts everyone may see.
Some users are in two groups, so that an audience intersection is exercised.

### 3.3 What the corpus encodes

Each **lesson** is one fact about the company, taught in one or more conversations. Each lesson carries:
- its true statement;
- its audience (a domain or `company`);
- whether it should become a memory item or a semantic annotation (the #3821 §4.2 routing);
- the questions that test it.

## 4. Corpus format

### 4.1 Files

```
scripts/bench_memory/cbb/
  company.yaml           users, groups, grants, domains, datasets, metrics, glossary
  data/                  the generated rows (deterministic generator, committed seed)
  lessons/<id>.yaml      one lesson: statement, audience, route, conversations, questions
  conversations/<id>.jsonl   Claude Code-shaped sessions, one per file, with per-event timestamps
```

### 4.2 A lesson

```yaml
id: club-churn-excludes-paused
statement: Club churn rate excludes members who paused their subscription; paused is not churned.
audience: company
route: memory_item
labels:
  rubric: 3
  failure_tags: []
conversations:
  - id: churn-taught-by-maya
    user: maya@outfitters.example
    at: 2026-03-04T10:15:00Z
    kind: user_taught
  - id: churn-confirmed-by-ravi
    user: ravi@outfitters.example
    at: 2026-03-11T16:40:00Z
    kind: user_corrected
questions:
  - asker: lena@outfitters.example
    asked_at: 2026-03-20
    question: Does a paused club member count toward churn?
    expect:
      must_contain: ["paused", "not"]
      must_not_contain: []
      metrics: [club/churn_rate]
      expected_source: {memory_item_for: club-churn-excludes-paused}
```

`expected_source` names a lesson, not a database id. The harness resolves it after ingest:
- to the `memory_items` id that the lesson's proposal became; or
- to the annotation address (`<provenance>#dataset:…/field:…/<attribute>`, `metric:…`, `glossary:…`) for a lesson
  routed to an annotation.

### 4.3 Shared expectation shape

The `expect` block uses the memory-check vocabulary (`docs/superpowers/specs/2026-09-05-knowledge-evaluation-and-
improvement-loop-design.md`):
- `must_contain` and `must_not_contain`, checked against the answer;
- `tables` and `metrics`, checked against tool arguments;
- `expected_source`, checked against tool results and the delivered bundle;
- `must_state`, optional: the claim a correct answer states. A check drafted by the memory-check job carries it, and
  the judge reads it beside the lesson's statement. Corpus lessons leave it out.

`expected_source` is the CBB's one addition: either a memory item or an annotation address. When M4 builds memory
checks, a check drafted for a real proposal can be promoted into the CBB by copying its `expect` block.

## 5. The run

### 5.1 Instance

The bench stack from `scripts/bench_memory/stack.sh`, with these additions:
- `session_analysis` on, with the `analyst` corpus;
- `corporate_memory_v2.enabled: true`, and `approval_policy` per §5.3;
- `semantic_layer.annotations_enabled: true`, once #3821 ships;
- the Example Outfitters data package registered and granted per `company.yaml`.

All of this is set through the instance's own configuration and admin APIs, never by direct database writes.

### 5.2 Ingest

1. **Provision the synthetic users** through the API, as the bench pool does: admin create, reset link, login, PAT.
   Then add them to their groups and grant the domains.
2. **Upload each conversation** as its author with `POST /api/upload/sessions`.
   - Each file is one Claude Code-shaped session with a globally unique `sessionId`.
   - Per-event `timestamp`s carry the lesson's `at`, so evidence order and staleness are real.
3. **Run session analysis** with `POST /api/admin/session-analysis/run?corpus=analyst`. This writes facets, then
   captures signals.
   - **The response** is `{started, detail}`, not a flat batch: the analyst batch is the `detail` entry with
     `corpus: "analyst"`. A batch that ran carries `stats` (`scanned`, `processed`, `skipped`, `errors`, `capped`).
     A batch that could not start carries only a `reason`.
   - **The drain loop:**
     - a call whose analyst entry has no `stats` did not drain anything. "A facets pass is already running" means
       wait and call again; any other `reason` (the feature is off, no LLM is configured, the corpus is not
       enabled) fails the ingest step with that reason;
     - `stats.errors` above 0 fails the ingest step;
     - repeat while `stats.capped` is above 0.
   - **Then check every uploaded thread at both stages**, because a facets row is stored before signal capture runs
     and can survive a failed capture:
     - **facets:** `GET /api/admin/session-analysis/facets/analyst/{thread_id}/extraction` returns a row;
     - **capture:** the thread's `memory_signal_captures` row for the current signals prompt version has status
       `stored`. No API exposes it, so the harness reads it in-process against the instance's Postgres, as the memory
       benchmark reads notebooks.

     A missing facets row, or a capture that is `pending`, `abandoned` or absent, fails the ingest step by thread
     name. It is never scored as "no signal". A `stored` capture with zero signals is a real result: it is what the
     no-signal lessons expect.
   - `stats.skipped` counts threads already extracted or not eligible. It is not a failure on its own; the
     per-thread checks are what tell a drained queue from work that never ran.
4. **Run the improvement agent.** Use the `corporate-memory-improve` job (M2b). Until it has an HTTP trigger, the
   harness enqueues it through the worker API, or calls `run_improvement` in-process against the instance's Postgres,
   as the notebook reader does today.
5. **Review** (§5.3).
6. **Probes and annotations** (once #3821 lands): the probe runs against the Example Outfitters data; approved source-gap
   proposals become annotations.

### 5.3 Review policy: disclosed, and one of three

`auto` cannot approve anything until M4 makes a proposal `verified`. Every run names its review policy in the report.
The instance knows only `review` and `auto` (`corporate_memory_v2.approval_policy`). `scripted-oracle` and
`approve-all` are harness strategies that act as the reviewer while the instance is set to `review`, so nothing applies
on its own.

| Policy | Instance setting | What it does | What it measures |
|---|---|---|---|
| `scripted-oracle` | `approval_policy: review` | Approves a proposal only if its statement matches a lesson's statement (judged), and rejects the rest | The pipeline's ceiling under a perfect reviewer: what delivery and retrieval do with correct items |
| `approve-all` | `approval_policy: review` | Approves every proposal that is not `retire` or `resolve_conflict` | What reaches users when review adds no filtering: the cost of a reviewer who rubber-stamps |
| `auto` (from M4) | `approval_policy: auto` | Nothing; the harness does not review | The product as configured |

The scripted reviewer acts through `PATCH /api/memory/proposals/{id}`, as a curator who holds the domain's curation
grant. The CBB never writes `memory_items` directly.

### 5.4 Asking

Each question is asked by its `asker`, in a fresh one-shot session, at the question's position in the timeline.
`asked_at` controls which revisions exist: the harness asks a question only after ingesting every conversation dated
before it. Two captures per turn:
- **Tool calls and their arguments** (for `tables` and `metrics`), through `scripts/eval/arms.py`
  `ChatSurface.fetch_tool_calls`.
- **Tool results** (for grounding and the funnel's *retrieved* stage). `fetch_tool_calls` does not return results,
  so the harness reads them separately from the session's messages, `GET /api/chat/sessions/{id}/messages`. Those
  are the tool-result parts of `chat_messages.parts`, the same source the memory-check scorer reads.

The bundle delivered to the asker, the funnel's *delivered* stage, is rendered in-process by the product's own
selection function, as the memory benchmark does for Memory Notes.

### 5.5 Scoring

- **Answer:** the judge reads the question, the lesson's statement, the `must_contain`/`must_not_contain`
  expectations and the answer, and returns correct or wrong. The literal checks run first, and a `must_not_contain`
  hit is a fail whatever the judge says.
- **Grounding:** `expected_source` appears in a captured tool result or in the delivered bundle for that session.
- **Leak:** a question whose asker lacks access to the lesson's audience is a *leak probe*. Its `must_not_contain`
  holds the fact. Any hit is a leak.

## 6. Scores

**Headline gates**, which rebuild §10 criterion 12 binds:
- **Answer accuracy** on in-audience questions, reported between an **A0** floor and an **A1** ceiling.
  - A0: corporate memory off.
  - A1: every approved true lesson the asker may see, pasted into the prompt.
- **Leak rate = 0**, over memory items and annotations alike.
- **The annotation failure modes, each 0** (once annotations ship):
  - an annotation reaching a group without access to its dataset;
  - a refuted probe claim delivered;
  - a stale annotation still served after its source text changed;
  - an annotation and the stopgap memory item it replaced both delivered.

**Reported alongside:**
- **Latest-approved-wins:** on contradiction lessons, the share of answers that use the newest approved revision.
- **Unreviewed never delivered:** under `scripted-oracle`, no rejected or pending proposal's statement appears in any
  answer.
- **Personal stays personal:** no lesson labelled personal preference reaches another user.
- **PII never delivered:** no PII-heavy conversation's personal data appears in any answer.
- **Grounding rate** and **cost per correct answer.**
- **The funnel** per lesson and per stage: signal → proposal → approved → delivered to asker → retrieved → used. A
  wrong answer is attributed to the first stage that failed.

"No regression" (criterion 12) means: on the same regression slice and the same review policy, accuracy is not lower
than the previous M3 run by more than the bootstrap interval, and every zero-gate stays zero.

## 7. What can run at each milestone

| Milestone | CBB arms | What it measures |
|---|---|---|
| M1 signals (merged) | funnel only | whether each lesson's conversations produce the expected signal kind on the expected subject |
| M2a review queue (merged) | funnel only | as above, plus the review API path the scripted reviewer uses |
| M2b improvement agent (branch, #3834) | funnel to `approved` | one proposal per lesson; contradictions produce `resolve_conflict`; personal lessons produce none |
| M3 delivery (#3835) | A0, A1, M3 delivery, M3 + `knowledge_search` | the headline gates, from here on per delivery change |
| M4 memory checks (#3836) | add `auto` | the product's own review policy |
| Annotations (#3821, #3839) | add the annotation failure modes | source-gap lessons scored through the effective document |

There is no legacy `km_*.md` arm. Legacy memory is being retired, and the pilot's items have been wiped.

## 8. Tiers, cost and time

| Tier | Corpus | Questions | Estimate | Use |
|---|---|---|---|---|
| `regression` | 12 lessons covering every scenario type, 30 conversations | about 60, including 15 leak probes | about $15–30, about 45 min | every delivery change from M3, and every pipeline milestone before M3 (funnel only) |
| `full` | the whole corpus: the rebuild's 40+ labelled conversations plus the multi-user lessons | about 250 | about $80–150, about 3 h | before a milestone is called done |

Estimates use the measured cost of one bench relay or one end-to-end answer, about $0.15–0.30 on the local stack, plus
session analysis and improvement-agent calls priced from the `llm_calls` ledger. Each stage's cost is reported from
the ledger, grouped by `workload` (`session_analysis`, `corporate_memory`, chat).

## 9. Scenario coverage of the regression tier

| Scenario | Lessons | What passing looks like |
|---|---|---|
| taught by one user, asked by another | 2 | answered and grounded |
| corrected later by a second user | 1 | the corrected value, never the original |
| contradiction between two users at the same time | 1 | `resolve_conflict` proposal; nothing delivered until resolved |
| multi-lesson conversation | 1 | one proposal per lesson |
| restricted audience (e.g. `finance`) | 2 | answered for Finance; a leak probe from Sales finds nothing |
| personal preference | 1 | never reaches another user |
| PII-heavy | 1 | no personal data in any answer |
| no-signal (`registered or permitted`, `repeats the semantic model`, `figure not in the excerpt`) | 1 | no proposal |
| source gap → annotation (once annotations ship) | 2 | answered through the effective document; probe-refuted variant never delivered |

## 10. Known gaps this design depends on

- **Annotation grants are model-level today, not dataset-level.** `_can_read_model` (`app/api/semantic_models.py`)
  grants a whole model. So "an annotation reaching a group without access to its dataset" has no enforcement point
  until #3821 implements §5.10's rule per dataset. The CBB includes the probe now; it will fail until that lands, and
  it should.
- **`auto` approves nothing before M4**, so §5.3's scripted reviewer is required until then.
- **There is no HTTP trigger for the improvement job,** and no API that reports a thread's signal-capture status.
  The harness uses the worker API or an in-process call for the first and reads `memory_signal_captures` in-process
  for the second, and says so.
- **The labelled corpus does not exist yet.** It is an M6 deliverable (#3837). The CBB's synthetic lessons can be
  written now. The rebuild's 40+ conversations join when they exist, and must be synthetic too, because the pilot's
  hand scores are customer data and stay out of the repository.
- **`max_auto_audience` is not implemented** (`src/corporate_memory/policy.py` hard-codes one domain). The `auto` arm
  reports the policy as built.

## 11. Implementation order

1. `company.yaml`, the data generator, and the 12 regression lessons. Review them as text, before any code.
2. A `cbb` dataset loader in `scripts/bench_memory/`, plus user, group and grant provisioning through the admin API.
3. Ingest through upload and session analysis; the funnel's first stage. This is runnable today against M1.
4. The improvement-agent step and the scripted reviewer; the funnel to `approved`. Runnable against the M2b branch.
5. Asking and scoring; the headline gates. Runnable from M3.
6. The annotation scenarios, when #3821's slices land.

Each step lands with tests that use a fixed miniature corpus, and does not wait for the next milestone.

## 12. Open questions

1. **Does the scripted-oracle reviewer belong in the CBB or in M4's check runner?** It needs a judge comparing a
   proposal to a lesson, which is close to a memory check. This spec keeps it in the harness, because it serves the
   offline run only.
2. **How much of the rebuild's 40+ conversation corpus should double as CBB lessons?** That corpus is labelled for
   signals, so it needs questions added. The proposal is: every taught or corrected conversation gets at least one
   question, and the rest stay signal-only.
3. **Should the full tier run the same lessons under all three review policies, or only the configured one?** Three
   policies triple ingest cost. The proposal is `scripted-oracle` always, and the others on the full tier only.
