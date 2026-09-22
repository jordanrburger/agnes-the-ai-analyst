# Agent permissions: three buckets, layered, enforced server-side

> **Revision 3.** Rev 1 invented an authorization model and three reviews
> rejected it. Rev 2 ported Claude Code's model (cited throughout as **[CC]**,
> `code.claude.com/docs/en/permissions`) and security returned *"for the first
> time it is close, and the gap is small and specific"*. Rev 3 closes that gap:
> rules now select on **declared tool properties** instead of name patterns,
> because the name patterns were measured against the real namespace and three
> of rev 2's four worked examples were wrong.
>
> **Sign-off needed on §6 (the escape-hatch scope limit).** Everything else is a
> bug fix or a faithful port.

## 0. Decisions taken (product, not review)

Three revisions were driven by reviews — correctness, security, completeness.
These three are the product owner's, and they override review preference where
they conflict.

**D1 — Audience: admins now, every owner soon.** The management surface is
admin-gated in this change. The **data model is per-agent from day one** — an
agent's rules belong to that agent regardless of who wrote them — so opening it
to owners later is a change to *who may edit*, not a migration. This is why the
layer model in §3.5 stays: it is what makes the widening a permission flip.

*Consequence for UX:* round-2 UX judged the rule grammar against a
non-technical owner and found it unusable. With an admin-first audience that
finding is **deferred, not resolved**. §7.1 names the criterion that must be met
before the audience widens; shipping to owners without it re-opens the finding.

**D2 — Presentation: plain sentences, detail behind a click.** No rule syntax on
the panel. Every rule renders as a sentence a person can read; clicking it
reveals the underlying selector, the layer it came from, its provenance, **and
the concrete list of tools it currently matches**. That last part is not
decoration: three of rev 2's four example rules were wrong about what they
matched, and a detail view that *shows the matched set* is what makes such an
error visible at authoring time instead of in production.

**D3 — One batch, however long it takes.** Raised and reaffirmed: the ~102
authored labels (§3.3) land in a 3 700-line merge magnet, so a long-lived branch
carries real conflict risk. Mitigation, not re-litigation: **the label PR goes
first and merges early** (it is additive and independently safe), and the rest
of the work builds on a branch rebased onto it. Sequencing in §9.1.

## 1. The model being adopted

From [CC], the properties that carry this design:

1. **Three buckets — `deny`, `ask`, `allow`** — evaluated in that fixed order,
   first match wins, **specificity does not reorder**. A broad `deny` beats a
   narrow `allow`, so "deny with exceptions" is not expressible; a matching
   `ask` prompts even when a more specific `allow` also matches. (§3.1 states
   the same order; the buckets are listed here in evaluation order so the two
   cannot be read against each other.)
2. **A bare-name `deny` removes the tool from the model's context; a scoped
   `deny` leaves it listed and refuses the call.** Two strengths, deliberately.
3. **Globs are asymmetric, and that asymmetry is the safety property.**
   Verbatim: *"Deny and ask rules also accept glob patterns in the tool-name
   position… Allow rules accept tool-name globs only after a literal
   `mcp__<server>__` prefix… An unanchored allow glob such as `"*"`, `"B*"`, or
   `"mcp__*"` is skipped with a warning and doesn't auto-approve anything."*
   Rev 2 ported the syntax and dropped this. Rev 3 does not.
4. **A rule matching no known tool raises a startup warning**, to catch typos.
   This is the property that would have caught rev 2's `mcp__jira__*` matching
   nothing, forever.
5. **Layers with a managed tier**: *"If a tool is denied at any level, no other
   level can allow it"* — including the command line.
6. **`dontAsk`** auto-denies anything not explicitly allowed — **and carries a
   class denied *even when allowed*** (`AskUserQuestion`, MCP tools marked
   `requiresUserInteraction`, org-`ask` connector tools). Rev 2 quoted only the
   first half; the second half is the un-allowable ceiling this design needs.
7. **"Yes, and don't ask again" writes a rule**, offered **only when the prompt
   can show everything it would allow**; otherwise one-time approval only.

And the sentence that demotes this document's Part I:

> *"Permission rules are enforced by Claude Code, not by the model.
> Instructions in your prompt or `CLAUDE.md` shape what Claude **tries** to do,
> but they don't change what Claude Code **allows**."*

