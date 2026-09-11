# Agent operations surface — runs, attention, rail presence, inbound triggers, delegated authority

Status: **wave 1 implemented and shipped**; waves 2-6 remain a proposal.
Date: 2026-09-09 (wave 1 landed 2026-09-11).

This document defines the shipped contract for what wave 1 built — the
`agent_runs` record, its write paths and its read surfaces, including the
corrections §3.1 and §10 record. Everything from wave 2 on is still a
proposal and is not built.

Visual companion: [`2026-09-09-agent-operations-surface-mock.html`](2026-09-09-agent-operations-surface-mock.html) — the rail zone at both widths and the
`/agents/<slug>` page. Static mock, illustrative figures.

Related: [`2026-07-21-agent-profiles-and-agent-api-design.md`](2026-07-21-agent-profiles-and-agent-api-design.md)
(the agent-profiles foundation this builds on) and
[`2026-08-17-agent-schedules-design.md`](2026-08-17-agent-schedules-design.md)
(scheduled runs, whose observability gap is §2.1 here).

---

## 0. The idea in one sentence

**Introduce `agent_runs` as the single record of an agent having done
something — whatever started it — and make every surface the user asked for
a projection of that one record.**

Everything else in this document is either a projection of `agent_runs`
(the rail badge, the agent home page, the CLI/MCP run tools) or a new way to
create one (inbound triggers), plus one genuinely separate concern:
delegated admin authority (§7).

## 1. What already exists

This matters, because it is most of the machinery and it shrinks the
proposal considerably. Verified against the tree at `a9eb9079`.

| Capability | Where | State |
|---|---|---|
| Agent profiles, scope modes, builder UI | `agents` table, `/agents` (`agents.html`), `app/api/agent_builder.py` | complete |
| Agent PAT issuance | `POST /api/v1/agents/{id}/tokens` | complete |
| One-shot run (sync + background degrade) | `POST /api/v1/agents/{slug}/responses`, `agent_response` job kind | complete |
| Multi-turn sessions (AG-UI SSE) | `app/api/agent_sessions.py`, `agnes chat <slug>` | complete |
| Scheduled runs | `agent_schedules` (v120), `agents:run-due` scheduler row (`every 1m`) | dispatch only — see §2.1 |
| Outbound webhooks | `agent_webhooks`, `app/chat/webhook_delivery.py` (HMAC + resolve-and-pin SSRF guard) | complete |
| Per-agent memory notebook | `agent_memories`, `/api/v1/agents/{id}/memories` | complete |
| Agent-to-agent delegation (depth-1) | `app/api/agent_delegation.py`, `delegate_to_agent` in-sandbox SDK tool | complete |
| Run artifacts | `agent_artifacts`, `GET /sessions/{id}/artifacts` | complete |
| Chat list labelled + filterable by agent | `/chats` (`chats.html` — `agent_key`, agent filter, Agent A–Z sort) | complete |
| Per-agent cost vs. budget | `GET /api/v1/agents/{slug}/usage`, `src/llm_pricing.py` | complete |
| Local Claude Code → Agnes agents | MCP `agent_list`, `agent_ask`, `agent_usage` | sync-only — see §2.7 |
| **The agent asking its owner a question** | `QuestionGate` / `ApprovalGate` in `app/chat/runner.py` | **exists, and the answer is discarded — see §2.2** |
| Live notification transport | `app/notifications.py::publish_notification` → `notify:{user}` → `app/api/notifications_ws.py` | complete |

So: the runtime is built. What is missing is a **record** of what it did and
a **place to look at it**.

## 2. The gaps

### 2.1 There is no run record — this is the keystone

`agent_schedules` carries exactly three columns about what happened:
`last_run_at`, `last_status`, `last_job_id`. `last_status` is a *dispatch*
status from a closed set of three (`enqueued` / `backlogged` /
`failed_enqueue`, written by `record_dispatch_result`) and it is
**overwritten on every tick**. It says whether Agnes managed to queue a job.
It says nothing about whether the agent succeeded, what it concluded, what
it cost, or how long it took.

The actual outcome exists, scattered across three places that nothing joins:

- `jobs.payload_json["result"]` — `{answer, session_id, usage, timed_out}`,
  readable only via owner-scoped `GET /api/v1/jobs/{job_id}`, and only if
  you already know the job id;
- the resulting `chat_sessions` row (has `agent_id`, so `/chats` can label
  it) — but nothing links it back to the schedule that caused it;
