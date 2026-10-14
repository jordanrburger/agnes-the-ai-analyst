# Company decision log and decision requests — design

Status: draft for review, 2026-10-14. Not approved; no code until it is.
Part of the Company Brain effort: Blueprint v3 §01 (Decisions), §04 (the
"missing decision" failure class) and §07 (invariants 1, 2, 4, 5). Vision:
[#3412](https://github.com/keboola/agnes-the-ai-analyst/issues/3412) (open
question 3, "who answers a decision request?"). Memory umbrella:
[#3258](https://github.com/keboola/agnes-the-ai-analyst/issues/3258), Refs
TEAG-293. Session analysis v2:
[#4330](https://github.com/keboola/agnes-the-ai-analyst/issues/4330) (slice
SA2-15, repeated questions).

Decisions still open are batched for Jordan in §16. Each has a recommended
default, and the rest of this document is written against those defaults.

## 1. Problem

Agents answer from whatever they can find. When a company has made a decision
(the travel policy, what "active customer" means, which revenue figure the
board sees), an agent has no way to tell that decision apart from a fact
someone mentioned in a chat. It also cannot tell who decided it, whether it
still holds, or what replaced it. When the company has *not* decided something
yet, the agent picks a reading, and the loop may even write that reading down
as the company's position.

Pieces exist, but none of them is a company decision:

- **Artifact decisions** (`artifact_decisions`, migration 0180) record what was
  decided *about one artifact*. They are cascade-deleted with it, permissioned
  by artifact level, and never delivered to agents beyond artifact search.
- **Memory items** are evidence. They are reviewed knowledge, delivered to every
  agent, and the improvement agent may propose to change them. Invariant 1
  forbids memory from becoming authority.
- **Open Knowledge Questions** (`memory_open_questions`) already gather "people
  needed the organization to have decided this, and it hadn't". An admin can
  answer one, but the answer becomes an ordinary memory proposal, so a decision
  turns into evidence the moment it is written.

## 2. Outcome

1. **A Decision Log.** One place holds every Company Decision: what was decided
   and why, who decided and when, which domain it governs, and what it
   superseded. Only a person with decision rights in that domain can record
   one.
2. **Decisions reach every agent as authority.** They arrive through their own
   channel, clearly labelled as binding, and they outrank memory and documents.
3. **Decision requests.** When the organization hasn't decided something, the
   question is routed to the person who may decide it. It is deduplicated on
   the Open Knowledge Question key, and when it is answered it becomes a
   Company Decision.
4. **"Recorded once, never asked twice" is measured.** For every decision we can
   see whether the question it answered came back afterwards, and why.

## 3. Non-goals for v1

- Detecting repeated questions. That belongs to session analysis (SA2-15); this
  spec consumes it.
- Routing from an ontology or from job descriptions. Neither exists yet. The
  router is an interface, so they can plug in later (§7.3).
- LLM-detected contradictions *between* decisions. At record time the decider is
  shown similar active decisions and chooses whether to supersede one.
- Automatic decisions of any kind. No policy, threshold or agent ever records a
  Company Decision (§7.1).
- Merging with per-artifact decisions (§15, alternative A).
- Durable work items and ask-and-wait. The Work Loop coordinator owns those;
  §6.6 defines the one bridge between the two.

## 4. Terms

New entries go in a new `## Decisions` area of `GLOSSARY.md`, marked _(not built
yet)_. They are proposed in this PR and depend on Jordan's naming ruling (§16
J1).

- **Company Decision.** A choice the organization has made that every agent
  must follow, such as a policy, a definition or a standard. It records who
  decided, when, why, and which domain it governs. It stays in force until a
  later Company Decision supersedes it or a Decision Owner retires it. It is
  authority, not evidence: memory and documents never override it.
- **Decision Log.** The record of every Company Decision, including superseded
  and retired ones, so the history of what the organization decided is never
  lost.
- **Decision Request.** A question the organization has not decided, routed to
  the people with decision rights for it. People and agents who ask the same
  question again join it rather than opening another. It ends in a Company
  Decision, or is declined or withdrawn with a reason.
- **Decision Owner.** A person who may record, supersede and retire Company
  Decisions, and answer Decision Requests, for a memory domain. Being in a group
  that holds decision rights on that domain is what makes someone an owner.
  Admins are owners everywhere.
- **Decision Rights.** The grant that makes a group's members Decision Owners
  for one memory domain. It is separate from curating that domain's knowledge.

The existing Artifacts entry **Decision** violates the glossary's "no area
claims a generic word" rule. It is renamed **Artifact Decision**, with bare
"Decision" moved under _Avoid_. This changes the glossary only: the artifact UI
keeps saying "Decisions" on the artifact page, where the context is clear.

