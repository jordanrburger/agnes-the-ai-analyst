# Chat landing — design rationale

Why `/chat`'s pre-conversation state resolves the way it does: the content
model, the gate every suggestion passes, and the state-by-state resolution.
Shipped in PR #2389; the audit that preceded it is in that PR's history rather
than here, since it was pinned to one commit and one local instance.

The rules it holds to: capability-derived, click = send, an agent switch always
refreshes, an empty instance tells the truth, cut the copy, progressive
disclosure.

## 0. The problems this answers

The audit these numbers come from lived in the PR rather than the repo; its
findings, so the `P<n>` references below resolve:

| | Problem |
|---|---|
| **P1** | An empty instance offers four confident questions about data it does not have. |
| **P2** | A member switching to an unscoped agent gets "No suggested actions yet — add more relevant sources and capabilities to your Stack", which is a dead end: they cannot connect a source. |
| **P3** | An admin switching to an unscoped agent gets a governance question ("Who can see what?") under the agent's name, on the landing page of a data product. |
| **P4** | "Partially set up" is invisible — the only instance gate is a table count, so a lapsed credential and a working source look identical. |
| **P5** | First visit is four stacked text blocks between the orb and the composer. |
| **P6** | Clicking a suggestion fills the composer and stops, so acting on it costs a second gesture. |
| **P7** | Dead code: unrendered admin tasks, task-dialog CSS, an empty `TASKS` fallback. |
| **P8** | A redundant affordance at the top of the suggestions area — the "Suggested for you" heading, which labels what is self-evidently a list of suggestions. |

---

---

## 1. The content model

The screen is seven slots. Every state below is a different *resolution* of
the same seven, never a different layout — that is what keeps an agent switch
a recompose rather than a page swap.

| # | Slot | Always? | Content |
|---|---|---|---|
| 1 | Greeting | yes | "Good morning, {first name}" |
| 2 | Orb | yes | brand mark, focal point |
| 3 | **Identity** | yes | agent name. A *switcher* only when ≥2 agents; plain text otherwise (already true — verified). Always the page's `<h1>`. |
| 4 | **Description** | yes | the agent's `role`; the product sentence for the default agent |
| 5 | **Reach** | yes | what this agent can see — or why it cannot see anything |
| 6 | Composer | yes | the primary affordance |
| 7 | **Suggestions** | conditional | 0–4 cards, hard cap, no expansion. **No section label** (removes the redundant top affordance, P8) |

Slot 8, the one-time "take Agnes to your tools" line, is unchanged from
today and out of scope here.

### Copy cuts (P5)

First visit currently stacks description + reach + lede + trust between the
orb and the composer. New rule:

- **The trust line is removed entirely.** It was an unverifiable claim and it
  is the fourth text block in a row.
- **The product line appears only when the description does not already carry
  it.** Concretely: on the **default agent** the description *is* "what Agnes
  is for", so no extra line. On a **named agent** the description is about the
  agent, so a first-time reader gets one short product line beneath it.

Net first-visit copy: greeting + name + description (+ one line, named agents
only) + reach. Two text blocks for the common case, down from four.

---

## 2. Readiness — the gate every suggestion passes

A suggestion is offerable only if **the package it came from** is ready. Two
checks, resolved per package:

| Check | Resolves via | Fails when |
|---|---|---|
| holds tables | `data_packages_repo.list_tables(pkg_id)` | package authored, nothing in it |
| sources readable | each table's `connection_id` → `_can_read` (`app/services/admin_dashboard.py:318`) | credential missing or revoked; tables left over from an old sync |

**One small repo change is required.** `list_tables(pkg_id)` today projects
only `{id, name}` (`src/repositories/data_packages_pg.py:369` and its DuckDB
sibling) — it drops `table_registry.connection_id`, which is the join key to
source health. Adding that column to the projection is the whole of it, in
both siblings plus the contract test, per the parity rule. Without it there is
no way to tell whether a specific package's data is readable, only whether
*any* source on the instance is.

**Per package, not per instance.** This is stricter than the instance-wide
`sources_unhealthy` count the admin dashboard uses, and it is the whole of P4: a package carrying authored
`example_questions` while holding no readable tables produces a confident,
specific, unanswerable prompt — worse than the generic ones this effort set
out to remove.

**Fail closed.** Unknown readiness (a repo read raised) is treated as *not
ready*: the question is withheld, never shown with a caveat.

---

## 3. Where suggestions come from

