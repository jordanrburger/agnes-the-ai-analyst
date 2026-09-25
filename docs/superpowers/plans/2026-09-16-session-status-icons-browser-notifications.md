# Session status icons in the chat rail + browser notifications

**Goal:** every conversation row in the rail carries a live status indicator
(running · needs your input · finished while you were away · failed), and a
user who opts in gets a browser notification when a session needs input or a
reply finished streaming while they were not looking at it. Mirrors the
per-session status glyphs of the Claude Code desktop sidebar.

**Not in scope:** the `/chats` management page (server-rendered rows), Slack/
Telegram channels (already exist), any kai-agent engine change — every state
below is derived from frames the engine already emits (`tool-approval-request`,
`AskUserQuestion`, `finish`, `error`), so no engine PR is needed.

## Why a new per-user channel

The browser holds ONE WebSocket, to the open conversation (`/api/chat/
sessions/{id}/stream`), and closes it on switch (`openSession`). A session left
running keeps running server-side (`_linger_then_pause` waits for the turn) and
a pending approval stays pending for `approval_timeout_seconds` (300 s) — so
"waiting for your approval" on a background row is actionable, but nothing
tells the browser about it today. The existing `/api/notifications/ws` needs a
`DESKTOP_JWT_SECRET`-signed token nobody mints. So: a per-USER status stream,
built exactly like the chat WS (ticket in coordination KV → WS → coordination
pub/sub), plus a snapshot on `GET /api/chat/sessions` for the first paint.

## Contracts (both tasks build against these; do not drift)

### `session_status` frame

```json
{"type": "session_status", "chat_id": "…", "state": "running", "outcome": null,
 "turn_id": "…", "at": "2026-09-16T12:00:00+00:00"}
```

- `state` ∈ `running` | `awaiting_approval` | `awaiting_answer` | `idle`.
  Derived, in this priority: pending approvals → `awaiting_approval`; pending
  questions → `awaiting_answer`; `turn_in_flight` → `running`; else `idle`.
- `outcome` is set ONLY with `state = idle` and names what ended the last
  turn: `completed` | `error` | `cancelled` | `budget`; `null` when no turn
  ended in this live session (e.g. after a resume with nothing running).
- `turn_id` = `live.turn_id` (may be null). `at` = ISO-8601 UTC.
- Published on every CHANGE of `(state, outcome)` for a session — never
  twice for the same pair in a row (e.g. `assistant_message` then `done` both
  clear `turn_in_flight`; only the first publishes).

### Transport

- Pub/sub channel: `chat-status:{user_email}` (the session OWNER's email —
  `live.user_email`). Payload = the frame above as JSON.
- KV snapshot: key `chat-status:{chat_id}`, value = the frame minus `type`,
  `ttl_s = 7 * 24 * 3600`. Written on every publish. Read by the sessions
  list. Fail-soft on `CoordinationUnavailable` (log + continue, like
  `publish_notification`).
- `GET /api/chat/sessions` — each item gains `"status": <KV payload> | null`.
- `POST /api/chat/status/ticket` → 201 `{"ws_ticket": …, "ws_url":
  "/api/chat/status/stream?ticket=…"}`. Gate `require_chat_access`,
  `_reject_restricted_principal(user, "open the status stream")`. Ticket
  prefix `ws-status-ticket:`, same 60 s TTL, one-shot consume. Audit action
  `chat.status.ticket` (category `mutation`) via `log_safe`.
- `WS /api/chat/status/stream?ticket=…` — consume ticket (4401 on bad/expired,
  4503 on `CoordinationUnavailable`), `accept`, send `{"type":"ready"}`,
  subscribe to `chat-status:{user_email}` and forward each message verbatim
  (already JSON) to the socket; client may send `{"type":"ping"}` → server
  answers `{"type":"pong"}`; unsubscribe in `finally`. Register in
  `src/audit_posture.py::WS_POSTURE` as `"WS /api/chat/status/stream":
  "exempt:self"` and the ticket route in `POSTURE` with `chat.status.ticket`.
  Thread-safety of the handler: copy `notifications_ws.py`'s
  `run_coroutine_threadsafe` pattern (Redis listener thread ≠ socket loop).

### Frontend module API (`window.agnesSessionStatus`)

File `app/web/static/js/chat_session_status.js`, classic `defer` IIFE (not a
module — same reason as `rail_history.js`), loaded from `_app_rail.html`
inside the existing `{% if can_chat %}` block BEFORE `chat_row_menu.js`. It
runs on EVERY rail page, `/chat` included, so notifications fire from
`/library` too.

