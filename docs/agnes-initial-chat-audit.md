# Audit — the initial chat screen and its suggested prompts

**Read-only.** No production code changed for this document.

**What is audited:** branch `ek/chat-home-redesign` at `ab1c1ab70`, 14 commits ahead
of `origin/main`. This matters — the branch already carries a redesign of this
screen, so several findings below are about code that is days old and some are
regressions introduced by it. Where behaviour differs from `origin/main` it is
marked **[branch-only]**.

**How it was verified:** every state below was rendered against a live instance
(`127.0.0.1:8791`, `LOCAL_DEV_MODE`, demo data: 464 registered tables, 8 data
packages, 11 metric definitions, 11 agents, 4 recipes) and probed in the DOM.
Rendered strings in this document are copied from that instance, not
paraphrased. Screenshots are not embedded — the tooling cannot write image
files — so rendered text and measured values are given instead.

---

## 1a. Implementation map

### The screen

| Concern | Location |
|---|---|
| Empty-state container | `app/web/templates/chat.html:211` (`<aside id="chat-capabilities">`) |
| Hero (orb → identity → description → reach) | `app/web/templates/chat.html:291` **[branch-only]** |
| Greeting | `app/web/templates/chat.html:226` |
| First-visit lede | `app/web/templates/chat.html:388` |
| Zero-state heading + CTA | `app/web/templates/chat.html:413` |
| Agent switcher markup | `app/web/templates/chat.html:299` |
| Suggestions section | `app/web/templates/chat.html:644` |
| Route | `app/web/router.py:12859` |

The empty state is not one block: `#chat-capabilities`, `#chat-form`,
`#chat-agent-select`, `#chat-suggested` and `#chat-empty-extras` are siblings
of `.cloud-chat-main`, ordered by flex `order` in `chat.css`, and all hidden
together by one sibling rule (`#chat-capabilities[hidden] ~ …`) the moment a
conversation starts.

### Where suggestion content comes from

Four sources, resolved in this precedence order:

1. **Per-agent** — `_chat_agent_reach()` `app/web/router.py:13279`. Reads each
   of the caller's agents, resolves its `knowledge` ids against the
   data-package / memory-domain / collection registries, and collects the
   `example_questions` **authored by an admin on each data package**. Embedded
   in the page as `#chat-agent-reach-data`, keyed by agent slug.
2. **Plain chat** — `_chat_default_starters()` `app/web/router.py:13181`
   **[branch-only]**. Same shape under the reserved key `__default__`: the
   `example_questions` of every package in `get_accessible_ids(user,
   DATA_PACKAGE)`, round-robin, capped at 4. Falls back to the metric catalog
   (`"How is <metric> defined here…"`) when no reachable package has authored
   questions.
3. **Hardcoded sets** — `app/web/static/js/chat_dashboard.js`:
   `TASKS` (:112, **now an empty list**), `ADMIN_ZERO_TASKS` (:126),
   `MEMBER_ZERO_TASKS` (:152), `ADMIN_TASKS` (:194).
4. Nothing → the `#rdb-actions-empty` panel.

**Not LLM-generated, not config-driven.** Everything is either hardcoded in JS
or authored by an admin on a data package. Per-agent since this branch;
global before it.

### Agent switching

- Pick handler: `app/web/static/js/chat.js:2801`. **[branch-only]** it no
  longer POSTs a session — it sets `_pendingAgentSlug` / `_pendingAgentId`
  and calls `_renderAgentHero({animate:true})`. The session is created on the
  first message (`ensureWsReady`), binding the held slug.
- Re-render: `_renderAgentHero()` `chat.js:2902` repaints name, description,
  reach and starters synchronously, then runs a one-shot settle animation.
- Selected agent: `_selectedAgent()` `chat.js:2870` — the session's bound agent
  if there is one, else the pending pick, else `null` (= the plain chat).
- Reach lookup: `_reachFor()` `chat.js:2881` reads the embedded blob.

**There is no loading state**, because there is no fetch — the whole map is
embedded at render. That is why switching is instant; it is also why an agent
created after page load has no entry and silently falls back.

### The click handler

`_runAction()` `chat_dashboard.js:322`. **[branch-only]** it calls
`_fillComposer(text)` — prefill, focus, caret at end, **no send**. Falls back
to `_submitPrompt` only where no prefill function was wired.

### How the app knows the instance is empty