**Admin-authored `example_questions` on each data package**, gated by RBAC reach
∩ agent scope ∩ readiness (§2) and by the capability the *source kind* implies —
no per-question tagging, because the kind implies the capability:

| Source kind | Implied requirement |
|---|---|
| `data_package` | `query` + a readable source |
| `collection` | `collection_get` / `collections_search` |
| `memory_domain` | `knowledge_search` |
| `metric` (fallback) | `glossary_search` / `get_semantic_context` |

Resolved server-side in the existing render pass and embedded, so there is no
latency and no cost, and a failure degrades to fewer suggestions rather than to
wrong ones.

Two alternatives were considered and rejected. **Per-question declared
requirements** (`requires: ["query", "plugin:x"]`) means migrating a live field
and more authoring burden for a case the kind-implication already covers;
additive later if a real case needs it. **LLM-generated per agent, cached**
reintroduces the original bug at higher cost — a generated question naming a
column that does not exist is exactly the unanswerable prompt this work removes
— and making it safe means validating each one, which is a second round trip per
question. Revisit only if authored coverage proves inadequate, and then with
validation mandatory.

The weakness of the authored-only approach is cold start, and it is real: on an
instance where nobody has written `example_questions` the slot is empty and
stays empty. Two things shipped against it — questions derived from the metric
definitions, and an authoring field in the package builder — but neither makes
authoring happen.

---

## 4. API shape

### `GET /api/v1/agents/{slug}/capabilities`

`slug` accepts the reserved value `default` for the plain chat, whose reach is
the caller's own reach.

```jsonc
{
  "agent": {
    "slug": "revenue-retention", "name": "Revenue & Retention",
    "role": "Answers questions about recognized revenue…",
    "scope_mode": "selected",          // "all" | "selected"
    "is_default": false
  },
  "reach": [
    { "kind": "data_package", "id": "pkg_8143", "name": "Revenue Core",
      "ready": true,  "blocked": null,               "tables": 12 },
    { "kind": "data_package", "id": "pkg_5c62", "name": "Customer 360",
      "ready": false, "blocked": "source_unreadable", "tables": 9 }
  ],
  "tools": {
    "resolved":    ["catalog", "schema", "query", "glossary_search"],
    "unavailable": [{ "name": "web_search", "reason": "plugin_not_granted" }]
  },
  "starters": [
    { "id": "pkg_8143:0",
      "text": "What was net revenue retention last quarter?",
      "source": { "kind": "data_package", "id": "pkg_8143", "name": "Revenue Core" },
      "requires": ["query"],
      "variables": [] },
    { "id": "pkg_a0a3:1",
      "text": "How many sessions came from paid search in {{period}}, by country?",
      "source": { "kind": "data_package", "id": "pkg_a0a3", "name": "Web Sessions & Traffic" },
      "requires": ["query"],
      "variables": [{ "name": "period", "hint": "last week" }] }
  ],
  "computed_at": "2026-09-10T08:00:00Z"
}
```

**`blocked` vocabulary (closed):** `no_tables`, `source_unreadable`,
`not_granted`, `unknown`.

**Where `tools.resolved` comes from — this is the new backend work.** Compose,
in this order, then intersect with `AgentPrincipal.intersection`:

1. `FOUNDATION_TOOL_NAMES` (`app/api/mcp/foundation_tools.py:110`) — the
   instance-wide floor
2. the agent's `plugins` / `plugins_mode`
3. `_visible_passthrough_tools(user)` (`app/api/mcp_passthrough.py:107`)

Nothing composes these today (confirmed in the audit); this endpoint is the
first place that would.

**RBAC:** owner-or-shared read on the agent; `default` is self-scoped. Reach
and starters are already caller-filtered by construction.

**Audit posture:** a read, no cataloged action — declare an exempt reason in
`src/audit_posture.py` per the repo convention.

### How the chat page consumes it

**It does not fetch on first paint.** The same resolver runs in the existing
`/chat` render pass and embeds every agent's block, as today
(`#chat-agent-reach-data`). Switching is therefore instant and needs no
loading state.

The endpoint exists for (a) an agent created *after* page load, which has no
embedded entry and is fetched on demand, (b) the agent builder's preview, and
(c) CLI/MCP parity.

---

## 5. State-by-state resolution

Resolution is deterministic. Read top to bottom; the first matching rule wins.

### Slot 5 — Reach