**Not portable as-is:** [CC]'s parameter conditions (`Tool(param:value)`) are a
*built-in*-tool feature — *"When Claude Code loads a settings file, it skips any
`mcp__` rule that has parentheses."* Every Agnes tool is an MCP tool, so §3.4 is
our own construct, specified here, not a port.

## 2. What is true today (verified; unchanged across revisions)

**The graph works, unprompted.** "Who are our clients?" — no feature name used —
produced `fact_type_map` → `fact_search` and a correct answer; multi-hop
(`fact_neighbors` → `fact_claims`) reaches the exact source file and quote; a
nonexistent entity correctly returns nothing. This is the control proving the
host MCP surface is live and correctly authorized.

**The sandbox prompt tells every caller they are not an admin.**
`config/claude_md_template.txt:74-88` branches on `user.is_admin`;
`src/claude_md.py:376` reads `bool(user.get("is_admin"))` off a
`users_repo().get_by_email()` row (`app/chat/workspace_prompt.py:63-70`); the
`users` table **has no `is_admin` column** — admin is `Admin`-group membership.
Always falsy, so the admin branch is unreachable in production and reachable
only from `tests/test_chat_sandbox_guidance.py::_render`, which hand-builds the
key. Live: an admin asking "list the users" gets **no tool call at all** plus
"This account is not in the Admin group", while `admin_config_surface` succeeds
in the same session. The adjacent `user.get("groups")` is empty for the same
reason. Both branches name `agnes admin …`, which exits **127, not 403**.
`server_info` returns no identity, so the agent cannot check its own authority.

**Two paths, opposite admin-mutation policies.** The broker
(`app/api/broker.py:411-451`) replays GET/HEAD admin routes and refuses the rest
with `admin_mutations_require_interactive_auth`, audited both ways. Host MCP
tools self-call the same routes with the session's headers and succeed —
confirmed live: `admin_register_table(dry_run=true)` → `ok: true`.

**Safety properties confirmed sound**, and this design leans on them:
`require_admin` hard-denies any restricted principal *before* the
`is_user_admin` lookup (`app/auth/access.py:525-529` — an `AgentPrincipal`
carries its **owner's** id, so the reverse order would hand an admin-owned agent
god-mode); `chat_approvals:false` denies instantly; `UNATTENDED` is not in the
approved set, so unattended surfaces deny and audit; the auto-approve set is
exactly `{AskUserQuestion}`.

**A denied scheduled run reports success.** `last_status` is stamped at
**enqueue** time with vocabulary `enqueued`/`backlogged`/`failed_enqueue`
(`app/api/agent_schedules.py:274`), so a run whose action was denied mid-turn
shows green. There is no owner-facing run list.

**`allow_session` is inconsistent, not broken.** It works on the docker runner,
keyed on tool + exact arguments (`app/chat/runner.py:625-628`); it is a no-op on
kai, which "has no per-session grant" (`kai_engine_provider.py:477-489`).

### 2.1 The namespace measurement that forced rev 3

102 foundation tools: **56 read-only, 46 mutating, 13 destructive**. Rev 2's
example rules, evaluated against them:

| Rev 2 rule | Claimed | Actual |
|---|---|---|
| `deny *_delete` | "nothing gets deleted" | **2 tools.** 11 of the 13 destructive survive — `marketplace_remove`, `store_delete`, `admin_analytics_migrate`, … |
| `admin_*` | "every admin tool" | **17 names, 6 of them read-only** — and it **misses ~12 admin-gated tools not prefixed `admin_`** (`semantic_source_{add,sync,remove}`, `semantic_model_{detach,reattach,…}`, the mute and feedback pairs). `foundation_tools.py:206-216` says so in its own comments. |
| `mcp__jira__*` | "every tool from the jira source" | **0 tools, always.** No code produces an `mcp__…__…` name; `tool_registry.exposed_name` is admin free text with **no uniqueness constraint** (`src/db.py:6050-6062`, `app/api/admin_mcp.py:2035`). |
| `fact_*` | the knowledge graph | 5 tools — correct **by accident** |

[CC]'s globs work because `mcp__server__tool` has a prefix the MCP protocol
guarantees and `Bash(git diff:*)` matches command *content*. Agnes tool names
carry no such structure. **Rules must select on declared properties, not on
spelling.**

## 3. Design — the rules

### 3.1 Buckets and order

Each agent resolves to three ordered rule lists, evaluated **deny → ask →
allow, first match wins, specificity irrelevant** [CC]. No match falls through
to the **baseline** (§3.5).