**Two different signals, which can legitimately disagree.**

| | server signal | client signal |
|---|---|---|
| Where | `router.py:12956` | `_chat_capability_snapshot()` `router.py:13380` |
| Field | `resolve_journey()["setup"]["steps"]` → step `key=="tables"` → `done` | `chat_capabilities.tables_total` |
| Ultimately | `len(tables)` from `table_registry` (`app/services/admin_dashboard.py:329`) | `get_accessible_tables(user)` — RBAC-filtered |
| Scope | instance-wide | per caller |
| Gate | **admin only** — the whole block sits inside `if "member" not in _forced and is_user_admin(...)` | everyone |

Consequences worth naming:
- A **member never sees the empty-instance treatment**, however empty the
  instance is. The heading/lede/CTA are admin-only by construction.
- A step whose repo read *raised* reports `failed` and is treated as "we could
  not check", not as "there is no data" — deliberate, and correct.
- "Empty" means **zero registered tables**. It does not mean no sources, no
  packages, and no agents. A package can exist with no tables in it — that is
  a separate journey step (`packages_with_tables`) — which is exactly how
  finding **P1** below happens.

### How the app knows the user's role — the code disagrees with the brief

**There is no user-role enum, and there is no "Business Admin".** I searched
`src/`, `app/`, `cli/` and `docs/` for `business.admin` — zero hits.

Four unrelated things are called "role":

| Name | Location | What it actually is |
|---|---|---|
| `Role` (StrEnum) | `app/roles.py:14` | **Process/deployment plane** — `API`, `GATEWAY`, `WORKER`. Nothing to do with users. The obvious grep target, and a trap. |
| `users.role` column | schema v13 | **Nulled out and abandoned.** `app/auth/dependencies.py:487` records that gating on `session.user.role == 'admin'` silently made every admin non-admin after v13. |
| `role="admin"` | `app/auth/router.py:313` | A vestigial field on one token response. |
| `ADMIN_ROLE` | `app/auth/keboola_provisioning.py:62` | The *upstream Keboola project* role, used only at provisioning. |

The real model is **group membership**: `Admin` and `Everyone`, both seeded
`is_system=TRUE` (`src/db.py:3573-3574`), plus arbitrary named groups. Admin is
a god-mode short-circuit, not a tier.

`is_user_admin()` (`app/auth/access.py`) is the single choke point, and it
returns **effective** authority — it is `False` for:
- the subject of an active **view-as** (`app/auth/view_as.py`), and
- an admin who has **paused their own elevation** (`is_admin_paused`).

So the role dimension of the matrix has **three** states, not two: effective
admin, member, and *admin-with-authority-suppressed*. The third is real,
reachable, and was not in the brief.

### Dead code

| What | Where | Why dead |
|---|---|---|
| `admin-unreachable`, `admin-definitions`, `admin-try-as-analyst` | `chat_dashboard.js:194+` | Defined; only `admin-who-sees-what` is referenced. **[branch-only]** — narrowed from four to one. |
| `TASKS` | `chat_dashboard.js:112` | Now `[]`. Intentional (an empty slot beats unanswerable prompts) but it is the direct cause of **P2**. |
| `.rdb-dialog-fields`, `.rdb-dialog-error` | `chat_dashboard.css:348,401` | The fill-in-the-blank dialog they styled has no JS left. Zero references. |
| `.rdb-action-dismiss` | `chat_dashboard.css` | No renderer emits it. |

---

## 1b. State matrix

Dimensions actually reachable. **Session state collapses to two**, not three:
the only per-user history signal this screen reads is
`user_journey_state.first_asked` (`router.py`, `home_returning`). "Returning
with no history" and "returning with history" are indistinguishable to this
screen — the rail shows conversations, the empty state does not branch on them.

`✗` in the last column = **the screen offers a prompt that cannot be answered**.

