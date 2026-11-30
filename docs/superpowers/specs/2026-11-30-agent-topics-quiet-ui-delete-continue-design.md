# Agent topics: a quieter entry point, delete, and "Continue from here"

Status: proposal, 2026-11-30.

## Intent

A person talks to an agent in one main conversation. Agent Topics
(`GLOSSARY.md` → *Agent Topic*) already let them keep side conversations with
the same agent, and the `agent_topics` switch is on in production. Three
things are missing for topics to be something people reach for without being
pushed into them:

1. **Topics are optional and quiet.** Someone who never opens a topic should
   not see topic controls next to every agent. Creating one is a deliberate
   choice behind the ⋯ menu.
2. **A topic can be deleted**, not only marked done.
3. **A conversation can branch from any answer.** "Continue from here" takes
   the conversation up to that answer into a new topic, so the person can
   follow a side question without derailing the main thread. It is not
   called "fork": the word is too technical for the people who use chat.

Success: a person who has never used topics sees no change in their main
conversation; a person who wants a side thread gets one in two clicks from the
answer where the side question came up, with the agent already knowing the
context.

## Today (verified in code, 2026-11-30)

- Switch `agent_topics` (`app/switches.py`), rollout, default off; on in the
  Keboola production and dev instances together with `agent_conversations`.
- API `app/api/agent_topics.py`: create (`POST /api/v1/agents/{agent_id}/topics`),
  rename, mark done and reopen (`PATCH /api/v1/agent-threads/{session_id}`),
  mark read. Open-topic limit per person and agent, 20 by default.
- CLI `agnes chat topic new|rename|close|reopen|read`, `agnes chat topics`.
- Web entry points in the code: a **+** "New topic with <agent>" action on
  every agent row of the rail's Agents section, which opens an inline title
  field (`web/src/chrome/history/RailAgents.tsx`), and a **Done topics** link
  under it shown unconditionally; a `TopicTree` with **New topic** under the
  open agent in the classic `/agents` list
  (`web/src/features/agents-list/TopicTree.tsx`, which opens the title dialog
  of `startTopic`). Inside an open topic the header ⋯ has **Rename topic** and
  **Mark done** (`web/src/features/chat/ChatPage.tsx`); a done topic shows
  "This topic is done" with **Reopen**.
- **What production shows: no way into topics at all.** Production runs the
  `simple_agents_list` switch, whose `SimpleAgentsList` renders no
  `TopicTree`, and its rail has no Agents section. The header ⋯ of an agent's
  main conversation reads Copy transcript, Share…, Edit agent, Save as
  template…, Duplicate, Delete… (checked in the browser, 2026-11-30). A topic
  can be opened only from the CLI or when the agent posts into one.
- **Conversation history** (`web/src/features/chat/ConversationHistory.tsx`):
  a History icon in the conversation header, shown only when there is more
  than the current conversation, lists the current conversation, earlier web
  conversations with the agent (read only, with **Back to current**) and
  questions asked from data apps (`GET /api/chat/agents/{agent_ref}/conversations`).
  It lists no topics.
- `app/user_docs/agent-topics.md` still describes a conversation switcher
  under the agent's name with **New topic**; no such component exists in
  `web/src`, so that paragraph is stale.
- **Earlier attempt at branching.** The hackathon branch built **Open in
  topic** (`POST /api/v1/agent-threads/{session_id}/continue-in-topic`, switch
  `agent_message_actions`), which seeded a new topic with the quoted message
  and the six messages before it, on the legacy chat page. Its port to `main`
  (draft PR #5735) was closed without merging; the Linear ticket TEAG-964
  ("Hackathon → prod: agent topics as tasks…") is still *Needs decision* and
  also proposes archive, recap and recall for topics.
- No delete. `hard_delete_session` (`src/repositories/chat_sessions_pg.py`)
  deletes only rows with `agent_thread IS NULL`, and
  `DELETE /api/chat/sessions/{chat_id}/permanent` refuses agent threads
  (`refuse_agent_thread`).
- History reaches a fresh runtime from the stored messages:
  `_build_restore_bundle` (`app/chat/manager.py`) stages a bounded excerpt
  (24,000 characters, newest first) and the full history file at sandbox boot,
  and both the docker runner and the copilot runtime read them
  (`app/chat/copilot_runtime.py` `_session_context_files`). A session whose
  messages exist before its first turn therefore starts with that context
  without any runtime change.
- An answer's ⋯ menu (`web/src/features/chat/AnswerFooter.tsx`, `extras`
  ordered by `MENU_ORDER`) already holds per-answer actions (Run details, Pin
  to Home, Save as artifact, Make it an agent) and knows the answer's `turnId`.

## Goals