`deny` keeps [CC]'s two strengths: a **bare tool-name deny hides the tool from
`tools/list`**; a **scoped deny leaves it listed and refuses the call**.

### 3.2 Selectors

A rule names **one** of:

| Selector | Form | Available in |
|---|---|---|
| Exact tool | `fact_search` | allow, ask, deny |
| Declared property | `is:read_only`, `is:mutating`, `is:destructive`, `is:admin` | allow, ask, deny |
| Passthrough source | `source:<mcp_source_id>` | allow, ask, deny |
| Passthrough tool | `tool:<tool_registry_id>` | allow, ask, deny |
| Glob over tool names | `semantic_*`, `*` | **deny and ask only** [CC] |

Properties compose by intersection when a rule lists more than one:
`is:mutating is:admin` selects mutating admin tools.

**Why ids, not names, for passthrough:** `exposed_name` is free text with no
uniqueness constraint, so a name-keyed rule is ambiguous by construction. Rules
store `tool_registry.id` / `mcp_sources.id` and the UI renders the display name.
This is the fix for rev 2's `mcp__jira__*` matching nothing.

**Unmatched-rule warning** [CC]: a rule selecting no known tool is surfaced —
at write time in the UI, at startup in logs, and in the `/agents` panel as a
`no longer matches anything` badge. A property selector never goes stale; an
exact name or id can, when a tool is unregistered.

### 3.3 `is:admin` must be declared, not inferred

`progressive_tool` (`src/mcp_tooling.py:209-245`) today takes `read_only`
(**required**, with the stated rationale that "a new tool cannot be added
without someone deciding"), `destructive`, `idempotent`, `open_world`, `title`.
There is **no admin property** — admin authority is implicit in which REST route
the tool self-calls, which is exactly why the `admin_*` prefix misses twelve
tools.

Add `admin: bool`, **required on the same grounds as `read_only`**, and a guard
test over `FOUNDATION_TOOL_NAMES`. Without it the property model inherits the
name model's hole and this revision buys nothing.

`is:mutating` is defined as `not read_only` — derived, never stored twice.

### 3.4 Argument conditions — ours, not a port

`fact_search` — no conditions. `admin_register_table(dry_run:false)` — a
condition on a top-level scalar argument, **available to `deny` and `ask` only**,
never `allow`. [CC]'s reason applies unchanged: *"An allow rule for one
parameter value wouldn't establish that the call is safe overall."*

Constraints, adopted from [CC]'s built-in-tool behaviour: direct fields only (no
nesting); one field per rule; `*` wildcard in the value; an absent field never
matches. Since this is our construct and not a port, it needs its own tests
(§10) rather than an appeal to [CC].

### 3.5 Layers, and the baseline

Highest first; **denied at any layer, allowable by none** [CC]:

1. **Instance policy** — admin-set, not overridable by an owner.
2. **Owner default** — every agent this owner runs.
3. **Per-agent rules**.
4. **Baseline** — `is:read_only` → **allow**; everything else → **ask**.

The baseline is what an agent with **zero rules** gets, i.e. every agent that
exists today. Combined with §3.6 it reproduces today's behaviour: in chat, reads
run and mutations raise a card; unattended, reads run and mutations are denied.

> **No backfill, no migration, no new mode value, no `agents` column.**

Rev 1 died partly here: its `tools_mode` column had no default that was both
safe and non-breaking, and its `'none'` value was rejected by
`_SCOPE_MODE_VALUES` and six other hardcoded lists. Rules in their own table
with a fall-through baseline have neither problem.

**"No rules" and "cannot read the rules" are different states** — rev 2
conflated them and its own §10 contradicted its §3.4:

| State | Resolution |
|---|---|
| No rows for this agent | **baseline** (§3.5) — the normal case |
| Rules table absent (DuckDB app-state instance) | **baseline**, once, with a startup log line |
| Query raised, table exists | **deny**, fail-closed, audited |

Without this split, a DuckDB instance denies every tool call, because the table
structurally does not exist there.

### 3.6 Mode is a property of the surface

| Surface | Mode | An `ask` match becomes |
|---|---|---|
| Interactive chat (web) | `default` | approval card, as today |
| Slack and other chat surfaces | `default` | card where the surface can render one |
| Scheduled run, agent API, delegated child | **`dontAsk`** [CC] | **deny** |