- `decorateRow(li, session)` — idempotent. Ensures one
  `<span class="cloud-chat-list-status" data-state="…" role="img" aria-label="…">`
  sits right after `.cloud-chat-list-label` (before the surface/paused/pin
  badges); removes it when there is nothing to show. `data-state` ∈
  `running` | `attention` | `done` | `error`. Both renderers call it.
- `apply(chatId, status)` — records the status and re-decorates the rendered
  row(s) (`li[data-id]` in `#chat-list` and `#pinned-chat-list`).
- `markSeen(chatId)` — clears the unseen `done`/`error` marker; persists
  `seen[chatId] = status.at` in `localStorage["agnes.sessionStatus.seen"]`
  (try/catch, soft state) so a marker survives a reload only while unseen.
- `setCurrent(chatId | null)` — which conversation is open (chat.js calls it
  from `openSession` and `newChat`); used for suppression + auto-mark-seen.
- `isBrowserNotifyEnabled()` / `enableBrowserNotifications()` (requests
  permission; resolves to the resulting permission string) /
  `disableBrowserNotifications()`. Preference in
  `localStorage["agnes.notify.browser"]` = `"1"`; enabled means preference set
  AND `Notification.permission === "granted"`.
- Pure helpers, also attached to the public object and kept between the
  comment markers `// ── pure: begin ──` / `// ── pure: end ──` so a node
  harness can slice and run them unmodified (pattern:
  `tests/test_chat_onboarding_gap_resolver_resubmit.py`):
  - `deriveIndicator(status, seenAt)` → `"running" | "attention" | "done" |
    "error" | null`. `running`→running; `awaiting_*`→attention; `idle` with
    `outcome=completed` and `status.at > seenAt`→done; `idle` with
    `outcome=error|budget` and unseen→error; `cancelled`, null outcome, or
    seen → null.
  - `shouldNotify({status, prev, currentChatId, visible, focused, enabled})`
    → boolean. Never when `!enabled`. Never when the session is the current
    one AND the tab is visible AND focused (the card/answer is on screen).
    Fire on a transition INTO `awaiting_approval`/`awaiting_answer`, and on
    `running → idle` with outcome `completed` or `error`/`budget`. Not for
    `cancelled` (the user did that), not for `idle` snapshots on connect
    (`prev == null`).
  - `notificationCopy(status, title)` → `{title, body}`: attention →
    `"Agnes needs your input"` / `"<title>: approve a tool call"` or `"…:
    answer a question"`; completed → `"Answer ready"` / `"<title>"`; error →
    `"Turn failed"` / `"<title>"`. `title` falls back to `"Untitled chat"`.
- Row title resolution for copy: the row's `.cloud-chat-list-label` text if
  rendered, else `"Untitled chat"`.
- Notification: `new Notification(title, {body, tag: "agnes-session-" +
  chatId, icon: <favicon href from <link rel="icon">>})`; `onclick` →
  `window.focus()`, then `window.agnesOpenSession?.(chatId)` if present
  (chat.js sets it), else `location.href = "/chat?session=" + id`. Guard
  every use behind `"Notification" in window`.
- Tab title: prefix `(n) ` with n = rows currently in `attention`; restore the
  original `document.title` when n returns to 0.
- Lifecycle: on load (`DOMContentLoaded` is already past for `defer`; just
  run) `connect()`: `POST /api/chat/status/ticket` → open WS → on `ready`
  fetch `GET /api/chat/sessions` and `apply()` every `status` (this heals
  gaps after a reconnect too). Reconnect on close with backoff
  1 s → 2 → 4 → … capped at 30 s; on 4401 re-mint the ticket first; stop
  retrying on 4403/4503-style rejects after 3 tries. A `ping` every 30 s
  keeps proxies from idling the socket. The `ready` handshake of the
  CHAT socket is untouched — this is a separate connection.
- `apply` on a status for the current, VISIBLE conversation calls `markSeen`
  immediately (no "done" tick on the answer you just read) — visibility, not
  focus: focus gates only the notification. `visibilitychange` → visible and
  `window` `focus` both re-run the same catch-up for the current row.
- Dispatches `document` `CustomEvent("agnes:session-status", {detail:
  {chatId, status, indicator}})` after each apply (informational).

### Visual (rail.css, tokens only — `tests/test_design_system_contract.py`)