- G1. No topic control is visible to a person until they choose to use topics.
- G2. **New topic** lives in the conversation header's ⋯ menu.
- G3. **Delete topic…** permanently removes a topic and its messages, after a
  confirmation that names it (UX principle *destructive-confirms*).
- G4. **Continue from here** on a finished answer creates a topic holding the
  conversation up to and including that answer, opens it, and the agent's
  first turn there has that history as context.
- G5. CLI, REST and docs reach the same actions (rule 8, sync-map).

## Non-goals

- Branching ordinary chats with the default assistant (`/chat` sessions that
  are not agent threads). They have no topic container; that is a later step
  if people ask for it.
- Branching from the middle of a turn, editing an earlier message, or
  re-running an answer in place.
- Carrying the sandbox's files, tool state or running background work into
  the new topic. Only the conversation text travels.
- Merging a topic back into the main conversation.
- A new switch. Everything here sits under `agent_topics` (rule 19: one switch
  covers the capability).

## Anti-goals

- The main conversation changes for someone who never uses topics.
- A continued topic doubles anything that is counted per message: daily spend,
  token totals, LLM cost, or Brain signals from the person's corrections.
- Delete leaves orphans: a background run, an Agent Task or a sandbox still
  pointing at a topic that is gone.

## Approaches considered for "Continue from here"

**A. Copy the messages into a new topic (chosen).** The new topic is an
ordinary Agent Topic whose first rows are copies of the source conversation's
messages up to the chosen answer, followed by a marker row. Everything that
reads a conversation (the transcript, restore at sandbox boot, export, search)
works unchanged, and deleting either conversation never affects the other.
Cost: duplicated text in `chat_messages`, and every per-message counter has to
ignore the copies (see Constraints).

**B. A pointer to the parent and a cut-off.** The new topic stores
`continued_from_session_id` and the last message id, and readers prepend the
parent's history. No duplication, but every reader of history (restore,
transcript, export, session analysis, search, the unseen-posts digest) must
learn about the prefix, and deleting or clearing the parent silently changes
the child.

**C. Rewind in place.** A marker in the same conversation that limits the
agent's context to messages before it, like `/clear` does today
(`app/chat/context_clear.py`). Cheap, but it is not "going to the side": the
person loses the thread they were in, which is the opposite of the request.

A keeps one conversation self-contained and needs no change to the runtimes,
so it is the one to build. The hackathon's **Open in topic** was A with a
cut: it copied the quoted message and the six before it. A copies the whole
conversation up to the answer, because the restore path already bounds what
the agent reads (the newest 24,000 characters as context, the rest as a file
it can open), so a cut adds a rule without saving anything.

## Design

### 1. Quiet entry point (G1, G2)

The design targets what production runs: the simple Agents list and the
conversation header. Until a person starts a topic, nothing changes in the
list or the rail.

- **Create:** the conversation header ⋯, in the main conversation and in every
  topic, gets **New topic** as its first item. It opens the new topic at once,
  with no title to fill in (the person's decision, 2026-11-30).
- **Naming:** a topic starts without a title and shows as *New topic* (muted)
  in the header, the list and the history menu. After its first answer the
  existing chat auto-title (`_maybe_start_auto_title` in `app/chat/manager.py`,
  which already runs only while a session has no title) names it from the
  first message typed in the topic. **Rename topic…** sets a name the person
  chose, and auto-title never replaces it. `POST /api/v1/agents/{agent_id}/topics`
  takes `title` as optional, and `agnes chat topic new <agent> [title]` too.
- **The same ⋯ on the agent's row:** in the Agents list, the agent's row
  shows ⋯ on hover and while it is open, with the same items as the
  conversation header's ⋯ (New topic, Copy transcript, Share…, Edit agent,
  Save as template…, Duplicate, Delete…).
- **A topic shows in the list:** each open topic appears indented under its
  agent's row, selected while it is open, marked **New** right after it is
  created until the person leaves it, and bold with an unread dot when the
  agent posts into it. Each topic row has its own ⋯ (New topic, Rename
  topic…, Mark done, Copy transcript, Delete topic…). A done topic leaves the
  list and stays in Conversation history.
- **Find and switch:** the **Conversation history** menu lists, under
  Current, the person's open topics with that agent (title, unread dot), then
  a **Done topics** entry when there is at least one, then the earlier
  conversations as today. Picking a topic opens it in place, like picking an
  earlier conversation. Because the History icon already hides itself when
  there is nothing but the current conversation, someone who has never used
  topics sees no change.
