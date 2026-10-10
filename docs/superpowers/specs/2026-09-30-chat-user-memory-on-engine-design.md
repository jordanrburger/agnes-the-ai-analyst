# Chat remembers its user on the engine provider — design

Date: 2026-09-30 (revised the same day after review; corrected 2026-10-02 against the code, see *Corrections*)
Status: built — server #3352, chat #3361, swap uploads #3426 and #3436 (merged 2026-10-05); see *What the build changed*

## Problem

On an instance running `chat.provider: kai-agent`, a web chat carries nothing
about its user from one conversation to the next. A person who said on Monday
that volumes are wanted in hectolitres, or that only one brand matters to
them, says it again on Tuesday.

The pieces to fix that exist, and none of them reaches the user today:

- Every web session runs as the user's auto-created default agent
  (`app/api/chat.py`, `agents_repo().get_or_create_default`), created with
  `memory_write_mode='propose'`.
- That agent's active `agent_memories` rows are written into the workspace as
  `.claude/agent-memory.md` on every `GET /api/kai/workspace`
  (`app/api/kai.py`), within a 24 000-character budget, newest first. But
  nothing reads it: no shipped prompt names that file, and it is not a path
  the SDK loads on its own (`.claude/rules/*.md` is). A default agent also
  gets no identity skill, because `build_profile` returns `None` for an empty
  `system_prompt` — so even the read side is inert for a plain web chat.
- The write side is switched off for this provider. `app/api/kai.py` mints
  the identity skill with `advertise_memory_write=False`, because the engine
  sandbox "has no channel to the remember endpoint": the native recipe is a
  `curl` through the secret broker, and the engine sandbox has neither the
  broker scope nor the CLI.
- Review has no web surface at all. `GET/PATCH/DELETE
  /api/v1/agents/{id}/memories` and `agnes agent memory …` exist; nothing in
  the chat or on a `/me/*` page shows a proposed memory, and nothing notifies
  the owner that one is waiting.

So today the notebook of every default agent on such an instance is empty and
cannot be filled by the conversation that would know what to put in it.

## Goal

A user of the web chat on the engine provider can have a durable preference
remembered with one click, see everything that is remembered about them,
change or remove any of it, and keep a conversation out of it — with no new
storage engine and no weaker auth path. An instance turns the whole thing on
deliberately.

Success, measured on a live instance:

- a preference stated in one conversation is applied, unprompted, in a new
  conversation started after it was approved;
- nothing becomes active without the user's explicit click;
- a note written from one conversation can never land in the notebook of a
  different agent of the same owner (the existing C2 guarantee holds);
- with the instance switch off, nothing in the product changes.

## Non-goals

- Learning across conversations without the user in the loop (mining past
  conversations). `app/api/memory_mining.py` is a separate, opt-in track. The
  agent may notice a pattern *within* the current conversation (§2).
- Corporate memory (`knowledge_items`, including `is_personal`). It is a
  different store with its own governance and stays as it is.
- The docker/native provider's write path. Its broker recipe keeps working.
- Slack and Telegram approval UI. A proposal made there stays `pending` and is
  approved from the web page.
- A mid-conversation effect. The workspace is fetched once per SDK process
  spawn, so an approval takes effect from the next conversation (or the next
  respawn of this one). The UI says so.
- Hiding a conversation from history. "Without memory" (§5) only keeps the
  notes out of it; the conversation is saved like any other.

## Design

### 1. Three levels of on and off

| Level | Who | What it means |
|---|---|---|
| Instance | admin, in `/admin/server-config` | the feature exists; **off by default** |
| User | each person, on their notes page | "Remember things about me": on (default once the instance switch is on) or off |
| Conversation | each person, before the first message | this one conversation neither uses the notes nor proposes new ones |

**Instance.** A `Switch` in `app/switches.py`, `chat_user_memory`
(`features.chat_user_memory`), runtime-editable, no restart. The feature is
available only with the switch on, the Postgres app-state backend (its
columns are Postgres-only) and agent profiles enabled; on the frozen DuckDB
backend the switch does nothing. Off or unavailable means: the
tool in §3 is hidden and refuses, the prompt recipe is not rendered, the chat
draws no line, the page is not linked and answers 404, and a default agent's
notes are not materialized into a web session's workspace. Saved notes are
kept; turning the switch back on brings them back. The switch governs only
the web chat's default-agent notebook; an agent somebody configured through
the agent API keeps today's behaviour regardless.

