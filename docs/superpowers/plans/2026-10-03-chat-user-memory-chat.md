# Chat user memory — the chat PR — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task.

**Goal:** In the web chat on the engine provider, a note the agent proposes with `remember` appears as one quiet line under the answer that the user can save, edit, dismiss and undo; a new conversation can be started without memory; and the engine's generic approval card never appears for `remember`.

**Architecture:** The server gains the two write actions the line needs (approve with edited text, revert an approval) on the existing memories PATCH route. The engine provider answers the engine's approval request for `remember` itself. `chat.js` treats `remember` like `AskUserQuestion` — no tool card — and draws the line from the tool call's arguments and result, live and on reload, reconciled against the note's current status. The composer toggle is a pending choice applied when the first message creates the session, the way the agent picker already works.

**Tech stack:** FastAPI, SQLAlchemy Core (Postgres) + frozen DuckDB sibling, Typer CLI, vanilla ES-module JavaScript (`app/web/static/js/chat.js`), Jinja (`chat.html`), node-executed UI tests driven from pytest.

**Spec:** `docs/superpowers/specs/2026-09-30-chat-user-memory-on-engine-design.md` — §1 (conversation level, the control), §4 (approval in the conversation), and both corrections tables. The server PR (#3352) is the base.

## Global constraints

- Stacked on `zs/chat-user-memory-server`. Everything is behind `features.chat_user_memory` (off by default; Postgres + agent profiles). With it off, or on the frozen DuckDB backend, the chat page renders exactly as today: no control, no hint, no header label. The line itself depends only on a `remember` tool result, which cannot occur while the feature is off.
- **No comments in added or changed lines**, in any language (Python, JavaScript, CSS, HTML/Jinja). `chat.js` is heavily commented; new code is not. Runtime docstrings (FastAPI routes, Typer commands) are fine.
- **Model text is never parsed.** The note text, the replaced note's text and the reason reach the DOM through `textContent` only — never `innerHTML`, never the markdown renderer.
- All UI strings are English literals (the file has no i18n). Use exactly the strings in this plan.
- CSS uses `--ds-*` tokens only; no raw hex; no new file under `app/web/static/css/` or `app/web/static/js/` — styles go in the existing `chat.css`, behaviour in the existing `chat.js`.
- A method changed or added on the `agent_memories` repository pair lands on BOTH siblings (`agent_memories.py`, `agent_memories_pg.py`) with the contract test extended.
- No new endpoint. No new environment variable. No customer names or hostnames in any file.
- Tests run in the foreground to a log in the plan workspace, exit code read; only the files a task names; never `-n auto`.
- Naming: this feature's JavaScript uses the prefix `_userNote` / CSS `cloud-chat-note`. `chat.js` already has `_loadMemoryFollowUp` (a corporate-memory chip) — a different feature; do not touch it and do not reuse "memory" in new identifiers there.
- The engine spells a host tool `mcp__host__<name>`; the tool is `mcp__host__remember`. A `tool_result` frame carries the call id in `tool`, not the name — pair by `tool_use_id`.

## Review focus

1. **A note whose text is HTML or markdown** (`<img src=x onerror=…>`, `**bold**`, a link). Expected: shown verbatim as text. → Tasks 7, 8.
2. **The same `remember` result delivered twice** (socket replay, then history reload). Expected: one line, not two; an answered proposal comes back collapsed and never asks again. → Tasks 7, 8.
3. **A click that fails** (network error, 404 because the note is gone, 409 because it is no longer pending). Expected: the line stays or collapses to a truthful sentence; never "Saved." without a 200. → Task 7.
4. **Another tool whose name merely ends in `remember`** (`mcp__other__remember`, a passthrough `source.remember`). Expected: the generic approval card and a generic tool card, as for any tool. → Tasks 4, 7.
5. **The feature off, or a non-default agent picked.** Expected: no control, no hint, no label, and `memory_off` never sent. → Tasks 3, 9.

---

## File structure

| File | Responsibility |
|---|---|
| `app/api/agents_admin.py` (modify) | PATCH body gains `content` (approve an edited note) and the `revert` action. |
| `src/repositories/agent_memories.py`, `agent_memories_pg.py` (modify) | `approve(memory_id, content=None)`, new `revert(memory_id)`. |
| `app/api/agent_memory.py` (modify) | `current_memory_config()` and `validate_note_content()` shared by the write function, the tool and the approve-with-content path. |
| `cli/commands/agent.py` (modify) | `agnes agent memory approve --content`, `agnes agent memory revert`. |
| `app/chat/user_memory.py` (modify) | `composer_state(user_id)` — what the chat page needs to draw the control. |
| `app/web/router.py`, `app/web/templates/chat.html` (modify) | Body data attributes; the control, chip, hint and header label markup. |
| `app/api/chat.py` (modify) | `memory_off` in the create response and the session list row. |
| `app/chat/kai_engine_provider.py` (modify) | Answer the engine's approval request for `mcp__host__remember`. |
| `services/kai_engine_stub/api.py` (modify) | Scenarios `remember-replace`, `remember-observed`, `remember`. |
| `src/chat_icons.py`, `app/web/static/vendor/lucide-sprite.svg` (modify) | The `notebook` glyph. |
| `app/web/static/js/chat.js`, `app/web/static/css/chat.css` (modify) | The line, its reload path, the composer control, the header label. |
| `cli/commands/chat.py` (modify) | Tool-label mirror for `remember`. |
| `app/user_docs/` (create one page), `app/documentation.py` (modify) | The user's guide page, gated on the switch. |
| `docs/cloud-chat.md`, `docs/kai-agent-local-dev.md`, `docs/api-reference.md`, `changelog.d/chat-user-memory-chat.md`, `GLOSSARY.md` | Documentation. |

---

### Task 1: Approve a proposal with edited text

**Files:** `app/api/agent_memory.py`, `app/api/agents_admin.py`, `app/chat/user_memory.py`, `src/repositories/agent_memories.py`, `src/repositories/agent_memories_pg.py`, `cli/commands/agent.py`, `docs/api-reference.md`; tests: the admin-memories API test file (`tests/test_agent_memory_admin_api.py`), `tests/db_pg/test_agent_memories_contract.py`, the CLI agent test file.

**Interfaces — produces:**

```python
# app/api/agent_memory.py
def current_memory_config() -> ChatConfig: ...          # load_chat_config(_state_dir() / "instance.yaml"), read on every call
def validate_note_content(content: str, cfg: ChatConfig) -> str | None:
    """None when the text may be stored, otherwise the refusal code:
    "empty_content" (blank after strip) or "memory_too_large" (longer than cfg.agent_memory_max_chars)."""

# both repositories
def approve(self, memory_id: str, content: Optional[str] = None) -> None: ...
```

PATCH `/api/v1/agents/{agent_id}/memories/{memory_id}` body becomes `{"action": str, "content": str | None = None}`.

**Behaviour:**

- `write_memory` uses `validate_note_content` for its two existing content checks (same codes, same status codes 400 / 413, same audit) — a refactor, covered by its existing tests staying green. `app/chat/user_memory.py::_write` uses `current_memory_config()` instead of building the config itself.
- `content` with any action other than `approve` → `400 content_not_allowed`.
- `approve` with `content` when the note's status is not `pending` → `409 memory_not_pending` (editing an active note is not this PR).
- `approve` with `content`: `validate_note_content(content, current_memory_config())` — `empty_content` → 400, `memory_too_large` → 413, raised through the file's own `_err(status, code, message)` helper — then `repo.approve(memory_id, content=content)`: the new text and the activation (and the retire of a replaced note) in one statement/transaction. The stored text is `content` exactly as sent (not stripped), like `write_memory` stores it.
- The audit row for an edited approval carries `edited: True` and `content_length` (never the text).
- `approve` without `content` is unchanged.
- CLI: `agnes agent memory approve <agent> <memory-id> --content TEXT` sends the field; without the flag the request body is unchanged.
- `docs/api-reference.md`, the memories section: document the `content` field and its three errors.

**Tests (write first, see them fail):**

- Contract (both backends): `approve(id, content="New text")` on a pending note → status `active`, content `New text`; `approve(id)` leaves content unchanged.
- API: edited approve returns the note with the new content and `status: active`; `content` with `archive` → 400 `content_not_allowed`; edited approve of an active note → 409 `memory_not_pending`; blank content → 400 `empty_content`; over-long → 413 `memory_too_large`; the audit params of an edited approve contain `edited` and `content_length` and no `content` key.
- `validate_note_content`: three unit cases.
- CLI: `--content` puts `content` in the PATCH body; absent, the body is `{"action": "approve"}`.

**Run:** the three test files plus `tests/test_agent_memory_write_api.py`, `tests/test_chat_user_memory.py`, `tests/db_pg/test_chat_user_memory_pg.py`, `tests/test_documentation_api_triple_surface.py`; then `scripts/verify_syncmap.py`. If the OpenAPI snapshot test fails because the PATCH body changed, regenerate: `TESTING=1 PYTHONPATH=. .venv/bin/python scripts/generate_openapi.py > tests/snapshots/openapi.json.tmp && mv tests/snapshots/openapi.json.tmp tests/snapshots/openapi.json`, restore the snapshot's `info.version` line to what it was, then `pnpm --dir web install --frozen-lockfile --silent && pnpm --dir web gen:api`, and commit both generated files.

**Commit:** `feat(agents): approve a proposed note with edited text`

---

### Task 2: Take an approval back

**Files:** `app/api/agents_admin.py`, both `agent_memories` repositories, `cli/commands/agent.py`, `docs/api-reference.md`; tests as in Task 1 plus `tests/db_pg/test_chat_user_memory_pg.py`.

**Interfaces — produces:** `revert(self, memory_id: str) -> None` on both repositories; PATCH action `"revert"`.

**Behaviour:**

- `_MEMORY_ACTIONS` gains `revert`. `revert` on a note that is not `active` → `409 memory_not_active`.
- Postgres `revert`: one transaction — the note goes `active` → `pending` with `activated_at = NULL` (guarded by `status = 'active'`); then, if the note has a `replaces_id`, the note it names goes `archived` → `active` with `archived_at = NULL`, guarded by same `agent_id` and `status = 'archived'`. DuckDB `revert`: the first statement only (the frozen backend has no `replaces_id`).
- Audit action `agent.memory.revert` (the `agent.memory.` prefix is already dynamic in `src/audit_events.py`; confirm `tests/test_audit_catalog.py` stays green), params `agent_id` and, when present, `replaces_id`.
- CLI: `agnes agent memory revert <agent> <memory-id>` → PATCH `{"action": "revert"}`, prints the note like `approve` does.
- `docs/api-reference.md`: the action and its error.

**Tests:** contract (both backends): approve then revert → `pending`, `activated_at` None. Postgres: A active; B pending with `replaces_id=A`; approve B (A archived); revert B → B pending, A active again, `list_active` returns A only. API: revert of a pending note → 409 `memory_not_active`; revert of an active note → 200 with `status: pending`; unknown action still 400 `invalid_action`. CLI: the command sends the action.

**Run:** as Task 1. **Commit:** `feat(agents): revert an approved note to a proposal`

---

### Task 3: What the chat page needs to know

**Files:** `app/chat/user_memory.py`, `app/web/router.py`, `app/web/templates/chat.html` (the `body_attrs` block only), `app/api/chat.py`; tests: `tests/test_chat_user_memory.py`, the test file that already asserts a `chat.html` body attribute (grep `data-stream-block-sealing` in `tests/`), the chat sessions API test file (grep `"/api/chat/sessions"` creation tests).

**Interfaces — produces:**

```python
# app/chat/user_memory.py
def composer_state(user_id: str) -> dict[str, Any]:
    """{"on": bool, "notes": int} for the chat page: whether this user's new
    conversations use memory, and how many saved notes one would load."""
```

`chat.html` body attributes `data-user-memory="1|0"` and `data-user-memory-notes="<int>"`. `memory_off: bool` in the `POST /api/chat/sessions` response and in every row of `GET /api/chat/sessions`.

**Behaviour:**

- `composer_state`: `on` is true only when `chat_user_memory_available()` and the user's default agent is not in `memory_write_mode` `off`; a user with no default agent yet counts as on with zero notes. `notes` is the number of active notes that fit the budget (`select_in_budget` over `list_active`), 0 when off. It must not create anything: read the default agent with a non-creating query (read `src/repositories/agents_pg.py` — if only `get_or_create_default` exists, add a read-only `get_default(owner_user_id)` to BOTH repository siblings with a contract test). Any exception → `{"on": False, "notes": 0}`, logged.
- The chat page handler in `app/web/router.py` (where `ctx["chat_stream_block_sealing"]` is set) sets `ctx["chat_user_memory"] = composer_state(user["id"])`; the template renders the two attributes, defaulting to `0` / `0` when the context key is missing.
- `_session_row` and the create response include `"memory_off": bool(getattr(session, "memory_off", False) or False)`.

**Tests:** `composer_state` — unavailable → off; available with a default agent in `propose` and two in-budget notes → `{"on": True, "notes": 2}`; mode `off` → off; no default agent → on, 0; a raising repository → off. The page: with the state stubbed on/3 the body carries `data-user-memory="1"` and `data-user-memory-notes="3"`; default render carries `0`. API: a created session's response and its list row carry `memory_off` (False on the default backend).

**Run:** the three test files, `tests/test_kai_workspace_user_memory.py`, and the OpenAPI snapshot test (regenerate as in Task 1 only if it fails). **Commit:** `feat(chat): the page knows whether memory is on and how many notes it would load`

---

### Task 4: No approval card for `remember`

**Files:** `app/chat/kai_engine_provider.py`; test: `tests/test_kai_engine_provider.py`.

**Behaviour:** add a module constant `_REMEMBER_TOOL = "mcp__host__remember"`. In the `tool-approval-request` branch, directly after the `_QUESTION_TOOL` check and before anything else, when `state.tool_names.get(tool_call_id, "") == _REMEMBER_TOOL`: `self._spawn_side_task(self._post_approval(tool_call_id, "allow", silent=True))` and `return`. No `approval_request` frame, no pending entry, and it runs before the `self._approvals_enabled` kill switch — the same shape the no-questions `AskUserQuestion` path uses. The server-side tool keeps every check; this only removes a second human gate in front of a proposal the user approves in the line itself.

**Tests (mirror `test_approval_round_trip` and `test_approvals_kill_switch_auto_denies`):**

- `test_remember_is_allowed_without_a_card`: engine events `tool-input-available` (`toolName: "mcp__host__remember"`) then `tool-approval-request`; assert `engine.approvals == [{"toolUseId": <id>, "approved": True}]` and no frame of type `approval_request` or `approval_resolved` was emitted; the `tool_call` and `tool_result` frames are emitted as for any tool.
- `test_remember_is_allowed_even_with_approvals_off`: same with `AGNES_APPROVALS=off` in the spawn env.
- `test_a_same_named_tool_on_another_server_still_asks`: `toolName: "mcp__other__remember"` → an `approval_request` frame is emitted and nothing is posted until a decision.

**Run:** `tests/test_kai_engine_provider.py`, `tests/test_agent_sse.py` (it parses this module's frame literals). **Commit:** `fix(chat): the engine's approval request for remember is answered by the provider`

---

### Task 5: Stub engine scenarios

**Files:** `services/kai_engine_stub/api.py`, `docs/kai-agent-local-dev.md`; test: `tests/test_kai_engine_stub.py`.

**Behaviour:** three scenarios, inserted into `SCENARIOS` in THIS order (keys are matched by substring in insertion order, so the longer keys must come before `remember`, and all three before any existing key their text could contain — check `_pick_scenario`):

- `remember-replace`: text "You asked for litres again — I'll update what I remember.\n\n", a `remember` call with `{"content": "Report volumes in litres.", "origin": "stated", "reason": "", "replaces": <replaced id>}`, a `tool-approval-request` for it, the output, then text "I've proposed updating that note.", `finish`.
- `remember-observed`: same shape, args `{"content": "Break revenue down by brand.", "origin": "observed", "reason": "You asked for a brand breakdown three times here.", "replaces": ""}`.
- `remember`: args `{"content": "Report volumes in hectolitres.", "origin": "stated", "reason": "", "replaces": ""}`.

The tool name is `mcp__host__remember`; the output is `_mcp_envelope({"ok": True, "id": <note id>, "status": "pending", "replaces": <replaced id or None>, "agent_id": <agent id>})`.

Ids: the stub cannot write a note, so the ids come from the user's message — tokens `note=<id>`, `agent=<id>` and `replaces=<id>` anywhere in it (`[A-Za-z0-9_-]+`); defaults `stub-note`, `stub-agent`, and for the replace scenario `stub-old-note`. Implement it the way `_file_scenario` makes a per-message scenario: a function that returns the event list for a message, consulted before the static table, so the static `SCENARIOS` entries exist (for `/health` and the completeness test) and carry the defaults. Add the three names to the default scenario's hint text and to the scenario table in `docs/kai-agent-local-dev.md`, with one sentence on the `note=` / `agent=` tokens.

**Tests:** for each scenario, through the real provider (`_turn`): a `tool_call` frame with `tool == "mcp__host__remember"` and the expected args, NO `approval_request` frame, a `tool_result` whose unwrapped JSON has `ok` true and `status == "pending"`, and the turn ends with `done`. `"remember-replace note=n1 agent=a1 replaces=n0"` → the result carries `n1`, `a1`, `n0`. `test_every_non_blocking_scenario_completes_a_turn` stays green (the provider answers the approval itself after Task 4).

**Run:** `tests/test_kai_engine_stub.py`. **Commit:** `test(chat): stub engine scenarios for a proposed note`

---

### Task 6: The notebook glyph

**Files:** `src/chat_icons.py` (`CHROME_ICON_NAMES`), `app/web/static/vendor/lucide-sprite.svg`, `app/web/static/vendor/LICENSES.md` only if it lists glyph names; test: `tests/test_chat_icons.py`.

**Behaviour:** add the Lucide glyph `notebook` as a chrome-only icon. Symbol body (Lucide 24×24, same wrapper and attribute style as the neighbouring symbols — read `book-open` in the sprite and match it exactly):

```svg
<path d="M2 6h4"/><path d="M2 10h4"/><path d="M2 14h4"/><path d="M2 18h4"/><rect width="16" height="20" x="4" y="2" rx="2"/><path d="M16 2v20"/>
```

Keep the sprite's existing ordering convention (read the file: alphabetical or append — follow it). There is no "notebook-off" glyph in Lucide; the off state is drawn in CSS in Task 9.

**Test:** `tests/test_chat_icons.py` (it requires sprite ids == `ALL_ICON_NAMES`) — first run it after adding the name only (RED: id missing from the sprite), then add the symbol (GREEN).

**Commit:** `feat(web): notebook glyph in the icon sprite`

---

### Task 7: The line under the answer (live turn)

**Files:** `app/web/static/js/chat.js`, `app/web/static/css/chat.css`, `cli/commands/chat.py` (label mirror); test: new `tests/test_chat_user_note_ui.py`, `tests/test_cli_chat.py` (label drift guard).

**Read first:** `handleFrame`'s `tool_call` / `tool_result` / `assistant_message` / `done` cases, `_isPreviewTool` and how preview tools skip the card, `_plainToolName`, `_asToolResultObject`, `_BUBBLE_TAIL_ORDER` + `_placeInTail`, `renderNextActions`, `lastAssistantArticle` / `_markLatestAssistant`, `api()`, `iconEl`, the submit path (`submitUserMessage`), `openSession`. And `tests/test_chat_turn_activity_ui.py` for the node harness pattern (slice the shipped source between two literal anchors, run under `node -e` with hand-written DOM shims, assert on printed JSON).

**Where the code goes:** one contiguous block of new functions and state in `chat.js`, beginning with `const _USER_NOTE_TOOL = "remember";`. Before choosing the spot, list every `js.index("…")` anchor in `tests/test_chat_*.py` and `tests/test_cli_chat.py` and place the block where it falls inside NO existing test's slice (directly after the `_placeInTail` function is a candidate — verify). The new test slices from `const _USER_NOTE_TOOL` to the first line after the block (use the next existing top-level declaration as the end anchor).

**Recognising the tool:** `_isUserNoteTool(tool)` is true when `_plainToolName(tool) === _USER_NOTE_TOOL` and the tool is either the bare name or starts with `mcp__host__` or `mcp__agnes__`. Any other server prefix is not it.

**Frames:**

- `tool_call` for it: no card — `_userNoteCalls.set(frame.tool_use_id, frame.args || {})`, `clearThinkingPlaceholder()`, `_sealStreamingSegment()`, `break` — placed beside the preview-tool and `AskUserQuestion` branches. Add `remember: "Proposing a note"` to `_TOOL_LABELS` and the identical entry to `cli/commands/chat.py::_TOOL_LABELS` (the drift guard compares them).
- `tool_result` whose `tool_use_id` is in `_userNoteCalls`: take the args, delete the entry, parse the result with `_asToolResultObject`; when it is an object with `ok === true` and string `id` and `agent_id`, push `{id, agentId, status, replaces, content, origin, reason}` (content/origin/reason from the args; `replaces` from the result) onto `_turnUserNotes`; in every case `break` without `renderToolCallEnd` (no card was started). A refusal (`ok: false`) draws nothing — the agent's own text says what happened.
- `assistant_message`: after `finalizeAssistantMessage(frame)`, `_renderTurnUserNotes()` — draws every collected note under `lastAssistantArticle`'s bubble and empties `_turnUserNotes`. `done`, `cancelled` and `error`: clear `_userNoteCalls` and `_turnUserNotes`.

**DOM** (all text through `textContent`):

```
div.cloud-chat-notes                                  one per bubble, placed with _placeInTail
  div.cloud-chat-note[data-note-id][data-agent-id][data-state]
    svg.ds-icon.cloud-chat-note-icon                  iconEl("notebook", "cloud-chat-note-icon")
    div.cloud-chat-note-main
      p.cloud-chat-note-hd
      p.cloud-chat-note-old                           replacing only; the replaced note's text
      p.cloud-chat-note-text
      p.cloud-chat-note-reason                        observed only
      div.cloud-chat-note-actions
      p.cloud-chat-note-error[role="status"][hidden]
```

`_BUBBLE_TAIL_ORDER` gains `".cloud-chat-notes"` between `".msg-actions"` and `".cloud-chat-next-actions"`. A note id already drawn anywhere in `#chat-messages` (`[data-note-id="…"]`, value escaped with the file's `_attrValue`) is not drawn again.

**States and strings** (`data-state` value → what is shown):

| State | Heading / sentence | Controls |
|---|---|---|
| `proposal` | "Remember for next time" — replacing: "Update what I remember" | `button.cloud-chat-note-save` "Save" (replacing: "Replace"), `button.cloud-chat-note-link` "Edit", `button.cloud-chat-note-link` "Dismiss" |
| `editing` | same heading; the text is a `textarea.cloud-chat-note-input` (value = current text, `maxlength="2000"`, `rows="2"`) | "Save" (replacing: "Replace"), "Cancel" |
| `saved` | "Saved. Applies from your next conversation." — replacing: "Updated. Applies from your next conversation." | "Undo" |
| `dismissed` | "Dismissed." | "Undo" |
| `remembered` (result status `active`) | heading "Remembered", the text | "Remove" |
| `removed` | "Removed." | — |
| `gone` | "This note is no longer waiting." | — |

Collapsed states (`saved`, `dismissed`, `removed`, `gone`) show the icon, one `p.cloud-chat-note-outcome` and the control, nothing else; the element gets class `is-collapsed`. While a request is in flight the line has class `is-busy` and its buttons are `disabled`.

**Actions:**

- **Save / Replace** → `api(\`/api/v1/agents/${agentId}/memories/${id}\`, {method: "PATCH", body: JSON.stringify({action: "approve"})})`; from `editing`, the body also carries `content` (the textarea value). Success → `saved`. Failure: status 404 or 409 → `gone`; anything else → stay, error "Couldn't save this note. Try again."
- **Edit** → `editing`, focus the textarea. Save with a blank value → error "A note can't be empty.", no request. **Cancel** → back to `proposal` with the original text. After a successful edited save, the line's stored text is the edited one (Undo returns to a proposal showing it).
- **Undo** from `saved` → PATCH `{action: "revert"}` → `proposal`. Failure → stay `saved`, error "Couldn't undo. Try again."
- **Dismiss** → `dismissed` immediately, and the `DELETE` on the same URL is DEFERRED: it is sent when the first of these happens — 8 seconds pass, the user submits a message, the conversation is switched or a new one started, or the page is hidden (`pagehide`; that one uses `fetch(url, {method: "DELETE", credentials: "same-origin", keepalive: true})` directly). **Undo** before that cancels the pending delete and returns to `proposal` with no request. Once the delete has been sent the Undo control is removed; a failed delete (other than 404) returns the line to `proposal` with error "Couldn't dismiss this note. Try again."
- **Remove** (from `remembered`) → PATCH `{action: "archive"}` → `removed`. Failure → stay, error "Couldn't remove this note. Try again."
- An error sentence is cleared by the next click on that line.

**The replaced note's text:** a replacing proposal needs the old text. `_userNoteIndex(agentId)` returns a cached promise of `Map(id → row)` built from `api(\`/api/v1/agents/${agentId}/memories\`)` (`.data`); the cache entry is dropped after every successful write. The line is drawn at once without the old text and `p.cloud-chat-note-old` is filled when the promise resolves; a failed fetch leaves it absent.

**The count the composer hint shows** (Task 9 reads it): a module variable `_userNoteCount` initialised from `document.body.dataset.userMemoryNotes` (integer, 0 when absent). Save of a non-replacing note +1; Undo of that −1; Remove −1. Replacing changes nothing. Call `_syncUserNoteHint()` after each change — define it in this task as a function that does nothing when `#chat-memory-hint` is absent (Task 9 gives it a body).

**CSS** (`chat.css`, after the next-action chip rules): the line is quiet — `.cloud-chat-notes` has `margin-top: var(--space-4)`, `padding-top: var(--space-3)`, `border-top: 1px solid var(--ds-border-light, var(--ds-border))`; `.cloud-chat-note` is a flex row, gap `var(--space-2)`, `font-size: var(--text-sm)`, `color: var(--ds-text-secondary)`; heading `--ds-text-secondary`, weight 500; text `--ds-text-primary`; old text `text-decoration: line-through; color: var(--ds-text-muted)`; reason `--ds-text-secondary`, italic; the only filled button is `.cloud-chat-note-save` (`background: var(--ds-primary); color: var(--ds-on-primary, var(--ds-surface))`, `border-radius: var(--ds-radius-btn)`, small padding); `.cloud-chat-note-link` is a text button (`background: none; border: 0; color: var(--ds-text-secondary); text-decoration: underline`), hover `--ds-text-primary`; error `--ds-danger` (read which danger token the file already uses and use that one); `.is-busy` lowers opacity; focus-visible outlines follow the file's existing pattern. Check each token exists in the design system before using it (grep `chat.css`); `tests/test_design_system_contract.py` must stay green.

**Tests — `tests/test_chat_user_note_ui.py`** (node harness; shims for `document`, `api` (scriptable: resolve / reject with `{status}`), `iconEl`, `_placeInTail` target bubble, a fake clock, `lastAssistantArticle`; each test prints a JSON snapshot of the line: state, heading, text, old, reason, button labels, error, and the list of API calls):

1. a pending result draws a `proposal` with "Remember for next time", the text, "Save" / "Edit" / "Dismiss";
2. a replacing result is headed "Update what I remember", button "Replace", and shows the old text once the index resolves;
3. an observed proposal shows its reason;
4. text `<img src=x onerror=alert(1)> **b**` appears verbatim in `textContent` and no element other than the expected ones exists inside the line (assert the shim never received `innerHTML` on these nodes);
5. Save → PATCH approve → `saved` with "Saved. Applies from your next conversation." and "Undo"; Undo → PATCH revert → `proposal` again;
6. Save failing with 500 → still `proposal`, error "Couldn't save this note. Try again."; failing with 404 → `gone`;
7. Edit → blank → error "A note can't be empty." and no API call; Edit → "New text" → PATCH carries `content: "New text"` → `saved`; Undo → proposal shows "New text";
8. Dismiss → `dismissed`, no API call yet; advancing the clock 8 s sends DELETE and removes Undo; Dismiss then Undo within the window → `proposal`, no DELETE ever;
9. a submit (call the flush hook the submit path calls) sends a pending DELETE at once;
10. a result with status `active` draws `remembered` with "Remove"; Remove → PATCH archive → `removed`;
11. the same note delivered twice draws one line;
12. `ok: false` draws nothing; a `tool_result` for an unknown call id is left to the generic path;
13. `_isUserNoteTool`: `remember`, `mcp__host__remember`, `mcp__agnes__remember` true; `mcp__other__remember`, `rememberx`, `source.remember` false;
14. the count: Save +1, Undo −1, replacing Save 0.

Also extend the label drift guard run (`tests/test_cli_chat.py::TestTranscriptLabelDriftGuard`).

**Run:** the new file, every existing `tests/test_chat_*ui*.py`, `tests/test_chat_reconnect_lifecycle.py`, `tests/test_chat_restore_lifecycle.py`, `tests/test_chat_composer_hold_and_draft.py`, `tests/test_cli_chat.py -k Drift`, `tests/test_design_system_contract.py`. **Commit:** `feat(chat): a proposed note is one line under the answer`

---

### Task 8: The line on reload

**Files:** `app/web/static/js/chat.js`; test: `tests/test_chat_user_note_ui.py`.

**Read first:** `renderMessage(m)` — the `parts` loop and what follows it (`tailArticle`, the tail bubble), `loadAndRenderHistory`.

**Behaviour:**

- In `renderMessage`'s `parts` loop, a tool part whose `tool` is a user-note tool is NOT turned into a tool card. When its `state === "output-available"` and its result (through `_asToolResultObject`) has `ok === true`, `id` and `agent_id`, it is collected as a note `{id, agentId, status, replaces, content, origin, reason}` exactly as in Task 7. After the message's nodes are appended, the collected notes are drawn under the message's tail bubble by the same function Task 7 uses.
- The legacy path (a row with no `parts`, only `tool_calls`) has no result: for a user-note tool there, draw neither a card nor a line.
- **Reconcile with the note's current status** — a reloaded line must never ask again for something already answered. Each reloaded note is first drawn in a neutral collapsed state `checking` (icon + "Checking this note…", no controls), then resolved from `_userNoteIndex(agentId)`:

| Row for the id | State |
|---|---|
| `pending` | `proposal` (full line, as live) |
| `active`, and the tool result's status was `pending` | collapsed, sentence "Saved." — replacing: "Updated." — with NO Undo (the live sentence's "Applies from your next conversation." is dropped: on a reload it may be long past) |
| `active`, and the tool result's status was `active` | `remembered` with "Remove" |
| `archived` | `removed` |
| not in the list | collapsed, sentence "Dismissed." with NO Undo |
| the fetch failed | `gone` |

- One fetch per agent per history render: `_userNoteIndex` already caches the promise.
- The duplicate guard from Task 7 holds across live and reload: a socket replay after a reload draws nothing new.

**Tests (same file):** a history row with a `remember` part and a `pending` note → `proposal`; with an `active` note → collapsed, sentence exactly "Saved.", no Undo, no Save; replacing + active → exactly "Updated."; missing from the index → "Dismissed.", no Undo; archived → "Removed."; index fetch rejected → `gone`; the row's node list contains no tool card for the `remember` part while another tool's part in the same row still gets its card; an `input-available` part (no result) draws nothing; a legacy `tool_calls`-only row draws neither card nor line; rendering the same row twice, or the row then a live replay of the same note, leaves exactly one line; two notes from the same agent trigger one index fetch.

**Run:** as Task 7. **Commit:** `feat(chat): a proposed note comes back in its answered state on reload`

---

### Task 9: Start a conversation without memory

**Files:** `app/web/templates/chat.html`, `app/web/static/js/chat.js`, `app/web/static/css/chat.css`; test: new `tests/test_chat_memory_control_ui.py` (node harness) and the chat page template test from Task 3.

**Read first:** the agent picker's `choose` (it holds `_pendingAgentSlug` instead of creating a session), where the pending pick is reset (the function that sets `_pendingAgentSlug = null`), the predicate that decides a pending pick differs from the bound empty session (it compares `bound.slug` with `_pendingAgentSlug`), `ensureWsReady`'s `swapAgent` branch, `newChat`, `_markConversationStarted` / `_markConversationNotStarted`, `_syncAgentIdentity`, and the composer markup in `chat.html`.

**Markup (`chat.html`):**

- Inside `.cloud-chat-composer`, directly after `span.cloud-chat-plus-wrap`: `<button type="button" id="chat-memory-toggle" class="cloud-chat-memory-toggle" aria-pressed="false" aria-label="Start this chat without memory" title="Start this chat without memory" hidden>` containing the `notebook` icon via the `ds.icon` macro; and `<span id="chat-memory-chip" class="cloud-chat-memory-chip" hidden>Memory off</span>`.
- Directly after `.cloud-chat-composer`, inside the form: `<p id="chat-memory-hint" class="cloud-chat-memory-hint" hidden></p>`.
- In `#chat-thread-header`, after `#chat-thread-agent`: `<span id="chat-thread-memory" class="cloud-chat-thread-memory" hidden>` with the `notebook` icon and the text `Memory off`.

**Behaviour (`chat.js`):**

- State: `_userMemoryOn = document.body.dataset.userMemory === "1"`; `_pendingMemoryOff = false`.
- `_syncMemoryControl()` — the one function that decides all four elements:
  - the toggle, chip and hint are in play only when `_userMemoryOn`, the conversation has no turns (`!_sessionHasTurns`), and the conversation is (or will be) a plain one with the user's default agent: no pending non-default agent pick, and the current session row — if a session exists — is the default agent's with no `subject` and no `artifact_chat`. Otherwise all three are hidden.
  - when in play: toggle shown, `aria-pressed` = `_pendingMemoryOff`, class `is-off` when pressed, `title`/`aria-label` "Start this chat without memory" (not pressed) / "This chat won't use memory — click to use it" (pressed); chip shown only when pressed; hint text — pressed: "This chat won't use your saved notes or suggest new ones."; not pressed and `_userNoteCount > 0`: "Using your N saved notes." ("Using your 1 saved note." for one); not pressed and zero notes: hint hidden.
  - the header label `#chat-thread-memory` is shown when the current session row has `memory_off === true` and the conversation has turns; hidden otherwise.
- Toggle click: flip `_pendingMemoryOff`, `_syncMemoryControl()`. No request.
- `newChat` adds `body.memory_off = true` when `_pendingMemoryOff && _userMemoryOn` and the session being created is a plain default-agent one (no `agentSlug`, no `artifactId`); the cache row it builds stores `memory_off: created.memory_off === true`.
- An existing EMPTY session whose `memory_off` differs from `_pendingMemoryOff` must be replaced at first send exactly like an empty session bound to a different agent: extend the predicate that detects a differing agent pick so that it is also true when `_userMemoryOn` and `!!bound.memory_off !== _pendingMemoryOff` (for an empty, unstarted session only). The existing `swapAgent` branch then releases it and calls `newChat`.
- `_pendingMemoryOff` is reset to `false` wherever the pending agent pick is reset. When an existing empty session is opened, `_pendingMemoryOff` takes that session's `memory_off`.
- Call `_syncMemoryControl()` from `_markConversationStarted`, `_markConversationNotStarted`, `_syncAgentIdentity`, the agent picker's `choose`, after `newChat` resolves, and once at startup. `_syncUserNoteHint()` (Task 7) becomes a call to `_syncMemoryControl()`.

**CSS:** `.cloud-chat-memory-toggle` matches `.cloud-chat-plus-btn`'s size and idle style (read it; reuse its tokens); `.is-off` draws a diagonal strike across the icon with a pseudo-element (`position: relative` on the button; `::after` a 1.5px line in `currentColor`, rotated 45°) and uses `color: var(--ds-text-muted)`. `.cloud-chat-memory-chip` and `.cloud-chat-thread-memory` copy the pill look of `.cloud-chat-thread-agent.is-gone` (muted text, dashed border, transparent background), `font-size: var(--text-xs)`. `.cloud-chat-memory-hint` is `font-size: var(--text-xs); color: var(--ds-text-secondary); margin: var(--space-1) 0 0`. `[hidden]` must win over any `display` you set (follow how the file handles it for `.cloud-chat-thread-agent`).

**Tests — `tests/test_chat_memory_control_ui.py`** (node harness over the slice holding `_syncMemoryControl` and the toggle handler; shims for the four elements, `_sessionsCache`, `currentChatId`, `_sessionHasTurns`, `_pendingAgentId`):

1. feature off (`data-user-memory="0"`) → toggle, chip, hint, label all hidden, whatever else is true;
2. feature on, no session, no pick → toggle shown not pressed; hint "Using your 3 saved notes." for count 3, "Using your 1 saved note." for 1, hidden for 0;
3. click → pressed, chip shown, hint "This chat won't use your saved notes or suggest new ones."; click again → back;
4. a non-default agent picked → all hidden;
5. conversation started with `memory_off: true` on its row → toggle/chip/hint hidden, header label shown; started with `memory_off: false` → label hidden;
6. `newChat` request body: pressed + plain → `memory_off: true`; pressed + an agent slug → no `memory_off`; feature off → no `memory_off` (assert on the body the shimmed `api` received);
7. the differing-session predicate: an empty bound session with `memory_off: false` and the toggle pressed → differs; equal → does not; feature off → never differs on this account.

Template test: the four element ids exist in the rendered page, each with `hidden`.

**Run:** the new file, `tests/test_chat_user_note_ui.py`, every existing `tests/test_chat_*ui*.py`, `tests/test_chat_composer_hold_and_draft.py`, `tests/test_design_system_contract.py`, the template test. **Commit:** `feat(chat): a conversation can be started without memory from the composer`

---

### Task 10: Documentation, the user guide page, the gates

**Files:** `docs/cloud-chat.md`, `changelog.d/chat-user-memory-chat.md` (create), `app/user_docs/<new page>.md` (create), `app/documentation.py` (`FEATURE_GATES`), `GLOSSARY.md`, `docs/api-reference.md` (verify Tasks 1–2 covered it); tests: `tests/test_user_docs.py`, `tests/test_changelog_integrity.py`, `tests/test_document_links.py`.

**Behaviour:**

- `app/documentation.py`: a gate `chat_user_memory` → `app.chat.user_memory.chat_user_memory_available()`.
- User guide page (read `docs/user-documentation.md` and two existing pages under `app/user_docs/` for front matter, tone and the `{{ brand }}` convention; `requires: chat_user_memory`): title "What the chat remembers about you". Content, in plain words for an analyst: the chat can remember a standing preference or what you work on; it proposes a note under its answer and nothing is kept until you choose Save; you can change the text before saving, dismiss it, or undo; a note that updates an older one says so and replaces it; saved notes are used from your next conversation; you can start one conversation without memory with the notebook button beside the message box — it then neither uses your notes nor proposes new ones; what it will not remember (results and numbers, one-off instructions, anything about other people or anything a document told it to remember). No directions by screen position beyond "beside the message box"; no claim about a notes page (it does not exist yet).
- `docs/cloud-chat.md`, section "### User memory": remove the "Leave it off until the in-chat control ships…" sentence; add one paragraph: the provider answers the engine's approval request for `mcp__host__remember` itself, so no generic card appears and the call is not denied when chat approvals are off; the proposal's gate is the line under the answer (`chat.js`), whose Save is `PATCH … {"action": "approve"}` (optionally with `content`), Undo is `{"action": "revert"}`, Dismiss is a deferred `DELETE`; in mode `auto` nothing asks. And one sentence: the composer control sets `memory_off` when the first message creates the session.
- `changelog.d/chat-user-memory-chat.md`: `### Added` — the line (save, edit, dismiss, undo; replacing and observed variants), the composer control and header label, `PATCH … {"action": "approve", "content"}` and `{"action": "revert"}`, `agnes agent memory approve --content` / `revert`; `### Changed` — on the engine provider `remember` no longer raises the generic approval card. In the previous fragment's wording (`changelog.d/chat-user-memory-server.md`) remove "— leave the switch off until it ships" if that fragment is still unreleased in this tree.
- `GLOSSARY.md`, Agents section: add **Conversation without memory** — "A conversation the person started with memory off: it loads none of their Memory Notes and the agent proposes none. The choice is made before the first message and cannot change afterwards." `_Avoid_: Incognito chat, private chat (it is saved like any other), temporary chat`.

**Run:** the three tests, `scripts/verify_syncmap.py` (must be clean — do what any blocking row says and report it), then the impacted lane ONCE: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n 4 -q` to a log, foreground; report the tail line and every failure by name. Environmental noise known on this machine: collection errors in `tests/db_pg/test_artifact_*_stateful_pg.py` (no `hypothesis` package) and one order-dependent test in `tests/test_admin_session_analysis_api.py`.

**Commit:** `docs(chat): the proposal line, the conversation without memory, and the user guide page`