- **In a topic:** the header title is the topic's title, and the ⋯ menu reads
  **New topic**, **Rename topic…**, **Mark done**, the agent's items, then
  **Delete topic…** last after a separator. In a done topic it reads **New
  topic…** and **Delete topic…** (Reopen stays on the "This topic is done"
  notice). **Back to main conversation** sits where **Back to current** sits
  for an earlier conversation.
- **Unread:** an unread post in a topic shows on the agent's row as the
  unread mark the row already has; the History icon carries the same dot.
- The classic list's `TopicTree` and the rail's Agents section keep working
  for instances that run without `simple_agents_list`, minus their always-on
  **New topic** / **+** buttons, so every instance has one way in.
- The limit message keeps today's wording, which takes the number from the
  server's `topic_limit_reached` answer and never hard-codes it; **Continue
  from here** uses the same message.
- Fix the stale switcher paragraph in `app/user_docs/agent-topics.md` as part
  of the docs change.

### 2. Delete topic (G3)

- `DELETE /api/v1/agent-threads/{session_id}`: owner only (the same
  `_owned_thread_dep` gate as rename), topics only (`409 main_conversation`
  for the main one), `409 turn_running` while a turn runs, `409 topic_has_task`
  while any `agent_tasks` row points at the topic, whatever its status.
  `agent_tasks.topic_session_id` is NOT NULL with no foreign key
  (`migrations/versions/0358_agent_tasks.py`), so deleting such a topic would
  leave task rows pointing at nothing; the person marks the topic done
  instead. The web does not offer **Delete topic…** on such a topic and says
  why on hover (UX principle *disabled-says-why*).
- Order mirrors the permanent chat delete: fence background runs
  (`fence_runs_before_teardown`), tear down the sandbox (`_kill_quietly`,
  typed retryable refusal if teardown fails), delete the row and its messages
  in one transaction with the same scrubbing `hard_delete_session` does
  (`chat_message_feedback` deleted, `llm_calls` identity scrubbed, background
  run bindings scrubbed), then `purge_chat_sessions` for what was derived from
  it.
- The repository change is a topic-scoped delete on the conversation
  repository (`agent_conversation_repo().delete_topic`), taking the
  per-person-and-agent advisory lock the other topic writes take, rather than
  widening `hard_delete_session`'s `agent_thread IS NULL` guard.
- Web: **Delete topic…** in the topic's ⋯ and on a done topic's row under
  **Done topics**. Dialog: "Delete "<title>"? Its messages are deleted for
  good. To keep them, mark the topic done instead." Buttons **Delete topic**
  (danger) and **Cancel**. After delete the page opens the main conversation
  and toasts "Topic deleted."
- Audit: `agent.topic.delete` in `CATALOG` and `POSTURE`.

### 3. Continue from here (G4)

- Entry: **Continue from here (new topic)** in a finished answer's ⋯ menu
  (`AnswerFooter` `extras`, ordered after the existing items), only in an
  agent conversation (main or topic, open or done) with `agent_topics` on.
  Not on an answer still streaming, a failed turn, or an agent post the
  person has not answered (those have no turn of their own to end at).
- It starts the topic at once, with no dialog and no title, and opens it. The
  topic is named like any other: from the first message typed in it, never
  from the copied messages.
- `POST /api/v1/agent-threads/{session_id}/continue` with
  `{ "through_turn_id": "..." }` (an optional `title` is accepted for the
  CLI): owner only, `404` when the
  turn has no message in that conversation (`chat_messages.turn_id`),
  `409 turn_running` when that turn is not finished (`chat_turns`),
  `409 topic_limit_reached` at the limit, and `409 session_restricted` when
  the source session carries a held sensitivity decision (`restrict` or
  `erase`, `app/auth/session_sensitivity.py`), so a copy can never expose or
  outlive content that was held. It creates the topic (`created_by="person"`)
  and copies, in one transaction:
  - the messages `runtime_handoff.history_messages` would give the source
    (so a `/clear` before the chosen answer is respected and managed
    steering messages are left out), up to and including the last message of
    `through_turn_id`;
  - each copy keeps role, content, parts and `created_at`, gets a new id, and
    records `copied_from_message_id` (with no foreign key, so a copy stays a
    copy after its source is deleted); token counts, `spend_usd`,
    LLM latency and cost fields are zero on the copy;
  - each source turn gets one new turn id, shared by that turn's copies. The
    copies therefore keep their feedback, ⋯ menu and **Continue from here**
    without colliding with the source's feedback (looked up by `turn_id` and
    `user_id`). No `chat_turns`, `usage_turns` or `llm_calls` rows are copied,
    so **Run details** is not offered on a copied answer;
  - then one marker row, rendered as a divider: "Continued from <source
    title> · <time of the answer>", linking back to the answer in the source
    (the main conversation's title is the agent's name).