The owner does not choose the mode: choosing it per agent would let an owner
turn their own scheduled agent into an unattended auto-approver, which is the
property `dontAsk` exists to prevent.

**The un-allowable class** [CC]: under `dontAsk`, some tools are denied *even
when explicitly allowed*. Ours:

- `is:admin` — a restricted principal is refused by `require_admin` regardless
  (`access.py:525-529`), so allowing it unattended could only ever produce a
  confusing 403. Refuse the rule at write time instead.
- `is:destructive` — allowable interactively, never unattended. An owner who
  wants a scheduled deletion does it themselves.

This is the ceiling rev 2 was missing.

### 3.7 Rules never widen authority

A rule decides **whether to ask**, never **whether it is permitted**. Route-level
RBAC runs unchanged after every `allow`. Consequences:

- No new `ResourceType`, no `resource_grants` row, no "does the owner hold this
  tool" relation to invent — rev 1 needed all three and had none, and the
  write-gate it would have leaned on (`writer_can_access_item`) **fails open**
  outside `DATA_AUTHORITY_ITEM_TYPES`.
- An agent allowed `admin_register_table` on a schedule is **still refused**.
  §7's copy must say so, or an admin owner reads the greyed row as a bug.

## 4. Enforcement

```
decide(agent_id, tool_name, args, surface) -> allow | ask | deny
```

**Keyed on the session's `agent_id`, not on `AgentPrincipal`.** This reverses
rev 2's §9, which mandated teaching `agent_is_passthrough()` about permission
rules — security round 2 showed that fix is itself critical: an **admin owner
who adds one `deny` rule** would flip the identity path
(`broker.py:350`, `kai.py:826`) from a plain owner JWT to an `AgentPrincipal`,
and `require_admin` hard-denies those, **silently stripping every admin tool**.
`agent_is_passthrough` is left exactly as it is; the chat session already knows
its `agent_id` (it is on the session row) and that is what `decide()` reads.

Call sites, all server-side:

| Entry point | Note |
|---|---|
| MCP `tools/list` (SSE, Streamable, kai) | extend the existing filter; **remove the `if not universe` short-circuit**, which today returns the unfiltered list on an instance with no passthrough tools |
| MCP `tools/call` | **new** — this is the gate that makes it authorization rather than a UI filter. No generic call-path hook exists today; `install_tool_call_audit` enforces nothing. |
| Passthrough REST call endpoint | the path the docker harness's stdio MCP server forwards over |
| Approval gate | `ask` → card; `allow` → skip; `deny` → refuse. Ordering per [CC]: rules are evaluated regardless of what the in-sandbox gate returns, so a gate the sandbox hosts can never upgrade a `deny`. |

**Nothing is enforced in the engine.** `READ_ONLY_MCP_TOOLS`, which today
decides which tools raise a card, lives inside the kai service and **does not
exist in this repository**; the turn body Agnes sends carries no allowlist
(`kai_engine_provider.py:544-557`). After this change it is a UX hint.

**Nothing is enforced in the prompt** — §1.

**Known coverage limit:** the docker harness's 18 built-in stdio tools
(`cli/mcp/server.py`) do not pass any of the four seams; they arrive as broker
REST replays. That is §6, and the UI language in §7 is written to match.

## 5. In-flight: the card writes a rule

| Choice | Writes |
|---|---|
| Allow once | nothing |
| Don't ask again for this exact request | a per-agent rule keyed **tool + arguments** |
| Don't allow | nothing |

Arguments-keying matches the docker runner's existing `_session_approved`
behaviour; a per-tool key would make approving `delete(x)` pre-approve
`delete(y)`.

Three rules, and together they close the injection vector — a card whose content
the agent authored, in a product that ingests untrusted documents and
third-party skills:

1. **Offered only when the card can show the full scope of what the rule would
   allow** [CC]. The predicate, which rev 2 left undefined and reviews flagged as
   the resulting security boundary: **the rendered card must contain the
   complete argument set the rule will key on, untruncated.** Today's card
   truncates at 2000 chars — when truncation occurs, the option is not offered.
2. **Never offered on an unattended surface** — nobody to show it to.
3. **A card can only write a rule that affects interactive runs.** Arming a rule
   for scheduled runs requires the builder. An injected document can at most
   cause a human to allow something once, in a chat they are watching.

**Fix `allow_session` on the kai provider** in the same change, keyed the same
way, so one button label stops meaning two things.