Scoped under `html[data-ui-layout="rail"] .rail-history .cloud-chat-list-status`.
8 px circle, `flex-shrink: 0`, `pointer-events: none`.
- `running`: `background: var(--ds-primary)`, 1.4 s ease-in-out opacity pulse
  (`@keyframes cloud-chat-status-pulse`, 1 → .35 → 1).
- `attention`: `background: var(--ds-accent-warn-ink)` with a
  `box-shadow: 0 0 0 2px var(--ds-accent-warn-bg)` ring, slower 2 s pulse.
- `done`: `background: var(--ds-accent-success-ink)`, no motion.
- `error`: `background: var(--ds-accent-danger-ink)`, no motion.
- `@media (prefers-reduced-motion: reduce)` → `animation: none`.
- The row's `aria-label` is NOT changed (the indicator carries its own
  `role="img"` + `aria-label`: "Running", "Needs your input", "Finished",
  "Failed").
- Collapsed rail (`data-chat-sidebar="mini"` / rail_toggle): must not break;
  the dot may stay visible next to the initial — nice-to-have, not required.

## Tasks

### T1 — backend (`agnes-builder`, Opus)

Files: `app/chat/session_status.py` (new), `app/chat/manager.py`,
`app/api/chat.py`, `src/audit_events.py`, `src/audit_posture.py`,
`tests/snapshots/openapi.json` (`make update-openapi-snapshot`), tests,
`docs/architecture.md` (short subsection next to the chat WS description),
`changelog.d/session-status-stream.md` (`### Added`).

1. `app/chat/session_status.py`: `derive_state(live) -> str`,
   `build_status(live, *, outcome) -> dict`, `publish_session_status(user_email,
   chat_id, payload)` (pub/sub + KV, fail-soft), `read_session_status(chat_id)
   -> dict | None`, `status_channel(user_email)`, `STATUS_KV_PREFIX`. No DB, no
   HTTP — pure + coordination only.
2. `LiveSession` gains `last_published_status: tuple[str, str | None] | None`
   and `last_turn_outcome: str | None`. `ChatManager._publish_status(live,
   outcome=None)` computes `(state, outcome)`; returns early when unchanged;
   otherwise publishes. Outcome rules at `idle`: a `cancelled` frame this
   turn → `cancelled`; `confirmation_required` → `budget`;
   `live.turn_error_kind` set → `error`; else `completed`. Reset
   `turn_error_kind`/outcome bookkeeping when the next turn starts (check
   `_open_turn` / `send_user_message`).
3. Call sites — every place `turn_in_flight` flips or a pending dict changes:
   `send_user_message` (after `live.turn_in_flight = True`), the inbound
   (Slack) delivery path if it sets the flag separately,
   `_redeliver_pending_question`, the pump (`_pump_subprocess_to_ws`) after
   the bookkeeping for `approval_request` / `approval_resolved` /
   `question_request` / `question_resolved` / `assistant_message` / `done` /
   `cancelled` / `confirmation_required` / `error`, the retire paths
   (`_retire_pending_approvals` and the respawn/DEAD transitions in
   `_wait_for_exit_and_respawn` / `kill` — a turn that dies without `done` is
   `idle`/`error`). `grep -n "turn_in_flight = \|pending_approvals\|
   pending_questions" app/chat/manager.py` is the checklist. Publishing must
   never raise into the pump.
4. `GET /api/chat/sessions`: add `"status": read_session_status(s.id)`.
5. `POST /api/chat/status/ticket` + `WS /api/chat/status/stream` in
   `app/api/chat.py` per the contract. Audit catalog + posture entries.
6. Tests (all with the existing fakes — `tests/test_chat_api.py::
   _make_app_with_fake_provider`, `tests/chat_fakes.py::FakeHandle.emit`):
   - state derivation table test;
   - pump transitions: user_msg → `running`; `approval_request` →
     `awaiting_approval`; `approval_resolved` → `running`;
     `question_request` → `awaiting_answer`; `assistant_message` + `done` →
     exactly ONE `idle/completed`; `error` + `done` → `idle/error`;
     cancel → `idle/cancelled`; KV holds the last payload;
   - ticket: 201 shape, audit row written, restricted principal → 403,
     unauthenticated → 401/403 (whatever `require_chat_access` yields);
   - WS: `ready` first, then a published frame arrives; bad ticket → 4401;
   - sessions list carries `status` (null before any turn, populated after);
   - `tests/test_audit_catalog.py`, `tests/test_audit_route_posture.py`,
     `tests/test_audit_read_posture.py`, `tests/test_openapi_snapshot.py`,
     `tests/test_api_design_rules.py` stay green.

