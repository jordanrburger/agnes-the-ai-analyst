# Agent topics: quiet way in, delete, Continue from here — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make agent topics reachable on production without a title dialog, let a person delete a topic, and start a topic from any finished answer with "Continue from here (new topic)".

**Architecture:** Backend: a topic may be created untitled and is named by the existing chat auto-title; a new `chat_messages.copied_from_message_id` column marks copies; two routes on `/api/v1/agent-threads/{session_id}` (`DELETE`, `POST …/continue`). Web: the conversation header ⋯ and the agent's row ⋯ in the simple Agents list carry New topic; open topics show indented under their agent; the answer ⋯ carries Continue from here.

**Tech Stack:** FastAPI, SQLAlchemy Core on Postgres, Alembic; React + TanStack Query + `@keboola/design` patterns; Typer CLI.

**Spec:** `docs/superpowers/specs/2026-11-30-agent-topics-quiet-ui-delete-continue-design.md`. Approved look: the clickable demo in the Agnes artifact `SZHJ4vgLhr5XgI_kkKJNSoZE` (v6).

## Global Constraints

- Everything sits under the existing `agent_topics` switch (`app/switches.py`); no new switch, no new environment variable.
- Postgres only. The new column follows the `0619_chat_message_spend_usd` precedent (Alembic only, no DuckDB schema change).
- No comments in added or changed code (CLAUDE.md rule 2); the why goes in the PR.
- One `changelog.d/<slug>.md` fragment; never edit `CHANGELOG.md`.
- UI words, exactly: `New topic` (menu item and untitled placeholder), `Rename topic…`, `Mark done`, `Delete topic…`, `Continue from here (new topic)`, `Back to main conversation`, `Continued from <source> · <time>`, `View`. Never "fork" or "branch" in UI, CLI help or docs.
- Delete confirm: title `Delete this topic?`, body `<title> and its messages are deleted for good. To keep them, mark the topic done instead.`, confirm `Delete topic` (danger), cancel `Cancel`; success toast `Topic deleted.`
- Topic-limit wording stays the server-driven one in `startTopic.ts` (`topicLimitWords`), used by New topic and Continue from here.
- A person's rename always wins: auto-title writes through `set_title_if_unset` only.
- `.claude/rules/agents-ui.md` applies to every `/agents` change (no layout shift, skeleton parity, 44 px touch targets).
- Tests are basic coverage only (CLAUDE.md rule 13); API tests use the existing `world` / `seeded_app_both` fixtures in `tests/db_pg/test_agent_conversations_pg.py`.

## Review Focus

- A `/clear` inside the source before the chosen answer: the topic gets only the messages after the clear (Task 3 test `test_continue_respects_clear`).
- Continue on an answer whose turn is still running, failed, or is not in that conversation: 409 / 404, never a half-created topic (Task 3 tests).
- A continued topic is auto-titled from the first message typed in it, not from a copied question (Task 2 test `test_first_user_message_skips_copies`).
- Delete while a background run or sandbox holds the topic: teardown first, typed 503/409 on failure, never an orphan (Task 4 test `test_delete_topic_with_task_refused` and the teardown order).
- An untitled topic everywhere it is listed (header, list, history menu, CLI, rail, Inbox titles) reads `New topic`, never blank or `Untitled` (Task 1 CLI test, Task 5/7 vitest).

---

### Task 1: Untitled topics

**Files:**
- Modify: `app/api/agent_topics.py` (`CreateTopicBody`, `create_agent_topic`)
- Modify: `src/repositories/agent_conversations_pg.py` (`create_topic`, `_create_topic_on`, `acquire_topic_on` title types)
- Modify: `cli/commands/chat.py` (`chat_topic_new` title optional; `_thread_line` placeholder `New topic`)
- Test: `tests/db_pg/test_agent_conversations_pg.py`, `tests/test_cli_chat.py`

