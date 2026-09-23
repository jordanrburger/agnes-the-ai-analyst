# Agent builder on the chat engine — design

**Date:** 2026-09-21
**Status:** approved, in implementation
**Tracker:** Linear TEAG-135, GitHub issue #2698

## Problem

The `/agents` builder conversation (`POST /api/agents/{id}/builder/turn`,
`app/api/agent_builder.py`) is one structured LLM call per turn: no sandbox,
no tool loop, no engine. That was a deliberate first cut — the docstring
says a sandbox-backed engine "can replace `_llm_turn` later without the wire
contract changing" — and it has three consequences a pilot noticed at once:

- **Nothing streams.** The page shows "Thinking…" until the whole JSON
  answer lands. Next to the chat, which streams, the builder reads as broken.
- **The assistant cannot ask.** `AskUserQuestion` is a tool of the engine's
  sandbox; a single structured call has nowhere to run it, so the model
  guesses where it should have asked.
- **Grounding is a list, not a look.** The model is handed up to 60 candidate
  knowledge sources and plugins as text and picks ids from that list. It
  cannot open the catalog, search a knowledge base or read a data package's
  tables to decide whether the agent should be grounded in it.

Building agents is one of the most-used surfaces on the pilot (#2498), and
people who want the chat's behaviour already build agents in the plain chat
instead, where nothing fills the configuration in.

## Decision

Run the builder conversation as a real chat session on the instance's turn
engine, the same way the page's *Preview* pane already talks to the agent
being built. Everything that made the one-shot builder safe stays: the
model's output is untrusted, the patch crosses the same server-side
sanitizer, and nothing is written until the owner clicks Save.

The one-shot path is not deleted. It remains the fallback when the session
cannot be **opened** — chat disabled on the instance, no chat grant for
this user, a server too old to know the profile, the concurrency cap —
because the builder must never have the engine as its only door. An
engine that fails *after* the session is up (an `error` frame, a dropped
socket) is not a fallback trigger: the page shows the engine's own words
and keeps the transport, exactly as the Preview pane does, and the next
send reconnects or reopens. Falling back mid-conversation would silently
hand the owner a different assistant with no memory of the turn before.

Scope is the **agents** builder only. The other four builders share
`builder_shell.js` and `builder_core.py`; they can adopt the transport later
by supplying a profile and a context builder. Nothing here is designed for
them and nothing here blocks them.

## Architecture

```
/agents page                          server
────────────                          ──────
composer ─┐
          ▼
 BuilderEngine (transport)   POST /api/chat/sessions
   opens ONE session  ─────▶   profile: "agent-builder"
   per agent per page          profile_context: {agent_id, config, plugin_candidates}
                                 │ owner check, context rendered into the profile's CLAUDE.md
                                 ▼
   WebSocket  ◀──────────── ChatManager → KaiEngineProvider → engine sandbox
   token / assistant_message / question_request / approval_request / error
          │
          │ assistant_message.content (raw, with fenced trailers)
          ▼
   POST /api/agents/{id}/builder/engine-reply  {text, config, plugin_candidates}
          ◀── {reply, patch, suggestions, slots, draft, engine:"engine"}
          │
          ▼
 conversation pane ← reply (trailers stripped)
 configuration pane ← patch merged into the UNSAVED draft; Save stays explicit
```

### 1. A chat profile with per-session context

`app/chat/profiles.py` gains `AGENT_BUILDER = ChatProfile(slug="agent-builder", …)`:
a persona `CLAUDE.md` (what a good agent configuration is, the slots to fill,
the rule to ask when a slot is genuinely ambiguous, the rule to end a
configuring reply with a `builder_patch` trailer) and a read-only knowledge
skill describing the agent model — the same shape as the four Studio
profiles.

Profiles are static strings today. The builder needs the session to know
**which** agent it is editing and what its draft holds, so
`POST /api/chat/sessions` accepts a new optional field:

```json
{"surface": "web", "profile": "agent-builder",
 "profile_context": {"agent_id": "…", "config": {…}, "plugin_candidates": [{"id": "…", "name": "…"}]}}
```

- `profile_context` is refused (`400 profile_context_unexpected`) unless the
  named profile declares a context builder; today only `agent-builder` does.
- The builder for `agent-builder` lives in `app/api/agent_builder.py`
  (`engine_context(...)`). It loads the agent with the **owner** check
  (`_load_agent(..., require_owner=True)` — a non-owner gets the same 404
  the turn endpoint gives), overlays the page's unsaved `config` the way the
  turn endpoint does, lists the caller's reachable knowledge sources
  (`knowledge_sources_for(user)`) and the page's plugin candidates, and
  renders one Markdown section: current draft, open slots, candidates.
- The manager keeps the rendered text next to the profile slug
  (`_session_profile_contexts`, same lifetime as `_session_profiles`) and at
  spawn materializes `profile.claude_md + "\n\n" + context` into the session's
  `CLAUDE.md`. Nothing is persisted; a reload opens a fresh session with
  fresh context, which is what the page wants.

**Precedence fix.** `_spawn` today lets an agent row's dynamic profile win
over an explicitly requested static profile (`prof = dynamic_prof or prof`).
A web session opens on the caller's *default* agent, and a default agent
whose owner has given it instructions would therefore hijack every Studio
and builder session with that persona. An explicitly requested profile now
wins; a session that names no profile behaves exactly as before. Guarded by
a test.

### 2. Whose rights the session runs with

The builder session is created **for the owner, on the owner's default
agent, with the builder profile** — never with `agent_slug` of the agent
being edited. That is the point, not a shortcut:

- MCP tools run server-side under the owner's identity, so the catalog,
  knowledge search and package listings the assistant can call are exactly
  the owner's grants — the same set the sanitizer accepts ids from.
- The agent being edited is a draft; running the session *as* it would bind
  the conversation to whatever scope the draft happens to declare, and
  `AgentPrincipal` would (correctly) refuse to open the session at all for
  a `selected`-scoped agent whose PAT is the caller.
- Restricted principals (an agent's PAT) are refused at session creation
  (`_reject_restricted_principal`), which also closes the builder to them.

The owner check runs twice on purpose: at session creation (context
rendering) and at every `engine-reply` call (sanitizing). Neither call
writes; `apply` does not exist on this path.

### 3. The patch channel

The model ends a reply that changes the configuration with a fenced block,
the same contract shape as `next_actions`:

    ```builder_patch
    {"name": "Quarterly close helper", "role": "…", "knowledge": ["<id>"]}
    ```

The **client** owns the transcript, so the client collects the final
`assistant_message.content` and sends it, raw, to
`POST /api/agents/{id}/builder/engine-reply` with the page's unsaved
`config` and `plugin_candidates`. The **server** does all parsing: it
extracts `builder_patch` and `next_actions` (`src/next_actions.py`), runs the
existing `_sanitize_patch` against the owner's knowledge ids and the page's
plugin ids, and answers with the same envelope the one-shot turn answers
with (`turn_response`: `reply` stripped of trailers, `patch`, `suggestions`,
`slots`, `draft`, `engine`). The page merges `patch` into the unsaved draft
exactly as it merges a one-shot turn's patch. Save is the only write.

During streaming the pane withholds a half-open fence the way
`chat.js::_streamingSafeText` does, so the trailer is never seen half-drawn.

A reply with no trailer is a plain reply (`patch: {}`). A trailer that does
not parse is dropped and logged; the reply still renders. The model's
output is untrusted input on this path exactly as it was on the old one.

**Live-run amendment (2026-09-21, real engine, Opus 5).** The trailer alone
did not hold: with the profile's `CLAUDE.md` verifiably in the sandbox, the
model still followed the engine's own rails — it inspected the catalog
(good), asked its question (good), then wrote the agent to `outputs/`, tried
to publish it to the store and told the owner to paste the instructions
into the page by hand. It reached for *tools*; so the profile now hands it
one. `agent_builder_propose(agent_id, patch)` is a read-only MCP foundation
tool that self-calls `engine-reply` with `{patch}` under the caller's own
credential (same owner check, same sanitizer, still no write) and answers
with what was accepted. The page reads the patch off the `tool_call` frame
the moment it streams past and posts it to `engine-reply` with its plugin
candidates, so the panel fills mid-turn. The trailer stays as the fallback
the profile allows, and `engine-reply` also strips the engine's `sources`
trailer, which is a chat affordance the builder transcript has no use for.

### 4. Question and approval cards

`builder_preview.js` (the session/socket/stream service both builder pages
already load) learns two frames it ignored: `question_request` (parked until
`question_answer` with `answers` or `dismissed`, mirroring `chat.js`'s card)
and `approval_request` (`approval_decision` with `allow` / `allow_session`
/ `deny`). `question_resolved` / `approval_resolved` clear the card.
`builder_shell.js` gains the two pure view functions that draw them; the
page renders them in the conversation pane and delegates the clicks. The
builder profile only needs read-only tools, so an approval card should be
rare, but a turn parked on a card nobody can see would be worse than a card.

### 5. Hand edits between turns

The one-shot builder replays the whole transcript plus the page's config on
every call, so hand edits were always visible. A session remembers its own
transcript, so the page tells it what changed: when a field was edited by
hand since the last message, the next message carries a short trailing note
(`Edited by hand since your last reply: role → "…"`, values clipped). It is
visible in the transcript on purpose — the model should see it, and the
owner should see that the model saw it.

### 6. Transport selection and fallback

`BuilderEngine` is chosen when the page loads; the greeting stays local (no
engine call to say hello). The session opens on the first send. If opening
fails with `401`/`403` (no chat grant), `503 chat_disabled`,
`400 unknown_profile` (an older server), `429 concurrency_cap`, or the
socket errors before the first assistant message, the page switches to the
one-shot transport for the rest of its life and says so once
(`engineNotice`: "Answering without the chat engine — replies will not
stream"). A failure *after* the session is up (engine error frame) renders
the same error copy the Preview pane uses and leaves the composer live.

Cost is stated, not hidden: a session turn is an engine turn — a container,
a multi-step model loop, the chat model — where the one-shot turn was one
call to the instance's extractor model. The engine badge names the engine.
No configuration knob: the gate is "chat is enabled and the user may chat",
which is the gate the Preview pane already lives behind.

### 7. Recording

A builder session is an ordinary chat session (`surface: web`, title
`Agent builder · <name>`), so it appears in the owner's history, in
`/admin/sessions`, and in the LLM ledger under the chat workload — what
#2498 asked for and the ledger-only answer did not give.

## Testing

Thoroughness is the deliverable here, in this order:

1. **Unit, server.** Profile renders with context; `profile_context` refused
   for profiles without a builder; owner check on session creation (non-owner
   404, restricted principal 403); `engine-reply` parses a trailer, drops a
   malformed one, strips both trailers from `reply`, and sanitizes ids the
   owner cannot reach; explicit profile beats the default agent's dynamic
   profile; a session that names no profile is unchanged.
2. **Contract guards.** `tests/test_builder_shell_owns_the_turn.py` and
   `tests/test_every_builder_names_its_engine.py` extended for the new
   transport and views; `tests/test_audit_route_posture.py` for the new
   route; sync-map (`scripts/verify_syncmap.py`).
3. **Stub engine end-to-end.** `services/kai_engine_stub` gains a `builder`
   scenario (streamed reply ending in `builder_patch` + `next_actions`) and
   a `question` scenario (an `AskUserQuestion` approval request carrying
   `questions`). A test drives session creation → WebSocket → scenario →
   `engine-reply` through the real provider on a real socket, the way
   `tests/test_kai_engine_stub.py` does.
4. **Browser, local.** Stub engine + `LOCAL_DEV_MODE` server, driven through
   the built-in browser: streaming visible, question card answered, patch
   merged into the panel, Save persists it, fallback notice when the chat
   grant is removed.
5. **Live, real engine and model.** On a development instance with the real
   engine: one agent built end to end, a question asked and answered, ids
   proposed are ids the owner holds. This is the gate before the PR leaves
   draft.

## Out of scope

- The other four builders (skills, MCP, package, semantic model).
- Streaming for the one-shot path; it stays a fallback, not a product.
- Retiring the Studio agent-author profile (a different product: a store
  subagent, not an Agnes agent).
- Any cost or rate knob for builder sessions.