Blocked packages are an infrastructure fact. **Admins see why; members don't**
(decided). But a member still has to know the agent can't answer, or the
screen lies to them, so the *fact* survives for both and only the *diagnosis*
is admin-gated.

| Condition | Admin sees | Member sees |
|---|---|---|
| scope `selected`, ≥1 ready package | ready names + `"{N} unavailable"` (muted, `title` names the source) | ready names only |
| scope `selected`, **all blocked** | *"Its data is unavailable — {source} can't be read"* | *"Its data isn't available right now."* |
| scope `selected`, **zero items** | *"No data assigned to this agent yet."* (**P3 fix**) | same |
| scope `all`, instance ready | *"Everything you can reach"* | same |
| scope `all`, instance empty | *"Nothing connected yet"* | same |

The member's all-blocked line is my call, not yours — you said blocked
packages are admin-only, which settles the *count* and the *reason*. Silence
in the all-blocked case would leave a member staring at an agent with a name,
a description, no data line and no suggestions, which reads as broken rather
than as temporarily unavailable. If you'd rather they see nothing at all, it's
one line to cut.

### Slot 7 — Suggestions

| Condition | Renders |
|---|---|
| ≥1 offerable question | up to **4** cards. Surplus is dropped, not linked (§7). |
| instance empty, admin | **setup questions** (existing `ADMIN_ZERO_TASKS`) |
| instance empty, member | **access questions** (existing `MEMBER_ZERO_TASKS`) |
| agent scope `selected`, zero items | **nothing** + the note in slot 5 |
| agent scope `selected`, all blocked | **nothing** + the note in slot 5 |
| authored coverage zero, instance ready | **metric-definition questions** (fallback) |
| none of the above | **nothing.** No empty panel, no placeholder. |

**The empty panel is deleted.** "No suggested actions yet — add more relevant
sources and capabilities to your Stack" is a dead end for a member (P2) and
noise for everyone; when there is nothing to suggest the slot collapses and
slot 5 carries the explanation.

### The significant states

| # | Role | Instance | Agent | Visit | Renders |
|---|---|---|---|---|---|
| 1 | any | ready | default | first | greeting · Agnes · product sentence · "Everything you can reach" · composer · 4 questions |
| 2 | any | ready | default | returning | as 1, identical (nothing to cut — 1 has no extra line) |
| 3 | any | ready | scoped-ready | any | agent name · role · its package names · composer · **its** questions |
| 4 | any | ready | scoped-ready | first | as 3 + one product line under the role |
| 5 | any | ready | scoped-**blocked** | any | agent name · role · the all-blocked reach line, **admin/member split above** · composer · **no suggestions** |
| 6 | any | ready | scope `selected`, **zero items** | any | agent name · role · *"No data assigned to this agent yet."* + **Add data** · **no suggestions** |
| 7 | any | ready | scope `all` | any | agent name · role · "Everything you can reach" · the **default** question set |
| 8 | **admin** | **empty** | any | any | "Set up Agnes for your team" · one line · **[Add your first data]** · composer · **setup questions only** |
| 9 | **member** | **empty** | any | any | "Nothing is connected here yet" · *"Your admin connects the data — until then I can answer from general knowledge."* · composer · **access questions only** (**new — members get no empty treatment today**) |
| 10 | admin in view-as / elevation paused | any | any | any | resolves as **member** — `is_user_admin` is False. No separate design. |
| 11 | any | **partial** (P4) | default | any | as 1, but questions from blocked packages are withheld. Admin also sees the "{N} unavailable" mark; member sees only the ready names. |

State 6 has **one** branch, not two. Agents are owner-only today —
`agents_repo().list_for_user()` is `WHERE owner_user_id = ?`
(`src/repositories/agents.py:192`), and the chat page has no other source — so
the person looking at an under-configured agent is always the person who built
it. The line is *"No data assigned to this agent yet."* + **Add data** →
`/agents/{slug}`, unconditionally.

**Assumption, worth a note:** if agents ever become shareable, a second branch
comes back for the non-owner, who can't act. Nobody's name appears in the copy
either way (decided).

### Async states

| State | When | Renders |
|---|---|---|
| **Loading** | only when the embed misses (agent created after page load) and the endpoint is fetched | 4 skeleton cards at the real card height, ~120px block, no layout shift. `aria-busy="true"`. |
| **Error** | fetch fails or times out (2s) | no suggestions, no error card. Reach line falls back to *"Everything you can reach"*. A failed suggestion fetch must never produce a visible error — nothing was promised. |
| **Zero** | resolution yields nothing | slot collapses. Slot 5 explains. |