## 6. The escape hatch — needs sign-off

`/api/broker/agnes-api` is a general `{method, path, body}` replay channel with
**no route allowlist**; its only content gate is the admin check at
`broker.py:428-439`. Tool names never enter it. The docker harness's built-in
tools and the `agnes` CLI both arrive this way.

This is structurally **our `Bash`**. [CC]'s answer is instructive: `Bash` gets
rules matched against the command *string*, and a rule over the primary content
field is **refused with a startup warning** because a compound command bypasses
it.

**Option A (recommended).** Give the channel its own selector —
`api:POST:/api/collections/*` — in `deny` and `ask` only. Match **after routing,
on the resolved route template**, not on the raw path, so normalization and
traversal cannot slip a rule; the existing admin gate already decides on
`target.path`, the canonical path the dispatch will use, and this must match at
the same point.

**Option B.** Route-allowlist the channel outright. Stronger; larger blast
radius for existing sandbox workflows.

**Option C.** Leave it, and say so in the UI.

Under every option the UI says *"what it does without asking"*, never *"all it
can do"*. Rev 1's Part II promised restriction it could not deliver; that is the
finding that killed it.

## 7. UI

**Naming: "Actions".** "Tools" is spent twice — MCP plumbing, and the builder's
existing **Capabilities** section (*"what it can do — the tools it can use,
plugins and skills"*, `agents.html:1315-1331`). "Permissions" is worse:
permissions belong to a person, and §3.7's invariant is that an agent has none
of its own. Rename the incumbent **Skills & plugins** (*what it knows how to
do*); add **Actions** (*what it does without asking*).

### 7.1 Plain sentences, detail behind a click (D2)

**No selector syntax on the panel.** Each rule renders as one sentence; the row
is clickable and the detail is where the machinery lives.

```
What it does without asking

  ( ) Ask before anything that changes something          ← every agent today
  ( ) Don't ask for the everyday things
  (•) Custom                                              3 rules

        Never deletes or removes anything, anywhere                    ›
        Reads the knowledge graph freely                               ›
        Files tickets in Jira without asking                           ›

                                                     [ + Add a rule ]
```

Clicking a row opens the detail — and this is the load-bearing part of D2:

```
  Never deletes or removes anything, anywhere

    Applies to        13 actions          [ show them ]
      Delete a knowledge digest · Remove a marketplace entry ·
      Migrate analytics storage · Unsubscribe from a data package · …

    Rule              deny  is:destructive
    Set in            Instance policy — you can't change this here
    Added             admin@example.com · 12 Aug
```

**"Applies to — N actions, show them" is the single most important element on
this screen.** Rev 2's `deny *_delete` was labelled *"never, on any surface"* and
matched **2** of 13 destructive tools; `admin_*` missed twelve admin-gated
tools; `mcp__jira__*` matched nothing, ever. A detail view that resolves the
selector against the live registry and lists the result turns each of those from
a production surprise into something visible while you write it. A rule whose
matched set is **empty** renders as a warning, not a row (§3.2).

The action picker behind `+ Add a rule` reuses the builder's existing searchable
modal, not a 102-row page.

**Criterion before this opens to non-admin owners (D1).** Round-2 UX walked a
business user through "post a weekly summary to Slack every Monday" and found
seven stalls, the terminal one being the rule editor. Admins can be expected to
read `deny is:destructive`; owners cannot. Before the audience widens, the
`+ Add a rule` flow must be authorable **without typing a selector** — pick
actions or a preset, and the sentence and rule are generated. Until then the
management routes stay `require_admin`.

**Labels are a schema gap.** `fact_neighbors` renders today as "Fact Neighbors"
beside a paragraph written at a model. Add required `owner_label` (imperative,
2–5 words) and `owner_hint` (one sentence naming the effect; for a mutating tool,
what it does *not* do) to `progressive_tool` alongside `admin` (§3.3), served
from one endpoint both the builder and the card read, so the two surfaces cannot
name the same action differently. **A label describes the tool's maximum effect,
never its most common one.** Admin-registered passthrough tools with no label
render with provenance, never a bare identifier:

> **`post_message`** · from **Slack** (added by an admin) — nobody has described
> what this does yet.  [ Ask an admin to describe it ]

**An inert rule must say why.** Deny-beats-allow is invisible otherwise:

> ~~allow `is:mutating`~~ — **overridden.** Your admin's policy denies
> `is:destructive` for every agent on this workspace, and a deny always wins.
> *Set in Instance policy · you can't change this here.*

**Provenance per rule**, because a rule you do not remember creating is the one
you need to find: *you · 12 Aug* vs *allowed in chat · 28 Aug* (linked to the
session). Plus an account-level "standing permissions" list across all agents —
per-agent lists cannot answer "what have I agreed to".

**Scheduled runs must report what they skipped.** This ships in the same change
or the feature is worse than nothing. `last_status` gains run outcomes
(`ok` / `ok_with_skips` / `failed`); the row names the skipped action in plain
language with an **`Allow it →`** link opening the editor pre-filled; and a
notification fires, because the recovery path is otherwise entirely pull-based
and nobody opens `/agents` on a Monday morning. `Boundaries` currently hard-codes
"Sensitive actions — Require confirmation", false for an unattended run; it must
read the agent's actual rules.

**Dead-end copy.** The admin case must say **"including you"** — an admin owner
who can demonstrably run `admin_register_table` in their own chat will otherwise
file the greyed row as a bug:

> ☐ **Register a source table** — *admin action*
> Admin actions can't be handed to an agent by anyone, including you.
> Do it yourself at /admin/tables.

**Scope honesty**, per §6, stated as what *is* guaranteed:

> These are the actions **Agnes will run without stopping to ask you**.
> Everything else pauses for your OK in chat, and is refused on a schedule.

## 8. Part I — the prompt fixes, demoted

Kept because an agent that believes a false thing wastes turns and misleads
users. **Not** authority mechanisms (§1).

- **P1** — resolve `is_admin` from `Admin`-group membership in
  `app/chat/workspace_prompt.py`, failing **closed**. Same for the empty
  `groups`.
- **P2** — **delete the branch.** The template makes a factual claim about who
  the reader is, so any upstream bug prints a confident lie; unbranched prose
  true for every caller cannot. Keep P1 anyway (the flag has other consumers).
- **P3** — stop naming `agnes admin …`; the binary is absent (127, not 403).
- **P4** — `server_info` returns the caller's **admin status**, so the agent
  looks its authority up rather than being told. Reviews called this the
  highest-value item in the document. **Email and groups are not part of it**:
  no self-scoped surface exposes either, so the tool would have had to invent
  them. (`is_admin` is read from `GET /api/me/effective-access` and is *absent*,
  never `false`, when that read fails — "could not tell" and "you are not an
  admin" must not collapse. The rendered workspace prompt still carries the
  email as `user.email`.) The tool previously advertised a `user_email` it read
  from `/api/me`, a route the app does not serve — never populated in
  production, while its transport-mocking unit test passed.
- **P5** — "no tool for this here", not "you lack permission":

  > When you have no tool for something, say the capability is not available
  > here and name where it is. Never explain a missing tool as a permissions
  > problem — you cannot tell the two apart from inside, and guessing wrong
  > tells an admin they are not one.

- **P6** — mirror P2/P3/P5 into `app/initial_workspace_default/CLAUDE.md`, the
  static fallback (sync-map row 133).

## 9. Delivery

### 9.1 Sequencing inside the one batch (D3)

One batch was chosen with the conflict risk stated. The order below exists to
manage that risk, not to re-open the decision:

1. **Labels and properties first, merged early.** `progressive_tool` gains
   `admin`, `owner_label`, `owner_hint` (§3.3, §7); ~102 call sites in a
   3 700-line merge magnet. Additive, independently safe, and useless to
   conflict over — get it onto `main` before the long-lived work starts, and
   rebase onto it. *Acceptance:* every name in `FOUNDATION_TOOL_NAMES` carries
   all three, guarded like `read_only`.
2. **Honest reporting** — scheduled-run outcomes, the skipped-action row, the
   `Allow it →` link, the notification (§7). *Acceptance:* a run that skipped an
   action never renders as success. This is deliberately early: it is the only
   part that is useful on its own, and without it every later part is invisible.
3. **Prompt fixes P1–P6** (§8). Independent of everything else.
4. **Rules: storage, `decide()`, the four seams** (§3, §4). *Acceptance:* the
   §10 ordering, layer, three-state and invocation-vs-listing tests.
5. **Management UI, admin-gated** (§7, D1).
6. **The card writes a rule** (§5), last, because it is the surface where a
   mistake becomes standing authority.

### 9.2 Co-edits — none optional

- **Do NOT change `agent_is_passthrough` / `agent_narrows`** (§4). Rev 2
  mandated it and that was a critical bug.
- **`agents.py` ↔ `agents_pg.py`** is a frozen pre-A3 pair: co-edit both, extend
  the cross-engine contract test. New tables are **Alembic-only** plus the
  `src/db_pg.py` model; no `src/db.py` ladder step. The rules feature is
  **PG-only**, so it must raise `RequiresPostgresBackend` → typed `501` on a
  DuckDB instance and be listed in `_PG_ONLY_ROUTE_EXEMPTIONS` — distinct from
  the §3.5 "table absent → baseline" path, which governs *evaluation*, not the
  management API.
- **Audit**: a rule-based refusal has no action string today
  (`mcp.passthrough_denied` is passthrough-only). Register one in
  `src/audit_events.py` `CATALOG`; a card-written rule needs its own, since
  `chat.approval_decision` under-describes creating a standing grant. The row
  must name the agent. Declare a posture in `src/audit_posture.py` for every new
  route.
- **REST × CLI × MCP** for the rules surface, or a stated reason.
- **CHANGELOG** `## [Unreleased]` bullet in the same PR.
- Tests use `shared_app`/`seeded_app`, never `create_app()`.
- **`progressive_tool` gains three required fields** (`admin`, `owner_label`,
  `owner_hint`) — ~102 call sites, one mechanical PR, guarded like `read_only`.

## 10. Test plan

Ordering and layers:

- A broad `deny` beats a narrow `allow`; a matching `ask` prompts even when an
  `allow` also matches.
- An owner cannot widen past instance policy — **both directions**: a deny at
  any layer is allowable by none, *and* an owner-default `allow` under an
  instance-policy `ask` still asks.
- An unanchored glob in `allow` is **rejected at write time** (§1.3).
- A rule selecting no known tool surfaces as a warning, not silently.

Enforcement:

- **Invocation refused independently of listing** — call a denied tool directly,
  bypassing `tools/list`. This separates authorization from a UI filter.
- **Declared equals enforced**, parameterized by provider — and **stated as
  scoped**: on `provider=docker` only the passthrough subset is reachable
  server-side (§4), so the test asserts that subset and the gap is documented
  rather than passing vacuously.
- `tools/list` no longer short-circuits on a passthrough-free instance. Note
  this also changes what non-agent MCP clients see.
- **Three-state resolution** (§3.5): no rows → baseline; table absent →
  baseline + log; query raises → deny. Rev 2's single "fail-closed" test
  contradicted its own baseline.

Ceiling:

- **A scheduled agent allowed `admin_register_table` is still refused** —
  **asserting the principal type the test runs under**, or an admin caller
  exercises the god-mode short-circuit and the test proves nothing.
- `is:admin` and `is:destructive` are **refused at write time** in an `allow`
  rule for the unattended path (§3.6).
- **An admin owner who adds a `deny` rule keeps their admin tools** — the
  regression test for rev 2's critical.

Card and unattended:

- "Don't ask again" is not offered when the card truncated the arguments (§5.1),
  and never on an unattended surface.
- A card-written rule affects interactive runs only.
- An allowed action runs unattended without a card; anything else denies, audits,
  **and surfaces in the run outcome** — auditing is not telling.
- Scheduled-run outcomes (`ok` / `ok_with_skips` / `failed`) and the notification.
- `allow_session` on kai raises exactly one card for two identical calls.

Prompt:

- P1/P2 drive `workspace_prompt`'s **real entry point** against a seeded admin
  and a seeded non-admin — the test that would have caught the original bug.
- No `agnes admin` string on either branch; P6's mirror stays in step
  (extend `tests/test_chat_answer_provenance_and_charts.py`).

## 11. Open questions

1. **§6 sign-off** — A, B or C.
2. **Instance-policy UI** — new admin page or a section on an existing one.
3. **Shared agents** — rules are owner-set; a viewer must see whose authority
   the agent runs on. The builder already renders non-owner views read-only.
4. **Action-rate limiting.** `every 0m` is a valid schedule
   (`src/scheduler.py:356-360`) and this design makes the unattended path the
   recommended one. Out of scope here, but it should not stay out of scope for
   long.
5. **Engine degradation** — confirm the kai engine treats a refused tool as an
   answer, not a transport error; the latter produces the silent-empty-turn
   failure this codebase has hit before.