| # | Role | Instance | Agent | Visit | What renders today | Answerable? |
|---|---|---|---|---|---|---|
| 1 | Admin | set up | default | first | greeting · orb · "Agnes" · description · reach (4 pkg names) · lede · trust · composer · **4 package questions** | ✓ |
| 2 | Admin | set up | default | returning | as #1 minus lede and trust | ✓ |
| 3 | Admin | set up | **scoped** agent | any | agent name · its role · its 2 packages · **its 4 questions** | ✓ |
| 4 | Admin | set up | **unscoped** agent | any | agent name · its role · "Everything you can reach" · **1 card: "Who can see what?"** | ✗ **P3** |
| 5 | Member | set up | default | first/returning | as #1/#2, `is_admin:false` | ✓ |
| 6 | Member | set up | scoped agent | any | as #3 | ✓ |
| 7 | Member | set up | **unscoped** agent | any | **"No suggested actions yet — …add more relevant sources and capabilities to your Stack"** | ✗ **P2** |
| 8 | Admin | **empty** | default | any | "Set up Agnes for your team" · "Nothing is connected yet…" · **[Add your first data]** · **and 4 data questions** | ✗ **P1** |
| 9 | Member | **empty** | default | any | normal hero, no setup copy, `tables_total:0` · **4 data questions** | ✗ **P1** |
| 10 | Admin, view-as / elevation paused | any | any | any | renders as a **member** — `is_user_admin` is False | ✓ (inherits the member row) |
| 11 | any | partially set up | any | any | **indistinguishable from "set up"** — the only gate is `tables>0` | ✗ possible |

**Impossible / unreachable combinations**

- *Member + empty-instance setup copy* — impossible by construction (admin-gated).
- *No agent selected* — not a state. `_selectedAgent()` returns `null`, which
  **is** the default agent; the hero always names someone.
- *Agent with zero usable tools* — **not determinable in code.** See §1a
  capability signals below; row 4 is the closest reachable proxy (zero scoped
  knowledge), not the same thing.
- *Agent created after page load* — reachable, and has no entry in the embedded
  blob, so it silently falls back to row 4/7 behaviour.

### Verified rendered output (live, not inferred)

```
/chat                    h1=(agent identity) lede=- trust=- cta=- tables=464 admin=true  default starters=4
/chat?preview=newcomer   h1=(agent identity) lede=Y trust=Y cta=- tables=464 admin=true  default starters=4
/chat?preview=empty      h1=Set up Agnes…    lede=Y trust=- cta=Y tables=0   admin=true  default starters=4   ← P1
/chat?preview=member     h1=(agent identity) lede=- trust=- cta=- tables=464 admin=false default starters=4
/chat?preview=empty,member                                       tables=0   admin=false default starters=4   ← P1
```

Agent switch, measured in the DOM:

```
Finance Close   (0 scoped packages, admin) → ["Who can see what?"]                        ← P3
Finance Close   (0 scoped packages, member) → []  + "No suggested actions yet"            ← P2
Revenue & Retention (2 scoped packages)     → 4 questions from Revenue Core / Customer 360 ✓
```

---

## Prioritised problems

**P1 — An empty instance offers four questions about data it does not have.**
`?preview=empty` renders the heading *"Nothing is connected yet, so Agnes
answers from general knowledge rather than your company's data"* and directly
below it *"What was net revenue retention last quarter?"*. The page
contradicts itself on one screen.
Cause, exactly: `updateDashboardSuggestions(sessions, agentStarters)`
(`chat_dashboard.js:417`) treats a non-empty `agentStarters` as authoritative
and never reaches `buildSuggestedActions()`, whose `total === 0` branch is the
zero-data guard. `_chat_default_starters` reads packages and grants but never
consults the table count. **[branch-only regression, introduced 2026-09-10 in
`ab1c1ab70`.]** Note this is reachable for real, not only in preview: a
package can carry `example_questions` while holding no registered tables.

**P2 — A member switching to an unscoped agent gets nothing.**
Row 7. `TASKS` is `[]`, so the fallback is empty and the panel reads *"No
suggested actions yet — Ask Agnes anything below, or add more relevant sources
and capabilities to your Stack."* The link is a dead end for a member: they
cannot change an agent's scope. This is the moment the brief identifies as the
most important for teaching capability, and it is blank. **[branch-only.]**

**P3 — An admin switching to an unscoped agent gets a governance question
about the instance.** Row 4: under *"Finance Close — Answers questions about
Finance Close"* the single card is *"Who can see what?"*, which is not about
that agent at all. **[branch-only.]**

**P4 — "Partially set up" is invisible.** The only instance gate is
`tables > 0`. An instance with tables registered but no package holding any, or
with a source whose credential cannot read (`sources_unhealthy`), renders as
fully set up and offers questions that will fail at query time. The signals
exist (`packages_with_tables`, `sources_unhealthy`,
`admin_dashboard.py:328-331`); this screen reads none of them.

