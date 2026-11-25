# Web chat

A user with chat access opens `/chat`, sends a message and watches the reply
stream in, with tool calls as their own cards; a new user also gets the
"Getting started" onboarding checklist in the rail.

## Sub-features

- `chat-page` renders `/chat` for a user with the chat grant.
- `chat-turn` sends a message and renders a streamed reply, tool cards and
  tables, persisted across a reload.
- `chat-onboarding` the rail's "Getting started" checklist and its journey state.

## How to get to it (user POV)

- `/chat` in the browser, or `New chat` in the top bar.
- The rail's "Getting started" row (only while onboarding is open, and only
  for someone with no admin setup left).

## Driving it with the browser pane and cli

Preconditions:

- For `chat-page` and `chat-onboarding`: the plain `agnes-verify` launch.
- For `chat-turn`: `preview_start` `agnes-verify-chat` instead of
  `agnes-verify` (`.claude/launch.json`). It launches with
  `AGNES_VERIFY_CHAT=stub`, which also starts the scripted stand-in for the
  chat engine on the app port + 1 (`9101`), no model, no key.
- `doctor: OK`.
- The chat grant for `Everyone`. A fresh Postgres instance already has it;
  to confirm, `curl http://127.0.0.1:9100/api/admin/groups` → the `id` of
  `"name":"Everyone"` → `curl -X POST http://127.0.0.1:9100/api/admin/grants
  -H 'Content-Type: application/json' -d '{"group_id":"<id>","resource_type":"chat","resource_id":"chat"}'`
  answers `Grant already exists for this group/resource_type/resource_id`.

- **Page.** Navigate to `http://127.0.0.1:9100/chat`; `read_page` with
  `filter: interactive` shows `textbox "Message"` and `button "Send"`, and
  `read_console_messages` with `onlyErrors` is empty.
- **Turn.** Click `textbox "Message"`, type a keyword that picks the stub's
  turn shape, click `button "Send"`: `interleaved` (text → tool → text → tool
  → text), `table`, `fail`, `approval`, `error`, `markdown`, `canthelp` (needs
  `features.quick_choices`), `hiddenstep` (the two paragraphs must appear in the
  same moment) and `connectcard source=<id> session=<id> name=<service>` (the
  connection card; it asks `/api/v1/chat-connections/card`, which needs
  `features.agent_chat_setup` and `features.agent_conversations_enabled`). For
  `interleaved`, within a few seconds the URL gains `?session=<id>` and
  `get_page_text` shows `Used Server info`, `Queried web_sessions` and `CZ
  leads with 1204 sessions, ahead of DE at 998.`
- **Persistence.** Reload the page (`location.reload()`); `find "CZ leads"`
  still matches.
- **Onboarding row.** Navigate to `http://127.0.0.1:9100/chat?preview=member`
  (or open the rail's `Local dev only` menu and pick `Member`). `find
  "Getting started"` returns `button "Getting started — 2 of 3 steps
  complete"` (the numbers follow the journey). Clicking it sets
  `aria-expanded="true"` and opens `region "Getting started"` with the steps
  `Ask your first question`, `Add knowledge to your agents`, `Take Agnes to
  your tools` and `Skip onboarding`.
- **Onboarding state.** `curl http://127.0.0.1:9100/api/chat/journey` returns
  the six journey flags plus `onboarded` and `successful_answers`. `PUT` the
  same URL with all six `true` completes it: on reload the row reads
  `Getting started — 3 of 3 steps complete` and `#railGetStarted` carries
  `is-complete` (hidden). All `false` plus `"onboarded": false` re-arms it.

## Gotchas

- Without the stub, `/chat` renders but no message can be answered: there is
  no LLM key and no provider. That is enough for layout and onboarding work,
  not for anything a turn touches.
- Never fake frames by injecting into the WebSocket `onmessage` handler from
  the console. Nothing reaches the server, so nothing is persisted, no title
  is generated and a reload shows an empty session — defects of the harness,
  not the product. Use the stub engine.
- With no LLM key the session title is a cut of your first message; a
  model-written title needs a key.
- Without the chat grant the rail's "Getting started" row does not appear.
- As the admin `dev@localhost` the slot holds the admin's own
  `button "Finish setup — 3 steps left"` instead, and the analyst row is not
  rendered at all (not merely hidden) until instance setup is done. Use
  `?preview=member`: it changes what renders, not what you may do.
- "Set up Agnes" is the retired name of this row; the code comments still use
  it. The row counts three steps, not the six journey flags.
- The Browser pane reports `document.visibilityState === 'hidden'`, so page
  code gated on visibility (pollers) does not run there. Override
  `document.visibilityState`/`document.hidden` with `javascript_tool` and
  dispatch `visibilitychange`, then check state with JS, not screenshots.
- Stub engine knobs, compose profile and fidelity limits:
  [`docs/kai-agent-local-dev.md`](../../../../docs/kai-agent-local-dev.md).