These terms are deliberately not used:

- "Policy". It collides with Action Policy and with the memory approval policy.
- "Ruling" and "resolution". Both are already under _Avoid_.
- "Steward". It is under _Avoid_ for Metric Owner.

## 5. The record: Company Decision

### 5.1 Fields

The record is a new Postgres-only table, `company_decisions` (Alembic revision;
model in `src/db_pg.py`; `src/repositories/company_decisions_pg.py` registered
PG-only in `_REGISTRY`; reached through `company_decisions_repo()`).

| field | notes |
|---|---|
| `id` | text, prefix `dec` |
| `title` | ≤ 200 chars, required |
| `statement` | ≤ 2,000 chars, required. What was decided, phrased so an agent can follow it |
| `rationale` | ≤ 4,000 chars, optional. Why |
| `domain_id` | memory domain the decision governs. `NULL` means organization-wide, which only an admin may record |
| `status` | `active` · `superseded` · `retired`, stored rather than derived (unlike artifact decisions), because retirement exists |
| `decided_by_user_id`, `decided_by_name` | who made the decision. Defaults to the recorder; may name another person (§16 J3) |
| `decided_at` | when it was decided; may predate recording |
| `recorded_by`, `recorded_at` | always the caller |
| `supersedes_id` | self-FK, partial unique index (one successor per decision, as for artifact decisions) |
| `superseded_at` | set on the old row when its successor is recorded |
| `retired_at`, `retired_by`, `retire_reason` | the reason is required |
| `review_by` | optional date (§5.3) |
| `reaffirmed_at`, `reaffirmed_by` | latest reaffirmation |
| `request_id` | the Decision Request it answered, if any |
| `question_key` | the normalized question it answers, if any (§6.2). This links it to recurrence measurement |
| `source_refs` | JSONB list of typed references, at most 20: `{type, id}` with type ∈ `open_question`, `decision_request`, `memory_item`, `memory_proposal`, `artifact_decision`, `conversation`, `url`. Each is validated to exist where the type allows (invariant 2, provenance) |
| `created_at`, `updated_at` | |

### 5.2 Lifecycle

```
          record                      supersede (new row)
(request) ──────────▶  active  ──────────────────────────▶  superseded
                         │  ▲ reaffirm (review date reset)
                         │  └──────────
                         └──── retire (reason) ──────────▶  retired
```

- **Propose.** A decision is proposed through a Decision Request (§6), never as a
  draft `company_decisions` row. The table holds only authority.
- **Record** creates an `active` row. A request may be decided by recording a new
  decision, or by pointing at an existing active one ("already decided").
- **Supersede** records a new active decision with `supersedes_id`. In the same
  transaction the old row becomes `superseded`. The caller must be an owner of
  *both* domains. Only an `active` decision can be superseded, and cycles are
  refused. The supersede and cycle checks follow `src/artifacts/decisions.py`.
  They are extracted into a small shared helper only if that stays trivial;
  otherwise they are duplicated deliberately.
