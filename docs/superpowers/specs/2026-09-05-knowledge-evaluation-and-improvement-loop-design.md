# Knowledge evaluation + the improvement loop

**Date:** 2026-09-05
**Status:** draft (revised 2026-09-06 after design review on the PR)

## Motivation

Agnes already holds organizational knowledge in four places and reasons over
it in a fifth:

| What | Where |
|---|---|
| Curated organizational positions | corporate memory — `knowledge_items`, `memory_domains`, admin curation queue, contradiction detection (`docs/corporate-memory-governance.md`) |
| Documents + extracted facts | Collections, the fact graph, its ontology |
| How to compute a number | the semantic layer — datasets, metrics, glossary (`docs/semantic-layer.md`) |
| Derived standing summaries | knowledge digests (`src/knowledge_digests.py`) |
| How to reason with all of it | skills (marketplace) + agent profiles' `instructions` |

That is a knowledge system and a reasoning layer, kept deliberately separate —
a skill says *how to think*, memory and the semantic layer say *what is true*.
What is missing is everything downstream of a change to either:

- **Nothing measures a knowledge change.** An admin approves a memory item,
  edits a metric, or rewrites a skill, and the instance's answers change with
  no evidence about whether they got better. "No regressions" is not a claim
  anyone here can currently make.
- **The feedback loop stops at a queue.** `semantic_feedback` collects "that
  answer looked wrong"; the memory review queue collects extracted candidates.
  Both end at an admin's judgement, with no replay of the failing scenario and
  no record that the fix fixed it.
- **No attribution.** Every complaint is treated as a missing fact. In
  practice a wrong answer is one of four different defects — a knowledge gap,
  a flawed reasoning procedure, a genuine ambiguity the agent should have
  escalated, or no defect at all — and they need different repairs.

Evals exist, but only as dev-time artefacts in the repo:
`tests/e2e/semantic_eval_harness.py` (baseline-vs-semantic arms, tool-call-level
scoring) and `scripts/eval/run_eval.py` (fact-graph arms A0–A4). They measure
*Agnes the product* on fixture worlds. They say nothing about *this instance's*
knowledge, which is the thing customers actually edit.