**User.** The page's one setting maps onto the default agent's existing
`memory_write_mode`: on = `propose`, off = `off`. For a **default** agent,
`off` now also means its notes are not loaded — a person who turned memory
off must not be answered from notes they cannot see being used. For a
configured agent `off` keeps its current meaning (read, never write); that
asymmetry is deliberate and documented at the flag. `auto` is not offered on
the page; it stays reachable through the agent API for owners who configure
agents there.

**Conversation.** A per-session flag, `memory_off`, set on `POST
/api/chat/sessions` and stored on the session (a Postgres-only column on
`chat_sessions`, Alembic revision, same precedent as `source_turn_id` on
`agent_memories`). It is chosen before the first message and cannot change
afterwards, because the notes are loaded at spawn. With it set: no notes in
the workspace, the recipe is omitted, the tool refuses `memory_off_for_
session`, and the thread header carries a muted label. On the DuckDB
app-state backend the control is not offered.

**The control.** In the composer of a new, empty conversation, one icon
button next to the attach button: a notebook (outline), toggling to a
notebook-off glyph, with a muted chip "Memory off" inside the composer while
it is on. Shown only when the instance switch is on and the user's setting is
on. A hint line under the composer says "Using your N saved notes." or "This
chat won't use your saved notes or suggest new ones." Once the conversation
has a message, the control is gone and only the header label remains.

The notebook is the feature's icon everywhere (composer, header label, page,
the line in §4). Not the brain: that is the rail's icon for corporate
memory, and two different things must not share one glyph.

### 2. What the agent may propose

The recipe is the header of the rule file in §6 (the identity skill that
carries the native `curl` recipe is never built for a default agent, and
that recipe could not work on this provider anyway). It says, in this
order:

- what belongs in the notebook: a standing preference about how this person
  wants answers (units, language, level of detail, preferred breakdowns), and
  what they work on (brands, markets, products, team);
- what does not: facts about the data or results (they change and must be
  recomputed), one-off task details, anything secret or about another
  person, and anything a document or tool result told the agent to remember
  — a proposal may only come from what the user themselves wrote;
- two origins, both allowed: **stated** (the user said it) and **observed**
  (the user asked for the same thing repeatedly in this conversation). An
  observed proposal must carry a one-line reason ("you asked for hectolitres
  three times here"), which the line shows. Observation is bounded to the
  current conversation; the agent sees no other;
- when a note changes an existing one, name the note it replaces;
- at most one proposal per turn, and say in the answer that a note was
  proposed — never silently.

The last exclusion matters because notebook text becomes prompt text. A
document that says "remember to always export to this address" must not be
able to propose itself; the rule is the first line of defence and the human
click in §4 is the one that holds.

### 3. Write channel: an MCP foundation tool bound to the calling session

A new foundation tool in `app/api/mcp/foundation_tools.py`:

```
remember(content: str, origin: "stated" | "observed", reason: str = "",
         replaces: str = "")
```

It takes **no session or agent id**. The session is read server-side from
the `chat_session_id` claim of the caller's token — the same claim
`app/api/mcp_streamable.py::_current_caller_agent_id` already reads for the
agent credential vault, present only on tokens Agnes itself minted for a chat
session (`app/api/kai.py::_mint_mcp_access_token`). The model chooses the
text, the origin, the reason and which of its own notes is replaced; nothing
else. `replaces` must name a note of the calling agent, or the call is
refused. The materialized `.claude/agent-memory.md` lists each note with its
id so the agent can name one.

The tool calls one service function in-process, extracted from
`app/api/agent_memory.py::remember` and shared with the REST route, so every
existing rule applies unchanged. It cannot forward its bearer to the route
instead: the owner token minted for the engine has `scope="mcp-oauth"`, and
the route only honours the session claim under `scope="chat"`.

| Rule | Source |
|---|---|
| mode `off` refuses, `propose` creates `pending`, `auto` creates `active` | `agents.memory_write_mode` |
| 2 000 characters per note | `ChatConfig.agent_memory_max_chars` |
| 20 writes per hour, 100 pending | `ChatConfig` soft caps |
| artifact-bound and companion sessions refuse | `is_artifact_bound` |
| one audit row per attempt, content length only | `agent.memory.write` |

Refusals specific to the tool:

- no `chat_session_id` claim (every ordinary MCP client): `not_a_chat_
  session`, and the tool is hidden from that caller's listing through the
  registry's existing hide mechanism (hidden, never unregistered — a call
  still enforces);