- **Retire** ends a decision without a replacement ("we no longer have a policy
  on this"), and needs a reason. A decision recorded in error is retired with
  that reason. There is no hard delete, because the log is the history.
- **What can change after recording.** Only `title`, `rationale` and `review_by`
  are editable, and every edit is audited. Changing what was decided means
  superseding it (§16 J8). An agent following decision `dec_x` therefore always
  followed the same statement.

### 5.3 Bounded (invariant 5)

Decisions are authority, not learned material, so they do not lapse on their
own (§16 J5). An authority that silently disappears is worse than a stale one
that someone can see.

- `review_by` is optional. Once it passes, the decision's owners get one
  `decision_review_due` inbox item. The decision shows "review overdue" in the
  log and in its delivered rendering, until an owner reaffirms, supersedes or
  retires it.
- Delivery has a budget (§9.1). An instance cannot grow an unbounded rules file.
- The log shows the active count per domain, and owners see the oldest
  unreviewed decisions first.

## 6. Decision Requests

### 6.1 Fields

New Postgres-only table `decision_requests`, plus `decision_request_votes`.

| field | notes |
|---|---|
| `id` | text, prefix `drq` |
| `question` | ≤ 500 chars, required |
| `question_key` | normalized question (§6.2). Partial unique index where `status = 'open'` |
| `context` | ≤ 4,000 chars, optional. What is at stake and where it came up |
| `readings` | JSONB, optional, at most 5: `{label, statement, implies}`. The competing answers, following the knowledge-eval spec's decision-request shape |
| `domain_id` | optional. Routing key (§7.3) |
| `origin` | `open_question` · `memory_conflict` · `decision_review` · `person` · `agent` |
| `origin_ref` | typed reference, e.g. the open question id or the decision under review |
| `status` | `open` · `decided` · `declined` · `withdrawn` |
| `requested_by`, `requested_at`, `requested_via` | `requested_via` ∈ `web`, `cli`, `mcp`, `chat`. For an agent this records the human the run acts for, never the agent alone |
| `decision_id`, `decided_at` | set on `decided` |
| `closed_by`, `closed_at`, `close_note` | set on `declined`/`withdrawn`; the note is required |
| `escalated_at` | set once the overdue notice has gone to admins (§6.5) |

`decision_request_votes(request_id, user_id, created_at, via)`, with primary key
`(request_id, user_id)`.

### 6.2 Keyed on `question_key`

- `question_key` is the Open Knowledge Question key. In Python, `normalise_statement`
  (`src/repositories/improvement_proposals_pg.py`) computes it; in SQL,
  `memory_open_questions_pg._SIGNALS` computes the twin expression. The spec
  requires one Python function used everywhere, plus a test that it equals the
  SQL expression on a set of awkward subjects (allowed under test exception 3,
  non-obvious logic).
- Filing a question whose key already has an open request adds a vote and
  returns the existing request. This is how certification requests dedupe.
- SA2-15 will merge paraphrased keys within one Conversation Topic. Requests keep
  their raw key, and the merge mapping is applied when recurrence is read (§10),
  so a request never changes key under its owner's feet.

### 6.3 Sources

1. **Open Knowledge Question.** On the Improvement page's Questions tab, an admin
   or Decision Owner clicks "Request a decision". The request copies the
   question's subject and key, and its `origin_ref` points at the question. This
   is the main path. It replaces M6's interim "the Questions page is the
   decision request" (memory M6 plan, open question 2).
2. **A person** files one directly (web, CLI).
3. **An agent** files one through MCP `decision_request_file`. In web chat this
   goes through the chat approval preview, so the person confirms before anyone
   is notified (§16 J6). Rate-limited per user.
4. **Memory conflict.** A memory signal contradicts an active decision (§8, seam 3), or two teams' readings collide in a `resolve_conflict` proposal that a
   reviewer judges to be a policy question rather than a fact.
5. **Decision review.** A decision past `review_by`, or contradicted by new
   evidence, gets a request with `origin = decision_review` addressed to its
   owners. Deciding it means reaffirming or superseding.

No path raises a request without a person in the loop, except an agent's file
in a non-chat MCP client. There the human driving the client approves the tool
call itself. Raising requests automatically from Open Knowledge Questions above
a threshold is autonomy that has to be earned first (invariant 4; §16 J7).

### 6.4 Lifecycle and actions

```
file ──▶ open ──decide──▶ decided   (creates or links a Company Decision)
          │ ├─decline──▶ declined  (note: "no decision needed" / "not ours")
          │ ├─withdraw─▶ withdrawn (requester or admin)
          │ └─move─────▶ open, under another domain (owner of either domain, or admin)
          └─ vote (anyone who may see it; idempotent)
```

**Decide** runs in one transaction:

1. Insert the `company_decisions` row with `request_id`, `question_key` and
   `source_refs`, plus the request's `origin_ref`. Alternatively, link an
   existing active decision.
2. Close the request.
3. Upsert `memory_open_questions` for the key: status `decided`, `decision_id`,
   `decided_by`, and `considered_threads` = the key's current threads (§8, item
   1).
4. Enqueue the `decision_request_decided` job (§6.6).

After commit:

- notify the requester and voters (`decision_request_resolved`);
- write the audit entry.

### 6.5 Waiting and escalation

A request never expires, because the organization still lacks the decision.

- Once a day, the scheduler job `decision_reminders` sends admins one
  `decision_request_overdue` inbox item for each open request older than
  `company_decisions.request_escalate_after_days` (default 14). The event key is
  unique, so each request is notified once, and the job sets `escalated_at`.
- The same job sends the `decision_review_due` notices (§5.3).

### 6.6 Bridge to durable work items (agreed with the Work Loop coordinator)

The two are different records.

- A work item's question is run-scoped, addressed to one person, and its answer
  is evidence for one task; it expires.
- A Decision Request is organization-scoped and deduplicated; its answer is
  authority for everyone; it does not expire.

The bridge:

- When a run needs a policy answer, it files (or votes on) a Decision Request,
  and its work item waits on a `work_item_waits` row with
  `kind = 'decision_request'` and `ref_id = <decision_request_id>`. That table is
  owned by the Work Loop.
- Deciding a request enqueues the durable worker job `decision_request_decided`
  with payload `{decision_request_id, decision_id}`. The Work Loop's waiter
  matches on (`kind = 'decision_request'`, `ref_id`) and starts a new run with
  `decision_id` as its evidence reference. Re-authorization stays with the Work
  Loop.