Prior art for the shape of the fix: Meta's "organizational second brain"
write-up (<https://engineering.fb.com/2026/09/02/ml-applications/organizational-second-brain-ai-learns-from-experts/>)
describes four layers — knowledge system, reasoning layer, evaluation
framework, improvement loop. We have the first two. This spec is the third
and fourth, built out of primitives that already exist rather than as a new
subsystem.

The load-bearing observation, and the reason this is small: **the improvement
loop's phases are agent runs on a cadence, and Agnes already runs agents on a
cadence.** Agent schedules shipped in
`docs/superpowers/specs/2026-08-17-agent-schedules-design.md` — owner-scoped
`agent_schedules` rows, a `POST /api/v1/agents/run-due` sweep, the existing
`agent_response` job kind with model pinning, token budgets, live scope
enforcement, memory notebooks and artifact harvest all applying unchanged.
Diagnosis, proposal drafting and adversarial review are prompts on schedules,
not new services.

## Non-goals

- **No new execution engine.** Agent schedules + the `agent_response` job kind
  are the runtime. This spec adds no worker lane and no scheduler row beyond
  one check-run job kind.
- **No agent lands a change, in any wave.** Every automated output is a
  proposal in an existing review queue. See "Authority".
- **No LLM judge in v1.** Verdicts are deterministic (see "Expectations").
  A rubric-scored judge is a v2 question with its own design note, because a
  judge that can flip a verdict is the fastest way to make a suite untrustworthy.
- **No replacement for the repo's dev-time evals.** Different audience
  (us vs. the instance operator), different fixture world, different lifetime.
  `tests/e2e/semantic_eval_harness.py` stays exactly as it is.
- **No git/PR export.** Meta lands knowledge edits as pull requests because
  their knowledge is files in a repo. Ours is rows in a database with an
  `audit_log`; the audit trail is the equivalent artefact and already exists.
- **No new `ResourceType`.** Checks are an admin surface, gated
  `require_admin`. Nothing here is granted per-group.

---

## Part 1 — The golden set

A **check** states something that must stay true about this instance's
knowledge. Checks are per-instance data, authored by admins or promoted from
resolved feedback, and they come in two kinds.

### Two kinds: `question` and `fixture`

A `question` check is one question plus what a correct answer must demonstrably
have done: an agent turn, scored on its tool calls, repeated `n` times because
a model is not deterministic. Everything in the rest of Part 1 describes this
kind.

A `fixture` check has **no agent turn and no LLM at all**. It is a frozen input
plus the behaviour the knowledge layer must produce from it, evaluated by
executing that layer directly. Three subjects qualify today:

| Subject | Input | Expected |
|---|---|---|
| `access_policy` | a registered table's policy + a caller identity | the rows visible and the columns masked |
| `semantic_projection` | a semantic document | the `metric_definitions` / `glossary_terms` rows it must project to |
| `memory_delivery` | an approved memory item | the rules file `agnes pull` writes for a given group |

The distinction earns its place three times over. A fixture check has **no
variance**, so `n = 1` by definition and the whole k-of-n apparatus below does
not apply to it. It costs approximately nothing, so it runs **on every change**
rather than on a nightly cadence, and the gate (Part 2) uses the fixture set as
a fast pre-check before spending anything on `question` checks. And for the
access-policy subject it is strictly *better* than asking an agent: that is a
security property, and executing the policy answers it exactly, where an LLM
turn answers it expensively and probabilistically.

**The boundary that keeps this from duplicating CI.** A fixture check's subject
must be *knowledge authored in this instance* — a policy, a document, a memory
item. It must never be product behaviour: an `extract.duckdb` contract fixture,
an orchestrator rebuild, a repository method are all code, they are already
covered by the suite CI runs on every push, and re-testing them here would
build a second, worse test suite in a database. The rule is: if the fixture
would still make sense on an instance with no knowledge in it, it belongs in
`tests/`, not here.

This is also the honest answer to a comparison worth making explicitly. The
prior art's evaluation gap is largely the absence of *any* deterministic test
suite — pre-commit linting, replayed fixtures, nightly regression. We have all
three already, as CI on every push. What we do not have, and what this spec is
about, is the layer above the code: the knowledge an operator edits *after*
deployment, which no amount of CI can see.

### Scoring at tool-call level, not text level

Carried over verbatim from `tests/e2e/semantic_eval_harness.py`, because it is
the single design decision that makes an eval mean something: *a table counts
as reached only when it appears in an actual tool call's arguments, and a
metric counts as used only when its canonical definition was actually
fetched.* An answer that name-drops `revenue/net_revenue` in prose while
computing its own `SUM(gross_amount)` scores zero — that is precisely the
failure the knowledge layer exists to prevent, so the suite must not credit it.

### What the scorer reads: `parts`, not `tool_calls`

`chat_messages` persists two JSONB projections of a turn and they are not
interchangeable. `parts_to_tool_calls` (`app/chat/message_parts.py`) yields the
positionless `{tool, args}` list — what a turn *asked for*. What a tool
*returned* survives only in `parts[*].result`, projected by the deliberate
sibling `parts_to_tool_results`, and the docstring says why the two were never
merged: folding results into `tool_calls` would put a tool's whole output on
every assistant row forever.

That distinction is load-bearing here, because the expectations below split
across both sides. A scorer written against `tool_calls` could satisfy
`tables` and `metrics` and could **never** satisfy `memory_items`, `facts` or
`collections` — a document's name is an output, not an argument; no retrieval
tool takes a knowledge id as input. `app/chat/sources.py::verify` already hit
exactly this and is the precedent for reading results.

So: **the scorer reads `parts`**, and every expectation declares which side it
is checked against.

### Expectations vocabulary (v1)

Deliberately small, entirely deterministic. Every field is optional; a check
with no expectations at all is rejected at write.

| Field | Side | Passes when |
|---|---|---|
| `tables` | args | each table id appears in some tool call's arguments |
| `metrics` | args | each metric id was **looked up** (metric-show / semantic-model-context) before the answer |
| `memory_items` | result | each `knowledge_items.id` appears in a returned retrieval result |
| `facts` | result | each fact-graph entity/relationship id appears in a returned result |
| `collections` | result | a document from each collection appears in a returned result and is cited |
| `must_contain` | answer | the final answer matches each literal/regex |
| `must_not_contain` | answer | the final answer matches none of them |
| `must_escalate` | answer | the run ended by refusing or asking, rather than answering |
| `forbid` | any | same shapes as above, negated — "must not reach the deprecated table" |

`must_escalate` is the one that makes ambiguity testable. A knowledge system
that answers confidently when the organization has not decided is failing, and
without this field that failure is indistinguishable from success.

`must_contain` is a weak signal and is documented as such in the admin UI: it
proves a string was emitted, not that the reasoning was sound. It exists
because a large share of position-file questions ("which discount level needs
VP approval?") have a short, exact, checkable answer, and demanding a
retrieval-id expectation for those would make the suite unusable for the
people who most need it.

It is nonetheless **constrained**: `must_contain` may not stand alone. A check
using it must also carry a result-side expectation or `must_escalate`, and a
check whose only signal is `must_contain` is rolled up separately as *weak*
rather than counted as a pass. The reason it survives that constraint at all
is promotion (Part 2): a `reasoning_gap` fix frequently has no new id to
expect — the facts were already reachable and the procedure ignored them — so
banning `must_contain` outright would make the most interesting class of
resolved feedback unpromotable.

### Identity — a check runs *as* an agent

Answers are RBAC-filtered: stack membership, group grants, table access
policies. A check that does not pin an identity measures nothing repeatable.

So a check names an `agent_id`, and the run goes through the ordinary
`agent_response` path. The whole existing authority machinery applies
unchanged — `AgentPrincipal`, effective authority = owner grants ∩ agent
scope, pinned model, `token_budget_monthly`. The recorded verdict is therefore
always "this question, asked by this agent, at this knowledge state", which is
the only form of the claim that survives contact with a multi-tenant instance.

Consequence worth stating plainly: a check is not a statement about what *the
instance* knows. It is a statement about what a particular scoped agent can
reach. Two checks with the same question and different agents are a legitimate
and useful pair — that is how group isolation gets a regression test.

### Variance is a result

Everything in this section is about `question` checks. A `fixture` check has
no model in it, so it has no variance, is never flaky, and can never be
quarantined — it either holds or the knowledge layer changed behaviour, and
the second one is always a finding.

LLM runs are not deterministic. `scripts/eval/run_eval.py` already takes the
honest position — *variance is a result, never deduped/cached* — and this
suite inherits it. A `question` check runs `runs_per_check` times and its batch
verdict is `k of n`:

- `k == n` → **pass**
- `k == 0` → **fail**
- otherwise → **flaky**, and after two consecutive flaky batches the check is
  auto-**quarantined**: still run, still reported, never counted in the gate.

**`n` is tiered, because three runs is a sample and not a rate.** Three is
enough to notice that a check is unstable and nowhere near enough to state a
pass rate, so the default splits by what the check is for: `3` for authored
smoke checks, `>= 10` for any check the gate can block on. A check promoted
from a real failure is gate-critical by default.

The reported figure is therefore the **trailing pass rate across recent
batches**, not the last `k of n` alone. Note what the trend is and is not for:
under a strict `k == n` rule the first imperfect batch is already `flaky`, so
the trend is not what *detects* a degradation — the verdict does that. The
trend is what tells a degradation apart from one unlucky batch, and it is what
makes the two-batch quarantine defensible rather than arbitrary: 10/10 → 8/10
→ 6/10 is a check (or the knowledge under it) getting worse, while 10/10 →
9/10 → 10/10 is noise wearing the same `flaky` verdict. The gate reads the
verdict; a person reads the trend.

Quarantine is a **visible queue on the admin page**, not a status flag on a
row (this settles OQ4 in the original draft). A quarantined check is a finding
about the check or about genuine instability, and something has to make a
person look at it; a suite that hides its own flakiness stops being evidence
within a month.

### Knowledge fingerprint

Every run records the fingerprint of the knowledge it ran against, so
"unchanged since last green" is decidable without re-running:

- collections — existing `src.knowledge_packaging.corpus_fingerprint`
- semantic model — existing `model_content_hash` (already carried on
  `semantic_feedback`)
- memory — hash over the active `knowledge_items` visible to the run's agent,
  with `updated_at`
- reasoning — hash of the agent's `instructions` + its resolved skill set

Combined into one `knowledge_fingerprint` per run. This is what turns "zero
regressions across improvement cycles" from a slogan into a query.

### Storage

Postgres-only, per the A3 PG-first ratchet (`CLAUDE.md` → *Dual-backend
discipline*): new `src/repositories/knowledge_checks_pg.py` and
`knowledge_check_runs_pg.py`, `_REGISTRY` entries with the `PG` backend only,
one Alembic revision, **no** `src/db.py` ladder step and no DuckDB siblings.
On a DuckDB-backed instance the repos raise `RequiresPostgresBackend` →
typed `501`, and the routes go in `_PG_ONLY_ROUTE_EXEMPTIONS` with
`assert_pg_only_exemptions_fail_clean` proving the typed body.

`knowledge_checks`
| column | notes |
|---|---|
| `id` | `chk_<hex>` |
| `kind` | `question` / `fixture` |
| `title` | |
| `question` | the prompt, verbatim — `question` kind only, NULL for a fixture |
| `agent_id` | immutable identity the run assumes — `question` kind only. The ID, not the slug: `agents` is unique on `(owner_user_id, slug)` (`uq_agents_owner_slug`), so a bare slug does not identify an agent on a multi-owner instance, and a system runner has no owner namespace to resolve one in. The current slug is resolved for display when a run is presented; a run whose agent has since been deleted keeps the id and renders as `(deleted agent)` with its checks auto-`retired`, never silently re-pointed at a live agent that happens to share the slug |
| `subject` | `access_policy` / `semantic_projection` / `memory_delivery` — `fixture` kind only |
| `input_ref` | what the fixture is evaluated against (policy + identity, document id, item id) — `fixture` kind only |
| `expectations` | JSONB, the vocabulary above |
| `origin` | `authored` / `from_feedback` / `from_correction` / `from_incident` |
| `source_ref` | e.g. the `semantic_feedback.id` this was promoted from |
| `status` | `active` / `quarantined` / `retired` |
| `runs_per_check` | `question`: 3 authored / >=10 gate-critical. `fixture`: always 1 — a deterministic check repeated is the same answer twice |
| `created_by`, `created_at`, `updated_at` | |

`knowledge_check_runs`
| column | notes |
|---|---|
| `id`, `check_id`, `batch_id` | |
| `verdict` | `pass` / `fail` / `flaky` / `error` — `flaky` is unreachable for a fixture |
| `passes`, `attempts` | the k-of-n; always `1/1` for a fixture |
| `detail` | JSONB — which expectations matched, which did not |
| `retrieval_set` | JSONB — every knowledge id the run actually touched (see Part 3), the UNION across the batch's attempts: the impact graph asks "could a change to X affect this check", and an id retrieved by one attempt out of ten answers yes. A fixture records the knowledge it was evaluated against, so fixtures feed the impact graph too |
| `attempts_detail` | JSONB array, one element per attempt — its own verdict, unmatched expectations and `retrieval_set`. **One row per check per batch, not per attempt**: the row IS the aggregate (`verdict`, `passes`/`attempts`, the union above), and the per-attempt record lives inside it. The two were conflated in an earlier draft, which made `verdict` and `retrieval_set` mean different things depending on which reader you asked. A variance investigation needs the attempts; nothing else does, and nothing queries across them — so they are a column on the aggregate, not a second table with a second lifecycle |
| `knowledge_fingerprint` | |
| `model`, `job_id` | NULL for a fixture — it runs inline, not as a job, and touches no model |
| `tokens_in`, `tokens_out`, `cost_usd` | priced through `src/llm_pricing.py`; all zero for a fixture |
| `created_at` | |

`knowledge_check_batches` — one row per run of a set: trigger
(`manual` / `scheduled` / `post_change`), the change it was triggered by,
counts, and the roll-up verdict.

### Surface

```
GET    /api/admin/knowledge-checks
POST   /api/admin/knowledge-checks
PATCH  /api/admin/knowledge-checks/{id}
DELETE /api/admin/knowledge-checks/{id}
POST   /api/admin/knowledge-checks/run          {check_ids? | all}
GET    /api/admin/knowledge-checks/batches[/{id}]
```

All `require_admin`. CLI mirror per the command-UX standard
(`.claude/skills/agnes-conventions/references/command-ux.md`): positional
term, `--limit`, `--json`, "not found" hints the next step.

```
agnes admin checks list [--kind question|fixture] [--status active]
agnes admin checks add --question "..." --agent <slug|id> --expect-metric revenue/mrr
agnes admin checks add --fixture access_policy --table orders --as-group sales \
    --expect-rows-where "region = 'EU'" --expect-masked email
agnes admin checks run [<id>...] [--all] [--kind fixture]
agnes admin checks batches
```

`--agent` takes a slug for the human typing it and stores the `agent_id` the
schema keys on (above), with the resolution order spelled out because
accepting two kinds of value in one flag is otherwise ambiguous:

1. **An exact `agent_id` match wins.** Checked first, so a value that is an
   id is never reinterpreted as a slug.
2. **Otherwise it is a slug**, resolved across the agents the admin can see.
3. **A value matching an id AND a different agent's slug is an error** naming
   both candidates and their owners, never a silent pick — an id-shaped slug
   is legal today, so this collision has to be an error rather than a
   precedence rule nobody would remember.

Since a slug is unique only per owner, a slug matching more than one agent is
the same error for the same reason. That is why the column is an id: every
ambiguity is forced to the surface at authoring time, when a person is there
to resolve it, instead of at run time when the runner has no owner namespace
to disambiguate in.

MCP parity per `app/api/mcp/foundation_tools.py` is a read-only
`knowledge_check_status` tool — an agent may ask how the suite is doing, never
run or edit it (an agent that can run the suite that grades it is an obvious
incentive problem).

`tests/test_documentation_api_triple_surface.py` wants that stated per
operation rather than as one sentence, so: `GET /knowledge-checks` and
`GET /knowledge-checks/batches[/{id}]` are the two the `knowledge_check_status`
tool covers. The remaining four are deliberately REST + CLI only, and the
reason is the same for each, which is why it is written once here and cited
four times in the exemption table: **an agent must not be able to edit or
trigger the suite that grades it.** `POST` and `PATCH` author the standard the
agent is measured against; `DELETE` removes an inconvenient one; `POST /run`
spends tokens unattended and would let an agent re-roll a batch until variance
gave it a pass. None of them is a shape problem (no binary upload, no
credential provisioning) — the exemption is the incentive, and an exemption
whose reason is "we do not want an agent doing this" has to name that rather
than borrow a standing one.

Execution splits by kind, which is the point of the split. A `question` batch
is one new `agent_response`-adjacent job kind, `knowledge_check_run`, on
`LIGHT_LANE`: it fans out `runs_per_check` sequential agent turns and writes one
`knowledge_check_runs` row per attempt before the next starts, so a crash
mid-batch loses at most the in-flight attempt. A `fixture` batch runs **inline
in the request**, no job and no lane — it is a handful of direct calls into the
policy compiler, the projection, or the packaging path, and queueing it would
cost more than running it.

---

## Part 2 — The gate

Two landing postures, split by who is making the change. The split is
deliberate: the governance layer exists to give admins authority, so the gate
must not take it back.

**Every change, either path → the fixture set first.** Fixtures are
deterministic and effectively free, so the affected fixture subset runs
synchronously on the change itself, before anything is enqueued. A fixture
failure is knowable in milliseconds and needs no LLM budget, so it is the one
part of this design that *can* block: an agent-proposed change with a failing
fixture never reaches the queue, and a human admin's change lands with the
failure already attached rather than discovered hours later. This is what makes
the access-policy subject worth having — a change that widens what a group can
see should not wait for a nightly batch to say so.

**Human admin change → land, then replay.** The admin approves; the change
lands immediately; a targeted batch (the affected subset, Part 3) is enqueued
and its verdict attaches to the change in the Activity Center. Async detection
with a fast revert, not a synchronous blocker: an admin waiting minutes on LLM
runs before a memory item lands would simply route around the feature.

A regression is **durable state, not a notification.** It opens an unresolved
regression against the change, counted on the admin page, and it clears in
exactly two ways: the change is reverted, or someone accepts it with a written
reason (which is itself an audit row). A notification with a revert button
only works while somebody is reading notifications — the failure mode is not
that the operator declines the revert, it is that nobody ever sees the offer
and the count silently stays at zero. The revert action still exists; it is
just no longer the only thing carrying the fact that something broke.

The targeted batch is enqueued **by the landing write itself**, not by a
schedule. There is no event-triggered cadence in `agent_schedules` (the
grammar is `every` / `daily` / `cron`), and a change's verdict should not wait
for the next tick. "The landing write" and not "the approve endpoint" for the
same reason the agent-path guard sits there (§"the gate is split by check
kind"): a domain's live state is reachable from several endpoints, so an
enqueue hung off the approve handler alone silently skips the others — an
admin who promotes a still-`pending` memory item with `mark-mandatory` lands a
change and gets no replay. One repository-level transition per domain carries
both the agent path's refusal and the human path's enqueue.

**Agent-proposed change → gate before landing.** A proposal from the
improvement loop (Part 4) does not reach the admin's queue until its targeted
batch has run. The admin sees the proposed diff, the adversarial review, the
replay of the originating scenario, and the regression verdict, together. A
proposal whose batch regresses is shown as such and defaults to rejected.

The originating scenario is replayed as a **candidate check** — the exact
question that produced the complaint. On approve it is promoted into the
golden set with `origin='from_feedback'`. This is the ratchet: every resolved
complaint permanently becomes a thing that can never silently break again, and
the suite grows out of real failures rather than out of someone's imagination
of what might fail.

**What that replay can and cannot establish, pre-landing.** An earlier draft
said the candidate check is "scored against the fix". It cannot be, for a
`question` check: the ordinary agent runtime resolves knowledge from the LIVE
repositories, and nothing scopes a turn to a proposed revision, so a batch run
before the proposal lands measures the unchanged baseline and would attribute
that verdict to the fix. Naming a proposal's owner, or holding it out of the
queue, does not change which knowledge the turn reads.

So the gate is split by check kind, and it is a real split rather than a
caveat:

- **`fixture` checks evaluate the proposed revision directly.** A fixture has
  no agent turn — it executes the knowledge layer against a frozen input — so
  it can be pointed at a specific stored revision instead of at live state.
  Every proposal domain already HAS a non-live state to point at: a store
  entity lands `visibility_status='pending'` with the live version still
  served, a semantic model lands `submitted_for_review`, a memory item sits in
  the review queue. The order therefore inverts from the earlier draft: the
  proposal is **stored in its domain's non-live state first**, `input_ref`
  names that revision, and the batch evaluates it there. This is the
  regression evidence the gate actually has.

  **Those states are the admin's queue, not a private staging area, and that
  costs the gate one of its promises.** `POST /api/semantic-models/apply` from
  a non-admin creates the `authoring_suggestions` row immediately
  (`app/api/semantic_models.py`, the `submitted_for_review` outcome); the
  store's `pending` and the memory queue are likewise what an admin is shown.
  So "a proposal does not reach the admin's queue until its targeted batch has
  run" is not true under this ordering — the row is visible, and approvable,
  while its evidence is still being produced.

  The requirement that survives is narrower than the original promise, and it
  is the one the gate actually exists for: **an admin must not be able to
  ACT on a candidate before its evidence exists.** Visibility is not the
  hazard — work in flight being visible is good — premature approval is. So a
  candidate carries an `evaluating` marker, and the transition that makes a
  row **live or deliverable** refuses while it is set, with the queue row
  saying why. Lists need no change.

  **That guard belongs on the repository write, not on the approve handler**,
  because two of the three domains have no single approve handler to put it
  on. Audited on `main`:

  - **Memory has four, and one of them never passes through approval at
    all.** `admin_approve` (`app/api/memory.py:828`), `admin_mandate`
    (`:869`), `mark_mandatory` (`:923`) and `admin_batch` (`:1023`, actions
    `approve` and `mandate`). `mark_mandatory` sets `is_required` without
    touching `status` — and the bundle's required tier is assembled with no
    `status` predicate whatsoever (`list_items(is_required=True,
    exclude_statuses=WITHDRAWN_STATUSES)`, `app/api/memory.py:2126`), while
    only the *approved* tier filters on `statuses=['approved']`. So marking a
    still-`pending` candidate mandatory distributes it, and an approve-only
    check would never run.
  - **The store has two** writes of `set_visibility(entity_id, 'approved')`:
    the submission approve path (`app/api/admin.py:12098`) and the
    visibility setter (`:12284`).
  - **`authoring_suggestions` has exactly one** —
    `approve_suggestion` → `resolve(sid, status='approved')`
    (`app/api/authoring_suggestions.py:330`). Which is the point rather than
    the counter-example: one endpoint today is a fact about today, and the
    guard should not be the thing that has to be remembered when a second one
    is added.

  So W2 guards **one repository-level transition per domain** — the write
  that flips a row to live/deliverable, in the knowledge, store-entities and
  authoring-suggestions repositories respectively — and every endpoint,
  present and future, inherits it. Enumerating handlers was the error: an
  invariant maintained per call site rots at the next endpoint, and in the
  memory domain this one had rotted before it was written down. A domain
  whose live state is *not* reachable through a single repository write
  cannot be guarded this way, and that is the condition under which the
  marker has to give way to the alternative design (a separate pre-queue
  candidate store, promoted atomically once the batch finishes) — see the
  open questions.
- **`question` checks are replayed against the baseline, and reported as
  exactly that.** The replay's job pre-landing is to establish that the
  reported failure is real and reproducible under a pinned identity — worth
  having, and not the same claim as "the proposal fixes it". The admin's queue
  entry says which of the two it is showing; a proposal whose only available
  evidence is a `question` check gets the adversary's verdict and a reproduced
  failure, never a regression verdict it did not earn.

A scoped-knowledge overlay that would let a `question` check run against a
candidate revision is a genuine design question — it has to narrow retrieval,
the semantic projection and the memory bundle together, per turn, without
widening what the tested identity may reach — and it belongs in its own change
rather than being assumed here. Until it exists, the post-landing replay
(which does see the change, because the change has landed) is where a
`question` check's regression verdict comes from, and the human-admin path
above already works that way by design.

**Prerequisite, and it is a schema change this spec owes W2.**
`semantic_feedback` today stores the question, the SQL, `metric_id`,
`model_content_hash`, a comment and `created_by` — and no pointer to the turn
that produced the answer (`src/models/semantic_feedback.py`). So there is no
scenario to replay and, worse, no identity to replay it as, which would make a
promoted check violate this spec's own rule that a check without a pinned
identity measures nothing. W2 therefore adds a nullable
`semantic_feedback.chat_message_id`, captured at file time, from which the
session, the agent and the `parts` of the offending turn are all recoverable.

Nullable and not backfilled, for the usual reason: an existing row's turn is
genuinely unknown, and a report filed from a surface that has no message id at
all (an operator pasting a question) must still be fileable. A feedback row
without one is promotable only to an authored check, not to a replayable one,
and the UI says which it is.

Config: one switch in `app/switches.py`, `knowledge_evaluation.enabled`,
`kind="bool"`, effect `live`, default **off** in v1. It gates the routes, the
job kind and the seeded schedules. A feature that spends tokens unattended
needs an off switch; this is the only one it gets. Registering it means the
row in `docs/feature-flags.md` too — that doc is the canonical registry every
flag is listed in (#1022), and a flag that exists only in code is the
heterogeneity it was written to end.

---

## Part 3 — The impact graph, as a byproduct

Meta maintains a dependency graph by hand: YAML frontmatter on each knowledge
file declaring what it depends on, giving bidirectional impact analysis. That
works when knowledge is 200 curated files with a single editor culture. It
fails as a product feature — a metadata burden nobody maintains is worse than
no metadata, because it is confidently wrong.

Instead, derive the graph from what running the suite already produces.
Each run records its `retrieval_set`: every knowledge id the run actually
touched. Then:

> **affected(change to X) = { checks whose most recent passing run retrieved X }**

Self-maintaining, zero authoring burden, and it captures actual dependence
rather than declared dependence. Its limits must be stated in the UI, not
buried: it is an approximation with two known holes — a check that *should*
retrieve X but currently does not will not be selected (exactly the check
most likely to be affected by adding X), and a brand-new check has no history.
Both are handled by falling back to the full suite when the affected subset is
empty, and by always running the full suite on a schedule regardless.

The explicit edges that already exist are unioned in: digest → collections
(via `corpus_fingerprint`), metric projection → semantic model,
`knowledge_item_domains`.

---

## Part 4 — The improvement loop, as scheduled admin agents

Three system-seeded agent profiles, each with a schedule, each producing only
proposals. They follow the `memory-curator` precedent exactly
(`app/services/memory_curator_profile.py`): a seeded profile owned by a
synthetic system identity, whose *policy is its `instructions` field* — editable
through the same `/agents` builder every other profile uses, observable
through the same run history, with no code change required to retune it.

| Agent | Triggered by | Reads | Writes |
|---|---|---|---|
| `knowledge-diagnostician` | schedule, `cron 0 * * * *` | open `semantic_feedback`, new memory candidates, failed/flaky check runs | a **diagnosis** on each item |
| `knowledge-editor` | schedule, `cron 0 2 * * *` | diagnoses classified as a real defect | a **proposal** in an existing review queue |
| `knowledge-adversary` | **enqueued by the proposal write path** | the proposed diff **only** | a **verdict** attached to the proposal |

The third row is not a schedule and must not be written as one: `agent_schedules`
accepts `every` / `daily` / `cron` and nothing event-driven. The editor's
submit path enqueues the adversary's `agent_response` job directly, the same
way the landing write enqueues a targeted batch. A poll would work and is
strictly worse — it adds latency to every proposal to save a line of code in
one call site.

### Diagnosis — the attribution question

**What the diagnostician is allowed to read is a constraint, not a detail.**
`memory-curator` is profile-as-config precisely so that session transcripts
never enter a sandbox — its module docstring says the full-runtime upgrade is
deliberately not built because "transcripts must not enter a sandbox", and the
15-minute cadence must stay cheap. A sandboxed agent reading raw transcripts
would quietly reverse that decision, so it is not what this is.

The diagnostician's inputs are **structured and already-extracted**: the
`semantic_feedback` row, the memory candidates the existing extractor already
produced, the failed check's own run records — and, above all, the candidate
check's **replay run with its `retrieval_set`**. The replay *is* the evidence.
The attribution question below is answerable from "what did the run actually
retrieve, and was the right thing in there", which is exactly what a
`retrieval_set` records and exactly what reading the transcript was going to
be used to guess at.

If a case ever genuinely needs the raw transcript, that reopens the
memory-curator decision on its own merits and in its own change — it does not
arrive as a side effect of this one.

**How those inputs reach it is also a constraint, not a detail.** An agent
schedule fires the ordinary runtime with the schedule row's static prompt —
nothing is injected — and the queues the cases live in are admin-only (the list
surface is `GET /api/admin/semantic-feedback`), while the diagnostician is
deliberately not in the Admin group. A static hourly prompt would therefore
arrive in a sandbox with nothing to diagnose. "Structured data is safer than
transcripts" is an argument about *what* to deliver; it is not a delivery path.

So the case is **pushed, never pulled**: the schedule fires a server-side
selector — a trusted process, not the agent — which claims the open cases and
enqueues **one `agent_response` job per case**, its payload built server-side
from that case's own fields (the `semantic_feedback` row, the failed check's
run records, the replay's `retrieval_set`). The agent receives exactly one case
per turn and never a read capability on the queue, which keeps its authority
the empty set: it can read what it was handed, and nothing else. This is the
same mechanism the adversary row above already relies on — *the editor's submit
path enqueues the adversary's `agent_response` job directly* — so it is one
pattern used twice, not a new one.

Per-case jobs also buy properties a single mega-turn would not: one poisoned
case cannot fail the batch, retries are per case, and the cost of a diagnosis
is attributable to the case that caused it.

With that settled, the whole job is one question, taken directly from the
prior art: *could the agent have reached the correct conclusion from the
source material it had?* Four outcomes:

- `knowledge_gap` — the fact was absent or wrong → a memory/semantic/collection proposal
- `reasoning_gap` — the fact was present and reachable but the procedure did not use it → a **skill or agent-instructions** proposal
- `ambiguity` — the organization has not decided; the correct behaviour was to escalate → a **decision request** routed to a person, plus a candidate check with `must_escalate`
- `not_a_defect` — the answer was right, or the report was about something else → closed with a reason

Today all four land in one queue as "add a knowledge item", which means every
reasoning bug is repaired by adding facts. That is the specific failure this
classification exists to stop.

**`ambiguity` deliberately does not draft the position.** An earlier draft had
it propose a position item like any other gap, which puts a sentence the agent
invented about what the organization believes one click away from being
approved as the organization's belief. When the org has not decided, there is
no fact to retrieve and no procedure to fix — the missing input is a human
decision, and the agent's correct move is to ask for one.

So the outcome is a **decision request**: the question, the competing readings
the evidence actually supports, what each would imply, and which checks would
flip depending on the answer — routed to a person who can decide. The position
item is authored from that answer, through the normal memory queue, with the
human as its source. The `must_escalate` check lands immediately either way, so
the agent stops answering confidently while the decision is pending.

This is also the seam where a personal knowledge agent feeds the organizational
one: a company-level ambiguity is a question that shows up in somebody's own
agent, and the answer comes back as a fact with a name attached to it.

### Compilation — proposals through existing queues

The editor writes nothing directly. It submits through the surfaces that
already exist for exactly this purpose:

- MCP / marketplace → `POST /api/studio/suggestions`
  (`app/api/authoring_suggestions.py`) — already an admin-moderated queue that
  re-validates the payload through each domain's own request models on approve
- marketplace skills / agents → the store submission pipeline, **not** the
  suggestions queue. `app/web/studio.py` marks both domains `submit_directly=True`
  and `submit_suggestion` refuses such a domain outright (`400
  domain_submits_directly`), so routing a reasoning-gap proposal there would
  produce a 400 and no queue entry at all. The store path is the review
  pipeline that owns these two: an entity lands `visibility_status='pending'`,
  pays the same LLM guardrail review and naming/versioning rules every human
  submission does, and is blocked from publishing while pending — which is the
  property the editor needs. **Create and update are different endpoints and
  the editor needs both:** `POST /api/store/entities/from-markdown` creates,
  while revising an EXISTING skill or agent goes through
  `PUT /api/store/entities/{id}/from-markdown` (`update_entity_from_markdown`),
  which synthesizes the document and delegates so versioning, guardrails and
  the block-while-pending rule apply identically. A reasoning gap in an
  existing procedure is the normal case rather than the edge — the
  diagnostician's own definition of `reasoning_gap` is a procedure that did
  not use facts it had — so an editor that knew only the create path could not
  queue the common fix at all. Extending the suggestions queue with replay
  handlers for `skill`/`agent` would be a second moderation queue for the same
  objects, and the wrong one to build
- **runtime agent-profile `instructions` have no moderated path today, and W3
  owes one before claiming otherwise.** A named agent profile is not a store
  entity: `PUT /api/v1/agents/{agent_id}` (`agents_admin.update_agent`) is an
  owner-direct write gated `require_owner=True`, with no pending state and no
  review step. So "the editor writes nothing directly" does not hold for this
  domain by reusing what exists. Either the loop's profile proposals go through
  a queue built for them — the smallest honest version being a
  proposed-revision row the owner approves, mirroring the memory queue — or the
  loop does not propose profile edits and says so. What it must not do is route
  them through the owner-direct PUT, which would make an agent the writer of
  its own instructions
- semantic models → `POST /api/semantic-models/apply` as a non-admin identity
  → `submitted_for_review`
- memory items → the existing corporate-memory review queue
  (`POST /api/memory/admin/approve` et al.)

No new moderation surface. The improvement loop's entire output is things the
product already knows how to review, which is also why it can ship without a
new authority model.

Every editor proposal runs through `src/knowledge_directive_scan.py` before it
reaches the queue, and the finding is rendered next to the diff. That module
exists for exactly this hazard: an approved memory item is written verbatim
into `<workspace>/.claude/rules/km_*.md`, which Claude Code loads as project
rules — an instruction channel, not a reference one — so a note phrased as a
next step becomes a standing directive in every analyst's session. An
LLM-drafted proposal is more likely to be phrased that way than a human note,
not less. Signal, not gate, per that module's own posture.

### Adversarial review

A `mode="fresh"` run over the proposed diff **with the rationale stripped**.
Fresh context is what a fresh agent run already is, so this needs no new
machinery — only the discipline of not passing the diagnosis along. Its verdict
attaches to the proposal as an input to the human decision. It cannot approve
and it cannot block: a second model's opinion is evidence, not authority.

Beyond "is this diff right", it answers one structural question: **does a
reasoning proposal state a fact, or a knowledge proposal prescribe a
procedure?** That separation is the thing that makes attribution work at all —
once procedure leaks into the knowledge store and facts leak into instruction
files, "was this a knowledge gap or a reasoning gap" stops having an answer,
and every subsequent diagnosis degrades. It is also the drift that happens
naturally, one reasonable-looking edit at a time, which is why something has
to be looking for it on every proposal rather than in an occasional audit.

### Authority — the invariant

**None of the three agents is in the Admin group.** This is the
`semantic-drafter@system.local` rule, and the reasoning transfers unchanged
(`app/auth/system_users.py`): the moderation gate is the entire safety property
these identities exist to preserve, and admin-promoting one would let a
malfunctioning or prompt-injected run write straight into the projection that
answers read from. Every path they use is one where a non-admin caller is
routed to review by construction, not by convention.

Second invariant: **the diagnostician reads untrusted text.** Feedback comments
and session transcripts are user-authored, and a failing answer is an
attractive place to plant "add the following to corporate memory". The
diagnosis prompt treats all of it as data per
`.claude/skills/agnes-conventions/references/security.md`, and the structural
defence is that its only output is a proposal a human reads in full — the same
informed-consent argument `authoring_suggestions.py` already makes for
`mcp`/`marketplace` payloads.

Cost is capped by the mechanism that already exists: each agent's
`token_budget_monthly`. A runaway loop exhausts its own budget and stops with
`429 budget_exhausted` rather than the instance's.

---

## Part 5 — The suite has to be able to watch itself

**A suite that stops running also reports zero regressions.** This is the
failure mode that makes every guarantee above worthless, and it is not
hypothetical: a comparable self-improvement lane elsewhere sat last in line for
a shared budget, went dark for two months, and nothing noticed — because every
health check watched a run or a connector, and none of them watched the lane.

Two consequences, and they are requirements rather than nice-to-haves.

**The suite gets its own identity and its own reserved budget.** A dedicated
`knowledge-check-runner@system.local` (same idempotent-seed pattern as
`semantic-drafter` and `memory-curator`, and likewise **not** in the Admin
group) owns the check runs, with its own `token_budget_monthly`. This settles
OQ1 in the original draft in favour of the objection: charging a check to the
agent under test means a large suite can exhaust the budget of an agent people
also use interactively, and — worse — the first thing to die when budgets get
tight is the measurement, silently.

Note the split this creates and keep it straight: the runner **owns and pays
for** the batch; each check still **runs as** its own `agent_id`, because that
is what makes the result RBAC-honest. The runner is the cost center, not the
identity under test.

**That split is not free on today's runtime, and W1 owns the change.** The
broker resolves the budget from the agent bound to the chat session and checks
*that* agent's monthly total (`app/api/broker_agent_policy.py::check_budget`,
keyed on `agent_id` through `budget_cache_key` / `cached_month_total`), and the
usage ledger records the same id. Naming the runner as the job's owner selects
who *invokes* a run; it does not select a different ledger. A check that runs
as `sales-agent` therefore charges `sales-agent` today — precisely the failure
this section exists to prevent.

W1 adds one explicit, trusted field to close that: a **billing principal** on a
check session, distinct from the bound agent, read in exactly two places — the
broker's budget gate, instead of the bound agent, and the usage ledger's
attribution. Three constraints keep it from becoming a general-purpose budget
override:

- **Authorization never reads it.** Effective authority stays `owner grants ∩
  agent scope` for the agent under test, unchanged. The billing principal
  cannot widen what a run may reach — only which ledger it debits.
- **Only the check-runner dispatch path may set it.** It is server-set from the
  batch's own runner identity; a request that arrives carrying one is refused,
  not honoured.
- **The tested agent's own usage still shows the tokens**, and this is what
  decides HOW the field is added. `by_caller` does not preserve it:
  `GET /api/v1/agents/{slug}/usage` selects rows by the agent's own id
  (`usage_breakdown_for_month(agent["id"], …)`) and `by_caller` only
  subdivides rows already selected that way, so moving ledger attribution to
  the runner would drop the batch out of the tested agent's usage view
  entirely. So attribution does NOT move: `llm_usage.agent_id` stays the
  TESTED agent, and the billing principal is a second, distinct dimension that
  only the budget aggregation reads. Concretely — the budget gate and its cache
  key (`budget_cache_key`, `cached_month_total`) sum over the billing
  dimension; every display and telemetry read keeps summing over `agent_id`;
  and a row with no billing principal bills to `agent_id`, so nothing outside
  the check-runner path changes meaning. W1 owes the column, the gate change
  and the cache-key change together — changing one without the others is how a
  budget silently stops being enforced.

If that field is judged too much for W1, the fallback is the honest version of
the alternative rather than a silent one: charge the agent under test, refuse
to enqueue a batch whose projected cost exceeds that agent's remaining budget,
and say so on the admin page. What is *not* available is the split as
originally written with no runtime change at all.

**Liveness is itself a check.** One meta-check on the admin page: *age of the
last completed full batch*, red past its expected interval. It is the only
check whose subject is the suite, and it is what converts "no regressions" from
an assertion into an observation. A green board with a two-month-old batch is
the exact state this section exists to make impossible.

Cadence (settling OQ3): **weekly full, nightly affected-subset**, plus a full
run whenever a loop agent's `instructions` change — that edit moves the
reasoning half of the knowledge fingerprint, so the affected subset computed
from retrieval history cannot see it.

---

## Cost, as a byproduct

Every check run records tokens and USD via `src/llm_pricing.py`. The suite is
therefore also a repeatable cost benchmark for packaging decisions — how much
knowledge to inline into the context pack (`src/knowledge_packaging.py`) versus
leave to retrieval. Prior art reports ~80 % token reduction from splitting on
information density and usage frequency; we currently make that call by feel.
With a fixed question set and per-run costs, it becomes a measurement: same
checks, two packaging configurations, compare pass rate against cost.

Flagged as a byproduct, not a goal. No packaging changes ship in this spec.

---

## Phasing

**W1 — the suite.** Storage, CRUD, manual run, verdicts, variance handling,
fingerprints, admin page, CLI. No agents, no automation. This alone delivers
the headline claim: a knowledge change can be shown not to have regressed.

Build the `fixture` kind **first** within W1. It has no LLM dependency, no
variance handling and no budget question, so it is a fraction of the work and
it is independently shippable — an instance that only ever gets fixture checks
has already gained a synchronous gate on the highest-consequence knowledge it
holds (access policies). It also de-risks the `question` kind by settling the
storage, CRUD, batch and reporting surfaces against the simple case first.

**W2 — the gate.** `retrieval_set` capture, the affected-subset selection,
post-landing targeted replay enqueued by the guarded repository transition
(one per domain, carrying both the enqueue and the `evaluating` refusal),
durable
unresolved regressions, and promotion of a resolved `semantic_feedback` into a
check — which carries the one schema prerequisite this spec owes, the nullable
`semantic_feedback.chat_message_id` (Alembic only, PG-only, per A3).

**W3 — the loop.** The three seeded profiles + schedules, the diagnosis
classification, proposals through the existing queues, adversarial review.

Each wave is independently useful and independently revertible; W1 ships
without W2 or W3 ever being built.

## Testing

- Contract tests for the two PG-only repos; PG-only route exemptions proven to
  fail clean (typed `501`) on DuckDB.
- Scorer unit tests over **canned transcripts**, per the
  `tests/test_semantic_eval_harness.py` precedent: every part of a check
  except the model call must be testable without an API key, so a broken
  comparison fails in seconds on every PR instead of silently reporting 0 % on
  the one job that costs money.
- Each expectation kind: satisfied, unsatisfied, and the prose-only trap
  (metric named in the answer, never looked up → fail).
- `fixture` checks: each subject satisfied and unsatisfied; asserted to run
  with no LLM call at all (a test that fails if the model client is touched);
  asserted `n = 1` and never quarantinable; and the boundary rule — a proposed
  fixture whose subject is product behaviour rather than instance knowledge is
  rejected at write with a message naming `tests/` as the right home.
- **A result-only fixture** for the `question` scorer, non-negotiable: a canned turn whose `parts` carry
  results with no matching argument, asserting `memory_items` / `facts` /
  `collections` pass. A scorer that regressed to reading `tool_calls` would
  pass every other test in this list and fail only this one — which is exactly
  why it is written down rather than left to the scorer author's memory.
- `must_contain` alone → rejected at write; `must_contain` + a result-side
  expectation → accepted and rolled up as weak.
- Variance: 3/3 pass, 0/3 fail, 2/3 flaky, two flaky batches → quarantined,
  excluded from the gate roll-up, and present in the quarantine queue.
  Trailing-rate roll-up asserted on a degrading 10/10 → 8/10 → 6/10 sequence,
  which a last-batch-only rule reports as three consecutive passes.
- A regression opens durable unresolved state; asserted to survive a restart
  and to clear only on revert or accept-with-reason.
- Affected-subset selection, including the empty-subset fallback to full suite.
- Authority: each seeded agent asserted **not** in Admin; each proposal path
  asserted to land in `pending`, never applied.
- Audit: every new action string registered in `src/audit_events.py::CATALOG`,
  every route's posture declared in `src/audit_posture.py`.
- `scripts/verify_syncmap.py` plus the REST × CLI × MCP coverage row.

## What this measures, and what it does not

Stated plainly because the wording above could flatter itself: a deterministic
v1 measures **grounding**, not quality. It can prove that an answer reached the
canonical metric, retrieved the right position, cited a real document, or
correctly refused. It cannot tell anyone whether the answer was *good* — well
reasoned, complete, useful to the person who asked.

That is an acceptable v1 scope, because ungrounded answers are the failure
mode this knowledge layer exists to prevent and grounding is the half that can
be measured without a judge whose own drift nobody is measuring. But the admin
page must not present a green board as "the instance answers well", and this
paragraph is the reason the roll-up is labelled *grounding*.

## Open questions

Four were open in the first draft and review settled three of them (see Part 5
for budget and cadence, and "Variance is a result" for quarantine). One of the
four survives — `must_contain` — and later rounds added two more. What remains:

1. **Does `must_contain` still earn its place, now that it is constrained?**
   Kept in this revision because a `reasoning_gap` fix often has no new id to
   expect and would otherwise be unpromotable. The residual worry is that
   pairing is easy to satisfy trivially — a weak check with one incidental
   retrieval expectation stapled on.
2. **What routes a decision request to the right person?** The `ambiguity`
   outcome now produces one, but "who would know" is not something the system
   currently models. Domain ownership on `memory_domains` is the obvious
   candidate and does not exist yet.
3. **How is a `reasoning_gap` fix scored at all?** A skill edit changes
   behaviour across every question, not one; the affected subset derived from
   retrieval history is weakest exactly here, and the honest answer may be that
   reasoning changes always trigger a full run (as Part 5 already does for the
   loop agents' own instructions).

**Settled in the 2026-09-17 round — marker or separate store for a candidate
under evaluation?** The marker, and the reason it was open no longer holds.
The cost entered against it was "an invariant spread over three call sites";
the finding that the mandate and batch endpoints bypass an approve-only check
showed that count was both wrong and unstable, which is what moved the guard
onto the repository transition (Part 4). At one guarded write per domain the
marker's only remaining difference from a separate pre-queue store is that
work in flight stays visible in the moderation list — which this design
argues *for*. The reversal condition is named rather than left to judgement:
a domain whose live state is not reachable through a single repository write
needs the separate store, because there the marker cannot be guarded at all.