- The new topic is marked read up to the marker, so it does not show as
  unread, and the web opens it at once.
- The agent's first turn in the topic boots a fresh sandbox, which stages the
  copied history through the existing restore path. No runtime change.
- Audit: `agent.topic.continue` with the source session, the new topic and the
  number of messages copied (ids and counts only).

### 4. CLI, MCP, docs

- CLI: `agnes chat topic delete <topic id>` (asks unless `--yes`) and
  `agnes chat topic continue <session id> --through-turn <turn id> [--title …]`.
  `agnes chat history` (or the existing transcript command) prints turn ids
  so the CLI can name one.
- MCP: none for delete (destructive, person-only; classified `_EXEMPT` with
  that reason); `continue` gets the same classification unless a review asks
  for a tool.
- `app/user_docs/agent-topics.md`: rewrite *In the web* for the ⋯ entry
  point, add *Deleting a topic* and *Continuing from an answer*, and the two
  CLI commands. `docs/api-reference.md` for both routes. One
  `changelog.d/` fragment.
- `GLOSSARY.md` → *Agent Topic*: add that a topic can be started from an
  answer ("Continue from here", never "fork" or "branch" in the UI) and can be
  deleted.

## Constraints

- Postgres only, like the rest of agent conversations; one Alembic revision
  adds `chat_messages.copied_from_message_id` (nullable) if no existing column
  can carry it.
- **Counters ignore copies.** The daily spend re-seed sums
  `chat_messages.spend_usd` and chat cost reads token columns, so copies carry
  zero usage.
- **A correction typed once is captured once** (`.claude/rules/brain.md`,
  goal 3). Session analysis and the Brain fast path read copied messages as
  context, so a correction in the topic ("no, that's wrong") is read against
  what it refers to, but they never emit a signal whose evidence is a copied
  message. The same holds for every other reader that derives something from
  a person's words: personal capture, `src/standing_instructions/capture.py`
  and `src/product_events/backfill.py`. If the analysis input cannot mark
  context-only rows cheaply, the fallback is to skip copies entirely and
  accept the weaker context; the builder says which in the PR.
- The new topic goes through sensitivity classification like any other
  session.
- Private like any topic: only the person sees it, the agent's owner does not.
- No comments in code (rule 2); user-visible strings sentence case.
- `/agents` UI bar (`.claude/rules/agents-ui.md`): the list and conversation
  must not shift when a topic appears or disappears; measure before and after.

## Decided by the product owner

- Topics stay optional; the entry point is the ⋯ menu.
- A topic can be deleted, not only archived; **Mark done** stays as the
  archive.
- Branching is offered and is not called "fork".

## Calls made in this proposal (open to change)

- The name **Continue from here** for the action, and that its result is an
  ordinary Agent Topic rather than a new kind of thing.
- Copying (approach A) over a pointer or a rewind.
- Continue only in agent conversations, not in plain chats.
- Delete refused while any Agent Task row points at the topic, so a topic a
  task ever used can only be marked done.
- Continue refused from a session with a held sensitivity decision.
- Copies get fresh turn ids and no run records; Run details is not offered on
  them.
- The Brain reads copies as context but never captures from them.
- Continue allowed from a done topic too (it reads like reopening history
  without reopening the topic).
- Open topics are listed both indented under their agent in the Agents list
  and in the existing **Conversation history** menu; done topics only in the
  menu. Both are the Agents page owner's components, so the change is agreed
  with them before it is built.
- **Continue from here** over the hackathon's "Open in topic": the action is
  about where the conversation goes on from, not about a topic.

## Left to the builder

- Exact component split in the web (where the switcher's visibility check
  lives, how the marker row renders; reuse the `/clear` divider styling).
- Whether `copied_from_message_id` is a column or a key in the message's
  existing metadata, as long as the counters can filter on it cheaply.
- How the auto-title input skips copied messages (it reads the first message
  without `copied_from_message_id`).

## Verification

- Live, on an instance with `agent_topics` on and the copilot runtime (the
  production harness): continue from the third answer of a main conversation,
  ask "what did we decide two answers ago?" in the new topic, and the agent
  answers from the copied history; the main conversation is unchanged; the
  daily spend and `agnes admin telemetry chat-cost` did not grow from the copy.
- Delete a topic with a finished background run: the row, messages and
  sandbox are gone, `llm_calls` rows remain with scrubbed identity, the audit
  shows `agent.topic.delete`.
- A person with no topics sees no topic control in the rail, on `/agents` or
  in the conversation, other than **New topic** in ⋯.
- Basic route tests for the two endpoints (owner gate, `409` cases), per
  rule 13; the `/agents` UI checks from `agents-ui.md` for the removed
  buttons.