**Interfaces:**
- Produces: `POST /api/v1/agents/{agent_id}/topics` accepts `{}` or `{"title": null}` → 201 with `"title": null`. `create_topic(..., title: str | None, ...)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_topic_created_without_title(world, topics_on):
    r = world.client.post(f"/api/v1/agents/{world.agent_id}/topics", json={})
    assert r.status_code == 201
    assert r.json()["title"] is None

def test_blank_title_still_refused(world, topics_on):
    r = world.client.post(f"/api/v1/agents/{world.agent_id}/topics", json={"title": "   "})
    assert r.status_code == 422
```

In `tests/test_cli_chat.py`: `agnes chat topic new <agent>` with no title posts `{}`; a listed row whose title is null prints `New topic`.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_agent_conversations_pg.py -k "without_title or blank_title" tests/test_cli_chat.py -k topic -q`
Expected: FAIL (422 on `{}`).

- [ ] **Step 3: Implement**

`CreateTopicBody.title: str | None = Field(default=None, max_length=400)`; the validator runs only when not `None`. `_create_topic_on` stores `None` as-is (`title[:TITLE_MAX_CHARS] if title else None`). Auto-title needs no change: `_maybe_start_auto_title` already runs while `session.title` is empty.

- [ ] **Step 4: Run tests, then commit** `feat(topics): a topic can start without a title`

### Task 2: Mark copied messages and keep them out of counters and the Brain

**Files:**
- Create: `migrations/versions/0696_chat_message_copied_from.py` (`ALTER TABLE chat_messages ADD COLUMN copied_from_message_id text`; update `migrations/HEAD`)
- Modify: `src/models/chat.py` (column), `app/chat/types.py` (`ChatMessage.copied_from_message_id: str | None = None`)
- Modify: `src/repositories/chat_messages_pg.py` (`insert_message_on` gains `copied_from_message_id: str | None = None`; `get_first_user_message` adds `AND copied_from_message_id IS NULL`)
- Modify: `src/conversation_export.py` (`list_for_sessions` consumers skip rows with `copied_from_message_id`), `src/product_events/backfill.py` (`_chat_messages`, `chat_answers` filter), `src/standing_instructions/capture.py` (`_own_user_message` returns `None` for a copy)
- Test: `tests/db_pg/test_agent_conversations_pg.py`

**Interfaces:**
- Produces: `insert_message_on(conn, ..., copied_from_message_id: str | None = None)`; `ChatMessage.copied_from_message_id`.

- [ ] **Step 1: Write the failing tests**

```python
def test_first_user_message_skips_copies(world):
    # a session whose first user row is a copy and second is typed
    assert chat_message_repo().get_first_user_message(sid).content == "typed question"

def test_export_skips_copied_messages(world):
    recs = records_for_session_ids([sid])
    assert all(m["content"] != "copied question" for m in recs[0]["messages"])