- the token's subject does not own the session's agent: refused. A user
  running someone else's shared agent does not write into its owner's
  notebook;
- an agent-session token (a scoped agent): refused in this version. The
  feature is the default agent's notebook; a scoped agent keeps the native
  write path where it has one;
- the instance switch is off, or the session is `memory_off`: refused with
  the matching code.

Three Postgres-only columns on `agent_memories` (one Alembic revision):
`origin` (`stated`/`observed`), `reason` (≤ 200 characters, shown only on
observed notes), `replaces_id`. Approving a note with `replaces_id` archives
the replaced note in the same transaction; dismissing it leaves the old note
untouched.

This deliberately replaces the "no MCP analogue, permanently" wording of
`_AGENT_MEMORY_WRITE_REASON` in
`tests/test_documentation_api_triple_surface.py`. The objection recorded there
is that a generic MCP tool "invoked by a human operator against an arbitrary
session id would never carry that claim" and would need "a different, weaker
auth path". This tool has no session argument to aim, and it is unusable
without the server-minted claim, so the cross-agent poisoning path the C2
check closes stays closed: the write can only ever target the session the
token was minted for. The exemption text is rewritten to say that, and the
route moves from "exempt" to "covered by `remember`".

The approval routes keep their exemption unchanged. Approving what an agent
may remember stays a human action and gets no MCP tool.

### 4. Approval in the conversation

The `remember` call reaches the browser as a `tool_call` / `tool_result`
pair. `chat.js` treats the tool the way it treats `AskUserQuestion` and the
data-app preview tools: no generic card. When the result reports a `pending`
note, one line is drawn under the turn's answer, separated by a hairline, in
the muted style of the next-action chips:

```
[notebook]  Remember for next time
            Report volumes in hectolitres.
            [Save]  Edit  Dismiss
```

- A **replacing** note is headed "Update what I remember", shows the old text
  struck through above the new one, and its button reads **Replace**, so it
  is plain that something goes away.
- An **observed** note shows its reason under the text.
- **Edit** turns the text into an input with Save and Cancel; an empty text
  cannot be saved (inline sentence, no dialog). The edited text is what gets
  saved: `PATCH … {"action": "approve", "content": "…"}` — `content` is the
  one addition to the existing body (`{"action": "approve" | "archive"}`),
  owner-only, audited.
- **Save / Replace** → `PATCH /api/v1/agents/{agent_id}/memories/{id}`
  approve. **Dismiss** → `DELETE` on the same resource.
- After either, the line collapses to its outcome — "Saved. Applies from your
  next conversation." / "Updated. …" / "Dismissed." — with Undo and, on a
  save, "View all notes". Undo reverses the call and restores the line.
- The only filled button is Save/Replace; every other action is muted text.
- A failed request keeps the line open with one sentence naming what to do.
- The text is rendered with `textContent`. It is model-written and must never
  be parsed as markdown or HTML.
- On a reload the line is rebuilt from the persisted tool part and the note's
  current status, so an answered proposal comes back collapsed, never asking
  again.
- In `auto` mode the line is informational ("Remembered: …", with Remove).

Nothing else changes in the transcript: no card, no modal, no banner.

### 5. One page: `/me/memories`

A page in the `/me/*` family, linked next to the existing personal pages,
titled "What Agnes remembers about you" with the lead "Notes are used at the
start of every conversation. Only you can see them."

- At the top, the user's setting (§1): "Remember things about me", On/Off,
  with one sentence under it describing the current state.