- A work-item deadline expires only its own wait; the request stays open.
- The Work Loop marks this wait kind post-pilot: the CEO-brief pilot uses
  person-addressed questions only. This spec emits the job from stage D3
  onwards, whether or not anything consumes it yet.

## 7. Authority: who may decide, and how agents tell a decision from memory

### 7.1 Who may record (invariant 1)

Recording, superseding, retiring, reaffirming, deciding or declining requires
all of the following:

- **A person credential** (`require_person_credential`). Agent PATs, agent
  sessions, service principals and co-sessions are refused with
  `403 person_credential_required`. The improvement agent, schedules and the
  loop can never record a decision, so the loop never grants itself authority.
- **Decision rights** on the decision's or request's domain: membership in a
  group holding a `decision_domain` grant on it, or being an admin. A
  domain-less (organization-wide) decision is admin only. Moving or superseding
  across domains needs rights on both.
- A curator grant (`memory_domain_curation`) is **not** decision rights (§16 J2).
  Curating what the organization knows is not the same as deciding what it
  does.

### 7.2 How agents tell a Company Decision apart from a Memory Item

Each of the following enforces the distinction independently:

1. **Separate store, separate writer.** No memory proposal, policy or agent can
   create or change a decision. The improvement pipeline cannot reach
   `company_decisions` at all; it reads decisions only (§8).
2. **Separate delivery, labelled as binding.** Decisions arrive in their own rules
   file, `km_decisions.md`, under a fixed preamble (§9.1). In `knowledge_search`
   they come back as a distinct result type, `decision`, carrying the decision
   id, who decided, when, and the status.
3. **Precedence stated once, in behavior.** The standing instructions gain one
   rule: a Company Decision outranks memory items and documents; cite it by id;
   when they disagree, follow the decision and say so; when a question needs a
   decision that doesn't exist, say so and offer to file a Decision Request.
   This is a Behavior-class change, so a person always approves it (Blueprint
   §04), and it ships as its own PR in stage D2.
4. **Memory never restates a decision.** Answering a question by a decision
   writes no memory signal (§8, seam 2). This avoids two copies of one authority
   drifting apart.

### 7.3 Routing (`DecisionRouter`)

`src/company_decisions/routing.py` exposes one function,
`owners_for(domain_id) -> RoutingResult(user_ids, source, unowned)`. v1 resolves
it from:

1. `decision_domain` grants on the domain, expanded to group members, live on
   every call;
2. if there are none, or there is no domain: admins, with `unowned = true`. The
   log and request list show "No Decision Owner for this domain", and admins see
   the unowned count on the Health tab (§16 J4).

Later sources plug in behind the same function, each a separate change:

- ownership edges in the shared ontology;
- the accountable person in an agent job description;
- `metric_owners` for requests filed against a metric.

Routing is computed when it is needed, never stored: changing a grant reroutes
open requests immediately. Notification goes to the owners resolved when the
request is filed or moved (`decision_request_routed`, a "needs you" kind).
Owners see every open request in their domains whether or not they were
notified.

## 8. Relation to the memory pipeline (agreed with the Memory Coordinator, 2026-10-14)

The memory pipeline is the Memory Coordinator's. These five seams were agreed
with them. Seams 3 and 5 are technically agreed but wait on Jordan for timing
and the authority model (§16 J10, J11).

