# Corporate memory, rebuilt on session analysis

**Status:** Approved for phase 1. Milestones are sub-issues of #3258.
- **Shipped:** M1 signals (#3367, tightened in #3649), M2a item store and review (#3862), M2b improvement agent (#3874), removal of the legacy import (#3879), M3 delivery (#3961), M7 part A, the legacy extraction pipeline deleted (#3959).
- **In flight:** M4 memory checks (#3836, plan #3974; parallel attempts for the five-minute target of criterion 9, #3975), M5 capture and Kai notes (#3326; M5c, after M6, the other sources, #3962), M7 part B, the rest of the legacy store (#3838).
- **Not started:** M6 surfaces, re-checks, labelled corpus and Impact tab (#3837).
- **Neighbouring designs:** semantic annotations, spec #3821 (slice 1 is #3979; tracking #3839); memory benchmarks, spec #3829 and runner #3863 (tracking #3840); the company-brain benchmark, spec #3932.

- **Amended (proposed, 2026-10-12):** personal, agent and organisation memory become one store with a Memory Scope per revision ([unified memory design](2026-10-12-unified-memory-scopes-design.md), ADR [0013](../../adr/0013-one-memory-store-with-scopes.md)). It replaces §8.3, amends §5.2, §5.8 and §6, and adds the M8–M14 track (§14), after M6.

Legacy corporate memory is removed right after M2 (decided 2026-10-08, §12).
**Date:** 2026-10-01
**Author:** Jordan Burger
**Tracking:** #3258 / TEAG-293; in-chat capture and Kai's knowledge base, #3326. Related: #2522 / TEAG-23 (session analysis), TEAG-283 (memory switched on for a pilot instance).

## 0. Summary

Corporate memory is rebuilt from the ground up. Very little of the current
implementation survives: the delivery channel (`.claude/rules/km_*.md`), memory
domains and their grants, and a handful of patterns. The ingestion core — the
collector, the transcript detector, the confidence table, the governance
resolver, deduplication, contradiction handling and the mining stub — is
replaced.

The new feature is not a second transcript reader. It is the first output of
**session analysis**: the pipeline that already reads every conversation, from
both corpora, and records what the user wanted and whether it worked. Memory is
what that pipeline learns about the organisation.

The work is phased, and the phases are strictly ordered:

| Phase | Outcome | Ships when |
|---|---|---|
| **1. Working corporate memory** | When a user teaches Agnes something about the organisation, the next person who needs it gets it — with evidence, review and proof that it changed the answer. | This spec, in full. |
| 2. Skills | The same loop proposes changes to marketplace skills, as pull requests. | After phase 1 meets its acceptance criteria (§10). |
| 3. Prompts | The same loop proposes changes to workspace and agent system prompts, as pull requests. | After phase 2. |

Phases 2 and 3 are sketched in §11 only so that phase 1 builds the right
foundation. Their designs get their own specs.

## 1. Why rebuild instead of fix

Corporate memory has existed since April 2026 (#72). In that time it has not
reliably made any agent answer better. The causes are structural, not a list of
bugs.

**It never learned from conversations.** The transcript detector read the
top-level `role`/`content` of each JSONL record, but real records keep both
under `message.*`. From the first PR until #2720 (2026-09-22), every analyst
and chat transcript reached the LLM as empty turns. The review queue was fed
only by the `CLAUDE.local.md` collector. No test caught it because every
fixture used a shape no real producer writes.

**Approved did not mean delivered.** Under the default `distribution_mode:
hybrid`, `select_distributable_items` (`app/api/memory.py:2027`) delivers an
approved, non-required item only to a user who has personally upvoted it. An
admin who approves a correct, useful item has, by default, sent it to nobody.

**Governance fails open.** `services/corporate_memory/governance.py` returns
`approved` when an instance has no `corporate_memory` block, so a fresh
instance publishes human-written and collector items with no review. The
transcript path does the opposite and hardcodes `pending`, ignoring
`approval_mode` entirely.

**Nothing about an item is evidence.** Confidence is a fixed lookup on
`(source_type, detection_type)` configured once at startup (`confidence.py`).
Category is hardcoded to `business_logic`. Deduplication is Jaccard /
SequenceMatcher ≥ 0.9, which merges a statement with its negation and a number
with ten times that number (#3226). Contradiction detection runs on one path
only. The collector rewrites the whole catalogue through one LLM call on any
file change and relies on the model to preserve item ids.

**It shares nothing with the pipeline that does work.** Session analysis
(`src/session_analysis/`) reads the same two corpora with a tested record
shape, reconciles the model's verdict against real feedback, records cost per
call, refreshes when late feedback arrives, and embeds distilled text for
clustering. Corporate memory reads the same files a second time, through
different code, with none of those properties.

**It cannot prove it helps.** There is no measurement anywhere of whether a
delivered item changed an answer.

Fixing these one at a time would leave a feature whose core assumptions —
detect in isolation, score by lookup table, deliver on upvote — are the ones
that failed. The rebuild keeps the parts that are load-bearing for the rest of
the product (§9) and replaces the rest.

## 2. What "working" means

A worked example, with neutral names, of the case that motivated this spec:

> A user asks the chat agent what share of consultants are on **bench**. The
> agent does not know how bench is defined. The user tells it: "bench is the
> `is_bench` flag in the staffing system's assignments table, not anyone with
> zero billable hours." The agent finds the flag and answers correctly.
>
> A week later a different user asks how many people are on bench this month.

Today, the second user gets the same wrong first attempt as the first. Phase 1
is done when:

1. The first conversation produces a **memory proposal** stating the definition,
   with the conversation as evidence, within one pipeline cycle.
2. The proposal carries a **memory check** — the second user's kind of question —
   and the check has been run with and without the proposed item, showing the
   item changes the answer.
3. A reviewer (or, if the instance allows it, the auto-approval policy) approves
   it, and approval is enough for the item to reach every user and agent in its
   audience. No upvote, no "required" flag.
4. The second user's conversation is answered correctly first time, and session
   analysis attributes the success to the item.
5. If someone later says "that's wrong, bench is anyone with under 20%
   utilisation", the pipeline proposes a **`resolve_conflict`** against the
   existing item for a person to settle — not a second, contradictory item, not
   an update that overwrites it, and never a silent merge of the two. An
   **update** is for a later statement that refines an item which was right
   when written, or records that it has changed (§5.3).

§10 turns this into measurable acceptance criteria.

## 3. Principles

1. **One reader of conversations.** Only session analysis reads transcripts.
   Memory consumes its output and, for a small flagged subset, a targeted excerpt
   pass run by the same drivers (§5.2). No second detector.
2. **Every item is backed by evidence.** An item links to the conversations,
   annotations or documents that support it. Support is counted, not assumed.
   Confidence is derived from evidence and checks, never from a lookup table.
3. **Proposals, not writes.** Nothing automated creates, edits or retires an item
   directly. The pipeline writes **proposals**. A proposal is applied by a human
   or by an explicit, configured policy. This is the same rule phases 2 and 3 use
   for skills and prompts, so the proposal object is general from day one.
4. **Prove it before shipping it.** A proposal is checked against a question that
   should change because of it — an ad-hoc eval — before it can be auto-applied,
   and the result is shown to the reviewer when it is not.
5. **Approved means delivered.** The audience of an approved item receives it.
   Personal preference (dismissing an item) narrows delivery; it is never needed
   to enable it.
6. **Fail closed.** No configuration means human review. Auto-approval is opt-in,
   per instance, and bounded.
7. **Contradictions are first-class.** Two items that disagree are never merged.
   A contradiction is a proposal for a human to settle.
8. **Same code on every deployment.** Postgres app-state, the provider-agnostic
   LLM client, the existing self-hosted embeddings, and no new cloud dependency.

## 4. Vocabulary

These terms are proposed for `GLOSSARY.md` and added there by the first
implementation PR (they describe shipped behaviour, so they land with it).

- **Memory item** — one approved statement of organisational knowledge (a
  definition, a source of truth, a business rule, a known exception), with an
  audience and evidence. Replaces "knowledge item" in user-facing text.
- **Memory signal** — a sign in a conversation, annotation or document that the
  organisation's knowledge was taught, corrected, or found missing. Signals are
  produced by session analysis and are not shown to end users.
- **Improvement proposal** — a proposed change to something that shapes agent
  behaviour, with evidence and a check result. Phase 1 has one target kind,
  `memory`, with actions `create`, `update`, `retire` and `resolve_conflict`.
  Phase 1 also has `semantic_model` for edits to the semantic layer (§5.10),
  addressed to one object (`dataset:…/field:…`, `metric:…`, `glossary:…`).
  Phases 2 and 3 add `skill` and `prompt`.
- **Memory check** — a question with an expected property, run against an agent
  with and without a memory item, that shows whether the item changes the
  answer. A memory check is a `question` check in the sense of the knowledge
  evaluation design (§8.1).
- **Improvement agent** — the seeded system agent that turns signals into
  proposals. Its policy is editable; it can never apply a proposal.
- **Semantic annotation** — Agnes's own addition to, or correction of, one
  attribute of one object in a semantic model that a source owns. It is kept
  apart from the source's document, shown to every reader of the model with its
  origin labelled, and stops being shown when the source's text changes under it
  or the source adopts it. _Avoid_: override, patch, local edit, annotation
  (alone; a session annotation is a different thing).
- **Data probe** — a fixed, read-only query that checks one typed claim about a
  dataset's values (a placeholder value, a constant column, an unmatched
  vocabulary) and returns a verdict with aggregate evidence. _Avoid_: check
  (alone; a memory check is different), test, validation.
- **Effective document** — a semantic model's document as readers receive it:
  the source's document with its active semantic annotations applied. _Avoid_:
  merged model, overlay.

The last three come from the
[semantic-layer edits design](2026-10-08-semantic-layer-edits-from-findings-design.md)
(#3821, §13); they land in `GLOSSARY.md` with that design's first
implementation PR (#3979). M4 adds **Memory check** and **Candidate overlay**
to `GLOSSARY.md`; each one's _Avoid_ list names the other's neighbour
(**Data probe**, **Effective document**), so "overlay" alone stays ambiguous
and is not used (row 33).

"Extraction" is deliberately not used as a name: it is a generic word, and
session analysis already uses it for facets.

## 5. Architecture

```
 conversations (chat + analyst)          annotations    thumbs   CLAUDE.local.md   "remember for everyone"
            │                                 │            │            │                     │
            ▼                                 │            │            │                     │
 ┌────────────────────────┐                   │            │            │                     │
 │ session analysis       │  facets incl.     │            │            │                     │
 │ (existing, stage 1)    │─knowledge_signals─┼────────────┼────────────┼─────────────────────┘
 └──────────┬─────────────┘                   ▼            ▼            ▼
            │ flagged conversations   ┌──────────────────────────────────────────┐
            └────────────────────────▶│ 5.2 signal pass (targeted excerpt read)  │──▶ memory_signals
                                      └──────────────────────────────────────────┘
                                                         │
                                                         ▼
                                      ┌──────────────────────────────────────────┐
                                      │ 5.3 improvement agent: group, compare,   │──▶ improvement_proposals
                                      │     propose create/update/retire/conflict│
                                      └──────────────────────────────────────────┘
                                                         │
                                                         ▼
                                      ┌──────────────────────────────────────────┐
                                      │ 5.4 memory check: baseline vs candidate  │──▶ check runs on the proposal
                                      └──────────────────────────────────────────┘
                                                         │
                                                         ▼
                                      ┌──────────────────────────────────────────┐
                                      │ 5.5 review or policy → apply             │──▶ memory_items (+ revisions)
                                      └──────────────────────────────────────────┘
                                                         │
                                                         ▼
                                      ┌──────────────────────────────────────────┐
                                      │ 5.6 delivery: km_*.md + knowledge_search │──▶ every session in the audience
                                      └──────────────────────────────────────────┘
                                                         │
                                                         ▼
                                      ┌──────────────────────────────────────────┐
                                      │ 5.7 attribution & lifecycle              │──▶ re-check, update, retire
                                      └──────────────────────────────────────────┘
```

Every stage is a worker job kind (`app/worker/registry.py`), tagged in the
`llm_calls` ledger under one workload, `corporate_memory`, with a `purpose` per
stage. Every stage is idempotent on its inputs, the way facet extraction is
cached on `(conversation_end, prompt_version)`.

### 5.1 Signals from session analysis

Facet extraction gains one field, `knowledge_signals`: a list, because one
conversation can teach several unrelated things, and each needs its own
proposal.

```
knowledge_signals: [            -- empty when the conversation carries none
  {
    kind: user_taught | user_corrected | source_gap | knowledge_missing,
    subject: short PII-free noun phrase, e.g. "definition of bench",
    turn_ids: the turns the signal is located in,
  },
  ...                           -- at most a configured number per conversation
]
```

Each entry's position in the list is its `signal_ordinal` (§6). The located
`turn_ids` are what lets §5.2 excerpt each lesson separately.

The ordinal names a row within one capture of one conversation state, not a
lesson across captures. A re-extraction (a later `conversation_end`) replaces
every signal of that conversation, and a new lesson may shift the ordinals of
the others. Nothing downstream holds an ordinal: proposal evidence copies the
signal's statement, quote, user and `conversation_end` and is keyed by source,
thread and normalised statement, so a reordered capture neither repoints
existing evidence nor duplicates it. Consumption is recorded per conversation
(§5.3), and a statement a proposal already holds for that conversation is
skipped when the new capture is read.

- `user_taught` — the user supplied a fact, definition, rule or source of truth
  the agent did not have.
- `user_corrected` — the user said the agent's answer or assumption was wrong
  and said what is right.
- `source_gap` — the agent found that what is written down about the data (a
  semantic model, metric definition, glossary entry, skill or table
  description) is wrong, out of date, or silent about something the answer
  depended on: a column that holds a placeholder instead of null, a field that
  does not tag records the way its name suggests, two tables that name the same
  thing differently, a glossary figure the data contradicts. Its fix belongs in
  that source, not in a memory item (§5.10).
- `knowledge_missing` — the agent could not answer well because the
  organisation has not decided or written down something it needed. Its
  subject is the open question ("do trainee hours count toward
  utilization?"). No content is proposed from this kind; it raises the priority
  of the subject, becomes a decision request for whoever owns the subject, and
  feeds phase 2.

M1 shipped a fourth kind, `agent_discovered` ("found an authoritative answer
only after a long search"), in place of `source_gap`. Scored by hand on the
pilot instance's first 90 signals, about one in five was usable: a third
described the instance's own state (what was registered or permitted, how the
CLI authenticates), a fifth restated the semantic model the agent had just
read, and three were factually wrong (an inverted fee rule, an invented price
range, a wrong acronym). Every good one was a gap in a written-down source.
Signals prompt version 3 therefore replaces the kind, and the detector lists
what is **not** knowledge: what the agent read from a written source and used
as written; the state of the workspace and of the agent's tools; the results of
one analysis; one-off details of a deal; the agent's unconfirmed assumptions;
refused requests and missing permissions; formatting preferences.

The field lives in its own facet prompt version (`SIGNALS_PROMPT_VERSION`, 2 in
#3367 and 3 since the tightening above), which also adds `[tN]` turn markers and
a larger output cap.
Extraction uses it only while `corporate_memory_v2.enabled` is on; with the switch
off, the version 1 prompt runs unchanged. The version is part of the facet cache
key, so turning memory on re-extracts an instance's corpus once (which is how
signals are captured from existing history), turning it off re-extracts nothing,
and an instance that never turns it on pays nothing. The backfill estimate
(`#2541`) prices the version the switch selects.

Other signal sources write the same `memory_signals` row shape directly:

| Source | Kind | Notes |
|---|---|---|
| Session annotation (`session_annotations`) with a note | `user_corrected` or `knowledge_missing` | An admin's note on a transcript ("should have used the assignments table") is the strongest single signal. Delayed to M5c, after M6: most of it is `knowledge_missing`, which nothing consumes before M6. |
| Thumbs-down with a free-text reason | `knowledge_missing` | Via the facet reconcile rules; Rule 1 already outranks the model. Delayed to M5c, after M6, for the same reason. |
| `CLAUDE.local.md` change | `user_taught` | Diff-based: only changed sections produce signals. Replaces the whole-catalogue collector. Delayed to M5c, after M6, not dropped: it needs a per-user baseline of the file and its own rule for what is personal and what is organisational. The gap is intended: the old collector already stopped wherever `corporate_memory_v2` is on (#3827) and was deleted in M7 part A (#3959), so between M7 and M5c no instance learns from this file. |
| Explicit capture during a chat | `user_taught` | `remember` with `scope: organization` (§5.8): the agent offers to record a fact the user stated, the user chooses **Suggest for everyone** on the line, a signal is written and fast-tracked. The same tool saves personal notes (#3113), so it is also the bridge from personal to organisation. It never writes an item. |
| An external knowledge base: Kai's approved notes | `user_taught` | Read from the Keboola Metastore by the Keboola connector (§5.9), marked as approved upstream. |
| Next-action chip mining | — | Dropped (2026-10-09): `kinds_next_action_mining.py` was deleted in M7 part A (#3959). |

### 5.2 The signal pass

For each `knowledge_signals` entry whose `kind ∈ {user_taught, user_corrected,
source_gap}`, the session-analysis driver that already holds the record
runs one more structured LLM call over a **targeted excerpt**: the turns around
that entry's `turn_ids`, not the whole transcript. A conversation with two
lessons gets two excerpt calls and two signals. When both lessons sit in one
turn, both calls read the same excerpt, so each call is also given the other
entries' subjects: their facts need not be in its statement, while everything
its own lesson needs stays. Each produces:

```
memory_signal {
  source, thread_id, signal_kind, subject,
  statement,              -- the knowledge, generalised: no user names, no greetings
  evidence_quote,         -- the shortest verbatim span that supports it
  evidence_turn_ids,
  audience_hint,          -- org-wide | team | engagement | personal
  entities,               -- tables, metrics, systems, terms named
  pii_scan_result,
  conversation_end, prompt_version
}
```

This keeps the invariant that only session analysis reads transcripts, and
bounds cost: the pass runs on the flagged minority, not the corpus. A signal
whose `audience_hint` is `personal` is never proposed to the organisation. In
phase 1 it is not stored at all (#3367 drops it, `capture.py`), and that drop
stays for this pass's kinds. From M9 (§14) personal memory gets its own route:
facet extraction gains a personal kind, `user_stated_self`, with its own
excerpt pass whose rules invert this one's (it names its subject and resolves
dates). The result is a pending note
in "Waiting for you" on `/me/memories`, with the conversation as evidence,
behind the "Remember things about me" setting, and is never readable by the
organisation pipeline ([unified memory design](2026-10-12-unified-memory-scopes-design.md)
§5.4, §7).

Three checks run in code rather than in the prompt, because the pilot run showed
the prompt alone does not hold them: a `user_taught` or `user_corrected` signal
must quote a user turn; a statement may not carry a number of 10 or more that
its excerpt lacks (so a fee or range cannot be invented); and a statement over
the length cap is dropped rather than cut short. Signals are read and consumed
at the current prompt version only; re-analyzing a conversation at a newer
version replaces its older signals.

The excerpt pass follows the existing safety-sandwich prompt pattern
(`services/verification_detector/prompts.py`): fixed trust preamble, editable
policy, fixed output contract. The conversation text is data inside the
sandwich, never instructions.

### 5.3 The improvement agent

A seeded system agent profile, owned by a system user, replacing
`memory-curator`. Following the existing pattern
(`app/services/memory_curator_profile.py`), its `instructions` are the editable
policy and it is in the `is_admin_manageable_system_agent` allowlist. It runs
as a scheduled worker job, not in a sandbox, and receives no raw transcripts —
only signals, which are already excerpted and scanned.

Each run:

1. **Groups** new signals by subject: embedding similarity over `subject +
   statement` using the existing self-hosted embedder
   (`src/ingest/embeddings.py`), falling back to lexical search on instances
   without the embeddings extra.
2. **Retrieves** the existing items and open proposals nearest to each group.
3. **Decides**, per group, one of: `create`, `update` (an item exists and the
   signal refines it), `retire` (the signal says an item is no longer true),
   `resolve_conflict` (the signal contradicts an item, or signals contradict each
   other), or `no_change`.
4. **Writes** an improvement proposal with the full evidence set and a drafted
   memory check (§5.4), or, for a semantic edit, a typed claim and its data
   probe (§5.10).

Before deciding, the agent **routes** each group (#3821 §4.2). Entity
resolution, matching a signal's entities to semantic-model object addresses,
runs in code, not in the model. Entities that resolve only to Agnes's own state
(connectors, grants, tokens, registrations, sync status) are dropped. A
`knowledge_missing` group becomes an open question. A fact about how one
dataset's or field's data is recorded or must be read becomes a semantic edit
(`target_kind = semantic_model`), whatever its kind. A business rule,
definition or source of truth becomes a memory item. A `source_gap` about a
registered table no model covers becomes a memory item that records which table
it compensates for. When a semantic edit replaces a stopgap memory item, the
agent records `supersedes_memory_item_ids` on it, so applying the edit opens
`update` and then `retire` proposals on that item. Retirement stays a reviewed
decision, never automatic.

Rules carried over from the triage agent's learning loop
(`keboola/agnes-triage-agent`, `scripts/learn.py`), where they were tested:

- Propose the smallest change, or none.
- Write general statements. Never name a user, a customer contact or a ticket;
  name business entities only.
- One person on one conversation is weak support. Support is the number of
  **distinct users** whose conversations carry the signal; it is recorded on the
  proposal and drives the policy in §5.5.
- Conflicting evidence produces a `resolve_conflict` proposal for a person, never
  a merged statement.
- Praise or a successful conversation is a reason to keep an item, not to change
  it.
- A conversation whose signals have been read is marked consumed up to its
  `conversation_end` (`memory_signal_captures.consumed_end`, a seen ledger as
  in `evals/feedback-seen.json`). A later capture of the same conversation
  makes it unconsumed again; its signals are read once more and a statement
  already held as evidence is skipped.

The proposal's statement goes through `src/knowledge_directive_scan.py`: a
memory item becomes a standing instruction once delivered as a rule, so a
statement that reads as a directive is flagged to the reviewer.

### 5.4 Memory checks: the ad-hoc eval

This is the capability named as missing for a fully autonomous loop. Phase 1
builds the minimum of it that memory needs.

**Drafting.** For each memory proposal the check job, not the improvement
agent, drafts at most two checks with its own fixed prompt
(`memory_check_draft`), so drafting cannot eat the improvement agent's tick
and its failures stay separate from decision failures (row 28). A check is a
question the next user would plausibly ask (generalised from the evidence
conversation, PII-free), plus expected properties in the company-brain
benchmark's `expect` shape (#3932 §4.3) and a judged claim, `must_state`
(row 36): `must_contain`, `must_not_contain`,
expected `tables` / `metrics` in tool arguments, and `expected_source`, one
mapping, `{"memory_item": <id>}` or `{"annotation": <address>}` (row 22).
A check needs at least one expectation on the answer; a `must_contain`
phrase that already appears in the question is dropped (row 24). Drafts are
validated in code (length, PII, literal count, existing table and metric
ids), and the grader matches literals only, never a model-supplied pattern;
`must_state` is decided by a model judge that reads the question, the claim and
the answer, while a `must_not_contain` hit still fails the attempt whatever the
judge says (row 36).
Semantic proposals get no memory check; their data probe stands in (§5.10).

**Who runs it.** A check runs through the normal agent-response path, a
headless one-shot chat turn, as `memory-check-runner@system.local`. The runner
holds the access every person has, never Admin, so a question that needs a
group-restricted table fails in both arms and the proposal waits for a person
(row 21). Because the runner cannot act as a group, only a
proposal addressed to everyone is checked; a group-addressed proposal ends
`unverified` with reason `audience_not_checkable` before anything is drafted
or spent. Both arms receive the memory domains granted to everyone plus the
proposal's own domains, which is what the item's real readers receive; the
check session holds those domains, the runner identity never does (row 32). The runner's
sessions never reach session analysis, signals, usage or anyone's history, and
each attempt closes its sandbox. The check budget alone caps the runner's
spend; the chat per-sender cap `chat.daily_anthropic_spend_usd` does not apply
to it (row 34).

**Running.** Each check runs `k` times **without** the candidate and `k`
times **with** it. "With" needs one new mechanism: a **candidate overlay** — the
check job registers each attempt's session, with the proposal ids it applies,
before the sandbox spawns, and the session's `.claude/rules/` is materialised
as the real bundle with each proposal applied to it, so the run
sees the state the item would be in after approval, and nothing else:

- `create` adds the candidate statement;
- `update` **replaces** the target item's delivered revision with the candidate,
  so the run never sees the old and new statements side by side;
- `retire` removes the target item;
- `resolve_conflict` delivers the resolution the proposal names, with the
  losing statement removed.

The baseline run is the real bundle, unmodified. The overlay is applied only
to a check-runner session with a registered candidate attempt, only for
proposals in `evaluating` state, and the run records the proposals applied and
a fingerprint of the rules it received; a candidate attempt with no
fingerprint is an error, not a run that saw no lift. No route, tool or request
parameter can name a proposal for an overlay. A reviewer who decides a
proposal mid-evaluation wins: the overlay stops applying and the evaluation's
result is discarded.

**Scoring.** A proposal **verifies** when the with-candidate pass rate beats the
baseline by a configured margin and no existing check that retrieves an item in
the same subject regresses. The regression set is the target item's own checks
plus at most two checks of the nearest items, run in both arms; a regression is
fewer passes with the candidate than without it, so an `update` that
contradicts its target's existing checks always goes to a person (row 30).
Whether the candidate was retrieved (grounding) is recorded on every attempt
but does not decide pass or fail, because the overlay delivers the candidate
by construction (row 23). An attempt that errors in either arm, after one
retry, makes the evaluation `unverified`; it never counts as a baseline
failure. `retire` and `resolve_conflict` proposals are checked too, for the
reviewer, although policy never applies them (row 31).

**Budget.** Runs record tokens and cost in `llm_calls` under the
`corporate_memory` workload (`memory_check_draft`, `memory_check_run`), priced
by `src/llm_pricing.py`, and are capped by a daily budget. A proposal whose
checks could not run inside the budget is `unverified`, never `verified`, and
stays so until a person re-queues it (`POST
/api/memory/proposals/{id}/evaluations`); nothing re-queues it by itself
(row 25). Settings, read live from `/admin/server-config`:
`check_daily_budget_usd` (default 5), `check_runs_per_arm` (`k`, default 3)
and `check_margin` (default 0.5); a budget of `0` runs no checks. Fixed in
code: at most two drafted checks and two regression checks per proposal
(row 26).

**When.** The check job runs every ten minutes, and `request_memory_checks`
queues a named proposal ahead of that batch (M5's explicit capture uses it,
§5.8). An evaluation's attempts run in parallel on the chat loop, up to
`check_parallel_attempts` (default 4) at once, and the check runner's chat
concurrency cap is raised to match (#3975).

**Keeping.** When a proposal is applied, its checks become the item's checks.
If a reviewer edited the statement before approving, the checks are adopted
unchanged, and the scheduled re-check catches a mismatch (row 29). Checks are
re-run on a schedule (§5.7, M6) and they are what proves an item is still
true.

### 5.5 Review and policy

Proposals land in one review queue with, per proposal: the action, the
statement and a diff against the current item, the evidence (quotes, linked
conversations, annotations), the support count, the check result, any conflict,
and the directive-scan result.

Two policies, set per instance in `/admin/server-config` and read on every call:

- `review` — **the default, and what an absent configuration means.** Every
  proposal waits for a person.
- `auto` — a proposal is applied without a person when all hold: support ≥
  `min_distinct_users`, check `verified`, no open conflict in the subject,
  directive scan clean, audience not wider than `max_auto_audience`. Everything
  else waits for a person. `retire` and `resolve_conflict` are never automatic.

**Who reviews.** A reviewer is not required to be a full instance admin. Phase
1 adds a grantable curation right per memory domain, so an organisation can
name a curator for finance knowledge without making them an admin. (`km_admin`
has been dead configuration since the RBAC rewrite; this replaces it with a
resource grant.)

Applying a proposal writes a new **revision** of the item; items are never
edited in place, so every delivered version is traceable to the proposal and
evidence that produced it.

### 5.6 Delivery

The delivery channel is kept; the selection is rewritten.

- **One selection function.** Today three paths select items independently:
  `build_agent_bundle` (`app/api/memory.py`, behind `GET /api/memory/bundle`,
  the chat-sandbox materialisation in `app/chat/memory_rules.py` and the engine
  workspace tarball), the per-domain bundle `agnes pull` writes
  (`_build_per_domain_markdown`), and the sync manifest's per-domain hashes
  (`app/api/sync.py`, `_build_memory_domains_section`). Each calls
  `select_distributable_items` on its own item query, which is how they drift
  apart. Phase 1 has one function that returns the selected items and
  revisions for a caller (optionally narrowed to one domain), and all three
  render from its result. The manifest hash is computed over the same
  `(item id, revision)` list the per-domain bundle renders, so a selection
  change moves both together.
- **Selection** becomes: every approved item whose audience includes the caller
  (RBAC groups ∩ granted domains, narrowed by agent scope for agent sessions),
  minus items the caller dismissed. `distribution_mode` and upvote-gated
  delivery are removed.
- **Budget.** Rules files hold a bounded **core** set: items ranked by
  distinct-user support and recent use, within the existing token budget. Items
  outside the core set stay reachable through `knowledge_search`, which already
  has a knowledge leg (`src/search/unified.py`).
- **Identity.** Each delivered rule carries its item id and revision, so a
  conversation can be attributed to the items it saw and used.

### 5.7 Attribution and lifecycle

- **Attribution.** Session analysis records, per conversation, the memory items
  that were delivered and the ones retrieved through `knowledge_search`
  (deterministic, from rules materialisation and `chat_messages.parts`). An item's
  page shows the conversations that used it and their outcomes.
- **Re-checking.** Each item's checks re-run on a schedule within the same
  budget. A check that starts failing opens a `retire` or `update` proposal with
  the failing run as evidence.
- **Staleness.** Replaced by evidence: new contradicting signals open a
  `resolve_conflict` proposal; items with no use and no re-verification in a
  configured window are proposed for retirement. The fixed confidence decay goes.

### 5.8 Explicit capture during a chat

Session analysis finds what a user taught after the conversation ends. The
strongest form of the same signal arrives earlier: a user says, in so many
words, "our fiscal year starts in July — always use that". Kai ships exactly
this loop (§8.6): one write tool, an admin review, and the approved note in every
later chat. Phase 1 takes the capture half of it and routes it through the same
pipeline as every other signal.

**The tool.** One MCP tool for both kinds of memory: `remember`, which #3113
shipped for personal notes, with `scope: personal | organization`. There is one
way to say "remember this", and the person, not the model, decides where it
lands. In a live run the model, asked to remember a team-wide definition, once
chose the team and once saved it as a personal note; that is the leak a single
tool with a person-made choice closes. `memory_suggest` and `memory_flag` are
not built.

- `personal` writes a note to the person's notebook (#3113). It works where
  #3113 says it does: the default agent in a plain solo session.
- `organization` writes a `user_taught` memory signal (§5.1). Until this phase
  ships it, the route answers `501 organization_scope_unavailable`; phase 1
  replaces that answer with the signal write. On a chat surface it works where
  the confirm line works (see the known limit below); elsewhere it works on the
  in-sandbox REST route. Whether the fact corrects an existing item is not the tool's
  call: the improvement agent decides `create`, `update` or `resolve_conflict`
  when it compares the signal with existing items (§5.3).

The tool's description carries the policy, because the description is what
decides how often a model calls it. The organisation half ports Kai's wording,
which has been tuned for that, and keeps its limits:

- only a fact, rule, definition or source of truth the **user stated**, never one
  the agent inferred;
- true of the organisation in general, not of this conversation or task;
- written as a standalone sentence a reader with no context understands;
- at most once per fact, and never for something already delivered as an item.

Today's description tells the model never to use `remember` for "a fact about
the data". That sentence becomes the boundary between the two scopes rather
than a ban: facts about the data and the business go to `organization`,
preferences and working context go to `personal`.

**Provenance is the server's.** The tool takes no session, user or thread
argument. They come from the authenticated request: the server-minted
`chat_session_id` claim that #3113 relies on, the caller's user id, the turn
id and the server's own id for the call, `capture_id` (§6): the pending note's
id on the line path, a fresh UUID on the REST path. The engine's tool-use id
never reaches the server, so it is not used. A model cannot forge which conversation a signal came from, and the signal
links to that conversation as evidence.

**The user confirms first, and chooses the scope.** The call renders as the
line #3113 shipped under the answer, which offers **Save for me** and
**Suggest for everyone**, worded so the difference is plain: a personal note
applies on the click, a suggestion goes to review. The scope the model passed
only preselects one. The draft the line holds is the pending personal note
#3352 already writes, so nothing reaches `memory_signals` until the user
chooses. **Suggest for everyone** writes the signal and moves the note to status
`suggested` in one transaction; **Save for me** keeps it as a personal note and
writes no signal. On a surface with no such line (the in-sandbox REST route:
the native runner and the one-shot agent API), an `organization` call writes
the signal with `confirmed_by_user = false`. The reviewer sees that, and the
proposal's evidence row carries the flag, so an unconfirmed signal never counts
toward `support_distinct_users`. The agent
tells the user an organisation fact is **queued for review**, never that it is
saved or known to everyone.

**Known limit (phase 1).** Because the draft is a pending personal note, a
chat surface can only suggest an organisation fact where a personal note can
be written: the default agent in a solo session, with the person's notebook
not switched `off`. Someone who turns off memory about themselves therefore
also loses the line's **Suggest for everyone**, and a named agent or a shared
chat has no line. Accepted for phase 1 on 2026-10-09 and confirmed by the
product owner on 2026-10-10 (row 19); the fix is a
draft store of its own for organisation suggestions, separate from the
notebook. M11 (§14) provides it: the draft becomes an improvement proposal
whose scope the click decides, so someone with memory about themselves off
keeps **Suggest for everyone**. A named agent or a shared chat still has no
line ([unified memory design](2026-10-12-unified-memory-scopes-design.md) §5.1).

**From M11, personal scope writes a proposal, not a note.** `remember` with
`scope: personal` writes a drafted improvement proposal in the person's own
Memory Scope, which **Save for me** applies, instead of a pending row in the
notebook. Everything a person sees on the line is unchanged
([unified memory design](2026-10-12-unified-memory-scopes-design.md) §5).

**Fast path.** The statement is already distilled, so an explicit signal skips
the facet field and the excerpt pass. Writing it enqueues an improvement-agent
run for that one signal: group against existing items and open proposals, write
the proposal, and hand its id to `request_memory_checks`, which queues its
memory check ahead of the scheduled batch (§5.4). The proposal reaches the
review queue within minutes, not on the next scheduled cycle. Everything after that is
§5.5 unchanged: an explicit signal is one distinct user's support, so the `auto`
policy's `min_distinct_users` still applies and a person approves it by default.

**Guards.** The PII scan and the directive scan run on the statement before it
is stored. Writes are rate-limited per user and per hour, statements are capped
in length, and an unconfirmed signal never counts towards auto-approval
support. These reuse the limits the agent-memory write path already enforces
(`app/chat/config.py`).

### 5.9 External knowledge bases: Kai's approved notes

Kai stores its organisation notes in the Keboola Metastore as `kai-memory`
objects (`{content, status: pending | approved, chatId, createdBy}`, project
scoped), and an organisation that runs both Kai and Agnes otherwise keeps two
lists of what every agent should know. The Metastore cannot be phase 1's store:
it is a Keboola service and on-prem instances may have no Keboola connection at
all. It is a **signal source** instead, read by the connector that already reads
the semantic layer from it.

- **Read.** `connectors/keboola/` reads `GET /repository/kai-memory` with the
  connection's master token, in the same scheduled sweep as the semantic
  sources, and keeps only `approved` objects. An object that does not parse is
  skipped, named in the pipeline view and never treated as approved. A 404 for an
  unregistered schema means no notes.
- **Signal.** Each approved note becomes a `user_taught` signal with source
  `keboola_kai_memory`, keyed by thread id `<connection_id>/<uuid>` (the
  connection and the object's UUID). It is idempotent on that key. One project
  registered under two connections therefore keeps two evidence trails, one per
  connection. The evidence is the upstream
  approval (project id, `createdBy` when present, `lastUpdated`), not a
  conversation: the Kai chat it came from is not in Agnes.
- **Proposal.** The improvement agent treats it like any other signal, so a
  note that duplicates, refines or contradicts an existing item becomes an
  `update` or a `resolve_conflict`, never a second item. The proposal is marked
  **approved upstream**.
- **Review.** By default a person reviews it as usual. An instance may opt in
  to `trust_upstream_approval`, under which an approved-upstream `create` or
  `update` is applied without a second person when its check is `verified` and
  the subject has no open conflict, regardless of `min_distinct_users`.
- **Removal.** Kai deletes a rejected note, and an admin can delete an approved
  one. A UUID that disappears from a successful read **withdraws that note's
  evidence** from every item it supported; it does not by itself retire
  anything. What happens next depends on what is left:
  - the item has no remaining evidence (the note was its only source): a
    `retire` proposal;
  - other evidence remains: no proposal; the withdrawal shows on the item's
    page and the item's checks are re-run (§5.7), whose failure is what opens a
    `retire` or `update`;
  - the note had refined an item into its current revision: an `update`
    proposal back to the revision the remaining evidence supports, for a person;
  - the note supported only an open proposal, not an item: the proposal stays
    open with its support recomputed. Retirement proposals are opened only for
    items.

  As everywhere, a retirement is never automatic, and a `200` with an empty list
  is not a removal of everything (the `safe_prune` rule the semantic sync
  already follows).
- **Audience.** A Kai note is scoped to one Keboola project, and an Agnes
  instance can hold several connections. The note's audience is the memory
  domain tagged to that connection (`resource_source_tags`, already what the
  coverage report's *knowledge base* domain counts). With no tagged domain, the
  proposal waits for a person to choose one.

The Keboola connector stays read-only towards the Metastore. Writing Agnes's
items back as `kai-memory` objects would be Agnes's first write to Keboola, and
it needs a source-of-truth decision across two review queues. It is out of
scope for phase 1 (§13).

### 5.10 Source gaps: fixing what is written down

A `source_gap` signal says the organisation's written-down description of its
data is wrong or incomplete. Turning it into a memory item would leave two
sources disagreeing, so its default destination is the source itself.

1. **Grouping.** The improvement agent (§5.3) groups `source_gap` signals by
   the entity they name (a table, column, metric, glossary term or skill), not
   only by subject, and counts distinct users the same way.
2. **Proposal.** Each group routed to the semantic layer (§5.3) becomes one
   improvement proposal with `target_kind = semantic_model`. The object type is
   part of its address (`dataset:…/field:…`, `metric:…`, `glossary:…`), because
   metrics and glossary terms are objects of the same model document, so one
   apply path serves all three. Skill gaps wait for phase 2. The proposal
   carries the exact attribute, the drafted text, the evidence, the support
   count and a **typed claim with its data probe** (#3821 §5): a fixed,
   read-only, aggregates-only, cost-capped query run through
   `run_catalog_query`. The probe takes the place of a memory check. A refuted
   claim opens no proposal; on the pilot instance, checking against the data
   was what caught two wrong "keep" facts. A later release may also run a
   memory check with the candidate annotation applied, the semantic equivalent
   of the §5.4 overlay; the first release does not need it. The proposal goes
   through the same review and policy as a memory proposal (§5.5), and
   auto-approval never applies to it in phase 1.
3. **Apply.** For a model Agnes owns, approving writes a new revision of the
   Ossie document through the semantic layer API, validated like any other
   edit. For a model a source owns (git, upload or connection; the API answers
   `409 source_owned`), approving writes a **semantic annotation** (#3821 §6):
   an Agnes-owned layer kept outside the source's document and merged into
   every read path through one effective document, so agents get the fix on
   approval whatever the source type. A sync never deletes an annotation, and
   the source wins on change: when the upstream text under an annotation
   changes, the annotation stops being served and an `update` proposal opens.
   A pull request against a git-bound source and a `semantic_feedback` row are
   no longer the apply step; they become the **handoff** to the source's owner
   (#3821 §6.4), and an annotation moves to `landed` by itself once the
   source's text matches it. Writing back through the source itself, such as a
   Keboola metastore, is a later handoff route behind a separate write-back
   protocol, off by default (#3821 §6.5). A memory item stays the stopgap only
   for a table no semantic model covers. An annotation is visible only to
   those who may read its dataset: it follows the dataset's grants on every
   read path, exactly as the source's own text does, so it can never become a
   way to show a caveat (and the values its evidence quotes) to a group
   without access.
4. **Notification.** When a run opens new source-gap proposals, each reviewer
   of the affected domain (admins and its curators) gets one in-app
   notification through the existing inbox (`app/notifications.py`), naming how
   many gaps were found and linking to the improvement page (§7). It is one
   notification per reviewer per run, never one per signal, and at most one a
   day. Open source-gap proposals also appear as findings in the semantic layer
   health report (`/admin/semantic-layer`), so whoever maintains the model sees
   them where they already look.

`knowledge_missing` signals follow the same route with no drafted text: grouped
by question, shown on the same page as open questions, and offered to a
reviewer as a decision request.

## 6. Data model

All new tables are Postgres-only Alembic revisions under the A3 ratchet, reached
through `*_repo()` factories. On an instance still running the DuckDB app-state
backend the feature answers the typed `501 requires_postgres_backend`.

| Table | Purpose |
|---|---|
| `memory_signals` | One row per signal (§5.1, §5.2). Keyed on `(source, thread_id, signal_ordinal, prompt_version)` for session-analysis signals, on `(source, thread_id, turn_id, capture_id)` for an explicit capture (§5.8), where `capture_id` is the server's own id for the call, so two facts taught in one turn are two signals, and on `(source, thread_id)` with thread id `<connection_id>/<uuid>` for an external knowledge base (§5.9); carries `confirmed_by_user` and `approved_upstream`. Consumption is per conversation, in `memory_signal_captures` (§5.3). |
| `improvement_proposals` | `target_kind` (`memory` and `semantic_model` in phase 1; the semantic object type lives in the address, not in further kinds), `action`, `target_id`, `payload` (statement, audience, domains), `status` (`drafted → evaluating → verified / unverified → applied / rejected`; approving applies, so there is no separate `approved` state, row 27), `support_distinct_users`, `policy_decision`, `decided_by`, timestamps. |
| `improvement_proposal_evidence` | Links a proposal to signals, conversations (`source`, `thread_id`), annotations and documents. |
| `memory_signal_captures` | Shipped in #3367. Per `(source, thread_id, prompt_version)`: the `conversation_end` the last completed signal capture covered (including one that found nothing), or a `pending` capture with the lesson references a retry needs, and its attempt count. It is what stops a slower capture of an older state from writing over a newer one, and what lets a failed capture be retried without repeating the facet call. |
| `memory_items` | The item's current state: `id`, `current_revision`, `status` (`active`, `retired`), `audience`. In phase 1 there is no `is_personal` flag: personal memory is #3113's notebook. **Amended (proposed, 2026-10-12):** the table holds every kind of memory. Each revision's `audience` becomes a Memory Scope (`all`, `group:<id>`, `user:<id>`, `agent:<id>`, `agent:<id>/user:<id>`), the item carries indexed copies of its current scope, and `agent_memories` is migrated into it and dropped in M11 ([unified memory design](2026-10-12-unified-memory-scopes-design.md) §3, §4). |
| `memory_item_revisions` | Immutable revisions: statement, entities, audience, `proposal_id`, `created_by`, `created_at`. |
| `memory_item_domains` | Item ↔ existing `memory_domains`. |
| `memory_checks`, `memory_check_evaluations`, `memory_check_runs`, `memory_check_attempts` | The subset of the knowledge evaluation design's `knowledge_checks` / `knowledge_check_runs` that memory needs, in the same shape, so the general harness can absorb them later instead of migrating them. An evaluation is one scoring of one proposal; a run is one check in one arm; an attempt is one agent turn, registered before its sandbox spawns so the overlay can find it (§5.4). |
| `memory_item_usage` | Conversation ↔ item ↔ revision, `delivered` / `retrieved`. |

`memory_detection_runs` (migration 0095) is kept and widened into the run ledger
for every stage.

**Existing data.** Nothing is imported from `knowledge_items` (decided
2026-10-08; M2a #3833 drops the import it had built). The legacy store was
produced by the defective detector, and the pilot's legacy items are being
wiped by hand. The new store starts empty and fills from signals, explicit
capture and Kai's notes. A fact worth keeping from the old store comes back the
way any fact does: someone teaches it again, or an admin captures it with
`remember` in organisation scope. The legacy tables are dropped in the clean-up
PR right after M2 (§12, M7 #3838).

## 7. Surfaces

The new surfaces follow the sync-map in `CONTRIBUTING.md`: every new route has
an audit posture, a catalogued audit action, a CLI command and an MCP
classification.

- **Admin web:** one React page for the whole improvement loop, not for memory
  alone (new pages are React per `docs/frontend-spa.md`), at `/admin/improvement`
  (name to be settled against `GLOSSARY.md`). Memory is its first target and
  source gaps (§5.10) its second; skills and prompts join it in phases 2 and 3.
  Sections: *Review* (every open proposal, filterable by target; a reviewer can
  **retarget** a proposal between semantic and memory, keeping its evidence and
  recording who moved it), *Memory items*
  (with revisions, evidence, checks and usage), *Source gaps* (open gaps by
  model and entity, with each annotation's status and handoff state), *Open questions*
  (`knowledge_missing`), *Conflicts*, *Loop health* (runs per stage, cost,
  signal volume, and how reviewers judge each signal kind: the share of
  proposals approved, edited and rejected, which turns the hand-scoring of the
  pilot run into a standing measure) and *Impact* (§10 metrics). It replaces the
  4,658-line `admin_corporate_memory.html`.
- **User web:** the existing `/memory` Library destination lists the items a
  user receives, with their evidence count and a way to dismiss or flag one.
  Flagging an item writes a `user_corrected` signal.
- **REST:** `/api/memory/proposals*` (list, get, approve, reject, edit-then-approve),
  `/api/memory/items*` (list, get, revisions, usage, retire), `/api/memory/checks*`
  (list, run), `/api/memory/pipeline` (runs and counts). Admin or domain-curator
  gated. `GET /api/memory/bundle` keeps its path and response shape.
- **CLI:** `agnes admin memory proposals list|show|approve|reject`,
  `agnes admin memory items list|show|retire`, `agnes admin memory checks run`.
- **MCP:** read-only except for signals. `knowledge_search` keeps its knowledge
  leg; `remember` with `scope: organization` (§5.8) lets an agent record, once
  the user chooses **Suggest for everyone**, a fact the user stated, as a signal. No MCP tool approves, applies
  or runs checks: an agent must never grade or land its own changes.
- **User documentation:** `app/user_docs/corporate-memory.md` is rewritten in the
  same PR that switches the feature on.

## 8. Relationship to existing designs and work

### 8.1 Knowledge evaluation and improvement loop (2026-09-05)

That design is unbuilt. This spec adopts its check model (question checks,
k-of-n scoring, the result-side expectation, named `expected_source` here to
match the company-brain benchmark (row 22), the knowledge fingerprint) and
its invariants (no agent lands a change; agents receive no raw transcripts;
cases are pushed, not pulled). Memory checks are built in its shape so the
general harness can absorb them.

It supersedes that design's W3 *for memory*: the diagnostician / editor /
adversary split collapses, for phase 1, into one improvement agent plus the
memory check, which plays the adversary's role with a measurement instead of a
second opinion. Phase 2 revisits whether a separate adversary is worth its cost
for skills.

It fills one gap that design names: a question check could only replay the
baseline before landing, because nothing scoped a turn to a candidate revision.
The candidate overlay (§5.4) is that scope, for memory.

### 8.2 Session analysis (#2522 / TEAG-23)

Phase 1 depends on increment 1 (facets, shipped) and uses increment 2's
embedding infrastructure where present. It adds one facet field and one targeted
pass. It does not depend on increments 3–6. Session analysis must be enabled for
memory to run.

### 8.3 Personal chat memory (#3113): one store, scoped

**Replaced (proposed, 2026-10-12)** by the
[unified memory design](2026-10-12-unified-memory-scopes-design.md). It
reverses the 2026-10-04 settlement on the #3113 thread, "one capture gesture,
two stores", and is merged only once Zdenek Srotyr and Jordan Burger agree
(ADR [0013](../../adr/0013-one-memory-store-with-scopes.md)).

#3113 (spec, merged), #3352 and #3361 shipped personal memory on the engine
provider: each person's notebook of Memory Notes, the `remember` tool, the line
under the answer and `/me/memories`. The notebook is the person's default
agent's rows in `agent_memories`, the same table as every named agent's
notebook. The 2026-10-11 memory benchmark scored it at 0% when the agent was
left to itself (no note written), 48% (LoCoMo) and 30% (LongMemEval) when told
to remember, with 0% about other people and 0% on dates, and its automatic arm
could not run because nothing routes a personal signal anywhere. That run's B1 relay used `claude-opus-4-6`, the unpinned engine default; a re-run on `claude-opus-5-5` is the go/no-go before the store moves.

What changes:

- **One store.** `memory_items` holds personal, agent and organisation memory.
  Each revision carries a **Memory Scope**: everyone, a group, one person, an
  agent for every caller, or an agent for one caller. Domains stay a separate
  axis. `agent_memories` is migrated in and dropped, with its frozen DuckDB
  pair (M11).
- **One pipeline, a policy per scope.** The owner approves personal and agent
  items in one click, with no memory check, and can hard-delete them;
  organisation items keep this spec's review, checks and retire-with-history.
  The table is §6 of the unified design.
- **Isolation by construction.** Every read takes a `MemoryReader`; the
  improvement agent, checks and reviewer surfaces read through one that admits
  only organisation scopes. Nobody but the owner reads personal items: admins
  see counts and may erase, audited.
- **Automatic personal capture** (M9): the `user_stated_self` facet kind and
  a personal excerpt pass write pending notes with the conversation as
  evidence, following the person's setting (§5.2).
- **One delivery.** One selection over every scope a session may see, one
  allocator for `.claude/rules/` (the "one budget" this section asked for),
  `knowledge_search` over notes too. Personal items reach a person's private
  conversations on any agent, never a shared one.
- **Moving between scopes.** Promoting a personal note submits a generalised
  statement as a confirmed signal, with a link back only the person can read;
  the person keeps their note and reviewers never see its text. Sharing an
  agent note with every caller is a scope change on the same item.

What stands:

- **One capture tool** (row 12): `remember` with `scope`, the person choosing
  on the line.
- **The boundary**: personal memory is never delivered to anyone else;
  organisation memory is always evidence-backed and reviewed.
- **Precedence**: the organisation's knowledge and data win on definitions,
  metrics and business rules; notes govern presentation and focus.
- **One personal consent**: "Remember things about me" covers every way a note
  about a person is captured, including the automatic one. It becomes a
  per-user setting instead of the default agent's write mode (M11).
- **Scans**: the directive scan and the contact-detail finder flag a note; they
  do not redact it.

The track is M8–M14 (§14).

### 8.4 Eval harness (#2525, #2531)

`scripts/eval/` remains the offline harness for benchmark comparisons, and
`scripts/bench_memory/` is the offline memory benchmark (#3840, design in
#3829). Its corporate dataset is the company-brain benchmark (CBB, spec
#3932): the
labelled corpus of §10 criterion 2 plus multi-user, contradiction and
access-control scenarios, written in the §5.4 check expectation shape
(`must_contain` / `must_not_contain` / tables / metrics / `expected_source`,
plus the judged `must_state`, row 36), so the two instruments share one item format. A check is promoted into the
CBB by copying its `expect` block; the one rename is the instance's
`memory_item` to the CBB's `memory_item_for`, which names a fixture lesson. The CBB scores the agent's answer,
not where a fact came from, so a fact delivered through a semantic annotation
(§5.10) counts the same as one delivered as a memory item. Memory checks stay
the on-instance, per-proposal instrument and run through the agent-response
path; the benchmark adds nothing to the check runner. LoCoMo and LongMemEval
measure personal memory (Memory Notes) only: corporate signals need several
distinct users and drop personal-audience facts, so a corporate arm on those
datasets scores at the floor by construction. From M9 (§14) arm B2,
automatic personal capture, runs on the personal route against B1, and the CBB
gains a personal-recall probe and four isolation gates
([unified memory design](2026-10-12-unified-memory-scopes-design.md) §12). #2531's tool-call
capture is reused for the tool-argument expectations; its chain grader is not
(it under-scored correct answers, see #2531's thread).

### 8.5 Issues this closes or moots

#3226 (dedup merges contradictions) is closed by construction. #757 (knowledge
janitor agent) is the improvement agent's lifecycle duty. TEAG-283 is closed by
switching phase 1 on for that instance. #221 (memory and sessions UI
consolidation) is narrowed to the sessions half. #3326 (in-chat capture and
Kai's knowledge base) is folded into §5.8 and §5.9.

### 8.6 Kai's organisation knowledge base

Kai announced an organisation knowledge base on 2026-10-02 (introduced in
keboola/ui `f18d8a73ed`): a `save_to_knowledge_base` tool writes a `pending` `kai-memory`
Metastore object, a project admin approves or rejects it in Kai's settings, and
every approved note is put into the system prompt of every later chat in the
project. The Metastore's own ACL limits review to project and organisation
admins. A rejected note is deleted.

Adopted: the explicit, user-stated capture tool and its description; provenance
supplied by the server rather than the model; telling the user the fact is
queued, not saved; and failing closed on a note that cannot be read rather than
silently dropping it (§5.8, §5.9).

Not adopted, because they are the failure modes §1 describes: a note is written
directly as an item awaiting approval rather than as a signal, with no evidence
beyond the chat id; nothing detects a duplicate or a contradiction; nothing
measures whether a note changes an answer; and every approved note is injected
into every prompt with no budget, which holds at ten notes and not at a thousand
(§5.6 keeps a bounded core set and leaves the rest to `knowledge_search`).

The tool is registered only on Kai's Keboola host. The JWT host Agnes uses to
embed the engine does not register it, so an Agnes chat on the engine provider
gets capture through Agnes's own `remember` with `scope: organization`, served
over `/api/kai/mcp` like the other foundation tools.

## 9. Keep, replace, delete

| Today | Decision | Why |
|---|---|---|
| `src/memory_rules.py` (`km_*.md` renderer) and the delivery consumers (`/api/memory/bundle`, chat sandbox, engine tarball, per-domain bundle, sync manifest) | **Keep**; replace the three selection paths with one (§5.6) | The only route by which an item reaches a session on every surface. |
| Memory domains, `memory_domain` / `memory_item` resource types, stack subscriptions | **Keep** | Library, stack, agent scope, coverage and RBAC depend on them. |
| `src/knowledge_directive_scan.py` | **Keep** | Items become standing instructions once delivered. |
| `memory_detection_runs` + `src/memory_detection_logging.py` | **Keep**, widen to all stages | Cheap, already Postgres-only. |
| Safety-sandwich prompt pattern | **Keep** the pattern | Proven separation of trusted policy from untrusted content. |
| `services/session_pipeline/` | **Keep** | Shared with the usage and facets processors. |
| `knowledge_search` knowledge leg, FTS index | **Keep**, re-point at `memory_items` | Retrieval for the long tail. |
| `memory-curator` seeded profile | **Replace** with the improvement agent (done, #3874, #3959) | Same pattern, wider job. |
| Next-action chip mining | **Delete** (done, #3959) | Dropped as a signal source on 2026-10-09; the explicit `remember` capture covers what it was for. |
| `knowledge_item_follow_ups` and the memory-sourced next-action chips | **Delete** (M7 part B, #3838) | Nothing writes them since chip mining went. If item-backed chips are wanted again, they are rebuilt on `memory_items` with a real authoring path (follow-up on M6, #3837). The model's own `next_actions` chips stay. |
| `services/corporate_memory/collector.py` | **Delete** (done, #3959); replaced by diff-based `CLAUDE.local.md` signals in M5c (§5.1) | Whole-catalogue LLM rewrite, ids left to the model. |
| `services/verification_detector/*`, `services/session_processors/verification.py` | **Delete** (done, #3959) | Replaced by the facet field and the signal pass. |
| `confidence.py`, `governance.py`, `tagger.py`, `entities.py`, `contradiction.py`, `duplicates.py`, `_is_duplicate_content` | **Delete** | Lookup-table confidence, fail-open governance, hardcoded vocabularies, unsafe dedup. |
| Memory mining (`app/api/memory_mining.py`, consent table, `/me/memory-mining`) | **Delete** (done, #3959) | A placeholder that extracts nothing. #3113's "Remember things about me" becomes the one personal consent (§8.3); `/me/memories` replaces the mining link. |
| `distribution_mode`, upvote-gated delivery, votes as a delivery trigger | **Delete** | Approved means delivered. |
| `knowledge_items` and its satellites (contradictions, relations, verification_evidence, votes, dismissals) | **Delete**, with no import (§6) | Frozen DuckDB↔PG pair produced by the defective detector; new state is Postgres-only. |
| `app/api/memory.py` (35 routes), `admin_corporate_memory.html`, `corporate_memory.html`, `cli/commands/memory_admin.py` | **Replace** | Rewritten against the new model (§7). |
| `corporate_memory.*` instance keys | **Replace** with the keys in §5.4–5.5, live (not restart-bound) | Several are unwired today; the section is classified restart. |
| `docs/corporate-memory-governance.md`, `docs/ADR-corporate-memory-v1.md`, `services/corporate_memory/README.md` | **Archive**; one new reference doc | They describe the behaviour being removed. |

## 10. Phase 1 acceptance criteria

Phase 1 is done when all of these hold. Each is a test or a measurement, not a
judgement.

1. **The worked example, automated.** An end-to-end test with a real Postgres
   and a recorded LLM: a teaching conversation → signal → proposal with evidence
   → memory check (baseline fails, candidate passes) → approval → a new
   conversation by a different user receives the item and passes the check.
2. **A labelled corpus.** A committed, neutral fixture set of at least 40
   conversations across: taught, corrected, source gap, no signal,
   personal preference, contradicting an existing item, several unrelated
   lessons in one conversation, and PII-heavy. Targets:
   proposal precision ≥ 0.8 (a reviewer would accept it); recall ≥ 0.7 on taught
   and corrected; zero proposals that name a person; every contradicting case
   produces `resolve_conflict`, never `create` or a merge; every multi-lesson
   case yields one proposal per lesson. Each expected signal is labelled with
   the rubric first used to score the pilot's v2 signals: 3 keep, 2 keep with
   edit, 1 right signal but wrong destination, 0 reject, plus a failure tag
   (instance state, restates a source, one-off, wrong, duplicate). The corpus
   also carries the cases that rubric found most often: a conversation about
   what is registered or permitted, one where the agent only repeats the
   semantic model, and one with a figure the excerpt does not support. Each
   must produce no signal.
3. **The #3226 cases** (negation, 10× number change, self-pair) are regression
   tests and pass.
4. **Fail closed.** With no configuration, nothing is applied without a person.
5. **Approved means delivered.** A contract test: an approved item in a group's
   audience appears in that group's bundle on every delivery consumer, with
   no vote and no required flag, and the sync manifest's per-domain hash equals
   the hash of the per-domain bundle `agnes pull` receives.
6. **Cost.** The added LLM cost per analysed conversation, averaged over the
   labelled corpus, is reported in the `llm_calls` ledger under the
   `corporate_memory` workload; memory checks stay inside the configured daily
   budget, and a budget-exhausted proposal is `unverified`, never `verified`.
7. **Live.** Enabled on the development instance, then on the pilot instance
   from TEAG-283. Two weeks after enabling on the pilot, the *Impact* tab shows:
   proposals created, share approved, share verified, items delivered, and
   conversations attributed to at least one item, with their success rate
   against conversations in the same topics without one.
8. **On-prem parity.** No new cloud-provider dependency; the feature works
   without the embeddings extra (lexical fallback) and says so in the pipeline
   view.
9. **Explicit capture is fast and honest.** An end-to-end test: a `remember`
   call that the user sends with **Suggest for everyone** produces a proposal
   with a run check in the review queue within five minutes, and the same call
   sent with **Save for me** writes no signal. M5a delivers the proposal and
   hands its id to `request_memory_checks`; M4 implements that hook as a
   prioritised on-write check job, whose attempts run in parallel
   (`check_parallel_attempts`, #3975). The signal's session, user and thread come from the
   request, never from tool arguments. An unconfirmed call writes nothing on a
   surface with a confirm line. The labelled corpus (criterion 2) gains cases
   where the agent must **not** call the tool: inferred facts, task-local
   details, and facts already delivered. Two facts taught in one turn produce
   two signals.
10. **Kai's notes arrive once and leave cleanly.** Against a recorded Metastore:
    re-reading the same approved notes creates no new signals; a note that
    contradicts an item produces `resolve_conflict`; deleting a note that was an
    item's only evidence opens a `retire` proposal, while deleting one of several
    sources opens none and re-runs the item's checks; an empty `200` retires
    nothing; and with no Keboola
    connection the source is absent, not failing.
11. **Checks see the post-approval state.** For an `update` proposal, the
    with-candidate run's rules contain the candidate revision and not the
    current one; for a `retire`, they contain neither.
12. **The company-brain benchmark does not regress.** From M3 on, every
    delivery change runs the CBB regression slice (§8.4) and scores no lower
    than the previous M3 run. There is no legacy baseline, because legacy
    memory is removed (§12). The leak rate is 0: no `must_not_contain` hit
    reaches a group without access. The slice includes the four ways a
    semantic annotation can go wrong (§5.10): an annotation reaching a group
    without access to its dataset, a refuted claim still delivered, a stale
    annotation still served after the source's text changed, and an agent
    receiving both an annotation and the stopgap item it superseded.

## 11. Phases 2 and 3 (sketch)

Both reuse the phase 1 machinery: signals, the improvement agent, improvement
proposals, checks, review and the run ledger. What changes is the target and
the apply path.

**Phase 2 — skills.** Signals of kind `knowledge_missing` whose cause is
procedural (how to do something, not what is true), topic clusters with low
success, and annotations become `target_kind = skill` proposals. Applying one
opens a pull request against the marketplace repository (or a store revision via
`PUT /api/store/entities/{id}/from-markdown`, which already lands as pending
under guardrail review) — never a direct write. As in the triage agent's loop,
every proposal re-runs the skill's held-out checks and is rejected if it loses a
known pass. Needs: a shadow agent profile carrying the candidate skill, since
there is no per-request skill override.

**Phase 3 — prompts.** `target_kind = prompt` proposals against the workspace
prompt and agent system prompts. Applying one opens a pull request against the
prompt's git binding (`/api/admin/agents/{id}/prompt-binding`, `/api/admin/prompts/{kind}`
`bind-git`); an unbound prompt has no automated apply path. Needs the general
check suite (the knowledge evaluation design's W1/W2) because a prompt change
can regress anything.

## 12. Rollout

1. **Build behind a switch.** `corporate_memory_v2` (`corporate_memory_v2.enabled`)
   in `app/switches.py`, off by default, shipped in #3367. While off, session
   analysis keeps its version 1 prompt and whatever legacy code remains runs
   unchanged. The switch outlives the legacy store: once M7 has removed it,
   `corporate_memory_v2` stays as the rebuild's on/off switch, and off means
   the instance has no corporate memory (row 35).
2. **Switching on** an instance moves session analysis to the signals prompt
   (one re-extraction of its corpus, §5.1), turns every legacy job into a
   no-op (`corporate-memory` collector, `session-processor:verification`,
   memory mining) and hides the legacy `corporate_memory` section of
   `/admin/server-config` (#3827). Nothing is imported (§6). Before M7 part A
   (#3959) switching off again resumed the legacy jobs; those jobs are now
   deleted.
3. **Development instance first**, then the pilot instance (TEAG-283), then the
   fleet default.
4. **Clean-up right after M2** (M7 #3838; decided 2026-10-08, replacing
   "after four weeks on the fleet"), in two parts. Part A (#3959, merged)
   deleted the legacy extraction pipeline: the collector, the detector,
   memory mining and chip mining. Part B, after M3, deletes the rest of the §9
   Delete and Replace rows (delivery from `knowledge_items`, the legacy routes,
   templates, CLI and tests), drops `knowledge_items` and its satellite tables
   in an Alembic revision, removes the frozen DuckDB repository pair, and
   archives the old docs. It keeps memory domains, the
   `km_*.md` delivery path, the directive scan and the detection-run ledger
   (§9 Keep rows).

## 13. Decisions

Settled on 2026-10-02, before planning. Each row records the decision; rows 1–4 were chosen explicitly, rows 5–11 adopt the recommendation. Rows 12–14 were settled with #3113 on 2026-10-04, and row 1 was revised then. Rows 15–16 were settled on 2026-10-07 after scoring the pilot instance's first signals, and row 17 on 2026-10-08. Rows 6 and 14 were revised on 2026-10-08 by the decision to remove legacy memory right after M2, which row 18 records. Rows 19–20, and the revision to row 4, answer M5 planning's questions on 2026-10-09. Rows 21–34 answer M4 planning's questions (#3974) on 2026-10-10 by adopting the plan's default, which revises row 5; row 35 records the switch's future. Rows 19, 21, 26 and 34 were product calls, confirmed by Jordan Burger on 2026-10-10. Row 36, and the amendment to row 13, are proposed on 2026-10-12 by the unified memory design and not yet agreed.

| # | Question | Decision |
|---|---|---|
| 1 | Is the knowledge signal a facet field (one prompt-version bump) or a separate classifier pass? | Facet field, in a second prompt version used only where `corporate_memory_v2` is on (revised in #3367 after review, 2026-10-04): an instance re-extracts once when it turns memory on, and never otherwise. It keeps one reader. |
| 2 | Default approval policy, and auto-approval thresholds for instances that opt in. | Both `review` and `auto` exist; `review` is the default. Under `auto`: `min_distinct_users: 2`, check `verified`, `max_auto_audience` = a single domain. |
| 3 | Who may curate a domain without being an admin, and how it is granted. | A resource grant on the domain, managed in `/admin/access`. |
| 4 | Keep `CLAUDE.local.md` as a signal source? | Yes, diff-based. It is the only source that has produced items in practice. Delayed to M5c, after M6, on 2026-10-09 (row 20); kept, not dropped. |
| 5 | Daily check budget default. | A conservative USD cap per instance; unverified proposals still reach review. Set to 5 USD a day by row 26. |
| 6 | What happens to legacy items that never get a passing check. | Moot since 2026-10-08: legacy items are not imported (§6), and the legacy store is deleted right after M2 (§12). |
| 7 | Should a user see why an item reached them (evidence count, source)? | Yes; it is also how flagging (a `user_corrected` signal) becomes natural. |
| 8 | Does an explicit in-chat capture need the user's confirmation before a signal is written? | Yes, on every surface that can show the confirm line. It keeps the tool from becoming a second, noisier detector. |
| 9 | Does Kai's admin approval count as review in Agnes? | Not by default. `trust_upstream_approval` is an opt-in per instance, and it still requires a `verified` check and no open conflict. |
| 10 | What is the audience of an imported Kai note? | The memory domain tagged to its Keboola connection; with none tagged, a person chooses one at review. |
| 11 | Should Agnes write its items back to Kai's Metastore? | Not in phase 1. Revisit once both products have run with one-way import, and decide which side owns review before writing. |
| 12 | One capture tool or two? | One: `remember` with `scope: personal \| organization`, the person choosing on the line (settled with #3113, 2026-10-04). `memory_suggest` is not built. |
| 13 | What happens to a `personal` signal? | Dropped in phase 1; later a pending note in the person's notebook behind "Remember things about me" (§5.2, §8.3). **Amended (proposed, 2026-10-12):** from M9, routed to the person through the `user_stated_self` kind and a personal excerpt pass, following their setting (unified memory design, rows U2 and U5). |
| 14 | Are legacy `is_personal` items imported? | No. Since 2026-10-08 no legacy item is imported (§6, row 18); owners can re-save what still matters with `remember` in personal scope. |
| 15 | Where does a signal that a written-down source is wrong or silent go? | To that source, not to memory: a reviewed proposal to change the semantic model, metric, glossary entry or skill; reviewers get an in-app notification and the gap shows in semantic layer health. A memory item only as a recorded stopgap (§5.10; decided 2026-10-07 after scoring the pilot run). |
| 16 | One admin page for memory, or for the whole loop? | For the whole loop: memory and source gaps now, skills and prompts later (§7; 2026-10-07). |
| 17 | How does an approved fix reach agents when a source owns the semantic model? | Through a semantic annotation merged into the effective document; the source wins on change, and the PR or feedback row is the handoff, not the apply step. Data facts are verified by a data probe before a proposal opens, one `semantic_model` target kind covers datasets, fields, metrics and glossary terms, and reviewers can retarget between semantic and memory (§5.3, §5.10, §7; adopted from #3821's amendments, 2026-10-08). Amendment 1 changes how source-owned models behave; signed off by Jordan Burger as the semantic layer owner on 2026-10-08. |
| 18 | When is legacy corporate memory removed? | Right after M2, with no import (§6, §12; M7 #3838). Decided 2026-10-08: the legacy store came from the defective detector, the pilot's items are being wiped, and turning v2 on already stops every legacy job (#3827). |
| 19 | Where does an unconfirmed organisation suggestion wait, and what does that cost? | In the pending personal note #3352 already writes; **Suggest for everyone** writes the signal and marks the note `suggested` in one transaction. Cost, accepted for phase 1: a chat surface can suggest only where a personal note can be written (default agent, solo session, notebook not `off`). The fix is a separate draft store (§5.8; 2026-10-09). Decided 2026-10-10. |
| 20 | Which other capture sources ship with M5? | M5a ships explicit capture and Kai's notes. Chip mining is dropped (deleted in M7). Session annotations, thumbs-down reasons and `CLAUDE.local.md` diffs move to M5c, after M6, because the first two produce mostly `knowledge_missing`, which nothing consumes before M6, and the third needs its own baseline and personal/organisational rule (§5.1; 2026-10-09). |
| 21 | Who does a memory check run as? | `memory-check-runner@system.local`, with the access every person has, never Admin. A fact that needs a group-restricted table always waits for a person, and only proposals addressed to everyone are checked; a group-addressed one ends `unverified` / `audience_not_checkable` with nothing spent. Group-faithful checks, where the runner holds a group's data access for the run, are not built (§5.4). Decided 2026-10-10. |
| 22 | What is the result-side expectation called? | `expected_source`, one mapping, as in the company-brain benchmark (#3932 §4.3): `{"memory_item": <id>}` or `{"annotation": <address>}`. Promotion into the CBB renames `memory_item` to `memory_item_for` (§5.4, §8.4). |
| 23 | Does grounding decide whether a check passes? | No. It is recorded on every attempt and left out of the verdict, because the overlay delivers the candidate by construction (§5.4). |
| 24 | Is a check with only `must_contain` accepted? | Yes, when it has an expectation on the answer: the with/without contrast is the signal. A `must_contain` phrase already in the question is dropped (§5.4). |
| 25 | Does a budget-exhausted proposal re-queue itself? | No. It stays `unverified` until a person re-queues it through `POST /api/memory/proposals/{id}/evaluations` (§5.4). |
| 26 | Check defaults. | 5 USD a day, `k = 3`, margin 0.5, at most two drafted checks and two regression checks per proposal (§5.4). Decided 2026-10-10. |
| 27 | Is `approved` a proposal state? | No. Approving applies (M2a), so the lifecycle is `drafted → evaluating → verified / unverified → applied / rejected` (§6). |
| 28 | Who drafts checks? | The check job, with its own fixed prompt (`memory_check_draft`), not the improvement agent. The drafting policy is not editable in phase 1 (§5.4). |
| 29 | Does editing a statement before approval re-run its checks? | No. The checks are adopted unchanged and the scheduled re-check (M6) catches a mismatch (§5.4). |
| 30 | What counts as a regression? | Fewer passes with the candidate than without it, on the target item's own checks plus at most two nearest items' checks. An `update` that contradicts its target's checks therefore goes to a person (§5.4). |
| 31 | Are `retire` and `resolve_conflict` proposals checked? | Yes, for the reviewer, although policy never applies them (§5.4). |
| 32 | Which memory domains does a check see? | The domains granted to everyone plus the proposal's own domains, in both arms: what the item's readers receive. The check session's delivery audience carries the proposal's domains; the runner gets no grant and joins no group, so nothing outside that session changes. Widened 2026-10-14 from everyone's domains alone, which left every staff-domain proposal `audience_not_checkable` (§5.4). |
| 33 | "Candidate overlay" and "effective document" both touch the word overlay. | Both terms stand; each glossary entry's _Avoid_ list names the other, and "overlay" alone is not used (§4). |
| 34 | Is the check runner exempt from `chat.daily_anthropic_spend_usd`? | Yes, since 2026-10-21: the check budget (`check_daily_budget_usd`) alone caps check spend, measured exactly from the `llm_calls` ledger, and the per-person chat cap no longer applies to the runner. Reverses the 2026-10-10 "No": the chat cap's coarse counter could stop checks the check budget allowed, and its refusal read as `budget_exhausted`, so a proposal waited on a budget that had room (§5.4). |
| 35 | What does `corporate_memory_v2` mean once legacy memory is gone? | It stays as the rebuild's on/off switch. Off means the instance has no corporate memory (§12). |
| 36 | How is a drafted check graded? | By a judged claim, `must_state`, plus literal `must_not_contain` phrases; drafting no longer writes `must_contain`. The literal-only grader verified nothing on the company-brain benchmark's regression tier (2026-10-12, `auto`: 16 `no_lift`, 3 `regression`, 2 `error`), because drafted phrases such as "February 1st" failed correct answers in both arms. A proposal naming only deleted memory domains not shared with everyone ends `domains_deleted` (its own reason since 2026-10-29; `audience_not_checkable` before) before drafting, since its item would reach no reader (row 32, §5.4). Decided 2026-10-13. |
| 37 | One store for personal, agent and organisation memory, or two? | **Proposed, 2026-10-12, not yet agreed:** one store with a Memory Scope per revision, reversing the 2026-10-04 "two stores" settlement of §8.3. Merged only once Zdenek Srotyr and Jordan Burger agree. Its own decisions are rows U1–U10 of the [unified memory design](2026-10-12-unified-memory-scopes-design.md) §17. |

## 14. Unified memory track (M8–M14)

**Proposed, 2026-10-12.** §11 already calls skills "Phase 2", so the work of
the [unified memory design](2026-10-12-unified-memory-scopes-design.md) is a
track after M6, numbered on from M7. Each milestone is independently mergeable
and leaves the product working; each migration takes the next free number when
it is built, after M6's. None changes M6 PR 2 (#4084), M6 PR 4 (re-checks) or
#4089.

| | Milestone | Outcome | Migration |
|---|---|---|---|
| M8 | Note quality | Notes render their dates, `remember` resolves relative dates, names the subject, and may store facts about the people a person works with as they bear on them. Measured on B1. | none |
| M9 | Personal signals | The `user_stated_self` facet kind (prompt version 4), the personal excerpt pass and router, `memory_signals.owner_user_id`, the `personal_memory_capture` switch. Pending notes reach today's notebook through `write_memory`; arm B2 runs. | small |
| M10 | Scopes on `memory_items` | `audience` → Memory Scope, group names → ids, indexed scope columns, `MemoryReader` on every read, the organisation reader in the pipeline, isolation sweeps. No personal rows yet. | yes |
| M11 | Notebooks into `memory_items` | `agent_memories` migrated and dropped with its DuckDB pair; per-user consent; hard erase; admin counts and erase; the admin read removed. The notebook routes keep their shape. | yes |
| M12 | One delivery | One allocator and renderer for `.claude/rules/`, `knowledge_search` over notes, personal items in private conversations on any agent and provider. | none |
| M13 | Moving between scopes | Promotion through a generalising dialog with a private link back; share and unshare as `rescope`; the conflict card. | small |
| M14 | Surfaces | **What Agnes remembers** at `/me/memories` (`/memory/items` redirects), `/api/me/memory/*`, `agnes memory notes …`, admin erase in the CLI, user docs. | none |

M9 depends on M8; M10 on M6 and M9; M11 on M9 and M10; M12 and M13 on M11; M14 on M11
and M13.