```

- [ ] **Step 2: Run to verify they fail**, then **Step 3: implement** (Brain choice from the spec's fallback: copies are skipped entirely in `conversation_export`, so analysis, fast path and personal capture never see them; say so in the PR).
- [ ] **Step 4:** `.venv/bin/pytest tests/db_pg/test_agent_conversations_pg.py -k copies -q` and the migration round trip `.venv/bin/pytest tests/ -k "migration and head" -q` pass. Commit `feat(chat): mark copied messages and leave them out of analysis`.

### Task 3: `POST /api/v1/agent-threads/{session_id}/continue`

**Files:**
- Modify: `app/api/agent_topics.py` (route `continue_agent_thread`, body `ContinueBody{through_turn_id: str, title: str | None = None}`)
- Modify: `src/repositories/agent_conversations_pg.py` (`continue_topic`)
- Modify: `app/chat/context_clear.py`-style marker: add `continued_marker_parts(source_session_id, source_message_id, source_title, at)` next to `marker_parts`, stored the same way as the `/clear` marker, part type `continued_from`
- Modify: `src/audit_events.py` (`agent.topic.continue` in `CATALOG`), `src/audit_posture.py` (`POST /api/v1/agent-threads/{session_id}/continue`)
- Modify: `cli/commands/chat.py` (`agnes chat topic continue <session-id> --through-turn <turn-id> [--title]`), `tests/test_documentation_api_triple_surface.py` (`_EXEMPT` entry, reason updated to cover delete and continue: person-only, no MCP), `docs/api-reference.md`, `tests/db_pg/test_endpoints_smoke.py`
- Test: `tests/db_pg/test_agent_conversations_pg.py`

**Interfaces:**
- Consumes: Task 1 untitled create, Task 2 `insert_message_on(copied_from_message_id=...)`.
- Produces: response `ThreadOut` plus `"copied": int`; repo `continue_topic(*, session_id: str, main_session_id: str, user_email: str, agent_id: str, title: str | None, limit: int, messages: list[ChatMessage], marker_parts: list[dict]) -> tuple[ChatSession, int]`.

- [ ] **Step 1: Write the failing tests**

```python
def test_continue_copies_up_to_turn(world, topics_on):  # 2 turns in main, continue through turn 1
    r = post_continue(main_id, turn_1)
    assert r.status_code == 201 and r.json()["copied"] == 2 and r.json()["title"] is None
    msgs = list_messages(r.json()["session_id"])
    assert [m.role for m in msgs][:2] == ["user", "assistant"] and all(m.copied_from_message_id for m in msgs[:2])
    assert msgs[-1].parts[0]["type"] == "continued_from"
    assert all((m.spend_usd or 0) == 0 and not m.tokens_in for m in msgs)
    assert msgs[0].turn_id != turn_1
    assert len(list_messages(main_id)) == 4

def test_continue_respects_clear(...)        # only messages after the last /clear are copied
def test_continue_unknown_turn_404(...)      # detail code "turn_not_found"
def test_continue_running_turn_409(...)      # "turn_running", no topic created
def test_continue_held_session_409(...)      # "session_restricted" when effective decision in HELD
def test_continue_at_limit_409(...)          # "topic_limit_reached" with "limit"
```

- [ ] **Step 2: Run to verify they fail** (404 on the route).
- [ ] **Step 3: Implement.** Selection in the route: `runtime_handoff.history_messages(repo, source)` sliced through the last message whose `turn_id == through_turn_id`. Checks in this order: owner (`_owned_thread_dep`), `has_turn` → 404, turn finished (`chat_turns_repo().get_turn(...).outcome` set, else `turn_status(...).in_flight` false) → else 409, `effective_decision` in `HELD` → 409, then the repo call (limit → 409). The repo method takes the pair lock, creates the topic, inserts copies in one transaction with new ids, one new turn id per source turn, `created_at` from the source, zero usage, `copied_from_message_id`, then the marker row; the topic's `last_message_at` is now. Source title: the topic's title, or the agent's name for the main conversation.
- [ ] **Step 4: Run tests**, `python3 scripts/verify_syncmap.py`, `make update-openapi-snapshot`; commit `feat(topics): continue a conversation in a new topic from an answer`.

### Task 4: `DELETE /api/v1/agent-threads/{session_id}`

**Files:**
- Modify: `app/api/agent_topics.py` (route `delete_agent_thread`)
- Modify: `src/repositories/chat_sessions_pg.py` (extract the scrub block of `hard_delete_session` into `_scrub_deleted_session_on(conn, chat_id: str) -> None`, reused by both)
- Modify: `src/repositories/agent_conversations_pg.py` (`delete_topic(session_id: str) -> bool`: pair lock, `DELETE FROM chat_sessions WHERE id=:id AND agent_thread='topic'`, scrub, delete `agent_thread_post_receipts` rows)
- Modify: `src/audit_events.py` / `src/audit_posture.py` (`agent.topic.delete`), `cli/commands/chat.py` (`agnes chat topic delete <id> [--yes]`), `docs/api-reference.md`, `tests/db_pg/test_endpoints_smoke.py`
- Test: `tests/db_pg/test_agent_conversations_pg.py`

**Interfaces:**
- Produces: `DELETE` → 204; errors `409 main_conversation`, `409 turn_running`, `409 topic_has_task`, typed teardown failure as `delete_session_permanently` does.

- [ ] **Step 1: Write the failing tests**

```python
def test_delete_topic(world, topics_on):
    tid = _new_topic(world)
    assert world.client.delete(f"/api/v1/agent-threads/{tid}").status_code == 204
    assert world.client.get(f"/api/v1/agent-threads/{tid}").status_code == 404