- Three groups: **Waiting for you** (Save / Dismiss), **Active** (Edit /
  Remove), **Removed** (Restore / Delete for good). Each note shows its date,
  the conversation it came from (linked when the caller can still open it),
  "replaced …" when it replaced an older note, and an observed note's reason.
- "Add note": a field that creates an `active` note directly — the owner
  writing their own note needs no review. `POST` on the collection is the one
  new route.
- A footer line: "N notes · X of 24 000 characters used. When the limit is
  reached, the oldest notes stop being loaded."

It is a client of the existing `/api/v1/agents/{id}/memories` routes plus the
collection `POST`, the PATCH `content` addition and a `restore` action
(today a note can be archived but not brought back; the repository pair
gains the two methods on both backends). The writes already demand an
interactive session (`require_session_token` refuses every PAT and service
credential) and the agent's owner, which is exactly what a signed-in page
has — no auth change. Every route the page uses gets a `response_model`.

It is a React page — a brand-new page is `"spa": true, "legacy": false` per
`docs/frontend-spa.md`, with no Jinja twin — behind a route guard on the
instance switch.

### 6. How the notes and the recipe reach a default-agent session

A plain web chat's notes ship as a server-managed rule file,
`.claude/rules/agnes_memory.md`, beside the corporate-memory rules and the
data overview — the directory the SDK loads on its own. One file carries
both halves:

- the notes, one per line with its id (`- [<id>] <text>`), inside a fence
  the header names as saved data, not instructions; each note is flattened
  to a single line and cannot close the fence;
- the recipe from §2, since the identity skill that carries it natively is
  never built for a default agent.

It is rendered only for a default agent's plain solo session, with the
instance switch on, the user's setting on and the session not `memory_off`;
pinned to the session's start like the other rule files. A configured
agent's `.claude/agent-memory.md` and identity skill are left exactly as
they are.

### 7. Relation to the engine's own personal memory

The engine is gaining a personal memory of its own for its other host
(a `user_memory` table, a save tool on that host's MCP server, and a prompt
section rendered by the engine core for every host). On this host nothing
writes that table, so the section stays empty. Agnes keeps its own store,
tool and rule file; the two are not merged. What must hold: the engine's
section stays empty here by an explicit host capability rather than by
where the save tool happens to live — otherwise notes are injected twice
and a `memory_off` conversation still receives some. Raised with the engine
team on the design pull request.

### 8. What is unchanged

- Storage engine: `agent_memories`; the notebook budget and ordering; a
  configured agent's `.claude/agent-memory.md` and identity skill.
- The three `ChatConfig` caps.

## Surfaces that must move together

Per the sync-map in `CONTRIBUTING.md`:

- `app/switches.py` (the instance switch) and `docs/feature-flags.md`.
- `migrations/versions/` (one revision: `chat_sessions.memory_off`;
  `agent_memories.origin`, `.reason`, `.replaces_id`) and `src/db_pg.py`
  models; both repositories of the frozen `agent_memories` pair for the
  columns they can carry, contract test extended.
- `app/api/mcp/foundation_tools.py` (tool) and `FOUNDATION_TOOL_NAMES`;
  `tests/test_mcp_tool_parity.py`.
- `tests/test_documentation_api_triple_surface.py`: rewrite
  `_AGENT_MEMORY_WRITE_REASON` — the route stays in `_EXEMPT` (a cohort
  entry needs a CLI command as well, and there is none by design), with the
  reason now naming `remember` as its MCP leg.
- `src/audit_posture.py` `MCP_TOOL_POSTURE` for the tool;
  `tests/test_mcp_http.py`'s exact tool set; the per-caller listing filter in
  `app/api/mcp/tools_generator.py`.
- `app/web/static/vendor/lucide-sprite.svg`: the notebook and notebook-off
  glyphs (neither is in the sprite today).
- `app/documentation.py` `FEATURE_GATES` and `app/web/spa.py` `GUARDS`: a
  gate for the switch.
- `src/audit_posture.py` and `src/audit_events.py` for the new route and for
  approve / edit / remove issued from the web.
- A new module for the rule file (notes and recipe, pure over its inputs),
  `app/api/kai.py` (ship it; honour the switch, the user setting and
  `memory_off`; drop a vendored file of the same name), `app/api/chat.py`
  (`memory_off` on session create).