---

## 6. Click behaviour

**Default: send immediately.** `_runAction` submits; no prefill, no extra click.

**Exception: a question with a declared variable.** Detected by `{{name}}` in
the authored text — so the *author* decides, per question, and the exception
cannot become the default by drift.

| Authored text | Click does |
|---|---|
| `Which accounts churned last quarter?` | **sends** |
| `How many sessions came from paid search in {{period}}, by country?` | **prefills**, with `period` selected so typing replaces it |

Backward compatible: every existing plain string sends. A question with a
placeholder renders it visibly distinct in the card (dotted underline) so the
reader knows before clicking that this one will need a word.

---

## 7. The cap

**Four cards, hard.** Two clean rows of the existing 2-column grid; three
leaves a ragged half-row.

**No expansion control** (decided). When more than four are offerable, the
surplus is dropped silently — no "more", no count, no link to a longer list.
The slot is a way in, not an index; a reader who wants the full picture goes
to the Library, which is what it's for.

Ordering therefore matters more than it would with an expander. Stack-first,
then round-robin across packages so one well-authored package can't take all
four slots — the round-robin already ships on this branch
(`_chat_default_starters`).

This retires rule 6 as originally framed. Progressive disclosure still holds
in the sense that matters — the screen shows more as the instance gains
capability, and nothing before then — it just isn't an expand/collapse
control.

---

## 8. What Phase 3 would change, per state

Ordered for reviewable, independent diffs.

| # | Change | Files | Fixes |
|---|---|---|---|
| 0 | `list_tables()` projects `connection_id` (both repo siblings + contract test) | `data_packages.py`, `data_packages_pg.py`, `tests/db_pg/` | unblocks 1 |
| 1 | Per-package readiness gate in the resolver | `app/web/router.py` (`_chat_default_starters`, `_chat_agent_reach`) | P1, P4 |
| 2 | Zero-data precedence: readiness gate runs *before* starters win | `chat_dashboard.js` (`updateDashboardSuggestions`) | **P1** |
| 3 | Reach-line variants + unscoped note | `chat.html`, `chat.js` (`_renderAgentHero`), `style-custom.css` | P2, P3 |
| 4 | Delete the empty panel and the section label | `chat.html`, `chat_dashboard.js/.css` | P2, P8 |
| 5 | Click = send; `{{var}}` prefill exception | `chat_dashboard.js` (`_runAction`) | rule 2 |
| 6 | Copy cut: drop trust line, conditional product line | `chat.html`, `router.py` | P5 |
| 7 | Member empty-instance state (lift the admin-only gate) | `router.py` | rule 4 |
| 8 | `GET /api/v1/agents/{slug}/capabilities` + tool composition | new `app/api/agent_capabilities.py`, `audit_posture.py`, route-coverage + api-reference registries | rule 1 |
| 9 | Delete dead code | `chat_dashboard.js/.css` | P7 |

Items 0–7 need no new endpoint (0 is a one-column repo projection; the rest is UI). Item 8 is the backend addition and
is independently shippable.

---

## 9. Decisions and what's still open

Decided 2026-09-10:

| | Decision |
|---|---|
| Metric fallback | **Keep.** When no reachable package has authored questions, offer the definition lookups rather than an empty slot. |
| Blocked packages | **Admins only.** The count and the reason are admin-gated; see the reach table for the member's line. |
| Naming an owner | **Never.** Moot today anyway — agents are owner-only. |
| Card count | **Four.** |
| Expansion | **None.** Hard cap at four, surplus dropped. Rule 6 retires as an expand control. |
| Recipes | **Parked**, not rejected. |

Still open:

1. **The member's all-blocked line** (§5). My call, not yours — flagged there.
   Cut it if you'd rather members see nothing.
2. **Recipes.** Admin-authored runnable analyses are RBAC-registered and would
   be the strongest "worked example you can fork", but they aren't questions,
   so they need an affordance of their own rather than a fifth card. Parked
   until the question slot is proven.
3. **Cold start** is the one weakness of the authored-only approach (§3, option
   A): on an instance where no admin has written `example_questions`, the slot
   is empty and stays empty. Nothing in this spec fixes that, and I don't think
   it should — it's an admin-onboarding problem, and worth watching once this
   ships to see whether authoring actually happens.