def test_delete_main_conversation_refused(...)   # 409 main_conversation
def test_delete_topic_with_task_refused(...)     # any agent_tasks row on the topic → 409 topic_has_task
def test_delete_other_persons_topic_404(...)
```

- [ ] **Step 2: Fail**, **Step 3: implement** in the order of `delete_session_permanently`: fence runs, `_kill_quietly(..., confirm=True)`, repo delete, `purge_chat_sessions`, audit. **Step 4: pass**, OpenAPI snapshot, commit `feat(topics): delete a topic`.

### Task 5: Web — New topic without a dialog, the topic's ⋯, delete, untitled display

**Files:**
- Modify: `web/src/features/agent-conversation/api.ts` (`call` accepts `'DELETE'`; `newTopic(agentId: string, title?: string | null)`; `deleteTopic(sessionId: string): Promise<void>`; `continueTopic(sessionId: string, throughTurnId: string): Promise<TopicItem & { copied: number }>`)
- Modify: `web/src/features/agent-conversation/startTopic.ts` (no prompt: create untitled, then `onCreated`; export `topicLimitWords`)
- Modify: `web/src/features/chat/ChatPage.tsx` (header menu: `New topic` first in main and topic; in an open topic `Rename topic…`, `Mark done`, then `Delete topic…` last with `separator`; in a done topic `New topic` and `Delete topic…`; `ConfirmAction` for delete; untitled topic title `New topic` muted)
- Test: `web/src/features/chat/ChatPage.test.tsx`

**Interfaces:**
- Consumes: Tasks 1, 4 routes.
- Produces: `conversationApi.deleteTopic`, `conversationApi.continueTopic`, `startTopic(agentId, onCreated)` with no dialog.

- [ ] **Step 1: vitest** — header menu of a main conversation starts with `New topic`; of an open topic contains `Rename topic…`, `Mark done`, `Delete topic…`; confirming delete calls `DELETE /api/v1/agent-threads/<id>` and toasts `Topic deleted.`; an untitled topic renders the title `New topic`. A 409 `topic_has_task` shows `This topic receives an agent task's results. Mark it done instead.`
- [ ] **Step 2: fail**, **Step 3: implement** (delete mutation `meta: { success: 'Topic deleted.' }`; after delete open the main conversation), **Step 4:** `pnpm --dir web exec vitest run src/features/chat/ChatPage.test.tsx` and `pnpm --dir web typecheck` pass; commit `feat(web): start, rename, finish and delete a topic from the conversation menu`.

### Task 6: Web — Continue from here and the marker line

**Files:**
- Modify: `web/src/features/chat/AnswerFooter.tsx` (prop `onContinueTopic?: () => void`; extra `{ id: 'continue', label: 'Continue from here (new topic)' }`, `MENU_ORDER` gains `'continue'` first)
- Modify: `web/src/features/chat/AssistantMessage.tsx`, `web/src/features/chat/Transcript.tsx` (pass `onContinueTopic(turnId)` only when the chat is an agent conversation, main or topic, and topics are on; name avoids the existing `onContinue`)
- Modify: the transcript renderer of the `/clear` divider (find `cleared_frame` / context-cleared rendering) to render a `continued_from` part as `Continued from <source> · <time>` with a `View` link that opens the source conversation scrolled to the message
- Modify: `web/src/features/chat/ChatPage.tsx` (handler: `conversationApi.continueTopic(chatId, turnId)`, then open the new topic, limit wording on 409)
- Test: `web/src/features/chat/AnswerFooter.test.tsx`, `web/src/features/chat/ChatPage.test.tsx`