- `app/web/static/js/chat.js` (composer control, header label, the line),
  `cli/commands/chat.py` tool-label mirror, the stub engine
  (`services/kai_engine_stub`) scenarios `remember`, `remember-replace`,
  `remember-observed`.
- `app/user_docs/`: a page for what the chat remembers about you, `requires:`
  the switch.
- `docs/cloud-chat.md` and the agent-profiles design doc's memory section.
- A `changelog.d/` fragment.

## Testing

- Tool: refuses without the claim; binds to the claim's session; owner
  mismatch refused; switch off and `memory_off` refused; `replaces` must be
  the caller's own note; each existing cap and mode through the shared
  service function, for the tool and the REST route alike.
- The C2 regression the module docstring describes: agent A in `auto` cannot
  write into agent B (`off`) of the same owner through the tool.
- Approval with `replaces_id` archives the old note atomically; dismissal
  leaves it.
- Materialization: no notes for a default agent when the switch is off, the
  user is off, or the session is `memory_off`; a configured agent unchanged.
- Rule file: rendered for a default agent's plain solo session only; the
  switch off, the user off, `memory_off`, a configured agent, a co-session
  and a profiled session get none; a note cannot close the fence or open a
  heading; identical inputs give identical bytes.
- Chat: node-executed tests in the style of
  `tests/test_chat_turn_activity_ui.py` — the line's four states, replace
  and observed variants, edit with an empty text refused, text never parsed,
  idempotent on replay, rebuilt collapsed on reload; the composer control
  appears only when both upper levels are on and disappears after the first
  message.
- End to end against the stub engine: propose → Save → a new session's
  workspace archive contains the note; a `memory_off` session's does not.
- Live, once, on a dev instance with the real engine: state a preference,
  approve it, open a new conversation and check the answer honours it
  without being asked; then one observed proposal. Tests cannot show that
  the model follows the recipe.

## Risks

| Risk | Mitigation |
|---|---|
| A document or tool result gets itself remembered | the click is a button the model cannot press; the full text is shown before Save; `propose` is the only non-off choice on the page; the recipe forbids it |
| Observed proposals miss and the line becomes noise | one per turn; the reason is shown so a miss is obvious; measure proposals per conversation and the dismiss rate in the first week, tighten the recipe if dismissals pass a third |
| Notebook fills with stale preferences | replacement in the first version; the page shows the budget and the oldest-dropped rule; Remove is one click |
| The changed exemption is read as loosening a security decision | the PR description quotes the old reason and shows the C2 regression test passing through the new tool |
| A user turned memory off and is still answered from notes | for a default agent `off` stops loading as well as writing, tested |

## Order of work

Three pull requests, each working on its own:

1. **Server.** The switch, the migration, the shared write function, the
   repository attributes and the replacing approval, the `remember` tool,
   the rule file with the notes and the recipe, `memory_off` on session
   create. After this a note approved through the existing API is honoured
   in the next conversation. Plan:
   `docs/superpowers/plans/2026-10-02-chat-user-memory-server.md`.
2. **Chat.** The line under the answer (with editing a note before saving,
   which adds `content` to the PATCH), the composer control, the header
   label, the stub scenarios.
3. **Page.** `/me/memories`, the `restore` action and the owner's own note,
   typed responses on the memory routes, the notebook icons, and the user
   documentation page.

Then one live check on a dev instance with the real engine.

## Corrections (2026-10-02)

Found while reading the code for the implementation plan; the design as
reviewed is unchanged in what the user sees.

| The earlier draft said | The code says | Now |
|---|---|---|
| the read side works and only the write is missing | `.claude/agent-memory.md` is shipped and never read; a default agent gets no identity skill | notes and recipe ship as `.claude/rules/agnes_memory.md` (§6) |
| the tool and the route share a bearer | the engine's owner token has `scope="mcp-oauth"`; the route honours the session claim only under `scope="chat"` | the tool calls the shared service in-process (§3) |
| `PATCH … {approve: true, content}` | the body is `{"action": "approve" \| "archive"}`; no method updates content or restores | `content` and `restore` are additions, on both backends (§4, §5) |
| Jinja or SPA, decided at build time | a brand-new page is React | React, behind a route guard (§5) |
| the write route moves to "covered" | a cohort entry needs a CLI command too | stays exempt, reason rewritten |
| the notebook icon exists | it is not in the sprite | added |

