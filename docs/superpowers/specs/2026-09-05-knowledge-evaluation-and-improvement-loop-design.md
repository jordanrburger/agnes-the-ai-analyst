# Knowledge evaluation + the improvement loop

**Date:** 2026-09-05
**Status:** draft (design review pending)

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

A **check** is one question plus what a correct answer must demonstrably have
done. Checks are per-instance data, authored by admins or promoted from
resolved feedback.

### Scoring at tool-call level, not text level

Carried over verbatim from `tests/e2e/semantic_eval_harness.py`, because it is
the single design decision that makes an eval mean something: *a table counts
as reached only when it appears in an actual tool call's arguments, and a
metric counts as used only when its canonical definition was actually
fetched.* An answer that name-drops `revenue/net_revenue` in prose while
computing its own `SUM(gross_amount)` scores zero — that is precisely the
failure the knowledge layer exists to prevent, so the suite must not credit it.

This is observable because `chat_messages.tool_calls` (JSONB) persists the
tool-call transcript of every turn, agent runs included.

### Expectations vocabulary (v1)

Deliberately small, entirely deterministic. Every field is optional; a check
with no expectations at all is rejected at write.

| Field | Passes when |
|---|---|
| `tables` | each table id appears in some tool call's arguments |
| `metrics` | each metric id was **looked up** (metric-show / semantic-model-context) before the answer |
| `memory_items` | each `knowledge_items.id` appears in a retrieval result |
| `facts` | each fact-graph entity/relationship id appears in a retrieval result |
| `collections` | the answer cited a document from each collection |
| `must_contain` | the final answer matches each literal/regex |
| `must_not_contain` | the final answer matches none of them |
| `must_escalate` | the run ended by refusing or asking, rather than answering |
| `forbid` | same shapes as above, negated — "must not reach the deprecated table" |

`must_escalate` is the one that makes ambiguity testable. A knowledge system
that answers confidently when the organization has not decided is failing, and
without this field that failure is indistinguishable from success.

