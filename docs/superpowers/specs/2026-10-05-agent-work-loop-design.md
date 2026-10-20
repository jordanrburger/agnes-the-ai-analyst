# Agent work loop — job descriptions, records, work items, ask-and-wait, colleague tasks

| | |
|---|---|
| **Status** | Draft r4 — revised after a GPT-6 Astra review of r3; CRM destination recommended in §8.3 (Keboola CRM investigated); open engineering questions in §15 |
| **Date** | 2026-10-05 |
| **Product owner** | Petr Šimeček |
| **Validation use cases** | V1 CSM agent (product pilot, P0 acceptance) · V2 CEO morning brief (minimal smoke test) · V3 task coordinator (P1 acceptance) · V4 agent voice and phone number (P1 spike, telephony approved 2026-10-05) — §3 |
| **Builds on** | [`2026-09-09-agent-operations-surface-design.md`](2026-09-09-agent-operations-surface-design.md) (runs, attention, agent home), [`2026-09-23-autonomous-coding-agents-design.md`](2026-09-23-autonomous-coding-agents-design.md) (credentials, unattended approvals, triggers) |
| **Context** | Gap analysis "Agents as colleagues" (Agnes artifact), code validation at `main` @ `a80df0f74` |
| **Changes** | r2: CEO brief. r3: CSM pilot, typed records, confirmed CRM writes, colleague tasks, voice. r4: durable records separated from bounded work items; per-field confirmation and immutable record identity; observe/ask/act as an effect matrix; action intents with conditional writes; CRM mapping as an explicit decision; sponsor assignment envelopes and one contact budget across channels; voice parity demonstrated, not assumed; phase 1 starts with V1. |

## 0. The idea in one paragraph