**P5 — First visit is four stacked text blocks.** Measured on
`?preview=newcomer`: description (20 words) + reach line + lede (20 words) +
trust line, between the orb and the composer. The description and the lede are
adjacent and both explain what Agnes is.

**P6 — Prefill costs a click.** `_runAction` fills the composer and stops.
**This was built to your instruction on 2026-09-10**; recording the reversal so
it is deliberate. The one thing prefill bought: a suggestion is a *template* you
can edit ("last quarter" → "last month") before spending a turn. Whether that is
worth the click is the open question in §Phase 2.

**P7 — Dead code.** Three unrendered `ADMIN_TASKS`, the task-dialog CSS
(`.rdb-dialog-*`), `.rdb-action-dismiss`.

**P8 — The redundant top-of-suggestions affordance: I could not identify it
with confidence.** The only interactive element inside `#rdb-actions` is the
"your Stack" link *inside the empty panel* — not at the top, and only visible
in state 7. The likeliest referent is the non-interactive `SUGGESTED FOR YOU`
label above the cards. **Flagging rather than guessing — please confirm which
element you mean.**

---

## Capability signals — what exists, and what does not

Phase 2's first rule ("a suggestion may only be shown if the active agent can
actually execute it") is **half-satisfiable today**.

**Derivable now:**

| Signal | Source |
|---|---|
| Which data packages / memory domains / collections an agent is scoped to | `agent_scope` rows; `agents_pg.set_scope` `:338` |
| Which of those the *caller* may reach | `get_accessible_ids(user, ResourceType.X)` `src/rbac.py:221` |
| Effective authority for a scoped agent | `AgentPrincipal.intersection: dict[resource_type, frozenset[ids]]` `app/auth/session_principal.py:21` — owner grants ∩ agent scope, rebuilt live per request |
| Whether a *source* can actually be read | `_can_read()` → `secrets.has(...)`, aggregated as `sources_unhealthy` `admin_dashboard.py:328` |
| Registered tables, packages holding tables, unpackaged tables | `admin_dashboard.py:326-332` |
| Canonical metrics / glossary | `metric_definitions`, `glossary_terms` (11 metrics on the demo instance) |

**Not derivable — do not assume it:**

- **There is no resolved per-agent tool manifest.** I searched for
  `effective_tools`, `resolve_tools`, `tool_manifest`, `_agent_tools` — nothing.
  What exists is `FOUNDATION_TOOL_NAMES` (`app/api/mcp/foundation_tools.py:110`,
  a static instance-wide tuple), `_visible_passthrough_tools(user)`
  (`app/api/mcp_passthrough.py:107`, MCP passthrough per user), and the agent's
  own `plugins` / `plugins_mode`. **Nothing composes these into "what can this
  agent do".**
- **There is no health signal for a tool**, only for a source.
- So "this agent has zero usable tools" (matrix row from the brief) **cannot be
  computed today**. A backend addition would be required — roughly, a
  `GET /api/v1/agents/{id}/capabilities` returning the composed
  foundation ∩ plugins ∩ passthrough set intersected with `AgentPrincipal`,
  plus per-source readability. I will cost that in Phase 2 if you want it.

**What this means for rule 1:** suggestions can be guaranteed answerable with
respect to **data reach** today, and that is what the package-question source
already does. They cannot be guaranteed with respect to **tools**. I would not
claim otherwise in the UI.

---

## Open questions for you

1. **P8** — which affordance at the top of the suggestions area do you mean?
2. Should **partially set up** (P4) become a real state, or is table-count
   enough? Making it real means reading `sources_unhealthy` /
   `packages_with_tables` on this screen.
3. Is the **tool-capability backend addition** in scope, or should Phase 2
   restrict the guarantee to data reach and say so honestly?
4. **P6** — click-to-send loses the edit-before-send affordance. Accept, or
   keep prefill for the subset of questions with an obvious variable in them?
5. The demo instance's two scoped agents were configured **by me** to make
   switching visible. Real deployments may have *no* scoped agents at all,
   which makes rows 4 and 7 the common case rather than the edge. Worth
   confirming against a real instance before Phase 2 weights the design.

---

## Review resolutions (2026-09-10)

### Q1 — the "redundant affordance at the top of the suggestions area": identified

`#rdb-actions` has exactly four children. Measured at 1440×900:

