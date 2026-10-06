# Agent builder Preview pane — behaviour spec

**Date:** 2026-09-25
**Status:** approved, not yet implemented
**Tracker:** Linear TEAG-208 (checklist items 1–6), GitHub issue #2823

## Problem

An external pilot building a small agent works in a loop: edit the
configuration on the right, test it in the Preview pane on the left, edit
again. Their headline report was *"I thought it was broken, but it was just
slow with no feedback."* Six defects, all on that loop:

1. The greeting does not show when Preview opens.
2. Nothing says what is happening while the first turn loads.
3. Markdown in the answer shows raw.
4. The text box loses focus while the agent is thinking.
5. There is no way to restart the preview.
6. Nothing says the configuration changed since the preview started.

The cause of 1–4 is that the Preview pane is not the chat page. It is a
second, minimal chat client — `builder_preview.js` (session + socket
service), `builder_shell.js` (pure HTML-string views: `message`,
`conversation`, `composer`) and `previewPaneHtml` / `renderConvPane` in
`agents.html` — and `skills.html` carries a near-copy of the pane. The chat
page (`chat.js`) already renders the agent's greeting on an empty session,
handles the `ready` / `runner_ready` frames, renders markdown through
`renderMarkdownSafe`, and never rebuilds its composer. The mini-client handles
only `token / assistant_message / done / tool_call / question_* / approval_* /
error`, renders `esc(text)` into `white-space: pre-wrap`, and rebuilds the
whole pane — textarea included — on every streamed token. Items 5 and 6 are
builder-only features the chat page never needed.

Found on the way: **Stop on the Preview pane does nothing today.**
`data-ag-stop` falls through to `BuilderShell.abortTurn()`, the one-shot
fetch aborter, and never reaches `preview.cancel()`.

## Decision

Share the chat page's pieces into the mini-client as modules, and fix the
shared shell once so every surface built on it — the `/agents` Preview, the
`/agents` Create-tab conversation, the `/skills` preview, the semantic-model
builder — gets the same behaviour. Do not embed `/chat`. The decision record
below has the alternatives.

## Behaviour

### 1. Greeting

- A preview whose agent has a non-empty `greeting` opens with one assistant
  row rendering it, and that row leads the transcript for the whole
  conversation — it must not vanish the moment the user replies to it, or a
  greeting that asked a question leaves a bare answer on screen. It is
  rendered client-side, never sent, and never part of the preview's message
  list — the same rule main chat applies (`chat.js`,
  `loadAndRenderHistory`, which appends to the DOM and keeps it).
- Before a session exists the row tracks the greeting field live (a DOM
  swap on input, no re-render — the caret stays in the configuration
  field). When a session is opened fresh, the page snapshots the greeting
  it was opened with, beside the stale-configuration snapshot (§6), and the
  row shows that snapshot for the rest of the conversation: what is on
  screen is what the model was told it said.