- `llm_usage` rows for the cost.

Consequence: **"see what the scheduled agents did and how it went" has no
data model to render.** This is why the requested change is not a UI change.
Every other item below is blocked on this one.

### 2.2 The agent already asks — and Agnes throws the question away

`QuestionGate` (`app/chat/runner.py:762`) turns the model's
`AskUserQuestion` into a real user round-trip, and `ApprovalGate` does the
same for gated tool calls. Both are armed on every surface. Whether anyone
can *answer* is decided at the fan-out by
`ChatManager._resolve_if_unattended` (`app/chat/manager.py:3284`), and its
logic is precise about two cases:

- a capable sink might still attach (a browser opening mid-request) — leave
  the request pending for the gate's full `chat.approval_timeout_seconds`;
- **`Surface.API`** — no client can *ever* attach, because a
  `HeadlessSink`/`StreamingSink` is seated by construction. Resolve
  immediately as `UNATTENDED`, which dismisses the question (or denies the
  approval).

A scheduled run is `Surface.API`: `app/chat/headless.py:186` documents that
`surface` there is "always `Surface.API`, never a caller-supplied" value.
So when a nightly agent asks its owner something, the question is
auto-dismissed **immediately** — not after a timeout — and the run concludes
without it.

And here is the part that makes this cheap: `_resolve_if_unattended`
**already writes an audit row** for it (`chat.question_answer` with
`decision: "unattended"`, or `chat.approval_decision`). The fact that the
agent had a question is already recorded. It is simply recorded somewhere
nobody looks.

This is the most valuable finding in this document: the requested "icon
telling me it wants to ask me something" is not a feature to invent. It is a
signal the system already produces, already audits, and then discards.
Persisting it is a small change at one known seam.

### 2.3 The rail has no agents in it

`_app_rail.html` has one `Agents` destination row. No per-agent presence, no
pinning, no badge. Two rail contracts constrain any change here, both
guarded by tests and both stated emphatically in that file's own header
comment:

- **every row carries an icon** (`tests/test_ui_layout_theme.py::TestRailChatsDestination`)
  — the rail collapses to a 56px glyph strip, so a text-only row is a row
  that disappears;
- **the two fixed zones must not move** while the conversation list between
  them scrolls.

### 2.4 There is no place to *operate* an agent

`/agents` is a *builder* — identity, knowledge, capabilities, surfaces,
schedules, boundaries. There is no surface that answers "what has this agent
been doing", and no route of the shape `/agents/<slug>`.

### 2.5 External triggering is PAT-on-REST only

`POST /api/v1/agents/{slug}/responses` with an agent PAT already works as an
external trigger. What it does not offer: a per-trigger secret that rotates
independently, HMAC request signing, templating an inbound payload into the
prompt, a per-trigger rate limit, or any visibility of the resulting run
(§2.1 again).

An agent PAT is also the wrong credential to hand a CI system: it is a
bearer token for that agent's *whole* API surface, including reading its
memory notebook.

### 2.6 An agent cannot hold admin authority, by design

`AgentPrincipal` (`app/auth/session_principal.py:33`) documents it
explicitly: effective authority is *a restriction of* its owner's access,
"and never the Admin god-mode short-circuit". That is load-bearing — it is
what makes "an agent can never inherit its owner's admin authority" true.

There is, however, an existing deliberate exception, and it is the right
foundation: **D-C2** — an item a *third-party* admin explicitly granted to
the agent (`agent_scope.granted_by`, granter distinct from the owner) is the
agent's own authority in its own right and *may* exceed what the owner
personally holds.

Separately, tool exposure is per-*plugin* (`plugins`, an opaque id-list JSON
column) with no tool-level allowlist.

### 2.7 Local Claude Code → Agnes is fire-and-forget

MCP `agent_ask` is sync-only and says so: on timeout it returns a `job_id`
and there is deliberately no MCP tool to poll it ("an MCP tool call blocking
on a poll loop is a poor fit for a chat turn" — correct, but the answer is
an async pair, not nothing). There is no MCP tool to list runs, read a run,
answer a parked question, or manage schedules — while the CLI has
`agnes agent schedule list/add/remove/enable/disable`. That is a standing
REST × CLI × MCP parity debt (a `CONTRIBUTING.md` sync-map row).

---

## 3. The keystone: `agent_runs`

One row per agent execution, **created at dispatch and closed by the
worker**, whatever triggered it.