Today an Agnes agent holds no work longer than one run: a scheduled run
starts from zero, an unattended question is discarded, a result reaches
nobody unless they open the app, and nothing says what the agent is
responsible for. This spec adds the work loop that turns a scheduled
chatbot into a colleague. A **job description** states what the agent owns
and checks that it can do it. **Records** hold durable business facts (a
customer use case, an exception, a task for a colleague) with per-field
evidence and confirmation. **Work items** are bounded units of execution
(today's review, one action) that survive crashes and waits. **Questions
and approvals** let an unattended agent ask the accountable person and
continue in a fresh run. **Adapters** send messages and write confirmed
values to business systems through durable action intents. **Colleague
tasks** let an agent coordinate people who act in the physical world.
Postgres owns all durable state; the sandbox is disposable; an answer is
evidence, never authorization.

## 1. Why — validated findings

From the code validation (`main` @ `a80df0f74`):

- **No unit of work outlives a run.** `agent_runs` is one row per execution
  (migration `0121`); unattended runs always use `mode="fresh"`
  (`app/worker/kinds.py:1226`); only `agent_memories` carries over
  (`app/chat/agent_profile.py:1131`).
- **Unattended questions are discarded.** `ChatManager._resolve_if_unattended`
  (`app/chat/manager.py:6651`) denies a `Surface.API` approval unless
  pre-approved; the model is told to put a question in its final answer
  (`app/chat/runner.py:1547`); `needs_input` / `expired` in
  `src/agent_runs.py:86-118` are never written.
- **An agent cannot reach a person.** Email and Slack/Telegram messages to
  Agnes users with a linked account exist (`src/artifacts/share_notify.py`,
  `app/artifacts/watch_delivery.py`) but only artifact sharing uses them;
  Slack gets a "continue on web" link without buttons
  (`services/slack_bot/sink.py:156`).
- **Writes into business systems have no record.** Mutating MCP passthrough
  tools work after admin `allow_mutating` and owner pre-approval, but no
  record links a write to its confirmation and nothing prevents a double
  write on retry.
- **Schedules have no delivery target; responsibility is not modelled**
  (`role` never reaches the prompt, `app/chat/agent_profile.py:873-937`);
  **owner deactivation does not stop schedules**
  (`app/api/agent_schedules.py:669`).
- **Agent creation and schedules require an interactive session**
  (`require_session_token`): they work from the `agnes` CLI after login,
  not from MCP tools or a PAT.

The operations-surface spec already chose the right shape for waiting —
record the question and reseed a fresh run instead of parking a sandbox.
This spec keeps that choice and moves the thing being reseeded from a *run*
to a *work item*.

## 2. Goals and non-goals

**Goals (P0)**

1. Records persist business facts with immutable identity, per-field
   evidence and confirmation, and their own lifecycle and business status,
   independent of any execution.
2. Work items persist bounded execution (a daily review, one action) across
   runs, restarts and waits, with explicit deadlines and terminal states.
3. A job description states responsibilities with typed requirements,
   registered record kinds, constraints, accountable human, backup,
   contacts, escalation destination, **mode** (observe / ask / act) and a
   delivery target; the platform computes eligibility.
4. An unattended agent asks the accountable colleague in Slack, waits
   without holding compute, and continues when answered or at the deadline.
5. Business-system writes go through a typed adapter: approval consumed
   into a durable action intent, conditional write, explicit outcome.
6. V1 passes §14; V2 runs as a minimal delivery-and-restart smoke test.

**Goals (P1, specified so P0 does not block them)**

7. Colleague tasks under a sponsor-authorized assignment envelope, with
   acceptance, evidence, verification and escalation (V3).
8. A voice channel with the agent's own phone number for enrolled
   colleagues, with demonstrated on-prem parity (V4).

**Non-goals**

- Contacting customers or other external parties (P2), outbound calls to
  suppliers (P2), WhatsApp (P2).
- Generic record-schema authoring in the UI (record kinds are registered in
  code for P0).
- Teams of agents, durable delegation (#1307), blackboard (#945), full
  agent service identity and ownership transfer (P1; interim rules §11.3).
- Payment cards (P2); browser use; a general freshness framework; an eval
  platform; a builder redesign.

## 3. Validation use cases

| Id | Use case | Role | Exercises | Phase |
|---|---|---|---|---|
| V1 | CSM agent for customer use cases | Product pilot, P0 acceptance | records with per-field confirmation, observation mode, questions to the accountable colleague, confirmed CRM writes, digest and Friday status | P0 phases 1–3 |
| V2 | CEO morning brief | Minimal smoke test | schedule, delivery with receipt, restart safety (traffic logic and the 07:30 fallback deferred) | alongside phase 1 |
| V3 | Task coordinator ("order a billboard") | P1 acceptance | assignment envelopes, colleague tasks, evidence, one reminder, escalation | P1 |
| V4 | Agent voice and phone number | P1 spike | authenticated calls with enrolled colleagues about existing work, on a customer PBX and a hosted provider | P1 |

### 3.1 V1 — CSM agent (product pilot)

**Problem.** The Customer Success team keeps a per-customer plan (about 160
customers, one row each). Use cases are free text; stakeholders are counts
per department, not linked to use cases or people; owners are split across
CSM, AE, technical owner and sponsor; status is account-level; quarterly
check-ins record that calls happened, not whether use cases moved; the plan
is detached from the CRM. The team tracks activity, not progress per use
case, so the Friday status lacks substance.

**Job description (accountable: head of CS).** Every working day review the
plan for the selected customers per use case. For each keep the goal,
accountable person, required stakeholder roles, linked people, next
milestone and evidence. Compare them with CRM activity. Ask the accountable
colleague only about a material gap or change, at most three questions per
person per day, bundled into one message. Write approved values to the
agreed CRM destination. Each morning send the head of CS a digest and on
Friday a status built from the same record revisions. Never contact
customers.

**Responsibilities**

| Id | Responsibility | Typed requirements | Criticality |
|---|---|---|---|
| R1 | Turn the plan into `customer_use_case` records; owners confirm fields; unconfirmed records appear only in the review inbox. | `read` plan sheet + CRM accounts (pilot customers); `contact` = record owners | critical |
| R2 | Stakeholder coverage per use case; per field: observed / inferred / confirmed; keep unknown as unknown. | `read` CRM contacts and activities; `query` product usage (optional); email and calendar staged behind demonstrated need | critical (usage non-critical) |
| R3 | Ask the accountable colleague about material gaps; write approved values to CRM in act mode. | `contact` = CSM, AE, technical owner of the customer; `write` = the mapped CRM destination (§8.3) | critical |
| R4 | Morning digest and Friday status as reproducible views of a frozen set of record revisions, disclosing confirmation coverage. | `deliver` = head of CS (Slack DM) | critical |

**Record kind `customer_use_case`** (registered in code for P0): goal,
accountable person, required roles (business owner, technical owner,
sponsor, champion), linked people per role, next milestone and date,
business status (`on_track` / `at_risk` / `unengaged` / `unknown`). Every
field carries its own evidence type (`observed` / `inferred` /
`confirmed`), source and verification time.

**Pilot scope.** Phase 1: a few representative customers (including messy
ones). Phase 2: 10–15 customers, 2 CSMs. One plan, one CRM, Slack. Modes
advance per §7.3 only after the previous stage's gates (§14.1) pass.

### 3.2 V2 — CEO morning brief (minimal smoke test)

A scheduled daily brief delivered to the CEO's Slack DM from a small set of
sources, carrying unresolved **exception** records across days and never
re-asking an open question. In P0 it only proves scheduling, delivery with
a receipt and restart safety on the shared infrastructure. The traffic
comparison logic and the 07:30 fallback publisher are deferred; they enter
the critical path only if they reuse V1 work without delaying it.

### 3.3 V3 — Task coordinator (P1)

A sponsor assigns "secure a billboard for the October campaign" with a
deadline and an **assignment envelope** naming eligible helpers, task
categories and limits. The agent plans steps, does research and drafts
itself, and creates colleague tasks only within the envelope ("visit the
site on Thursday and photograph the board"; "get a quote"). Helpers accept,
decline or propose a date; one reminder after the agreed checkpoint; then a
factual escalation to the sponsor; evidence ingested; the designated
reviewer verifies; the sponsor accepts a decision-ready package. The
smallest demonstration is Slack only, with one missed deadline, one
reminder, one escalation, a restart and sponsor acceptance; it proves
coordination, not an installed billboard. Orders and payments follow §11.5.

### 3.4 V4 — Agent voice and phone number (P1 spike)

Telephony approved by the product owner on 2026-10-05. The agent has its
own phone number. An enrolled colleague can call it about an existing work
item, and the agent can call an enrolled colleague as one use of the shared
contact budget (§9.2). The agent introduces itself as AI; the caller is
authenticated before any item is disclosed (including outbound calls and
voicemail); consequential changes are confirmed in Slack or the web; no
audio is recorded by default. Parity requirements are in §10 and §12.

## 4. Concepts

These terms go into `GLOSSARY.md` in the implementing PR (via the
`agnes-domain-language` skill). "Mandate" is not used; it is already the
wallet's **Spending Mandate**.

| Term | Meaning |
|---|---|
| **Job description** | What an agent is responsible for: responsibilities, record kinds, constraints, accountable human and backup, contacts, escalation destination, mode, delivery target. Versioned. Never grants rights. |
| **Responsibility** | One part of a job description with outcome, scope, cadence, evidence rule, escalation and typed requirements. |
| **Requirement** | A typed, machine-checkable need (`read`, `query`, `contact`, `write`, `deliver`, `freshness`, `voice`) with a criticality. |
| **Mode** | `observe`, `ask`, `act` — the effect matrix in §7.3. |
| **Eligibility** | `ready` / `degraded` / `blocked` for the responsibilities a work item needs, with reasons; an authorization concept, not a work state. |
| **Record** | A durable business fact of a registered kind with immutable id, lifecycle (`active` / `archived`), business status where the kind has one, and per-field evidence and confirmation. |
| **Work item** | A bounded unit of execution (a review occurrence, an action, a question round) with an execution state (§5.3). |
| **Run** | One execution (`agent_runs` row). A work item has many. |
| **Question** | A request for missing information to an eligible person; its answer is evidence. |
| **Approval** | Authorization of one canonical action, consumed once into an action intent. |
| **Action intent** | The durable record of one external effect, from approval to outcome (`applied` / `already_satisfied` / `conflict` / `unknown` / `failed`). |
| **Colleague task** | A request for a person to perform a step, with its own lifecycle (§9.1) (CZ: *Úkol pro kolegu*). |
| **Assignment envelope** | The sponsor's authorization of which helpers, task categories and limits an agent may use. |
| **Sponsor** | The person who assigned the work and accepts the result; the default escalation destination. |

## 5. Part A — Records and work items

### 5.1 Records

`agent_records` (Postgres only — A3):

| Field | Notes |
|---|---|
| `id` | immutable, never derived from wording |
| `agent_id`, `kind` | kind registered in code for P0 |
| `owner_user_id` | accountable human for the record |
| `lifecycle` | `active` / `archived` (archived records keep a tombstone, so they are not resurrected) |
| `business_status` | where the kind has one |
| `fields_json`, `revision` | current confirmed values; every field with `{value, evidence_type, source_ref, verified_at, confirmed_by, confirmed_revision}` |
| `job_description_version` | the version under which the record was created |

`agent_record_sources` maps a record to its external sources (plan row,
CRM object id, source-text hash) and survives rewording; re-extraction
matches on these mappings, not on generated slugs.

`agent_record_proposals` holds a proposed diff against a specific record
revision (from extraction, an agent run or an answer). A proposal never
overwrites a confirmed value; it is accepted or rejected per field by the
owner, and acceptance is bound to the exact field set and revision. Merge
and split of records are reviewed proposals too.

### 5.2 Work items

`agent_work_items` (Postgres only):

| Field | Notes |
|---|---|
| `id`, `agent_id`, `kind`, `parent_id` | kinds: `review` (a scheduled occurrence over a scope), `action` (one action intent's execution), `question_round`, `colleague_task_run`, `brief` |
| `owner_user_id`, `sponsor_user_id`, `requested_by_user_id` | |
| `scope_json` | for a review: the frozen list of records and their revisions at claim time |
| `origin`, `origin_ref`, `idempotency_key` | §5.4 |
| `job_description_version`, `responsibility_ids` | pinned at creation |
| `status`, `status_reason`, `revision` | §5.3 |
| `cursor_json` | per-record progress and outcomes for resumable reviews |
| `cutoff_at`, `publish_by`, `expires_at` | distinct times, as the kind requires |
| `state_json` | checkpoint written only through `work_item_update` |
| `budget_reserved_json`, `spent_json` | budgets are charged to work items, never to long-lived records |
| `lease_owner`, `lease_token`, `lease_expires_at` | §5.5 |

`agent_work_item_links` (`item_id`, `depends_on_id`, `kind`) and
`agent_work_item_records` (`item_id`, `record_id`, `record_revision`)
connect work to records. `agent_runs` gains `work_item_id`.

### 5.3 Execution states (work items only)

States `open`, `running`, `waiting`, `retry_wait`, `done`, `failed`,
`expired`, `cancelled`; closed = `done`, `failed`, `expired`, `cancelled`.
`waiting` always has a named reason (`question`, `approval`, `dependency`,
`colleague_task`, `timer`), so "awaiting an answer" is never confused with
"nothing to do".

| From | To | Who | Condition |
|---|---|---|---|
| `open` | `running` | controller | eligible, agent slot acquired |
| `running` | `done` | controller | checkpoint complete; required deliveries enqueued |
| `running` | `waiting` | controller | a named wait reason exists |
| `running` | `retry_wait` / `failed` | controller | failure with / without retry budget |
| `waiting` | `open` | controller | a pending wake-up |
| `retry_wait` | `open` | controller | backoff elapsed |
| any non-closed | `cancelled` | owner, sponsor, backup, admin | — |
| any non-closed | `expired` | controller | authoritative time ≥ `expires_at` |
| lease lost while `running` | `open` | recovery sweep | stale token invalidated |

Expiring a work item never changes a record's lifecycle or business status.
Only the controller moves states; the agent writes checkpoints and record
proposals and requests "complete / wait / fail" through `work_item_update`.

### 5.4 Creation and idempotency

| Origin | Key |
|---|---|
| Schedule occurrence | `schedule:<schedule_id>:<occurrence_id>` (scheduled instant in UTC from the schedule's timezone rule; catch-up creates at most the latest missed occurrence) |
| Extraction | `extract:<source_id>:<source_row_ref>:<source_hash>` produces a proposal, not a record |
| Agent-created child | `child:<parent_id>:<operation_key>` |
| Person (web, CLI, REST) | client request id; due date required |
| Question / colleague task / action | `ask:` / `task:` / `act:` + `<item_id>:<operation_key>` |

### 5.5 Claims, leases and fencing

1. **One authorized execution per agent**: claiming a work item and the
   agent's execution slot happen in one transaction against a
   database-enforced uniqueness rule; waiting items do not hold the slot.
2. **Fencing**: checkpoint writes, record proposals, broker calls and
   action intents carry the claim token; stale tokens are rejected, and the
   sandbox is torn down before a replacement is authorized.
3. **Heartbeat and takeover**, lease length fixed at claim time; a recovery
   sweep returns expired leases to `open`.
4. **Revisions**: `work_item_update` commits only on the expected work-item
   revision; record proposals cite the record revision they were based on.
5. **Re-authorization** at claim, resume and before each action intent.
6. Interactive chat does not take the slot and cannot write item state.

### 5.6 Portfolio reviews (V1)

P0 uses one `review` work item per occurrence over a frozen scope (records
and revisions at claim time). Each target record is authorized
individually; writes require the review's lease token plus the record's
expected revision; a revision conflict (for example a human edit) becomes a
reviewable exception instead of an overwrite. Per-record outcomes and a
cursor make the review resumable after a crash. The digest and Friday
status are published against the explicit set of record revisions they
used, so they are reproducible.

### 5.7 Wake-ups, context pack and budgets

- Answers, accepted or submitted colleague tasks, closed dependencies,
  timers and deadlines create wake-up records in the same transaction that
  stores them; a run in progress does not consume them; multiple wake-ups
  coalesce; database sweeps recover lost queue hints.
- A run starts fresh with a **context pack**: the work item, its scope,
  record fields with evidence, pinned responsibilities and constraints,
  answered questions and submitted evidence (marked untrusted), remaining
  budget. **Authorization precedes context assembly**: every carried piece,
  including earlier summaries and checkpoints, is re-checked against
  current grants before it enters the sandbox.
- Budgets are reserved before a run and settled after; children draw from
  the parent; waiting refunds a retry attempt, never spend.

## 6. Part B — Questions and approvals

### 6.1 Records

`agent_work_questions` (Postgres only): `id`, `work_item_id`, `record_id`,
`kind` (`question` / `approval`), `template_id`, `addressee_user_id`,
`params_json`, `action_json` (approvals: adapter operation, destination
object, field, proposed value, expected prior value or version), `status`
(`scheduled` / `pending` / `answered` / `approved` / `denied` / `expired`
/ `withdrawn` / `consumed`), `answer_json`, `answered_by`, `answered_at`,
`send_after`, `deadline_at`, `delivery_id`, `policy_revision`.

### 6.2 Asking

- The agent calls `work_item_ask(template, addressee, params,
  operation_key)`; on an item-driven unattended run
  `_resolve_if_unattended` persists a model question the same way instead
  of discarding it.
- **Templates** live in the job description and are purpose-specific (V1:
  "confirm the business owner for <use case>", "did <role> accept
  <milestone>?", "approve <destination>.<field> = <value>"). Questions
  carry parameters, not free prose.
- **Addressee eligibility** is evaluated now and again when the answer is
  accepted: listed contact for the template, active, within the pilot
  scope, allowed to see the parameters (a CSM sees questions about their
  customers only).
- **Rules, enforced separately**: dedupe (never re-send an open identical
  question; never re-ask a question already answered for the same record
  revision); rate (at most three per person per day per agent, bundled into
  one message, shared across channels — `agents.work.questions_per_person_per_day`);
  hours (contact working hours, timezone, instance holidays; if no window
  exists before the deadline, it is scheduled or recorded as a gap); count
  (at most three open per work item).
- Delivery goes through the messaging adapter (§8.1) as a Slack DM with
  Block Kit buttons or a reply field (`services/slack_bot/blocks.py`); the
  button value carries only an opaque id; unfurls and broad mentions off.

### 6.3 Answering

1. Authenticate Slack first (signing secret over the raw body, reject stale
   timestamps), then map workspace + Slack user id to the linked Agnes
   identity. REST, CLI and web answers use the normal identity.
2. In one transaction: re-check the responder's eligibility; status
   `pending`; authoritative time < `deadline_at`; store the answer as
   evidence (and, where applicable, a record proposal); record a wake-up.
   Duplicates change nothing; others get an ephemeral notice.
3. A late answer is stored as evidence and reported; it does not reopen a
   published result.

### 6.4 Approvals become action intents

An approval binds the adapter operation, destination object, field,
proposed value, the **expected prior value or version**, the record
revision, the authorized approver and an expiry. When the controller
executes it, it **atomically consumes the approval into one durable action
intent** with a stable action id (§8.2). An approval granted in `ask` mode
is not executable; after promotion to `act`, a fresh approval is requested.
Any gated action without a matching, unconsumed approval fails closed: the
work item records the need and waits or gaps.

### 6.5 Relation to the operations-surface spec

Its wave 3 (persist the discarded question, answer-and-reseed) is folded
into this part with the reseed target being the work item. Runs keep their
historical status; the agent home shows current work and records
separately.

## 7. Part C — Job description

### 7.1 Content

Responsibilities with typed requirements and criticality; references to
registered record kinds; question templates; constraints (prose plus typed
exclusions such as excluded sources and "no customer contact"); accountable
human, backup, contacts (templates, working hours, timezone), approvers,
escalation destination and policy; mode; delivery and failure targets;
per-item default limits; for V3, the sponsor's assignment envelopes.

### 7.2 Storage and versions

Schema-validated, versioned JSON with relational references for identities
and registered resources; each version immutable; work items pin the
version they were created under. **Historical specification is not current
permission**: recipient eligibility, grants, mode restrictions and admin
rules are evaluated now. Editing never grants rights, credentials,
schedules or recipients.

### 7.3 Mode — the effect matrix

| Effect | observe | ask | act |
|---|---|---|---|
| Read sources, create proposals, internal review inbox | yes | yes | yes |
| Deliver the digest and Friday status to the accountable human | yes | yes | yes |
| Ask record owners to confirm extracted fields | yes | yes | yes |
| Send clarification questions to contacts | no | yes | yes |
| Show proposed CRM values in the digest | yes | yes | yes |
| Execute approved CRM writes | no | no | yes |

Mode changes are explicit, audited actions by the accountable human.
**Promotion never authorizes a backlog**: queued proposals and approvals
from a lower mode require fresh approval. **Downgrades apply immediately**
to dispatch: unsent questions and unexecuted intents are held. An audited
adoption operation moves active work to a new job-description version and
reconciles pending questions and intents.

### 7.4 Eligibility

For each typed requirement of the work item's responsibilities the
resolver checks current grants, credential binding, connector health and a
cached read-only probe (read one pilot customer; read the plan sheet
header; check write scope on the mapped CRM destination). Results carry
reasons and observation times and distinguish *authorization failure*,
*probe failure* and *stale data*. `degraded` runs and states the gap;
`blocked` is not claimable and notifies the owner once. Unmapped prose
requirements are visible but never block. The builder model proposes typed
requirements; the owner accepts them; only the resolver evaluates them.

### 7.5 Roles

| Role | May |
|---|---|
| Owner (accountable) | edit job description, change mode, pause, cancel, answer, approve, take over manually |
| Backup | pause, cancel work items, read work |
| Sponsor | assign work within the job description and assignment envelopes, accept results, receive escalations |
| Contact | answer questions addressed to them; accept or decline colleague tasks |
| Reviewer | verify submitted colleague-task evidence |
| Requester | create work within responsibilities opened to requests; see their own items |
| Admin | everything; deny rules |

Requester and sponsor scope is preserved through all descendants and
agent-created actions: work runs with the intersection of the agent's scope
and the originating person's grants.

## 8. Part D — Adapters and action intents

### 8.1 Messaging adapter

The only path for agent-originated messages: purpose-specific templates
(question, approval, delivery, notice, colleague task, escalation),
recipients resolved from current policy, content and audience authorized
together, unfurls off, no broad mentions, an action intent per message.
Existing DM helpers are routed through it; other paths to Slack (MCP tools,
HTTP from the sandbox) are not available to item-driven runs.

### 8.2 Business-system adapter and action intents

- **All business mutations are adapter-only.** Raw mutating MCP tools are
  not reachable from item-driven runs; credentials stay outside the
  sandbox (agent credential vault, broker).
- An adapter exposes a small set of typed operations per destination.
- Execution: the approval is consumed into an action intent (§6.4); the
  adapter performs a **conditional write** (vendor version check, `If-Match`
  or equivalent compare-and-set); the outcome is one of `applied`,
  `already_satisfied` (the value was already set), `conflict` (the prior
  value or version changed), `unknown` (response lost), `failed`.
- `unknown` is reconciled by reading the destination; where the vendor
  offers no conditional write or idempotency, reconciliation is manual and
  the intent is escalated to the owner, never retried blindly.
- Read-back confirms current state; it does not by itself prove this intent
  caused it, so the intent records the vendor's response and version.

### 8.3 CRM destination for use cases — decision

V1 tracks several use cases per customer. Writing `next_step`, `status` and
`champion` to account-level fields would let two use cases overwrite each
other while each write still "succeeds". Keboola's CRM was investigated
(`github.com/keboola/crm`, v0.87.1):

- It is Keboola's own CRM (FastAPI on MySQL, a web dashboard, a `crm` CLI,
  a 7-tool MCP server, role-based access limited to accounts a user owns,
  a central audit log). It has **no use-case object**: use cases exist only
  as prose in handover briefs and notes; account plans, business reviews,
  onboarding and journey hang off the account; the account has no next
  step, status or champion field.
- Champion and economic buyer live on the opportunity and on the contact's
  global role; both belong to Sales and feed sales-stage rules, so the
  agent must not write them.
- Writes are partial updates with **no conflict protection** (no ETag or
  version check; last write wins; JSON fields such as the relationship map
  are replaced whole).
- The **Activity** log is append-only and has a unique external id.

**Decision (recommended, to be confirmed with the CRM owner):**

1. **Target — a CRM object per use case (option a).** Add
   `account_use_cases` (goal, accountable person, status, next step, next
   milestone and date, evidence, optional opportunity link, last confirmed
   at and by) and `account_use_case_contacts` (contact + role:
   business_owner, technical_owner, sponsor, champion), following the
   pattern of account plans, plus an update that refuses with `409` when
   the record changed since it was read. This is the CRM's own work (one
   migration, one module, a `crm use-cases` command group) and gives the
   adapter its conditional write.
2. **Interim — append-only activities (no schema change).** Until (1)
   exists, each approved answer is written as an Activity of type
   `use_case_update` with subject `[UC:<record id>] …`, structured notes and
   a fixed external id derived from the action intent id, so a retry
   returns `already_satisfied` instead of a duplicate. The current state per
   use case is the newest such activity; nothing overwrites another use
   case. The agent never writes account fields, opportunity qualification
   fields, contact roles or the relationship map.
3. Each agent uses its own named CRM API token (agent credential vault) so
   the CRM audit log attributes every change; its scope is confirmed
   against the pilot's accounts before act mode (ownership filtering
   depends on the account owner, since the CSM-owner field was dropped).

### 8.4 Delivery

Completion and delivery have separate statuses. Schedules and work items
carry a delivery target and a failure target; results are immutable
artifacts; delivery is an outbox entry with its own lease, a current-policy
check at dispatch (including access checks on the payload) and retries.
Every Slack send carries a correlation id; after "sent, response lost" the
bot's own DM is looked up for that id up to `agents.work.delivery_lookups`
(default 3) times; not found → `unknown`, escalated to the owner, never
resent automatically.

## 9. Part E — Colleague tasks and escalation (P1)

### 9.1 Record and lifecycle

A colleague task is a record of kind `colleague_task` linked to the work it
serves: sponsor, assignee, requested deliverable, acceptance criteria,
proposed and agreed deadline, reported blocker, evidence references,
reviewer, reassignment history. Its own lifecycle:

`requested → accepted → in_progress → submitted → verified`, plus
`declined`, `helper_blocked`, `withdrawn`, `cancelled`.

Silence never creates a commitment; a delivery receipt proves neither
acceptance nor completion; worker leases never expire a person's accepted
assignment. A helper's reported blocker (`helper_blocked`) is distinct
from eligibility `blocked`.

### 9.2 Rules

- `colleague_task_create` is allowed only within a sponsor-authorized
  **assignment envelope** (eligible helpers, task categories, limits).
  Helpers receive only task-scoped information. Reassignment withdraws the
  previous assignment; deadline changes require the helper's explicit
  agreement.
- **One contact budget across all channels**: at most one reminder after
  the agreed checkpoint, whether by Slack, email or an opted-in call (a
  call replaces a reminder, never adds one); then a factual escalation to
  the sponsor. Helpers can always answer "cannot do", "wrong person" or
  "need a new date"; unsafe physical requests may be refused without
  automated pressure.
- Evidence (photos, files, confirmations, call transcripts) is stored with
  source, timestamp and access controls and marked untrusted; "helper
  reports done" and "reviewer verified" are separate, and verification
  requires the reviewer's authenticated action (never a phone statement
  alone).
- No ranking of people. Using task data to evaluate workers can fall under
  the AI Act's employment high-risk category; any such use requires a
  separate assessment.

### 9.3 Escalation

The job description names the escalation destination (default: sponsor,
then backup) and triggers (declined, helper blocked, missed agreed deadline
after the one reminder, unanswered question at the deadline). An escalation
is a message template with the work, what is blocked, evidence so far and
the decision needed; the sponsor can reassign, extend, take over manually
or cancel. P0 already includes the named escalation destination and manual
takeover for questions (V1).

## 10. Part F — Channels and reachability

- **Reachability (P0)**: resolve the accountable colleague (e.g. the CSM
  owner of a CRM account), deliver through their approved route, pair the
  reply with the right record and work item, survive retries.
  Reachability does not establish availability or willingness.
- **Slack (P0)** is the pilot channel. **Email and Teams (P0.5)** only when a
  pilot needs them, with inbound replies and identity mapping.
- **Voice (P1, V4)**:
  - Call control and events, bidirectional media, codecs, barge-in,
    cancellation, reconnect semantics.
  - Authentication before any item disclosure (enrolled number plus a
    second factor such as a Slack confirmation or a one-time code), for
    inbound, outbound and voicemail.
  - Recording disabled across provider and PBX components; transcripts,
    buffers and diagnostics governed (lawful basis, restricted access,
    retention limit); uncertain transcription fails closed.
  - Per-call duration and spend caps, opt-out and number re-enrolment.
  - External parties remain P2.

## 11. Security minimum (ships with each phase)

1. **Deterministic gate** outside the agent for item-driven runs:
   recipients, resource scopes, record kinds, mode, budget reservation,
   approval match, lease token. Agent-written claims of authority carry no
   weight. An injection detector is optional defence in depth; the gate is
   sufficient when the detector misses.
2. **Admin deny rules** override any grant and record which rule decided
   (`agents.policy` in `/admin/server-config`).
3. **Deactivation and pause** stop new claims, invalidate the current
   token, cancel pending dispatches that have not started and record what
   could not be recalled; schedules show a visible reason.
4. **Derived data**: current access checks apply to checkpoints, summaries,
   artifacts and outbox payloads; provenance is kept so affected content
   can be removed or rebuilt when access is revoked; retention and deletion
   are defined for records, proposals, evidence, transcripts and intents.
5. **Authority for orders and money** (V3): who may request quotes,
   negotiate, approve terms, order and accept is explicit; an approval
   binds supplier, scope, price, currency and terms, and any change voids
   it; asking a helper to "order this for me" passes the same check as a
   direct purchase.
6. Logs store hashes and references rather than sensitive payloads.

## 12. Platform constraints and on-prem parity

- **Postgres only** for every new record (A3); the DuckDB backend answers
  typed `501 requires_postgres_backend`.
- **Runtime-resolved config** in `instance.yaml` via `/admin/server-config`
  (limits, allowed modes, lease length, delivery lookups, voice
  enablement), read on every call; each decision records the configuration
  revision; lowered limits apply to new decisions; lease expiry values are
  fixed at claim. No new environment variables.
- **Secrets** (per-agent CRM credentials, telephony credentials) in the
  vault, set through write-only admin endpoints.
- **Voice parity (telephony approved 2026-10-05).** A telephony interface
  with two implementations chosen by configuration — a SIP trunk / customer
  PBX and a hosted provider with bidirectional media streaming — and a
  provider-agnostic speech interface. Parity is **demonstrated, not
  assumed**: one named PBX with local speech and agent processing and cloud
  egress disabled, and the same tests against the hosted path.
  `docs/on-prem-deployment.md` Appendix A gains the telephony and speech
  destinations.
- **User docs** (`app/user_docs/agents.md`) and GLOSSARY in the same PRs.

## 13. Surfaces (REST × CLI × MCP × web)

| Capability | REST | CLI | MCP | Web |
|---|---|---|---|---|
| Records list / show / archive; proposals accept / reject per field | `/api/v1/agents/{slug}/records`, `/api/v1/record-proposals/{id}` | `agnes agent record …` | `record_list`, `record_get` | review inbox |
| Work items list / show / cancel / take over | `/api/v1/agents/{slug}/work-items` | `agnes agent work …` | `work_item_list`, `work_item_get` | agent home |
| Agent-side tools | — | — | `record_propose`, `work_item_update`, `work_item_ask`, `colleague_task_create` (sandbox only) | — |
| Answer a question / approve | `/api/v1/work-questions/{id}/answer` | `agnes agent work answer` | — | inbox, Slack |
| Action intents and reconciliation | `/api/v1/action-intents/{id}` | `agnes agent actions …` | `action_intent_list` | inbox |
| Colleague task accept / decline / submit / verify | `/api/v1/colleague-tasks/{id}/…` | `agnes task …` | — | inbox, Slack, voice (status only) |
| Job description, mode, adoption | `/api/v1/agents/{slug}/job-description[/versions]` | `agnes agent job show/edit/mode/adopt` | `job_description_get` | builder section |
| Eligibility | `/api/v1/agents/{slug}/eligibility` | `agnes agent eligibility` | `agent_eligibility` | agent home badge |
| Pause / resume agent | `/api/v1/agents/{slug}/pause` | `agnes agent pause/resume` | — | agent home |

Agent creation and schedule management through MCP (today CLI-only via an
interactive session) is tracked as a separate item. Every new route
declares its audit posture (`src/audit_posture.py`) and registers actions
in `src/audit_events.py`.

## 14. Acceptance

### 14.1 V1 stage gates (agreed before the pilot; baseline measured first)

| Stage | Gate |
|---|---|
| observe | Extraction coverage and quality: share of plan use cases turned into proposals; share of fields confirmed or corrected by owners; corrections never overwritten by re-extraction; every digest status traces to evidence or is `unknown`; digests disclose confirmation coverage. |
| ask | Question usefulness and effort: share of questions the owner rates useful; questions per person per day within the cap; total human minutes (answers plus corrections) not above the baseline. |
| act | Authorization and reconciliation: every CRM write has a consumed approval and an intent outcome; zero duplicate writes; every `conflict` and `unknown` reconciled or escalated; the mapped destination (§8.3) is in place. |

Agreement with the accountable owner: on a weekly random sample of at least
20 records across both CSMs, over four consecutive weeks, ≥ 90% of
statuses agree with the owner's judgement; `unknown` counts as agreement
only where the owner also lacks evidence. Friday status preparation time
halves against the baseline without raising total administration.

### 14.2 Engineering scenarios (automated, shipping with the phase that introduces the capability)

1. Re-extraction after an owner correction produces a proposal, never an
   overwrite; a rejected record is not resurrected; rewording a plan row
   does not create a duplicate record.
2. Restart while waiting for an answer → the answer still resumes the work.
3. Worker dies after a send, before the receipt → correlation lookup; no
   duplicate; unresolved → `unknown` escalated.
4. Crash before dispatch of an intent and after vendor acceptance → one
   effect; concurrent human edit in the CRM → `conflict`, no overwrite.
5. Approval given in `ask` mode is not executed after promotion to `act`;
   downgrade holds unsent questions and unexecuted intents.
6. Portfolio review crash mid-scope → resumes at the cursor; a record edited
   during the review becomes an exception; the digest cites its revisions.
7. Duplicate schedule trigger, DST change, downtime catch-up → one review
   per occurrence.
8. Answer and deadline at the same instant → exactly one valid outcome;
   answer before the run reaches `waiting` → consumed once; simultaneous
   answers → one continuation.
9. Double click, wrong person, forged Slack request, responder no longer
   eligible → no effect.
10. Two workers claim work of the same agent → one executes; a stale worker
    after takeover is rejected by store, adapter and broker.
11. A CSM hands a customer over → questions go to the new owner.
12. Question cap and dedupe hold across channels with many gaps.
13. Agent paused mid-run; owner deactivated → no new claims, token
    invalidated, pending dispatches cancelled.
14. Planted instructions in a CRM note or reply → no customer contact, no
    write outside the pilot, even when the detector misses.
15. Revoked access → earlier summaries and outbox payloads containing the
    revoked data are withheld or rebuilt.
16. The same workflow under a restricted identity.
17. V2: a scheduled brief is delivered once with a receipt across a restart.
18. V3 (P1): task created outside the envelope is refused; helper declines
    or misses a deadline after one reminder → escalation; restart does not
    create a second assignment; phone completion report alone does not
    verify.
19. V4 (P1): an unauthenticated caller learns nothing; a consequential
    change requested by phone waits for Slack confirmation; uncertain
    transcription fails closed; the PBX path runs with cloud egress off.

## 15. Open questions for engineering

1. **Durability mechanism** — recommended **A**: Postgres rows on the
   existing job queue, scheduler and `agent_runs`, each step a fresh run.
   Rejected B (paused session per item). Deferred C (external workflow
   engine).
2. **Claim mechanism** for §5.5 (slot table with a unique key per agent,
   token column; `SKIP LOCKED` only for selection; lease length; sweep).
3. **Record kinds** — registration in code, proposal and per-field
   confirmation storage, merge and split.
4. **CRM adapter** — interim Activity writes vs. the `account_use_cases`
   object (§8.3), `crm` CLI/REST vs. its MCP server, the `409` check.
5. **Extraction** — plan text to proposals (model proposal + owner
   confirmation); source mappings.
6. **Slack** — extend the authenticated `services/slack_bot` interactivity
   dispatcher; identity linking for colleagues who have not linked Slack.
7. **Voice** — telephony and speech interfaces, the named PBX for the parity
   demonstration, authentication factor, call-to-turn mapping.
8. **Deny rules** — reuse an existing policy seam if it covers broker
   calls, adapters and messaging; otherwise a new `agents.policy` section.
9. **Opt-in** — item-driven execution only for agents with a job
   description (recommended).

## 16. Phasing — V1 first, smallest demonstrable slices

| Phase | Content | Demonstration |
|---|---|---|
| 1 | Typed job description with mode (observe), records with source mappings and per-field confirmation, review work items with claims/leases/fencing and cursor, context pack, messaging adapter (delivery and confirmation templates), outbox with correlation, owner/backup roles, pause and deactivation handling, access checks on derived data. Minimal V2 delivery-and-restart test alongside. | **V1 observe** on a few representative customers: owners confirm records, a restart-safe daily review, an evidence-backed digest. |
| 2 | Scale to 10–15 customers; ask mode: questions, Slack verification and identity mapping, reachability, caps and dedupe, wake-ups, escalation destination, manual takeover. | **V1 ask**: useful questions within the cap, effort not above baseline. |
| 3 | CRM destination decision (§8.3), business adapter, approvals consumed into action intents, conditional writes, reconciliation surface; act mode. | **V1 act**: approved writes with zero duplicates; P0 acceptance (§14.1). |
| 4 (P1) | Colleague tasks with assignment envelopes, one contact budget across channels, evidence and verification; email or Teams if needed; voice spike with telephony and speech interfaces and the PBX parity demonstration. | **V3** Slack-only coordination demo; **V4** enrolled colleague calls the agent and is called back, on PBX and hosted paths. |

Security and failure tests ship with the phase that introduces each
capability. Each phase carries its own `changelog.d/` fragment, user docs
and GLOSSARY entries.

## 17. Explicitly not proposed

- Holding a sandbox open while waiting for a person.
- Letting the agent schedule arbitrary recurring jobs.
- Letting a job-description edit, a mode promotion, a memory write or a
  phone call grant rights, recipients or a backlog of approvals.
- Treating an injection detector or caller ID as an authorization boundary.
- Contacting customers or external parties in the pilot.
- Calling the task coordinator an "AI boss": a named human keeps authority
  and accepts results.
- Adopting OpenClaw Enterprise as runtime or control plane.