### T2 — frontend (`agnes-builder`, Opus)

Files: `app/web/static/js/chat_session_status.js` (new),
`app/web/static/js/chat.js`, `app/web/static/js/rail_history.js`,
`app/web/static/js/chat_onboarding.js`, `app/web/static/css/rail.css`,
`app/web/templates/_app_rail.html`, `app/web/templates/profile.html`, tests,
`changelog.d/session-status-icons.md` (`### Added`).

1. The module per the contract above.
2. `chat.js`: `_makeSidebarItem` → `window.agnesSessionStatus?.decorateRow(li,
   s)`; `openSession` → `setCurrent(chatId)` + `markSeen(chatId)`; `newChat`
   (or wherever `currentChatId` is cleared) → `setCurrent(null)`; expose
   `window.agnesOpenSession = (id) => openSession(id)` once at boot.
   `loadSidebar` re-renders rows — `decorateRow` reads the module's cached
   status so a re-render never drops an indicator.
3. `rail_history.js::makeRow` → same `decorateRow` call, guarded.
4. `_app_rail.html`: load `js/chat_session_status.js` (`defer`) inside the
   `{% if can_chat %}` block, before `chat_row_menu.js`.
5. `rail.css`: the visual block above.
6. `profile.html` → Notifications section: a "This browser" row
   (icon: bell), state `Enabled` / `Off` / `Blocked in browser settings`
   (`Notification.permission === "denied"`), button `Enable` (calls
   `window.agnesSessionStatus.enableBrowserNotifications()` — the module is
   on every rail page, so it is available here) or `Disable`; hidden when
   `!("Notification" in window)`. Keep the server-rendered `dsec-sum` as is.
7. `chat_onboarding.js` long-run nudge — MINIMAL extension: the offer is also
   made when browser notifications are offerable (`"Notification" in window
   && Notification.permission !== "denied" && !enabled`), not only when
   Telegram is configured. The card gets a `data-notify-browser` button
   "Notify me in this browser" (→ `enableBrowserNotifications()`, then a
   one-line confirmation via `hooks.renderAssistant`) next to the Telegram
   button when THAT is offerable; the intro copy becomes channel-neutral
   ("I can notify you the moment it's done — then you're free to switch
   tabs."). Existing nudge tests under `tests/test_chat_onboarding_*.py` must
   pass (adjust only the copy assertions this change moves, nothing else).
8. Tests:
   - node harness (skip without node, as the existing ones do) over the
     sliced pure region: `deriveIndicator` table, `shouldNotify` table
     (current+visible+focused suppresses; `prev == null` never notifies;
     `cancelled` never notifies), `notificationCopy` strings;
   - static contract (pattern `tests/test_chat_pin_conversations.py`): both
     renderers call `decorateRow`; the rail partial loads the script inside
     `can_chat`; chat.js sets `window.agnesOpenSession` and calls
     `setCurrent`/`markSeen` in `openSession`; the module guards
     `"Notification" in window`; rail.css has the four `data-state` rules, a
     `prefers-reduced-motion` guard, and no raw hex (design-system contract);
     the profile row exists and is gated on `Notification` support;
   - `tests/test_design_system_contract.py`, `tests/test_ui_layout_theme.py`,
     `tests/test_chat_pin_conversations.py`, `tests/test_rail_journey_chrome.py`
     stay green.

## Verification (integrator, after both land)

1. `scripts/verify_syncmap.py`, then `--lane impacted`, then `--lane fast`.
2. Stub E2E (`kai-engine-stub` + `agnes-dev-kai` from `.claude/launch.json`;
   pick free ports): type `approval` → the open row shows `attention`, a
   second session shows the first as `attention` while browsing; approve →
   `running` → `done` tick that clears on open. Prove the notification path by
   replacing `window.Notification` with a recorder via `javascript_tool` (the
   sandboxed browser cannot grant the real permission) and asserting the
   `(title, body, tag)` triples.
3. Real kai-agent E2E (memory: `real-kai-agent-local-e2e`): engine `:3011`,
   Agnes `:8001` (`agnes-dev-kai-real-3011`), ngrok tunnel. One turn that asks
   the agent to use `AskUserQuestion` before answering → `awaiting_answer` on
   the row + recorded notification; answer → `running` → `done`. Second turn
   plain question, switch to another conversation mid-stream → the background
   row pulses, then shows the tick; notification recorded on completion.
4. `/agnes-review`, then PR (changelog fragments in, `gh pr ready`).