PG-only, per the A3 ratchet: an Alembic revision, a SQLAlchemy model in
`src/db_pg.py`, `src/repositories/agent_runs_pg.py`, a `_REGISTRY` entry
with the `PG` backend only, no `src/db.py` ladder step (the DuckDB ceiling
stays `FROZEN_DUCKDB_SCHEMA_VERSION = 124`), and `RequiresPostgresBackend`
→ typed `501` on a DuckDB-backed instance, with the route listed in the
parity sweep's `_PG_ONLY_ROUTE_EXEMPTIONS`.

```
agent_runs
  id                    text pk
  agent_id              text  not null
  owner_user_id         text  not null      -- whose authority the run held
  trigger_kind          text  not null      -- manual|schedule|webhook|delegation|api
  trigger_ref           text                -- schedule id | trigger id | parent session id
  triggered_by_user_id  text                -- who caused it (null for webhook)
  prompt                text  not null
  job_id                text                -- jobs.id, when it went through a job
  session_id            text                -- chat_sessions.id → the transcript
  status                text  not null      -- queued|running|succeeded|failed
                                            --  |needs_input|cancelled|expired
  summary               text                -- the run's own one-line "what I did"
  outcome_json          jsonb
  attention_reason      text                -- the question asked, or the error
  acknowledged_at       timestamptz
  acknowledged_by       text
  error_code            text
  error_message         text
  tokens_input          bigint
  tokens_output         bigint
  tokens_cache_read     bigint
  tokens_cache_creation bigint
  cost_usd              numeric
  started_at            timestamptz not null
  finished_at           timestamptz
  duration_ms           bigint
```

Four design rules carry the whole thing:

**(a) The row is created at dispatch, not at completion.** A queued or
backlogged run is a visible run. `_dispatch_if_due` in
`app/api/agent_schedules.py` opens the row at the same point it currently
calls `record_dispatch_result`, and `_create_agent_response_impl` opens one
for a manual/API run.

**(b) `agent_schedules.last_status` / `last_job_id` stay, demoted to a
cache** of the newest run for that schedule. The existing builder section
in `agents.html` keeps working untouched; the new surfaces read `agent_runs`.

**(c) The worker is the only writer of terminal state.** `app/worker/runtime.py`
already has the exact seam: `_run_one` / `_drain_in_flight` pass the
handler's return value to `jobs_repo().complete(..., result=...)` and then
call `_notify_in_flight_agent_response(job_id, "completed")` for the
`agent_response` kind specifically. Closing the run row goes beside that
call — the same place outbound webhooks already fire from. No new dispatch
path, no polling.

**(d) `attention` is derived, never stored as a flag.** A run needs
attention iff `status IN ('needs_input', 'failed')` and
`acknowledged_at IS NULL`. Storing a boolean invites it to disagree with the
status; a derived predicate cannot.

**Cost** is computed through `src/llm_pricing.py` — the existing
model-aware, cache-aware table — never a second price table.
`budget_tokens()` stays the one definition of a chargeable token.

**Retention.** Runs are unbounded growth on an active instance. Config
`agents.runs.retention_days` (default 90) with a scheduler sweep row, and
the sweep deletes only `finished_at IS NOT NULL AND acknowledged_at IS NOT
NULL OR status NOT IN ('needs_input')` — an unanswered question is never
swept out from under its owner.

### 3.1 Read surface

```
GET  /api/v1/agents/{slug}/runs      ?status=&trigger_kind=&limit=&cursor=
GET  /api/v1/agents/{slug}/runs/{id}
GET  /api/v1/agent-runs/attention                -- across all my agents
POST /api/v1/agents/{slug}/runs/{id}/acknowledge
POST /api/v1/agents/{slug}/runs/{id}/answer      -- see §4
```

The attention path is deliberately NOT `/api/v1/agents/attention`, which
this section originally proposed: `agents_admin` owns the `/api/v1/agents`
prefix, declares `GET /{agent_id}`, and is registered first in
`app/main.py`, so that path resolves as `agent_id="attention"` and 404s.
Corrected during wave 1's implementation — and the path it has reads better
anyway, since "what needs me" spans an owner's agents rather than belonging
to any one of them.

Owner-scoped with the established posture: `404`, not `403`, when a run
exists but belongs to someone else (matching `GET /api/v1/jobs/{job_id}`),
plus the same defence-in-depth binding — an agent-A PAT must not read a
run of agent B even under one owner.