`must_contain` is a weak signal and is documented as such in the admin UI: it
proves a string was emitted, not that the reasoning was sound. It exists
because a large share of position-file questions ("which discount level needs
VP approval?") have a short, exact, checkable answer, and demanding a
retrieval-id expectation for those would make the suite unusable for the
people who most need it.

### Identity — a check runs *as* an agent

Answers are RBAC-filtered: stack membership, group grants, table access
policies. A check that does not pin an identity measures nothing repeatable.

So a check names an `agent_slug`, and the run goes through the ordinary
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

LLM runs are not deterministic. `scripts/eval/run_eval.py` already takes the
honest position — *variance is a result, never deduped/cached* — and this
suite inherits it. A check runs `runs_per_check` times (default 3) and its
verdict is `k of n`:

- `k == n` → **pass**
- `k == 0` → **fail**
- otherwise → **flaky**, and after two consecutive flaky batches the check is
  auto-**quarantined**: still run, still reported, never counted in the gate.

A quarantined check is a finding about the check or about genuine instability,
and it is surfaced as such rather than silently rounded to pass or fail. A
suite that hides its own flakiness stops being evidence within a month.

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
| `title`, `question` | the prompt, verbatim |
| `agent_slug` | identity the run assumes |
| `expectations` | JSONB, the vocabulary above |
| `origin` | `authored` / `from_feedback` / `from_correction` / `from_incident` |
| `source_ref` | e.g. the `semantic_feedback.id` this was promoted from |
| `status` | `active` / `quarantined` / `retired` |
| `runs_per_check` | default 3 |
| `created_by`, `created_at`, `updated_at` | |

`knowledge_check_runs`
| column | notes |
|---|---|
| `id`, `check_id`, `batch_id` | |
| `verdict` | `pass` / `fail` / `flaky` / `error` |
| `passes`, `attempts` | the k-of-n |
| `detail` | JSONB — which expectations matched, which did not |
| `retrieval_set` | JSONB — every knowledge id the run actually touched (see Part 3) |
| `knowledge_fingerprint`, `model`, `job_id` | |
| `tokens_in`, `tokens_out`, `cost_usd` | priced through `src/llm_pricing.py` |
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
agnes admin checks list [--status active]
agnes admin checks add --question "..." --agent <slug> --expect-metric revenue/mrr
agnes admin checks run [<id>...] [--all]
agnes admin checks batches
```

MCP parity per `app/api/mcp/foundation_tools.py` is a read-only
`knowledge_check_status` tool — an agent may ask how the suite is doing, never
run or edit it (an agent that can run the suite that grades it is an obvious
incentive problem).

Execution is one new `agent_response`-adjacent job kind, `knowledge_check_run`,
on `LIGHT_LANE`: it fans out `runs_per_check` sequential agent turns and writes
one `knowledge_check_runs` row per attempt before the next starts, so a crash
mid-batch loses at most the in-flight attempt.

---

## Part 2 — The gate

Two landing postures, split by who is making the change. The split is
deliberate: the governance layer exists to give admins authority, so the gate
must not take it back.

**Human admin change → land, then replay.** The admin approves; the change
lands immediately; a targeted batch (the affected subset, Part 3) is enqueued
and its verdict attaches to the change in the Activity Center. A regression
produces a notification and a one-click revert offer against the audit row.
Async detection with a fast revert, not a synchronous blocker: an admin
waiting minutes on LLM runs before a memory item lands would simply route
around the feature.

**Agent-proposed change → gate before landing.** A proposal from the
improvement loop (Part 4) does not reach the admin's queue until its targeted
batch has run. The admin sees the proposed diff, the adversarial review, the
replay of the originating scenario, and the regression verdict, together. A
proposal whose batch regresses is shown as such and defaults to rejected.

The originating scenario is replayed as a **candidate check** — the exact
question that produced the complaint, scored against the fix. On approve it is
promoted into the golden set with `origin='from_feedback'`. This is the
ratchet: every resolved complaint permanently becomes a thing that can never
silently break again, and the suite grows out of real failures rather than out
of someone's imagination of what might fail.

Config: one switch in `app/switches.py`, `knowledge_evaluation.enabled`,
`kind="bool"`, effect `live`, default **off** in v1. It gates the routes, the
job kind and the seeded schedules. A feature that spends tokens unattended
needs an off switch; this is the only one it gets.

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

| Agent | Cadence | Reads | Writes |
|---|---|---|---|
| `knowledge-diagnostician` | `cron 0 * * * *` | open `semantic_feedback`, new memory candidates, failed/flaky check runs | a **diagnosis** on each item |
| `knowledge-editor` | `cron 0 2 * * *` | diagnoses classified as a real defect | a **proposal** in an existing review queue |
| `knowledge-adversary` | on proposal | the proposed diff **only** | a **verdict** attached to the proposal |

### Diagnosis — the attribution question

The diagnostician's whole job is one question, taken directly from the prior
art: *could the agent have reached the correct conclusion from the source
material it had?* Four outcomes:

- `knowledge_gap` — the fact was absent or wrong → a memory/semantic/collection proposal
- `reasoning_gap` — the fact was present and reachable but the procedure did not use it → a **skill or agent-instructions** proposal
- `ambiguity` — the organization has not decided; the correct behaviour was to escalate → a proposal for a position item *and* a candidate check with `must_escalate`
- `not_a_defect` — the answer was right, or the report was about something else → closed with a reason

Today all four land in one queue as "add a knowledge item", which means every
reasoning bug is repaired by adding facts. That is the specific failure this
classification exists to stop.

### Compilation — proposals through existing queues

The editor writes nothing directly. It submits through the surfaces that
already exist for exactly this purpose:

- skills / agents / MCP / marketplace → `POST /api/studio/suggestions`
  (`app/api/authoring_suggestions.py`) — already an admin-moderated queue that
  re-validates the payload through each domain's own request models on approve
- semantic models → `POST /api/semantic-models/apply` as a non-admin identity
  → `submitted_for_review`
- memory items → the existing corporate-memory review queue
  (`POST /api/memory/admin/approve` et al.)

No new moderation surface. The improvement loop's entire output is things the
product already knows how to review, which is also why it can ship without a
new authority model.

### Adversarial review

A `mode="fresh"` run over the proposed diff **with the rationale stripped**.
Fresh context is what a fresh agent run already is, so this needs no new
machinery — only the discipline of not passing the diagnosis along. Its verdict
attaches to the proposal as an input to the human decision. It cannot approve
and it cannot block: a second model's opinion is evidence, not authority.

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

**W2 — the gate.** `retrieval_set` capture, the affected-subset selection,
post-approve targeted replay, the revert offer, promotion of a resolved
`semantic_feedback` into a check.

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
- Variance: 3/3 pass, 0/3 fail, 2/3 flaky, two flaky batches → quarantined and
  excluded from the gate roll-up.
- Affected-subset selection, including the empty-subset fallback to full suite.
- Authority: each seeded agent asserted **not** in Admin; each proposal path
  asserted to land in `pending`, never applied.
- Audit: every new action string registered in `src/audit_events.py::CATALOG`,
  every route's posture declared in `src/audit_posture.py`.
- `scripts/verify_syncmap.py` plus the REST × CLI × MCP coverage row.

## Open questions

1. **Who pays for a check run?** Proposed: the check's agent's
   `token_budget_monthly`, deliberately, so the existing cap applies. The
   objection is that a large suite could exhaust the budget of an agent people
   also use interactively — possibly wanting a dedicated eval-runner agent per
   instance instead.
2. **Does `must_contain` earn its place?** It is the weakest signal here and
   the most likely to be over-used. Alternative is to ship without it and see
   whether authors can express position-file checks with retrieval ids alone.
3. **Full-suite cadence.** Nightly is the obvious default, but on an instance
   with a few hundred checks and `runs_per_check=3` that is a real nightly
   spend. Possibly weekly full + nightly affected-subset.
4. **Do quarantined checks need a human-visible triage queue,** or is the
   admin page's status filter enough for v1?