1. **`memory_open_questions` stays the one home of question state** (agreed).
   - It gains a third status, `decided` (`QUESTION_DECIDED` in
     `QUESTION_DECISIONS`), and a nullable `decision_id` FK to
     `company_decisions`. `answered` keeps its meaning: an answer written as a
     signal (`answer_signal_id`).
   - Deciding snapshots `considered_threads` as answer and dismiss do.
     `reopened` and the `include_decided` filter key on a non-null status plus
     `considered_threads`, so "asked again after it was decided" comes for free.
   - A request in flight writes nothing there: its workflow lives in
     `decision_requests`, which points at the key.
   - **Known trap.** The question *listing* is derived from signals at the
     current prompt version (`_SIGNALS` filters `prompt_version = :pv`). After a
     re-extraction (SA2-7), a decided question can drop out of the list until
     new signals arrive, although its row and its decision survive, because the
     key carries no version. D3 coordinates with SA2-6
     ([#4404](https://github.com/keboola/agnes-the-ai-analyst/pull/4404)) so
     decided questions stay visible across versions, and D5 removes the
     dependency.
2. **A decided question writes no memory signal or proposal** (agreed), unlike
   "answer", which does. A decision is authority and an item is evidence; there
   is never a copy of one in the other. The decision is delivered through §9,
   with its own usage attribution (`company_decision_usage`, §9.3, the
   equivalent of `memory_item_usage`). The "never asked twice" measure (§10)
   counts on it.
3. **The improvement agent reads active decisions** (technically agreed; the
   memory track's slice; timing is Jordan's, J11).
   - Decisions are read-only retrieval candidates. A signal that agrees with one
     leads to `no_change`.
   - A signal that contradicts one never becomes an `update` or
     `resolve_conflict` against it. It gets a new decision action in
     `improvement_decision.py` that files a `decision_review` request to the
     decision's owners, with the signal as evidence.
   - A proposal whose statement restates an active decision is held with a
     finding.
   - The memory work is focused on proving phase 1 on the dev instance, and the
     Memory Coordinator would not start this before that pilot shows results.
4. **Contradicted memory items** (agreed).
   - At record time the decider may list memory items the decision contradicts.
   - The service files ordinary `retire` proposals into memory review, with the
     decision id as evidence.
   - The curator of the *item's* domain approves them, not the decider, so a
     decision never silently removes knowledge.
5. **Scope key** (technically agreed; the authority model is Jordan's, J10).
   - Decision scope is the memory domain, with a new `decision_domain` grant
     separate from `memory_domain_curation`. Who receives and who decides then
     sit on one axis, since memory domains already scope delivery through group
     grants.
   - On the dev pilot a single organization-wide domain is shared with everyone,
     so decision scope starts out effectively organization-wide.

## 9. Delivery to agents

### 9.1 Rules file

- **Endpoint.** `GET /api/decisions/bundle` returns the active decisions the
  caller receives. Audience follows memory's domain rule: a decision in a domain
  reaches the groups that domain is shared with (`memory_domain` grant) and
  admins; a domain-less decision reaches everyone.
- **One writer.** `src/memory_rules.py`, today the only writer of `km_*.md`
  files, also writes `.claude/rules/km_decisions.md` from that endpoint and
  prunes it when it is empty. The file therefore reaches every place memory
  rules reach, with no new delivery path:
  - analyst laptops through `agnes pull`;
  - the chat sandbox through workspace convergence;
  - the Kai engine through the workspace tarball.
  Co-drive sessions get `knowledge_search` only, as they do for memory.
- **Fixed preamble.** "These are decisions your organization has made. They are
  binding. Follow them, cite the decision id when you rely on one, and do not
  let memory notes or documents override them. When something contradicts a
  decision, follow the decision and point out the conflict."
- **Each decision is rendered as:** title, statement, decided by and when, the
  domain, the id, and "review overdue" when applicable. Rationale is left out to
  save budget; it is available through `decision_get`.
- **Budget.** `company_decisions.bundle_token_budget` defaults to 4,000. It is
  allocated inside the rules allocator, which memory phase 2 (M12) will unify;
  when M12 lands this key becomes the decisions share of that allocator.
  - When the budget is exceeded, the most recently decided and most-retrieved
    decisions render in full, and the rest render as one line each (title plus
    id) under "More decisions: fetch with decision_get".
  - The response reports the truncation, and the Health tab shows it.
  - Nothing is ever silently dropped.

### 9.2 Search and tools

- `knowledge_search` gains a `decision` leg: lexical over title and statement,
  with the same audience filter as the bundle. Results are typed `decision`.
  A decision hit ranks above a `knowledge` hit of equal score, so authority
  wins ties.
- Two read-only MCP tools: `decisions_list` (filters: domain, status, `q`) and
  `decision_get` (one decision, with its rationale, sources and supersession
  chain).

### 9.3 Usage

`company_decision_usage(decision_id, user_id, kind ∈ delivered|retrieved, at)`
mirrors `memory_item_usage`. It is what lets §10 tell "the agent had the decision
and still couldn't answer" apart from "the decision never reached that person".

## 10. "Recorded once, never asked twice"

The measurement consumes session analysis and builds no detector of its own.

- **Asked again.** For a decision with a `question_key`: the `knowledge_missing`
  conversations on that key that are not in the decision's `considered_threads`
  and are newer than `decided_at`. In stage D4 this is exactly the existing
  `reopened` computation in `memory_open_questions_pg`, read per key.
  - Before SA2-15 it sees only the current signals prompt version.
  - SA2-6's carry-over keeps consumed signals consumed across a version change.
- **After SA2-15** (stage D5), the same number comes from SA2-15's per-key read
  API, which adds:
  - history across prompt versions;
  - paraphrased keys merged within a Conversation Topic;
  - same-Topic recurrence of questions never flagged `knowledge_missing`.
  That last one is reported separately as **asked again, answered**: the
  question recurred and the agent answered it, which is expected and not a
  failure.
- **Asked-twice rate** (the instance KPI): decided questions with at least one
  asked-again conversation within 30 days of the decision, divided by decided
  questions at least 30 days old. The target is 0. It is shown on the Decision
  Log and on the Improvement page's Health tab.
- **Diagnosis** per asked-again conversation, from §9.3 usage:
  - *Delivered and still missing*: the agent had the decision and did not use
    it. This is a behavior or procedure failure, and becomes a loop signal for
    that class.
  - *Not delivered*: an audience or domain gap. This is surfaced to the owner.
  - *Different question*: the owner marks it, and that files a new request.
- **Request flow health:** median time from filing to decision, open requests by
  age, the unowned count, and declined requests by reason.

## 11. RBAC

| action | gate |
|---|---|
| read the log / a decision | authenticated; filtered to decisions the caller receives (§9.1); owners and admins also see every decision in their domains, including superseded and retired |
| record · edit · supersede · retire · reaffirm | `require_person_credential`, then decision rights on the domain (both domains for supersede/move) in the service, as `src/corporate_memory/curation.py` does for curators; domain-less: `require_admin` |
| file a request · vote | authenticated (people and agents); rate-limited; votes need visibility of the request |
| see a request | the requester and voters; owners of its domain; admins |
| decide · decline · move a request | as for record |
| withdraw a request | requester (person credential) or admin |
| grant decision rights | admin, through `/admin/access` grants (`decision_domain`) |
| recurrence report | owners for their domains; admins for all |

New `ResourceType.DECISION_DOMAIN` (`decision_domain`, family KNOWLEDGE,
`resource_id` = memory domain id). It gets a `ResourceTypeSpec` and
`list_blocks` projection in `app/resource_types.py` and needs no migration.
Route-level gates use `require_resource_access(ResourceType.DECISION_DOMAIN,
"{domain_id}")` only where the domain is in the path. Routes keyed by a decision
or request id resolve its domain and check in the service, since the domain is
not in the path.

## 12. Surfaces

### 12.1 REST

| method | path | who |
|---|---|---|
| GET | `/api/decisions` (`domain_id`, `status`, `q`, `limit`) | reader |
| GET | `/api/decisions/{id}` | reader |
| POST | `/api/decisions` | owner |
| PATCH | `/api/decisions/{id}` (title, rationale, review_by) | owner |
| POST | `/api/decisions/{id}/supersession` | owner of both domains |
| POST | `/api/decisions/{id}/retirement` | owner |
| POST | `/api/decisions/{id}/reaffirmation` | owner |
| GET | `/api/decisions/bundle` | authenticated |
| GET | `/api/decisions/recurrence` | owner, admin |
| GET | `/api/decision-requests` (`status`, `domain_id`, `scope=mine\|routed\|all`) | scoped (§11) |
| POST | `/api/decision-requests` (accepts `open_question_id`) | authenticated |
| GET | `/api/decision-requests/{id}` | scoped |
| POST | `/api/decision-requests/{id}/votes` | authenticated |
| PATCH | `/api/decision-requests/{id}` (context, readings; domain = move) | requester for text while open; owner/admin to move |
| POST | `/api/decision-requests/{id}/decision` | owner |
| POST | `/api/decision-requests/{id}/declination` | owner |
| POST | `/api/decision-requests/{id}/withdrawal` | requester, admin |

All of these are PG-only. On the frozen DuckDB backend they return the typed
`501 requires_postgres_backend`, and while the switch is off they return the
same "feature off" answer as `corporate_memory_v2`. Every route declares its
audit posture in `src/audit_posture.py`.

**Audit actions** (registered in `src/audit_events.py`, written via `log_safe`):

- `decision.record`, `decision.update`, `decision.supersede`, `decision.retire`,
  `decision.reaffirm`;
- `decision_request.file`, `decision_request.vote`, `decision_request.update`,
  `decision_request.decide`, `decision_request.decline`,
  `decision_request.withdraw`.

### 12.2 CLI

- `agnes decision list|show|record|edit|supersede|retire|reaffirm|recurrence`
- `agnes decision-request list|show|file|vote|decide|decline|move|withdraw`

These follow the command-UX standard: a positional search term on `list`,
`--limit`, `--json`, and "not found" errors that hint the next step.

### 12.3 MCP

- **Read:** `decisions_list`, `decision_get`, `decision_requests_list` (the
  caller's own requests and those routed to them), plus the new `decision` type
  in `knowledge_search`.
- **Write:** `decision_request_file`. When called again with the same key it
  becomes a vote. It has a chat approval preview in `app/chat/approval_actions.py`.
- **Exempt, with no MCP tool:** record, edit, supersede, retire, reaffirm,
  decide, decline, move and withdraw. These go in `_EXEMPT` in
  `tests/test_documentation_api_triple_surface.py` with the reason "person
  credential only: an agent never records or decides a Company Decision
  (invariant 1)". This mirrors memory curation's exemption.

### 12.4 Web

- **Pages.** A React route `/decisions` (`web/pages/decisions.json`, `"spa": true,
  "legacy": false`), built from the pattern archetypes:
  - an `IndexPage` with two views: **Log** (filters: domain, status, `q`) and
    **Requests** (mine, routed to me, all for admins);
  - `DetailPage`s for a decision (statement, rationale, sources, supersession
    chain, usage, asked-again) and for a request;
  - a `FormPage` to record or decide.
- **Navigation.** A rail entry behind the switch.
- **Improvement page.** The Questions tab gains "Request a decision" on each
  question. A question shows "Decided: <title>" with a link once it is decided.
- **Notifications** (`app/notifications.py` `_REASONS`):
  - `decision_request_routed`: "needs you", for owners;
  - `decision_request_resolved`: for the requester and voters;
  - `decision_request_overdue`: "needs you", for admins;
  - `decision_review_due`: "needs you", for owners.

### 12.5 Docs that change with the code

- `app/user_docs/company-decisions.md`, which `requires:` the switch;
- `docs/api-reference.md`;
- the C4 model: new component `apiDecisions`, a worker job `decision_reminders`,
  and the relations to `apiKnowledgeSearch`, `memory_rules` and the inbox; then
  run `scripts/c4.py generate`;
- `docs/corporate-memory-v2.md`, the open-questions section;
- `GLOSSARY.md`, where "not built yet" is removed as each term ships.

## 13. Configuration, parity, backend

- **Switch.** `company_decisions` in `app/switches.py`, with config keys
  `("company_decisions", "enabled")`, default off.
- **Settings.** These keys are declared in `/admin/server-config`
  (`_KNOWN_FIELDS`); the section is classified in `_SECTION_BASELINE_EFFECT`.
  Each is read on every call with `get_value`:
  - `company_decisions.request_escalate_after_days` (int, 14);
  - `company_decisions.bundle_token_budget` (int, 4000);
  - `company_decisions.request_file_per_minute` (int, 6).
- **No new secrets.** No environment variable, Terraform or Secret Manager
  entry.
- **On-prem parity.** The same code path everywhere: Postgres, the existing
  worker and scheduler, the inbox, and `memory_rules`. There is no cloud-provider
  dependency and no new outbound destination, so nothing is added to on-prem
  Appendix A or B.
- **PG-only** under the A3 ratchet. There is no DuckDB sibling, and every
  repository is registered PG-only.

## 14. Verification and tests

Following the repo rule: each stage is verified by running it, with basic
coverage for the new feature (its main use case, one refusal, one boundary).
Beyond that, only the named exceptions apply:

- **Security (exception 2).**
  - An agent PAT and an agent session are refused on record and decide.
  - A curator without decision rights is refused.
  - A supersede across domains without rights on both is refused.
  - A reader outside a domain's audience never sees its decisions in the log,
    the bundle or `knowledge_search`.
- **Non-obvious logic (exception 3).**
  - Python `question_key` equals the SQL key.
  - Supersession is atomic, with cycle refusal and a single successor.
  - The bundle stays within budget and never drops a decision silently.
- **Bug replays** as they are found.

`test_documentation_api_triple_surface` and the `docs/api-reference.md`
inventory run by hand for each surface stage, because the lanes deselect them.

## 15. Alternatives considered

- **A. Generalize `artifact_decisions`** (nullable `artifact_id` plus a scope).
  Rejected:
  - its cascade-delete, artifact-level permissions, comment-thread provenance
    and accepted/rejected/deferred outcome all model a document review, not
    organizational authority;
  - widening a live table mixes two RBAC models in one repository.
  
  Later, an Artifact Decision can be *promoted*: an owner records a Company
  Decision with a `source_refs` entry of type `artifact_decision`.
- **B. Decisions as Memory Items with `kind = decision`.** Rejected: it puts
  authority inside the pipeline that invariant 1 says must never produce
  authority. Auto-approval policy, the improvement agent's update and
  conflict-resolution actions, and the memory token budget would all apply to
  decisions by default, and each would need an exception.
- **C. A separate log and request table (chosen).** Decision state for a question
  stays in `memory_open_questions`, so recurrence has one home, and the
  improvement pipeline only reads decisions.

## 16. Open decisions for Jordan

Each has a default; the spec is written against the defaults.

| # | Question | Default (recommended) | Alternatives |
|---|---|---|---|
| J1 | Names | **Company Decision**, Decision Log, Decision Request, Decision Owner, Decision Rights; the glossary's artifact "Decision" becomes **Artifact Decision** | "Corporate Decision", to pair with Corporate Memory; "Organization Decision" |
| J2 | Who holds decision rights | A new `decision_domain` grant on memory domains, separate from curation | Reuse memory curators; admins only in v1 |
| J3 | Recording on someone else's behalf (the CEO decided, an admin records it) | Allowed: `decided_by` names the decider, `recorded_by` is the caller; both are shown and audited | The recorder must be the decider |
| J4 | Domain with no Decision Owner | Route to admins, flagged "unowned" | The request waits, flagged, with nobody notified |
| J5 | Review dates | Optional; reminders only; a decision never lapses on its own | Required review date; an overdue decision stops being delivered |
| J6 | Agents filing requests | Allowed, deduped on `question_key`, rate-limited, confirmed by the person in chat | People only |
| J7 | Raising requests from Open Knowledge Questions automatically | Off; a person escalates. Earned later (invariant 4) | Above a threshold of distinct users |
| J8 | Changing a decision | Only by superseding; title, rationale and review date are editable | Editable statement with immutable revisions, like memory items |
| J9 | Relation to artifact decisions | Separate tables; promotion later via `source_refs` | Generalize `artifact_decisions` |
| J10 | Does decision authority sit on memory domains? | Yes: Decision Rights is a grant on a Memory Domain, so who receives and who decides share one axis | A separate decision scope (e.g. per group or business unit), independent of memory domains |
| J11 | When the improvement agent learns about decisions (§8, seam 3; stage D6) | After the phase-1 memory pilot on the dev instance shows results | Build alongside D3 |

## 17. Staged build plan

Each stage is one PR (or a small stack) behind the `company_decisions` switch.
`→` marks a dependency.

| stage | what | depends on | done when |
|---|---|---|---|
| **D0** | This spec plus the glossary entries | — | Jordan approves §16 (§8 is agreed with the Memory Coordinator) |
| **D1** Decision Log | Alembic `company_decisions`; repository; `decision_domain` resource type; service (record, edit, supersede, retire, reaffirm); REST, CLI, MCP read tools; audit; switch and config keys; React `/decisions` log, detail and record form; user doc; C4 | D0 | An owner records "Travel policy: economy under 6 h" in Finance and supersedes it; a non-owner, a curator and an agent PAT are refused; a reader outside Finance's audience can't see it |
| **D2** Delivery | `/api/decisions/bundle`; `km_decisions.md` via `src/memory_rules.py` (pull, chat sandbox, Kai tarball); `decision` leg in `knowledge_search`; `company_decision_usage`; the behavior-instruction PR (person-approved) | D1 | A fresh chat answers the travel question citing `dec_…`; with a contradicting memory item delivered, the agent follows the decision and names the conflict |
| **D3** Decision Requests | `decision_requests` and votes; file, vote, decide, decline, move, withdraw; `DecisionRouter`; inbox kinds; MCP `decision_request_file` with chat preview; "Request a decision" on the Questions tab; the `memory_open_questions` extension (`decided`, `decision_id`), keeping decided questions listed across versions with SA2-6; retire proposals for contradicted items (§8, seam 4); the `decision_request_decided` worker job (§6.6) | D1 | An Open Knowledge Question becomes a request; the owner is notified and decides; the question shows "Decided"; asking the same question again adds a vote rather than a new request |
| **D4** Never asked twice, v1 | Asked-again per decision from `reopened`; asked-twice rate; time to decision; unowned count; usage-based diagnosis; Health tab and log | D2, D3 | A decided question re-asked in a new conversation shows as asked again, with its diagnosis |
| **D5** Never asked twice, v2 | Read recurrence from SA2-15's per-`question_key` API: cross-version history, Topic-merged keys, "asked again, answered" | D4, **SA2-15** (→ SA2-3) | The KPI survives a signals prompt-version change |
| **D6** Memory interplay | The improvement agent reads decisions; contradiction → `decision_review` request; restatement held. Retire proposals for contradicted items at record time ship in D3, not here | D2, D3; the memory track's slice, timed by Jordan (J11) | A signal contradicting an active decision yields a review request, never a memory change to the decision's subject |
| **D7** Reminders | `decision_reminders` scheduler job: overdue requests to admins, review-due decisions to owners | D3 | Each notice is sent once per request or decision |

D2 and D3 can run in parallel after D1; D6 can run in parallel with D4.

**Later, unplanned:**

- promotion from Artifact Decisions;
- ontology and job-description routing sources;
- suggesting a domain for a request with an LLM;
- raising requests automatically from Open Knowledge Questions once escalation
  precision is measured;
- wiring the Work Loop's `decision_request` wait kind (the Work Loop's
  post-pilot slice).
