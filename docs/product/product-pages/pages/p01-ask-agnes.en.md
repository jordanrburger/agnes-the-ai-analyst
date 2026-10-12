# Chat with Agnes

**In Agnes:** Chat, Slack

Ask about your organization's data in plain language and get an answer that shows what it was built from.

> **Status:** Admin turns on

**Requires:** an admin turns on the web chat and grants it to your group; the instance needs an AI provider key.

## Why it matters {#why}

Most business questions are small: how many new customers last month, why a
region dropped in March. Answering them usually takes someone who knows which
table and which definition apply, and the person asking often cannot see how
the number was made.

In the chat you ask in your own words. Agnes looks up the tables, definitions
and documents **you** may see, runs the queries and answers with a figure, a
chart or a file. Under the answer it lists the sources it declares and warns
when a figure has none, so you know what to check before passing it on.

**Scenario.** A sales lead asks "How did revenue develop over the last 12
months, by region?". Agnes uses the registered revenue definition, draws a
chart and lists the revenue table and the metric under it. She asks "Why did
Europe drop in March? Check refunds.", then "Export it to Excel". Later she
asks a follow-up from Slack on her phone; both conversations sit in one list.

Chat, agent, artifact or data app? See [Which should I use?](p00-front#which).

## What you can do {#can-do}

**Ask in the web chat** · Admin turns on — Type a question and watch the steps
Agnes takes. Starter questions suggest what to ask.

**Check what an answer was built from** · Admin turns on — An answer with a
figure has a **Sources** row: the tables, definitions and documents it
declares. A declared source the answer never touched is marked unverified; a
figure with no declared source shows **none declared**.

**Use the official definitions** · Available — Definitions are on for every
instance (see [Metrics and business definitions](p03-trusted-numbers)). In
the chat, Agnes looks for the registered definition before calculating a
metric; a definition guides the answer, it does not guarantee it.
**Requires:** the web chat, which an admin turns on.

**Start from an overview of your data** · Admin turns on — A new chat begins
with a short overview of the tables you use most, metrics and semantic
models you can read, so it plans the answer sooner. It shows only what you
could look up yourself, as of when the chat started.

**Attach files and get files back** · Admin turns on — Add a spreadsheet, PDF
or published artifact. Get back a chart, an Excel or CSV file, a document or a
slide deck, and save it to your **Library** or publish it.

**Choose which agent answers** · Admin turns on — Pick an agent at the top of a
new chat; the whole conversation runs as that agent. See
[Agents that work for you](p05-agents).

**Share a conversation (co-drive)** · Admin turns on — Invite a colleague into
a new shared conversation you both drive. Everyone in it is limited to what
all current participants can access together. It appears in **Chats** as
**Shared** or **Shared with you**. **Requires:** the invited person has chat
access; the invitation is sent through the API for now (no Invite button in
the web chat yet); no file uploads in a shared conversation.

**Approve risky actions** · Available — Some actions pause and ask: **Allow
once**, **Allow for session** or **Deny**. Denying is always safe.

**Keep conversations in order** · Admin turns on — **Chats** lets you search,
pin, rename, archive and delete them.

**Let the chat remember your preferences** · Admin turns on — The chat may
propose a note such as "answer in Czech"; nothing is kept until you press
**Save**, and **What Agnes remembers** lists every note.

**Ask from Slack** · Admin turns on — Once the Agnes app is installed in Slack,
link your account and ask in a direct message, with `/agnes` or by mentioning
the app. Your access is the same as on the web.

**Call an agent** · Experimental — Press **Call** on an agent's card or dial its
number and talk it through; the transcript lands in your chats. A call cannot
look up data. **Requires:** Postgres app-state and a speech model key; phone
calls also need a telephone carrier.

Telegram only delivers notifications; you cannot ask it questions (see
[Governance, privacy and cost](p10-governance)).

## How it looks {#looks}

```screenshot
path: /chat
state: an answered question with a chart, the Sources row (one chip marked unverified) and the collapsed Assumptions row, two suggested follow-ups below
crop: conversation area, without the navigation rail
caption: An answer with a figure carries a Sources row, which lists the sources the answer declares and says so when none is declared.
```

```screenshot
path: /chat
state: an empty new chat with starter questions under the message box and the agent picker at the top
crop: message box, starter questions and agent picker
caption: Starter questions suggest what to ask, based on what you can access.
```

```screenshot
path: /chats
state: list with 8+ conversations, one pinned, one labelled Slack DM, one labelled Shared with you
crop: list area only, without the rail
caption: Web, Slack, shared and call conversations share one list.
```

**Walkthrough.** Open **New chat** and ask "How many new customers did we sign
last month, by country?". Open the **Sources** row: the table chip opens the
table, the metric chip its definition. Ask "Export that to Excel" and choose
**Download** or **Save to Library**.

## Who controls it {#controls}

- **Your access.** You see what your groups are granted, so colleagues can get
  different answers to one question. A shared agent works with its owner's
  access, narrowed by its scope, while row-level rules still apply to you. In
  a shared conversation everyone gets only what all participants can access.
- **Admins** turn on the web chat and grant it to groups, install Slack, and
  turn on chat memory and voice calls. Approving an action needs the web chat.
- **Limits.** Each person has a cap on conversations running at once and a
  daily AI spend limit. An unusually expensive answer pauses until you press
  **Continue**.
- **Privacy.** Admins can read transcripts. Everyone in a shared conversation
  sees everything said there. Agnes keeps a call's text, not its audio.

---

*Below: for builders*

## How it works {#how}

```diagram
title: A chat turn
kind: sequence
nodes: User; Web chat; Gateway (ChatManager); Sandbox; Broker; LLM provider; Agnes tools and data (MCP / REST, DuckDB)
edges: User -> Web chat: question; Web chat -> Gateway (ChatManager): message over WebSocket; Gateway (ChatManager) -> Sandbox: start or resume session; Sandbox -> Broker: model call, short-lived ticket; Broker -> LLM provider: request with real key; Sandbox -> Broker: tool call; Broker -> Agnes tools and data (MCP / REST, DuckDB): replayed as the session; Gateway (ChatManager) -> Web chat: streamed steps and answer
caption: The sandbox holds no credentials. Every model and tool call goes through the broker, which checks the model and budget before it adds the real key, and replays tool calls under the session's identity with access checked live.
```

Each conversation runs in its own sandbox. Before it starts, Agnes prepares a
workspace for the person: instructions filtered to their access, the plugins
and skills in their stack, corporate memory, saved notes and, if chosen, the
agent's profile. The sandbox holds no real credential. Model calls go to the
**broker**, which checks the pinned model and budget and adds the provider key
server-side. Tool calls are replayed inside Agnes under the session's
principal, rebuilt on every request:

- an ordinary session acts as the signed-in user;
- an agent session uses an `AgentPrincipal` (owner-derived authority ∩ agent
  scope, plus items an admin granted to the agent directly), with row-level
  policies bound to the caller;
- a co-drive session uses a `SessionPrincipal`: the intersection of the grants
  of all live participants (`left_at IS NULL`), never an admin short-circuit
  (`app/auth/session_principal.py`).

Co-drive is created by forking the owner's personal session
(`POST /api/chat/{session_id}/invite`). The invitee then asks for a one-time
ticket with `POST /api/chat/{session_id}/join-ticket` and opens the returned
WebSocket, `/api/chat/sessions/{id}/join?ticket=<ticket>`, which re-checks
participation before attaching. On the embedded `kai-agent` chat provider a
co-drive turn reaches no Agnes tools (`403 mcp_not_available_to_co_session`)
rather than running with wider access.

The **Sources** row is built from what the answer declares, then each
declared source is checked against what the turn actually ran. It is not an
execution-derived provenance record: an answer that declares nothing and
renders no figure shows no row.

Slack and voice calls use the same session machinery under the linked
person's identity. The Telegram bot is a separate service that links accounts
and delivers notifications; it runs no chat sessions.

## Build on it {#build}

**Complete example: ask an agent a question over REST.**

Prerequisites: the web chat is turned on for the instance (the session API
runs on the same machinery), you can use the agent `<agent-slug>`, and you
have a personal access token from your profile.

```bash
curl -X POST https://<your-agnes>/api/v1/agents/<agent-slug>/sessions \
  -H "Authorization: Bearer <your-token>" \
  -H "Content-Type: application/json" -d '{}'
# 201 {"session_id": "<session-id>"}

curl -N -X POST https://<your-agnes>/api/v1/sessions/<session-id>/messages \
  -H "Authorization: Bearer <your-token>" \
  -H "Content-Type: application/json" \
  -d '{"input": "How many new customers did we sign last month?"}'
```

Expected result: a stream of AG-UI server-sent events, starting with
`RUN_STARTED`, then `TEXT_MESSAGE_CONTENT` chunks (and tool-call events), and
ending with `RUN_FINISHED`.

Typical errors:

- `429` with `"code": "concurrency_cap"`: you already have as many
  conversations running as the instance allows; the body lists them.
  Finish or delete one and retry.
- `409 turn_in_flight`: the previous message in this session is still being
  answered.
- `503 chat_disabled`: the chat is off on this instance.

The same from the terminal:

```bash
agnes chat <agent-slug>                         # interactive, streaming
agnes chat <agent-slug> --once "How many orders yesterday?"
agnes chat transcript <session-id>              # same text as Copy transcript
agnes agent ask <agent-slug> "Summarize last week's refunds"
```

Reference:

- One-shot answer without a session: `POST /api/v1/agents/{slug}/responses`
  with `{"input": "..."}`; see [Agents that work for you](p05-agents).
- Your conversation count and limit: `GET /api/me`, or `agnes status`.
- Co-drive: `POST /api/chat/{session_id}/invite` with
  `{"invitee_email": "..."}` (owner only; the invitee needs chat access),
  then, as the invitee, `POST /api/chat/{session_id}/join-ticket` and the
  WebSocket URL in its `ws` field.
- MCP: `chat_skills` lists the skills and commands available in chat;
  `chat_upload_file` puts a file into a chat workspace.
- Voice settings for an agent you own:
  `agnes agent voice-settings <agent-slug> --enabled --language cs`.

## Extend it {#extend}

- **Skills and plugins** in a person's stack load into every chat sandbox and
  appear in the `/` menu. See [Skills and plugins](p08-skills-and-plugins).
- **Agents** give the chat a role, instructions, data scope and model; an
  agent can take its instructions from an artifact. See
  [Agents that work for you](p05-agents).
- **Corporate memory** and personal notes are staged into the workspace
  before each conversation. See [Company knowledge](p04-company-knowledge).
- **MCP sources** an admin registers add outside tools to the chat, gated by
  grants. See [Skills and plugins](p08-skills-and-plugins).

## What's next {#next}

- **Invite from the web chat.** Co-drive works end to end through the API,
  but the web chat does not yet draw an Invite control or the participant
  roster. Not available yet.

## Learn more {#more}

- User guide: *Chats, files and sharing*, *Asking good questions*, *What the
  chat knows about your data*, *What the chat remembers about you*, *Calling
  an agent* (under `/documentation`).
- Related pages: [Metrics and business definitions](p03-trusted-numbers),
  [Company knowledge](p04-company-knowledge),
  [Agents that work for you](p05-agents),
  [Publish and collaborate](p06-artifacts),
  [Connect your own tools](p09-your-tools),
  [Governance, privacy and cost](p10-governance),
  [Technical deep dive](t-technical-deep-dive).

<!-- sources: docs/product/product-pages/REVISION-1.md; docs/product/product-pages/research/astra-review-1.md; app/user_docs/chats.md (chats list labels, Sharing a conversation, Slack, co-drive artifact visibility); app/user_docs/asking-good-questions.md (Sources, none declared, unverified, Assumptions); app/user_docs/chat-memory.md; app/user_docs/voice-calls.md (no data tools, Postgres); app/user_docs/privacy-and-your-data.md; app/web/static/js/chat.js (renderSourcesChips; no Invite/Fork control); app/auth/session_principal.py (SessionPrincipal, AgentPrincipal); app/api/chat_copresence.py (invite: owner only, invitee needs CHAT access; join-ticket returns ws URL); app/api/chat.py (websocket /sessions/{id}/join); app/user_docs/chat-data-overview.md; CHANGELOG.md 1.4.0 (co-drive Invite/Fork button removed, API-only), co-drive uploads refused, kai-agent mcp_not_available_to_co_session; app/switches.py (chat default off, chat_approvals on, chat_user_memory off, chat_data_overview off, voice_calls off Postgres-only, agent_profiles on editable=False); app/web/router.py (_compute_can_chat CHAT grant); app/api/agent_sessions.py (create session 201 session_id, messages body input, 429 concurrency_cap, 409 turn_in_flight, 503 chat_disabled); app/api/agent_runtime.py (concurrency_cap_detail); cli/commands/chat.py; cli/commands/agent.py; app/api/mcp/foundation_tools.py; docs/product/product-pages/pages/p03-trusted-numbers.en.md (Definitions: no switch) -->