- [ ] **Step 1: vitest** — the menu shows `Continue from here (new topic)` only when `onContinueTopic` is passed; clicking it posts `{ through_turn_id }` and opens the returned topic; a `continued_from` part renders the line with `View`.
- [ ] **Steps 2–4** as above; commit `feat(web): continue from an answer in a new topic`.

### Task 7: Web — the agent's row ⋯, topics under the agent, history, rail cleanup

**Files:**
- Modify: `web/src/features/agents-list/SimpleAgentsList.tsx` (prop `under?: (agent) => ReactNode` rendered after each row), `SimpleAgentRow.tsx` (none beyond the menu it receives)
- Modify: `web/src/routes/agents/index.tsx` (`simpleMenuFor`: `New topic`, `Copy transcript` first, then the existing items; pass `under` rendering each agent's open topics from the one `GET /api/v1/agent-conversations` read the page already uses, whose rows carry `topics` per agent; refresh it on `agnes:agent-conversations-updated`)
- Create: `web/src/features/agents-list/TopicRows.tsx` (indented `ListRow`s with `RowMenuAction`; selected when open; `New` pill until the person leaves the topic; unread bold + dot; title `New topic` muted when untitled)
- Modify: `web/src/features/chat/ConversationHistory.tsx` (sections Topics and Done topics from `conversationApi.topics` / `doneTopics`, above Earlier)
- Modify: `web/src/chrome/history/RailAgents.tsx` (remove the `+` action, `startNewTopic`, `createTopic`, `newTopicOpen`, the inline form; keep `newTopicError` for reopen) and `app/web/static/css/rail.css` (`rail-topic-new*`, `rail-agent-new-topic` rules)
- Modify: `web/src/features/agents-list/TopicTree.tsx` (no `New topic` button; render only when the agent has a topic)
- Test: `web/src/routes/agents/index.test.tsx`, `web/src/features/chat/ConversationHistory.test.tsx`, `web/src/features/agents-list/TopicTree.test.tsx`

- [ ] **Step 1: vitest** — simple list: an agent with one open topic renders a nested row titled with the topic's title; the row menu starts with `New topic`; ConversationHistory lists `Topics` and `Done topics`; TopicTree has no `New topic` button.
- [ ] **Steps 2–4**, then the `/agents` UI checks of `.claude/rules/agents-ui.md` (filmstrip of `/agents?open=<agent>` with a topic; WebKit and Chromium; 1440×900 and iPhone 15 Pro); commit `feat(web): topics under their agent and the agent's menu in the list`.

### Task 8: Docs, glossary, changelog, local gate

**Files:**
- Modify: `app/user_docs/agent-topics.md` (rewrite *In the web*; remove the stale switcher paragraph; add *Deleting a topic*, *Continuing from an answer*, *How a topic is named*; CLI lines for `delete` and `continue`)
- Modify: `GLOSSARY.md` → *Agent Topic* (started from an answer with "Continue from here", named automatically, deletable)
- Create: `changelog.d/agent-topics-continue-delete.md`

- [ ] **Step 1:** write the docs. **Step 2:** local gate: `python3 scripts/verify_syncmap.py`; `.venv/bin/pytest tests/db_pg/test_agent_conversations_pg.py tests/test_cli_chat.py tests/test_documentation_api_triple_surface.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_route_auth_guard.py -q`; `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`; `pnpm --dir web check`. All green. **Step 3:** commit `docs(topics): delete, continue and automatic names`.
- [ ] **Step 4:** live check on a local instance with `agent_topics` on (verify-agnes-app, `AGNES_VERIFY_PORT=auto`): New topic, first question names the topic, Continue from here, the agent answers from the copied context, delete. Then a whole-branch adversarial review, push, draft PR.