- An empty greeting shows the existing empty state ("Talk to *name* the way
  your team will.").
- Restart clears the snapshot, so the current greeting shows again.
- **The model is told it greeted.** Today neither main chat nor the preview
  does this: a greeting of "What's the customer's company name?" followed by
  the user's "Nike" reaches the model as a bare first turn it cannot
  interpret. `build_profile` (`app/chat/agent_profile.py`) takes the
  session's surface; when that surface displays the greeting (`web` today)
  and the greeting is non-empty, the persona gets one paragraph after the
  authored instructions: *"You opened this conversation with the following
  greeting, which the user has already read: «…». Treat the user's first
  message as a reply to it."* Nothing is added on any other surface. Both
  call sites pass the surface: `ChatManager._spawn_live` and the kai
  workspace tarball (`app/api/kai.py`). Because every preview send saves the
  working copy first and Restart re-spawns, the greeting on screen is exactly
  the one the model is told about. See ADR-PV-2.

### 2. Loading phases

The socket service has one field for "something is happening": `phase`,
`null` or `{kind, tool?}`. `busy` is derived from it (`phase !== null`), and
the former `processing` flag is a phase kind. The busy row's text is the
phase label until tokens arrive, then the streamed text; during a `tool`
or `tool_input` phase the label ("Running *tool*…") stays visible as a muted status line under the streamed text, so a tool
called after prose has streamed is still announced — streamed text is never
hidden to make room for a label.

| kind | label | starts | ends |
|---|---|---|---|
| `resolving` | supplied by the page — `/agents`: "Saving configuration…", `/skills`: "Preparing the preview…" | `send()` calls `resolveSlug` | it resolves |
| `opening` | "Opening a session…" | `POST /api/chat/sessions`, or the ticket POST on a reconnect | response |
| `starting` | "Getting the agent ready…" | socket open | `runner_ready`, an `activity` frame, or the first output (`token`, `tool_call`) — NOT `ready` |
| `thinking` | "Thinking…" | `user_msg` sent — after `ready` on a fresh session, immediately on a reused one | first `token`, `assistant_message`, `done` or `error` |
| `tool_input` | "Running *tool*…" | `activity` frame with `kind: "tool_input"` (the model is writing the call's arguments) | `tool_call`, the next token or the next `activity` frame |
| `tool` | "Running *tool*…" | `tool_call` | `tool_result` or the next token |
| `processing` | (busy row stays) | `assistant_message` while the page post-processes the reply | the page is done |

- The `resolving` label belongs to the page because only the page knows
  what `resolveSlug` does (`/skills` does not save; a template preview POSTs a
  scratch agent). Protocol phases and their labels live in the service.
- `ready` does not end `starting`: it is socket readiness, not a turn
  phase. On kai-agent the turn's own `activity starting` lands right after it,
  and letting `ready` move the phase flipped the label to "Thinking…" and back
  within a few milliseconds. The manager broadcasts `ready` again after a
  mid-turn re-spawn; that must not regress a `tool` phase to `thinking`
  either. Its one effect on the phase is on an idle pane: a seat reporting
  `turn_in_flight` paints the working state.
- On the docker provider a reconnected warm session sends no `runner_ready`,
  so the pane may show "Getting the agent ready…" until the turn's first output.
  Accepted.
- An `activity` frame sets the phase to its `kind` one to one: `starting`,
  `thinking` or `tool_input` (with `tool`). The kai-agent provider sends one
  per phase on every turn, so on that provider `starting` and `thinking` are
  also set by `activity` frames: `starting` while the engine prepares the turn
  (the sandbox boot on a cold session), `thinking` once the engine hands the
  turn to the agent.
- The providers differ here. The docker provider's runner sends
  `runner_ready` once it booted and no `activity` frames. The kai-agent provider
  has no Agnes-side runner, so it sends no `runner_ready`; its `activity` frames
  are what moves the phase. The `tool_input` label uses the `tool` phase's verb,
  so the pane and `/chat` say the same thing while a call is being written.
- The busy row also keeps the turn's **activity trail**: the tools the turn
  has run, in the order their `tool_result` frames arrived, as
  "ran *a*, *b* ×2" (MCP namespaces stripped, a repeated tool counted by its
  full name; two tools whose short names clash keep their full names). A
  result is counted once per `tool_use_id`, because a reconnect replays the
  turn buffer and its `tool_result` frames to a pane that kept its state. The
  phase alone cannot do this: it ends on the next frame, so a 2 s tool call in
  a 40 s turn left no trace and the turn read as one long "Thinking…". The
  trail follows the phase label after " · " ("Thinking… · ran catalog,
  schema"); once text streams it is the muted status line under the text,
  after the running tool's label when there is one. It is `state.ran`,
  emptied by `send()`, so it lasts until the answer lands and starts empty on
  the next turn. A `tool_call` or `tool_input` alone does not add to it: the
  running tool already has its label, and "ran" names only finished calls.
  Both providers send `tool_result` with the tool's name. It is text, not tool
  cards (ADR-PV-1).
- After 8 s in one phase the busy row reveals "still working — the first
  start on an instance is the slow one". The reveal is a CSS animation delay
  on the row, which is rebuilt on each phase change, so no timer exists.
- The user's message appears the moment Send is pressed, muted until the
  frame is on the socket. If the session cannot be opened, the row is removed
  and the text is handed back into the composer — into an empty composer as
  is, otherwise prepended to what the user typed in the meantime.
- One streaming convention for every pane: streamed text shows in the busy
  row (the Create pane's rule today; the Preview used to show a separate row
  plus a busy row).

### 3. Markdown

- One shared sanitizer, `app/web/static/js/components/markdown_safe.js`:
  `AgnesMarkdown.render(text, decorate) -> string`. It parses with `marked`
  into an inert `<template>`, runs the sanitizer moved verbatim from
  `chat.js` (dangerous-tag blocklist including the SMIL and `foreignObject`
  cases, `on*` attributes, URL schemes, `srcset`, `style` URLs), applies the
  optional `decorate(fragment)` hook, and serializes. `chat.js`'s
  `renderMarkdownSafe` becomes `AgnesMarkdown.render(text, applyInlineIcons)`
  and its private copy is deleted. Icons stay chat-only.
- Every template that loads `builder_shell.js` loads `vendor/marked.min.js`,
  `markdown_safe.js` and the shared `markdown.css` (the `.msg-body` rules
  moved out of `chat.css`). A missing `marked` is a load-time failure, not a
  fallback to escaped text.
- `BuilderShell.message` renders a row through `AgnesMarkdown.render` when
  the row carries `markdown: true`, otherwise through `esc()`. Assistant
  rows, the greeting and the busy row while it shows streamed text are
  markdown; user rows, phase labels and margin notes are escaped. The flag is
  per row, not per role, because the busy row is sometimes prose and
  sometimes a label.
- Partial streams render through the same parser on every token, as main
  chat does.
- The preview does not aim at full-chat parity (tool cards, charts, result
  previews). "Open in full chat →" stays for that.

### 4. Focus

- The composer has one state: `idle`, `busy`, `locked` or `readonly`.
  `busy` means a turn is in flight: the textarea stays enabled and the Send
  button becomes Stop. `locked` means there is nothing to preview yet (an
  un-named agent, an empty skill body): disabled, with the reason as the
  placeholder. `readonly` is "you cannot send, but this is still your text"
  (the Create pane with no model configured). The former `busy` / `readOnly`
  / `stoppable` options are gone; `stoppable` existed only because `busy`
  was overloaded to mean "not usable yet". The `/skills` preview, which never
  passed it, gains a working Stop.
- The composer is rendered once per pane mount and never rebuilt during a
  turn. Both buttons are always in the markup; a `data-busy` attribute on
  the composer box selects which one shows. On every update the page
  replaces the transcript element and the note line only; the full pane
  rebuild remains for a tab or agent switch, where the shell captures and
  restores the active element and its selection.
- The user can type while the agent works. Enter while busy does nothing;
  the Stop button in the same corner is the answer to "what now". Nothing is
  queued: a queued message that fires into a persona the user is about to
  restart is a trap.
- Stop stops the preview. It reaches `preview.cancel()`, which works before
  the socket exists as well: during `resolving` or `opening` it fails the
  pending open, and the pending user row is handed back as on any other open
  failure.
- An open refused by the server is explained the way an engine error is:
  through the same copy table, keyed on the response's `kind`. A refusal for
  too many open conversations names the count ("3 of 3") and what to do;
  the server's `hint` line, which carries the user's address and is written
  for a log, never reaches the screen.

### 5. Restart

- A "Restart preview" control sits in the note line under the transcript,
  beside "Open in full chat →", whenever a session or any message exists.
- It works mid-turn: cancel, then reset. The server does not cancel a turn
  when its last socket detaches (`detach_sink` lingers, then pauses), so the
  cancel frame is sent first and the close follows it. A socket that closes
  milliseconds after a frame is a normal client event; the WebSocket route
  treats the resulting `RuntimeError` from a receive on an already
  disconnected socket as the disconnect it is, not as an error to log.
- No confirmation. A preview conversation is disposable, and a dialog in the
  edit→test loop is the friction the report is about.
- The abandoned session is archived (`DELETE /api/chat/sessions/{id}`,
  which is archive, not erasure): its sandbox is torn down, so it stops
  counting toward the per-user session cap — without this, three Restarts
  in a row filled `concurrency_per_user` and the fourth preview start was
  refused — and any turn still running ends with it. Its transcript is kept
  and exported; it leaves the chat rail, which a throwaway preview
  conversation should. A preview worth keeping is opened in full chat
  before the restart. A failed archive never blocks the restart (the slot
  then lingers until the idle timeout, as before).
- After Restart the transcript is empty, the greeting shows again, and the
  stale banner is gone.
- Leaving the builder page — a reload, a link away, a closed tab — archives
  the live preview session the same way (`pagehide`, a keepalive `DELETE`),
  and blanks the pane so a back/forward-cache restore shows a fresh preview
  rather than the old transcript over an archived session. Without this,
  every reload left a session holding a per-user slot for the idle timeout,
  and the third reload was refused. The builder conversation is not
  archived on leave: it is re-adopted when the agent's builder reopens.

### 6. Stale-configuration banner

- The page fingerprints the fields that reach the persona — `slug`,
  `name`, `instructions`, `tone`, `greeting`, `knowledge`, `plugins` — one
  rule with no exceptions. `name` is in because the agent-context skill
  materialized at spawn names the agent, and a ready agent keeps its slug on
  a rename. `role` is not in it: it describes the agent to people looking at
  it from the outside (cards, pickers, the builder assistant) and is never
  part of what the agent runs on. `surfaces` and `status` are not in it
  either.
- The fingerprint is of the configuration the preview's save SENT, copied
  before the request goes out, with the slug the save returned. An edit made
  while the save is in flight therefore reads as a change. A failed save
  opens no preview: the open fails and the message comes back. A session
  already running on an OPEN socket keeps taking messages when a save
  fails, since the banner covers the edits; a dropped socket plus a failed
  save is refused and the message handed back, because the reticket can
  404 and fall through to a fresh open on the previous configuration.
- The preview session is keyed by the agent's id, not its slug. A draft
  rename re-derives the slug; the server binds the session to the id, so the
  next send keeps the session it was built with and the banner stays up
  until Restart. One known inexactness, older than this design: when a reused
  session's sandbox is re-spawned (a failed resume, a reaped sandbox, a
  protocol re-spawn), the spawn re-reads the agent row by id and runs the
  LATEST saved configuration, so the banner can call it older than it is. It
  errs toward a false "changed", and Restart resolves it.
- The snapshot is taken when a session is actually opened fresh, not when
  one is reused: the page computes the fingerprint while resolving the slug
  and commits it when the service reports a fresh session. A reconnect that
  finds its session gone and opens a new one therefore snapshots the current
  configuration rather than reporting a false change.
- While a session exists and the working copy's fingerprint differs from the
  snapshot, the note line reads "Configuration changed since this preview
  started. Restart preview" — in the same slot, at the same height, so a
  keystroke in the configuration never shifts the transcript. The control
  in that line is the Restart control, and "Open in full chat →" stays
  beside it: the banner replaces the sentence, not the session's link.
- The comparison is against the working copy, not the saved row: every send
  saves anyway, and "changed since the preview started" is true either way.
- Sending while stale keeps the current session — the persona the
  transcript was built with — and the banner stays up. Restarting on send
  was rejected: it would silently mix two personas in one transcript (which
  the `/skills` preview does today on a draft edit; out of scope here, noted).

### 7. Tone reaches the agent

- `tone` is an attribute of the agent itself, but today it is stored and
  never used: `build_profile` builds the persona from `system_prompt`,
  `name`, `description`, `slug` and the scope fields only, so the builder's
  Concise / Friendly / Formal / Playful selector changes nothing the model
  sees (TEAG-208 item 7b). The preview this spec makes trustworthy would
  otherwise show a selector that does nothing.
- `build_profile` appends one line after the authored instructions,
  before the greeting paragraph: *"Tone: <tone>."* — the stored value as
  authored, with the default `concise` included. On every surface: tone is
  the agent's own, not a property of where the conversation happens.
- `role` stays out by design. It is the outside description of the agent
  and is not passed to the model; item 7b's role half is resolved as
  intended behaviour, not a defect.

### 8. The form and the builder assistant say which fields the agent sees

The Identity section labels `role`, `tone` and `greeting` alike today, and
the builder-assistant's field glossary (`app/chat/profiles.py`) calls `role`
"a one-line description" without saying for whom. After §1 and §7 the three
fields have three different fates, and the form has to say so in the label
itself — the existing `Label <em>— qualifier</em>` pattern, no new element:

| field | label |
|---|---|
| Role | Role *— one line, for people choosing the agent; the agent never sees it* |
| Instructions | unchanged |
| Tone | Tone *— how the agent speaks* |
| Greeting | Greeting *— its first line; the agent knows it opened with it* |
| Name | unchanged |

The same three sentences go, in prose, into the builder-assistant glossary
(`profiles.py`: "`role` is a one-line description for the people choosing
the agent on cards and pickers — the agent never sees it. `tone` is one of
concise, friendly, formal, playful and is passed to the agent. `greeting` is
the agent's first line to its users; the agent is told it opened with it.")
and into the MCP `agent_builder_propose` tool's field description
(`app/api/mcp/foundation_tools.py`), so the web form, the builder assistant
and the MCP tool cannot disagree about what a field is for. A contract test
pins the three sentences to the three places.

## Decision record

**ADR-PV-1 — The builder preview is a thin client that borrows the chat
page's pieces; `/chat` is never embedded.**
The Preview pane — and the skills preview and the builder conversation,
which share `builder_shell.js` + `builder_preview.js` — stays its own small
client. What it shares with `/chat` is shared as modules: `markdown_safe.js`
(the one sanitizer), `markdown.css`, the web-chat WebSocket protocol. Never
by rendering the chat page inside the builder. "Tool cards and charts in the
preview" is a question for the SPA
(`2026-09-23-web-frontend-contracts-and-react-design.md`), where preview and
chat become one component; an embed mode bolted onto the legacy `chat.html`
would be throwaway.

| Option | Why not |
|---|---|
| iframe `/chat?agent=<slug>&embed=1` | No embed mode exists; `chat.html` is a full page (rail, sidebar, capabilities hero, boot side-effects) in a 12.5k-line file slated for replacement. It fixes one of three surfaces: the skills preview needs `preview_skill` session extras `/chat` cannot open, and the Create-tab conversation keeps the focus bug. Restart and the stale banner need the builder to own the session lifecycle regardless. Owner's verdict: a full chat makes the pane too busy. |
| Keep the preview fully separate, copying code | That is the defect being fixed: two markdown paths, two greeting rules, two composer behaviours. |

Consequence: any behaviour the preview and chat must share is added as a
module both load, and `tests/test_markdown_safe_shared.py` fails a second
markdown→`innerHTML` path.

**ADR-PV-2 — The agent greeting is rendered, never persisted, and the model
is told it greeted only where the user saw it.**
`agents.greeting` is authored text. Every surface that shows it renders it
client-side on an empty session (web chat, builder preview); no
`chat_messages` row is written. The model learns it greeted through one
surface-gated paragraph in `build_profile`: present when the session's
surface displays the greeting (`web` today), absent otherwise (Slack,
Telegram, `/responses`, MCP `agent_ask`), because telling the model it said
something the user never read misroutes the first turn. Settles #2823 open
question 1.

| Option | Why not |
|---|---|
| Persist the greeting as the first assistant row at session creation | It reaches the model only through the respawn "restore context" side door (`ChatManager._build_restore_context`, worded for restarts); it adds billing and session-analysis rows for a turn no model ran; every surface would have to agree on when to write it. |
| Leave it out of the model's context (main chat today) | A greeting that asks a question gets an answer the model cannot interpret. |

Consequence: a surface that starts showing the greeting must extend the gate
in `build_profile` in the same change; the unit test enumerates `Surface`
values so a new one fails until it is placed.

**Invariant (recorded in `CLAUDE.md` → Security invariants):** there is
exactly one markdown→HTML sanitizer in the web app,
`app/web/static/js/components/markdown_safe.js`; no page parses markdown into
`innerHTML` by any other path.

## Testing

Automated:

- `tests/test_markdown_safe_shared.py`: `chat.js` has no sanitizer of its
  own; every template that loads the shell loads `marked`, the module and
  the sheet; the blocklist is a superset of the old one; a node-driven XSS
  corpus (`onerror`, `javascript:`, `<animate>`, `srcset`, `foreignObject`)
  is stripped.
- `tests/test_builder_preview_frames.py` (node harness): the phase sequence
  on a fresh open, a reused session and an error mid-phase; a second `ready`
  during `tool` does not regress; the pending row is removed and the text
  handed back on an open failure; `cancel()` during `opening` fails the
  send.
- `build_profile` unit tests: the greeting paragraph is present for `web`
  with a non-empty greeting, absent for every other surface and for an empty
  greeting; the test enumerates `Surface`. The tone line is present on every
  surface with the stored value; `role` never appears in the persona.
- A contract test pins the §8 field sentences to the form, the
  builder-assistant glossary and the MCP `agent_builder_propose` description.
- The existing pins are rewritten, not deleted:
  `test_agents_preview_is_a_live_chat.py`'s escape test now asserts assistant
  text reaches the DOM only through `AgnesMarkdown.render` and user text only
  through `esc`; the "composer disabled until the agent has a name" test
  asserts the `locked` DOM.

Live, against the kai stub engine (`docs/kai-agent-local-dev.md`) in a
browser, because the goal is a builder iterating on a prompt and no unit
test shows that:

1. New agent with a greeting: the Preview shows it before any send; editing
   it updates the row without losing the caret; clearing it shows the empty
   state.
2. Send `doc`: the user's row appears at once; the busy row walks
   "Saving configuration…" → "Opening a session…" → "Getting the agent ready…" →
   "Thinking…" → streamed markdown; the final reply renders headings, lists,
   a table and code as HTML. (The manager's `ready` is engine-independent,
   so the `starting` → `thinking` step is visible on the stub.)
3. Send `wall` (tools before any text): "Running *tool*…" is the busy row
   and changes with each tool. Send `interleaved` (text first): the streamed
   text stays and the "Running *tool*…" status line appears under it on each
   `tool_call`.
4. Mid-stream: typing keeps the caret and the text to the end of the turn;
   Enter does nothing; Stop stops (the cancel frame reaches the server);
   Restart mid-turn sends the cancel before the close, clears the
   transcript and shows the greeting again.
5. Edit `instructions`: the banner replaces the note line with no layout
   shift and no caret loss; sending keeps the same session id; Restart
   clears the banner and the next send opens a new session id. Restarting
   the server between two sends (the reconnect path) does not raise a false
   banner.
6. Send `error`: the phase row is replaced by the translated error. With the
   stub stopped, a send fails to open and the text comes back into the
   composer — as is when empty, prepended when not. With the stub throttled,
   the slow hint appears after about 8 s in one phase.
7. `/skills`: phases read "Preparing the preview…", markdown renders, Stop
   works, focus is kept. The semantic-model builder and the two admin
   builders load without console errors.
8. `/chat`: an `everything` turn renders as before (icons, tables) — the
   extraction lost nothing.
9. Greeting context, against a real model: greeting "What's the customer's
   company name?", user sends "Nike" — the answer treats Nike as the
   customer. The same agent through `/responses` gets no greeting paragraph.
10. Tone, against a real model: the same agent as `playful` and as `formal`
    answers the same question in a visibly different register in the
    preview.

## Out of scope

TEAG-208 item 7 (the caller's identity) and 8–10. Item 7b is settled here:
tone reaches the model (§7), role does not by design. The `/skills` preview silently changing persona on a draft
edit. Tool cards and charts inside the preview.