| element | rendered | visible | clickable |
|---|---|---|---|
| `h2.rdb-actions-hd` | "Suggested for you" — 18px tall, at the top | yes | **no** |
| `ul.rdb-actions-list` | the four cards | yes | cards are |
| `p.rdb-panel-note` | "Loading suggestions…" | no | no |
| `div.rdb-actions-empty` | "No suggested actions yet…" | no | contains one link |

So **nothing at the top of this region is clickable**. The only candidate for
"redundant affordance" is the non-interactive `Suggested for you` label; the
only link in the whole section is "your Stack", inside the hidden empty panel.
Recorded as: **remove the label** (it sits between the composer and four
self-evident question cards). Flagging that if you meant something else, it is
outside `#rdb-actions` — most likely the agent switcher's chevron in the hero.

### Q2 — tool capability: IN SCOPE

Phase 2 will specify the backend addition. Confirmed absent today: no
`effective_tools` / `resolve_tools` / `tool_manifest` anywhere; only
`FOUNDATION_TOOL_NAMES` (static, instance-wide,
`app/api/mcp/foundation_tools.py:110`), `_visible_passthrough_tools(user)`
(`app/api/mcp_passthrough.py:107`), the agent's own `plugins` / `plugins_mode`,
and `AgentPrincipal.intersection` for resource authority.

### Q3 — "partially set up": to be validated, not assumed

What can be established locally: partial completion is the **steady state**,
not an edge case — this instance reports *5 of 6 steps complete*, and the
outstanding one is "Simulate a person", an access-QA action rather than a
data-completeness step. So a high step count does **not** by itself prove the
data is incomplete, and P4 must not be justified on the journey counter.

The question that actually matters cannot be answered from this machine: **do
real deployments sit in a state where a package has authored questions but no
readable tables behind them?** The signals to check on a real instance are
`packages_with_tables` and `sources_unhealthy` (`admin_dashboard.py:328-331`),
both already computed. Proposed validation, in order of cost:

1. Read those two numbers on one or two real instances. Minutes, decisive.
2. If `sources_unhealthy > 0` or `packages_with_tables < packages` occurs in
   the wild, P4 is real and Phase 2 must gate on more than the table count.
3. If neither occurs, table count is sufficient and P4 is deferred.

**RESOLVED 2026-09-10 — confirmed by product ("it can happen"). P4 is real and
is in scope for Phase 2.**

Consequence for the design: "is this instance ready to be asked a data
question" stops being one boolean and becomes three, all already computed in
`admin_dashboard.py:326-332`:

| signal | field | failure it catches |
|---|---|---|
| anything registered at all | `tables` | nothing connected |
| the tables are reachable | `packages_with_tables` (vs `packages`) | a table in no package is invisible to every analyst — it cannot be granted or pulled |
| the source can actually be read | `sources_unhealthy` | tables registered by an earlier sync, credential now broken; the question fails at query time |

A suggestion may only be offered when all three hold **for the package that
question came from** — which is stricter than an instance-wide check and is
the form Phase 2 should specify, since the resolver already works per package.
Note the sharpest case: a package carrying authored `example_questions` while
holding no readable tables produces a confident, specific, unanswerable
prompt — worse than the generic ones this whole effort set out to remove.

### Q4 — click behaviour: send, with a narrow prefill exception

Default is **send on click**. Prefill is kept only for a suggestion carrying an
obvious variable (a date range, an entity name), which becomes an explicit
fill-in-the-blank. Each such case to be justified individually in the Phase 2
spec, not used as a default.

### New direction — the switcher must disappear when there is nothing to switch

**Already true.** Verified by forcing the one-agent path: the control renders
as plain text — caret `display:none`, border and background transparent,
`cursor: default`, button `disabled`, no `aria-haspopup`. Only the name
remains.

The name deliberately stays: it is the page's `<h1>` and its only heading, so
removing it would leave the screen with no heading at all in the accessibility
tree. Phase 2 keeps that unless you say otherwise.

### New direction — an unscoped agent should say so

Adopted. This is the fix for **P2** and **P3**: instead of an empty panel
(member) or an instance-level governance question (admin), an agent with no
scoped knowledge states its own condition. Phase 2 will specify the copy and
distinguish two genuinely different cases:

- scope mode `all` — reaches everything its owner reaches (not a defect);
- scope mode `selected` with zero resolvable items — actually misconfigured,
  and its owner is the person who can fix it.