**Backfill.** One migration-adjacent script reconstructs history from
`jobs` rows whose payload carries `metadata.trigger == "agent_schedule"`
(the schedule id and name are already in there) joined to their result's
`session_id`. Imperfect for pre-existing rows — no `summary`, coarse cost —
and the UI labels reconstructed rows as such rather than implying it always
knew.

---

## 4. Attention: persist the question instead of discarding it

### 4.1 The mechanism

`_resolve_if_unattended` currently dismisses the request and audits the
dismissal. Change it, **on the `Surface.API` branch and only when the
session belongs to an `agent_runs` row**, to first persist the request
against that run:

- `status = 'needs_input'`, `attention_reason` = the question text (or the
  approval's tool + reason), and the `question_request` /
  `approval_request` frame stored in `outcome_json.pending_request`;
- then resolve the gate as it does today, so **the run does not hang** — the
  runner still gets an answer within its timeout and the turn winds down
  cleanly. We are recording the question, not holding a sandbox open
  overnight waiting for one.

That last point is the important trade-off and it is deliberate. Holding a
paused sandbox is expensive and fragile (`sandbox_paused_at` exists, but a
multi-hour park across a worker restart is a different reliability
problem). Recording the question and letting the run conclude means
"answering" is **a new run seeded with the previous run's context**, not a
resumption of the old one. It costs one extra turn's tokens and buys a
mechanism with no long-lived state.

`POST /runs/{id}/answer` therefore: creates a *new* run with
`trigger_kind='manual'`, `trigger_ref=<original run id>`, a prompt built
from the original prompt + the question + the owner's answer, and marks the
original `acknowledged_at`. `mode:"continue"` against a still-live session
is a later optimization for the case where the session happens to still be
warm, not the contract.

### 4.2 Surfacing it

- **Rail badge** — a dot on the `Agents` row and on each pinned agent row
  (§5). Server-rendered for first paint (the same division of labour
  `.rail-icon-mode` uses: the server supplies what must be right before
  paint, script owns the truth), reconciled by `rail_agents.js`.
- **Live push** — `publish_notification(owner_email, {kind:
  "agent_attention", agent_slug, run_id, reason})` over the existing
  `notify:{user}` channel. No new transport.
- **Two icons, not one**, because the user asked for two different things:
  a **question** mark for `needs_input` and a **warning** for `failed`.
  Distinct glyphs and distinct copy — "wants to ask you something" is not
  "hit a problem", and collapsing them into one dot loses the distinction
  that makes the badge worth clicking.
- Per the empty/blocked/forbidden vocabulary
  ([`2026-08-29-empty-blocked-forbidden-vocabulary-design.md`](2026-08-29-empty-blocked-forbidden-vocabulary-design.md)),
  a failed run's state panel says what failed and what to do, never just
  "error".

### 4.3 Bounding it

A nightly schedule that asks a question every night and never gets an answer
must not accumulate forever:

- `needs_input` runs expire to `expired` after
  `agents.runs.needs_input_ttl_hours` (default 72);
- at most **one** unacknowledged `needs_input` run per schedule — the next
  due tick records `blocked_on_question` rather than dispatching. This is
  the same reasoning as the existing backlog guard (bound the pile-up to
  one, consume the tick so the next check is a cadence away), and it means a
  broken unattended agent nags once rather than 30 times a month.

---

## 5. The UI: pinned agents in the rail + an agent home

### 5.1 Rail — a new pinned-agents zone

A third region between the chat zone and the browse destinations:

```
New chat  ·  Chats (collapsed-only)
─────────────────────────────────────
AGENTS                          ← pinned agents, ≤8
  ◐ Finance analyst        (!)  ← attention glyph
  ◐ Skill auditor
─────────────────────────────────────
[ conversation history — Pinned · Recent ]   ← scrolls
─────────────────────────────────────
Library · Agents · Admin · profile
```

- Each pinned agent is an ordinary `.rail-i`: an avatar tile (the agent's
  initial) as its glyph, which **satisfies the every-row-carries-an-icon
  contract** and reads correctly in the 56px strip, plus the label and the
  attention glyph.
- The zone is capped at 8 and does not scroll, so the two fixed zones stay
  fixed and the conversation list keeps its own box. If the cap binds, the
  `Agents` destination row owns the rest — the same "cap with a
  destination" principle the Recent list already follows.
- Hidden entirely when `can_agent_profiles` is off, and when the caller has
  pinned nothing (an `AGENTS` header over an empty region is exactly the
  dead chrome the rail's own comments warn about).

**Pinning is per-caller, not per-agent**, because a shared agent can be
pinned by someone who is not its owner. New PG-only table:
`agent_pins(user_id, agent_id, position, created_at)`. Not a column on
`agents`.

Clicking a pinned agent goes to `/agents/<slug>` — the operations page, not
straight into a chat, because what the user asked to see from the rail is
what the agent has been doing. Starting a chat is one button on that page.

*Rejected: expanding a pinned agent in place to reveal its chats.* The
rail's own header comment already argues this out for the conversation
sections: a 240px column cannot answer "which of these did the Finance agent
run", and an in-place disclosure spends a caret, a persisted flag and a
state class on something a destination does better.

Guards to update: `tests/test_ui_layout_theme.py`,
`tests/test_web_nav_user_parity.py` (the new route must be reachable from
the rail, that page's menus, or global search — a route missing from all
three is unreachable and the guard says so).

### 5.2 `/agents/<slug>` — the agent home

New route, `{% extends "base_page.html" %}` (gradient hero + `{% block
toolbar %}`), `ds.*` macros, `--ds-*` tokens only.

- **Hero** — name, role, `draft`/`ready`, model, month-to-date spend vs.
  budget (from the existing usage endpoint), and an attention banner when
  something is waiting.
- **Toolbar** — `Chat` · `Run now` · `Edit` · `Pin to rail`. `Edit`
  deep-links the existing builder (`/agents?open=<slug>`) rather than
  duplicating it: two editors for one agent is the failure mode to avoid.
- **Runs** — the new thing. A table of `agent_runs`: when, trigger (naming
  the schedule or inbound trigger), status pill, duration, cost, and the
  run's own `summary` line. Row click opens a slide-out panel (the
  `.obs-panel` pattern already used by the Activity Center) with the
  transcript, its artifacts, and two actions:
  - **Answer** on a `needs_input` run (§4.1);
  - **Talk about this run** — `POST /api/v1/agents/{slug}/sessions` with a
    `context: {run_id}` seed, so the new conversation opens knowing the
    run's prompt, summary and outcome. This is the user's "be able to talk
    to them about it", and it needs no new machinery beyond the seed.
- **Schedules** — the same rows the builder edits, each now showing its last
  N run outcomes inline (a row of status dots) instead of one dispatch
  status.
- **Triggers** — §6.

### 5.3 Per-agent chat history

`/chats` already filters by agent. The agent home embeds that same list
filtered to this agent and links out to `/chats?agent=<slug>`. **No second
chat-list renderer** — the rail comment records what happened last time two
renderers owned one list.

---

## 6. Inbound triggers

New PG-only table:

```
agent_triggers
  id, agent_id, name, secret_hash, prompt_template, enabled,
  rate_limit_per_hour, last_fired_at, created_at, created_by
```

```
POST /api/v1/agents/{slug}/triggers/{id}/fire
```

Authenticated by **HMAC over the raw body**, not by session or PAT:
`X-Agnes-Signature: sha256=<hex>` plus a timestamp header, a ±5 minute
window, and a constant-time compare. This deliberately mirrors the
*outbound* `webhook_delivery` signing convention in reverse, so the codebase
has one signing scheme rather than two.

- Secret shown once at creation (the `agent_webhooks` precedent).
- `prompt_template` interpolates the JSON body — rendered with Jinja2
  `SandboxedEnvironment` and a size cap, per the security playbook's
  non-negotiable on rendering authored templates.
- Returns `202 {run_id, status_url}` — **never the answer**. Same reasoning
  as C11 on outbound webhooks: the trigger's caller is not necessarily
  entitled to the data the turn touched. The caller reads the outcome via
  `GET /runs/{id}`, and the trigger secret authorizes reading only runs it
  itself created.
- Per-trigger rate limit; `enabled=false` kills it without deleting history.
- Audit: `agent_trigger.create` / `.delete` / `.fire` registered in
  `src/audit_events.py`'s `CATALOG`, written through `log_safe`, posture
  declared in `src/audit_posture.py`.
- Client IP for the rate limit and the audit row comes from
  `app.auth.client_ip.trusted_client_ip`, never leftmost XFF.

**Gated off by default** — `agents.inbound_triggers.enabled` — because it is
an endpoint that answers without a session credential. `can_agent_profiles`
is not a sufficient gate for that.

*Why not just document the agent PAT?* Because the PAT is a bearer token for
the agent's entire API surface including its memories, and it cannot be
rotated per integration. A trigger secret authorizes exactly one verb. That
is a real least-privilege gain, and it is the whole justification for this
section.

---

## 7. Delegated authority: capabilities, not admin

This is the sharp edge of the request, and the honest answer is: **do not
give an agent admin rights.** Not as caution — the god-mode short-circuit is
what makes `AgentPrincipal`'s central guarantee true, and an agent PAT
holding admin would put instance-wide authority in whatever CI system holds
the token.

Instead, extend the mechanism that already exists for exactly this problem.

### 7.0 First: most of this needs no new authority at all

Reviewing the two motivating jobs route by route showed that the capability
grant is the **last** resort, not the first. Three tiers, in the order they
should be reached for — and the ladder is deliberately the same shape as
`agent_memories`' existing `memory_write_mode` (`off` / `propose` / `auto`),
because that ladder already solved this problem once for memories.

**Tier 1 — propose into an existing queue. No new authority whatsoever.**

`POST /api/authoring-suggestions` is gated `get_current_user`, not
`require_admin` (`app/api/authoring_suggestions.py:286`), and a *machine*
writing into it is already the established pattern: the memory miner writes
`domain="corporate-memory"` rows with `created_by="memory-miner"`
(`app/api/memory_mining.py:102`). An agent can write proposals into the same
queue today, under its own ordinary identity, and a human resolves them via
the admin half (`approve_suggestion` / `reject_suggestion`).

**Tier 2 — own the artifact. No new authority whatsoever.**

Store writes are mostly *not* admin-gated. `PUT /entities/{id}/from-markdown`
authorizes on `entity["owner_user_id"] == user["id"] OR is_user_admin(...)`
(`app/api/store.py:2526`), and a new revision lands at
`visibility_status='pending'` with `set_visibility_if_pending` guarding the
transition. So an agent whose owner owns the skills it maintains performs
ordinary owner writes, into a review state, with no admin anywhere. Same for
reading its owner's own session transcripts: `profile_session_download` is
`get_current_user`.

**Tier 3 — a capability, only for a genuinely admin-only decision route.**

What survives the first two tiers is small: the routes that *decide* rather
than propose. In the two motivating jobs that is essentially one cluster —
corporate-memory approve/reject — plus fleet-wide (not own) session reads.

The rule that follows: **a capability is justified only when the job's
decision route is `require_admin` today and no propose-path substitutes for
it.** Anything reachable by Tier 1 or Tier 2 must not get a capability, and
§7.1's vocabulary is scoped accordingly.

### 7.1 Capability scope rows

Add an `item_type` to `agent_scope`: **`capability`**, whose `item_id` comes
from a closed vocabulary in a new `src/agent_capabilities.py`. Each
capability maps to a specific, enumerated set of endpoints and tools — never
"admin":

| Capability | Authorizes | Why not Tier 1/2 |
|---|---|---|
| `memory.review` | `GET /api/memory/admin/pending`, `POST /api/memory/admin/approve`, `/reject`, `/edit`, `/batch` | all `require_admin` (`app/api/memory.py:795-1064`); deciding is the point — proposing is Tier 1 |
| `sessions.audit` | fleet-wide session reads (`app/api/admin_sessions.py`, `admin_user_sessions.py`) | own-session read is Tier 2; *other people's* is admin-only by design |
| `suggestions.resolve` | `POST /api/authoring-suggestions/{id}/approve`, `/reject` | the resolving half of the Tier 1 queue |

Deliberately **not** capabilities, having been checked and found reachable
without one: editing a skill (Tier 2), reading a skill's markdown
(`GET /entities/{id}/markdown`, non-admin), requesting verification
(`request_entity_verification`, non-admin), and writing memory proposals
(Tier 1). `semantic.health`, `store.moderate` and `tables.register` were in
an earlier draft of this table on the assumption that they would be needed;
they are not needed by either motivating job and are dropped rather than
carried speculatively — a capability vocabulary is a security surface and it
should grow only on a demonstrated route.

### 7.2 The rules that make it safe

1. **A capability row may only be written by an admin who is not the
   agent's owner.** This is the existing D-C2 asymmetry (`granted_by`
   distinct from owner ⇒ the item is the agent's own authority) — but
   *enforced*, not merely recorded. An owner cannot self-grant a capability
   to their own agent, and an admin who owns the agent cannot either. This
   is the single most important rule in this document.
2. **Resolved live, per request**, inside the existing
   `resolve_agent_authority(agent_id)` — the token bakes in no grants, so
   revocation takes effect on the next request with no stale-replay window.
   That contract already holds; capabilities join it rather than bypass it.
3. **`require_admin` is untouched.** A new
   `require_agent_capability(Capability.X)` dependency accepts *either* a
   real admin user *or* an `AgentPrincipal` holding that capability. No
   existing gate is loosened.
4. **Every capability-authorized request writes an audit row** naming the
   capability, the agent, and the granting admin.
5. Admin surface: `/admin/agent-capabilities` + `POST
   /api/admin/agents/{id}/capabilities`, gated `require_admin`.

### 7.3 Tool allowlist

Add `tools_mode` (`all` / `selected`) plus `agent_scope` rows of
`item_type='tool'` holding foundation-tool names, resolved at the existing
`feature_hidden_tool_names()` seam in `app/api/mcp/foundation_tools.py` —
that function is already the per-listing tool-hiding hook, and it already
documents the right posture (hidden, never unregistered; a call to a hidden
tool still runs its own gate, so the two cannot disagree).

### 7.4 The two motivating jobs, worked through concretely

**A — corporate-memory evaluation.**

| Step | Authority needed |
|---|---|
| read pending items to judge | Tier 1 read: `GET /api/memory` is `get_current_user` |
| judge each one against a rubric | none — this is the model's turn |
| **write the verdict** | either Tier 1 (`POST /api/authoring-suggestions`, a human resolves) **or** Tier 3 `memory.review` (decides directly) |

So this job runs in two flavours, and the choice is the operator's:
*propose* needs **nothing new** and keeps a human in the loop; *decide*
needs one capability. Start on propose, promote to `memory.review` once its
verdicts have been watched for a while — the same progression
`memory_write_mode` already offers for agent memories.

Scope caveat, unchanged: this replaces the *governance/approve* half
(`services/corporate_memory/governance.py`'s threshold decision), **not** the
extraction half in `services/session_processors/verification.py` — that is a
tight structured-output loop with a wall-clock budget and a documented
2026-07-15 incident behind it, and an agent turn is the wrong shape for it.

**B — nightly skill check *and fix*.**

The "fix" half is the part that sounds like it needs admin and does not:

| Step | Authority needed |
|---|---|
| read the skills to review | none — `GET /api/store/entities/{id}/markdown` is non-admin |
| read sessions to see how skills actually behaved | **Tier 2** for its owner's own (`profile_session_download`); Tier 3 `sessions.audit` only for a fleet-wide sweep |
| judge the skill | none |
| **fix a skill the owner owns** | **Tier 2** — `PUT /api/store/entities/{id}/from-markdown`, ordinary owner write, lands at `visibility_status='pending'` |
| fix a skill someone else owns | Tier 1 — propose; the owner accepts |
| publish/verify the fixed skill | admin, and **stays** admin — `set_entity_verification` is a trust signal and an agent must not mint it |

A single-owner skill-maintenance agent therefore needs **no capability at
all**. Only a fleet-wide auditor does, and only for the session reads.

That last row is the design's real load-bearing line: the agent may author
the fix, and a human still decides that the fix is trustworthy. Which is the
same division `visibility_status='pending'` already enforces for every human
author.

### 7.5 What I want before this ships

A `tests/db_pg/` contract test proving an owner-granted capability row is
**refused** (not merely flagged), a parity-sweep exemption entry, and its
own PR reviewed with `/agnes-review --adversarial` — `agnes-reviewer-rbac`
is in scope by construction here.

---

## 8. Local Claude Code → Agnes agents

New MCP tools in `app/api/mcp/foundation_tools.py` (thin `/api/v1` callers,
guarded by `tests/test_mcp_tool_parity.py`), each mirrored in
`cli/commands/agent.py`:

| MCP tool | CLI | Purpose |
|---|---|---|
| `agent_run(slug, prompt)` | `agnes agent run` | async sibling of `agent_ask` → `{run_id}` |
| `agent_runs(slug, status, limit)` | `agnes agent runs` | the run list |
| `agent_run_get(run_id)` | `agnes agent run show` | status, summary, outcome, cost |
| `agent_run_answer(run_id, answer)` | `agnes agent answer` | answer a parked question |
| `agent_attention()` | `agnes agent runs --attention` | what needs you, across agents |
| `agent_schedule_list/add/remove` | (exists) | pays off the standing parity debt in §2.7 |
| `agent_trigger_list/add/remove` | `agnes agent trigger …` | §6 |

`agent_ask` stays exactly as it is — a sync one-shot is the right tool for a
short question, and its docstring's argument against blocking-poll remains
correct. `agent_run` + `agent_run_get` is the async pair that argument
implies.

Per the command-UX standard: positional search term, `--limit`, `--json`,
result origin always labelled, and a "not found" that names the next step
(`cli/query_hints.py`).

## 9. Surface parity

| Concern | REST | CLI | MCP | UI |
|---|---|---|---|---|
| Runs list / read | new §3.1 | new | new | agent home §5.2 |
| Attention | new | new | new | rail badge §4.2 |
| Answer a question | new | new | new | run panel §5.2 |
| Pins | new | — (rail-only) | — | rail §5.1 |
| Schedules | exists | exists | **new** | builder + agent home |
| Inbound triggers | new §6 | new | new | agent home §5.2 |
| Capabilities | new admin §7 | `agnes admin` | — | `/admin/agent-capabilities` |

Pins are deliberately UI-only (a rail preference is not an API concern) and
capabilities deliberately have no MCP tool (an agent must not be able to
enumerate or request its own authority).

## 10. Phasing

The request opens with "light UI changes". It is worth saying plainly that
§2.1 means the first wave has no UI at all — the page the user wants has
nothing to render until the run record exists. After that it moves quickly.

| Wave | Content | Visible? |
|---|---|---|
| **1** | `agent_runs` + repo + worker close path + read endpoints + backfill | no |
|  | *Landed. One gap left open deliberately: a `delegation`-triggered run gets no row yet — `ChatManager.handle_delegation` spawns a child session directly rather than through the `agent_response` job queue, so it has no dispatch or close seam to hook. The `delegation` trigger kind is reserved and the read surfaces already accept it. Retention (`agents.runs.retention_days`) is also not yet wired; §3 specifies it and there is no sweep behind it. One contract decided during review: an `agent_response` job bounds one WAIT leg, not the turn, and nothing enqueues another leg on its own — so a wait that expires with no answer closes the run `failed`/`wait_exhausted` rather than parking it in-progress with no future writer. It carries the session id and the tokens already spent, so the record says "this execution never delivered" without claiming the model failed.* | |
| **2** | `/agents/<slug>` agent home with the runs table; rail pinned agents; per-agent chat embed | **yes — this is the requested UI** |
| **3** | Persist the discarded question; `needs_input`; answer-and-reseed; notification push; TTL + one-question guard | yes |
| **4** | `agent_triggers` + HMAC fire endpoint + triggers section + CLI | yes |
| **5** | Capabilities + tool allowlist (own PR, adversarial review) | yes |
| **6** | MCP + CLI parity — can land incrementally alongside 2–4 | — |

Each wave carries its own `changelog.d/<slug>.md` fragment.

## 11. Open decisions

1. **Does `summary` cost a model call?** Cheapest is to ask the agent for it
   in the same turn (a closing instruction in the run's prompt scaffold) —
   free, but the agent can decline. A separate summarization call is
   reliable and costs tokens on every scheduled run. *Leaning: in-turn,
   falling back to the answer's first sentence.*
2. **Should `failed` runs raise attention by default?** A flaky nightly job
   would nag every morning. *Leaning: yes for the first failure in a streak,
   then suppress until it succeeds again* — the same "nag once" logic as
   §4.3.
3. **`/agents/<slug>` vs. absorbing this into `/agents`.** A separate route
   is proposed. The builder page is already 2 283 lines and the two jobs
   (build / operate) have different audiences.
4. **Do capabilities need a `ResourceType`?** They are not entity-scoped
   grants to *groups*, so probably not — but `app/resource_types.py` is the
   established registration point for anything grant-shaped and this should
   be checked against it rather than assumed.

## 12. Explicitly not proposed

- **Admin god-mode for agents** (§7) — capabilities instead.
- **Long-lived paused sandboxes** waiting for an answer (§4.1) — record the
  question, reseed a new run.
- **A second chat-list renderer** for per-agent history (§5.3).
- **A second editor** for agent config on the new page (§5.2) — deep-link
  the builder.
- **Replacing the corporate-memory extraction loop** with an agent turn
  (§7.4) — wrong shape, and there is an incident behind the current design.
- **A DuckDB sibling for any new table** — A3 ratchet: new app-state is
  Postgres-only.