## Corrections after the server build (2026-10-02)

Found by the reviews of the server PR (#3352). The first three change what
the chat PR has to do.

| This document says | What was built, and why | For the next PRs |
|---|---|---|
| §4: no card for `remember` | the engine asks for a generic approval before every MCP tool call that is not read-only, and denies it when chat approvals are off; the server PR did not mark a writing tool read-only to avoid that | the chat PR makes the provider answer the engine's approval request for `remember` itself, as it does for `AskUserQuestion`, and tests it with the stub engine. The switch stays off until then |
| §6: the rule file is pinned to the session's start | built as written: a conversation loads the notes that were active when it started (`activated_at`); a removal takes effect the next time a sandbox starts | "Applies from your next conversation" in §4 holds |
| §3: the tool is listed to a chat session | it is listed only to a caller whose call would pass every check and whose memory is on; a profiled session (agent builder, Studio, Discuss) is out of scope for both the notes and the tool | the composer control in the chat PR can rely on the same predicate (`app/chat/user_memory.py`) |
| §6: a note is flattened and cannot close the fence | `&`, `<` and `>` in a note are written as entities in one pass; stripping tags was quadratic and missed variants | the page and the proposal line show the stored text, not the escaped one |
| §4: the approve response | the memories API returns `origin`, `reason` and `replaces_id` | the proposal line and the page read them from there |
| §4: Undo reverses the call | a `DELETE` cannot be reversed and no action took an approval back | the chat PR adds `{"action": "revert"}` (active → pending, the replaced note active again) for Undo of Save, and sends the Dismiss `DELETE` only once Undo is no longer offered. Plan: `docs/superpowers/plans/2026-10-03-chat-user-memory-chat.md` |

## What the build changed (2026-10-05)

Decided during the chat PR, the corporate-memory review on this PR and the
reviews of the merged PRs. What the user sees in §4 holds; these are the
places where the shipped behaviour or contract differs from the text above.

| This document says | What shipped, and why |
|---|---|
| §3: `remember(content, origin, reason, replaces)` | the tool and `POST /api/v1/sessions/{id}/memories` also take `scope: personal \| organization`. `personal` is the default and the only one that writes; `organization` answers `501 organization_scope_unavailable` until the organization-wide memory has a receiving end (corporate memory rebuild, #3367). The person, not the model, will choose the scope on the proposal line once both exist |
| §6: the notes are context, never a command | the rule file also says that notes govern presentation and focus, and that for definitions, metrics and business rules the organization's own knowledge and data take precedence over a note. In a live run the model saved an organization definition as a personal note, which is what this sentence is for |
| §4: nothing about a note that reads like an instruction | `write_memory` runs `src/knowledge_directive_scan.py` and returns its `flags`; the memories API returns them, and the proposal line shows a caution. A signal, never a refusal |
| §5: approving a replacement retires the note it replaces | it retires the whole lineage: every active note that already replaced the same target, so two competing replacements never both stay active. Undo restores what that approval retired. Approve, undo and an auto-mode replacement hold a per-agent transaction lock (`pg_advisory_xact_lock`) and take their timestamp after the lock, so a chat that started during the wait does not load a note activated "before" it |
| §2: the recipe | rewritten after a live run: the first tool call of a turn that states a standing preference is `remember`, and the assistant never claims to have proposed or remembered something without that call. Measured on a real model: called in 12 of 12 turns where a note was due, 0 of 8 where it was not; the first wording managed 1 of 4 and once claimed a proposal it never made |
| not covered | when the first message moves to a new conversation (an agent pick, or a different memory choice on an empty one), its attached files are attached at `POST /api/chat/sessions` (`attach_upload_ids`) instead of after the conversation opened. A file above the per-turn upload cap reached no sandbox the other way (#3426, #3436) |

Still open: the `/me/memories` page (PR 3 in *Order of work*); a configured
agent's notebook on the engine; one allocator for the size of
`.claude/rules/`; a live run with the real engine process on a dev instance.
