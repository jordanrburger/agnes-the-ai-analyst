# Approvals, questions and artifacts on the agent-session API

**Date:** 2026-09-15 (revision 2, after external review)

**Status:** design; revision 2 folds in the GPT-6 Astra review (13 findings,
all accepted, see "Review log")

**Consumers:** the `/api/v1/sessions/{id}/messages` SSE stream and every
client of it: `agnes chat` (REPL and `--jsonl`), the desktop client, other
API callers. The web chat keeps its WebSocket path unchanged.

## Problem

The runner asks a human three kinds of things mid-turn and the v1 stream
throws all of them away: `frame_to_agui` (`app/api/agent_sse.py:52-82`)
maps only seven frame types and returns `None` for `approval_request`,
`approval_resolved`, `question_request`, `question_resolved` and
`confirmation_required`. A session driven over the API is treated as
unattended: `StreamingSink` sets no `supports_approvals`, so
`_resolve_if_unattended` (`app/chat/manager.py:3284-3332`) resolves every
approval as `UNATTENDED` (a deny) the moment it is raised on a
`Surface.API` session and parks it until the approval timeout on any other
surface. There is no REST route to answer an approval or a question (only
the two WebSocket handlers in `app/api/chat.py:853, 866, 985, 996`).
Artifacts have routes (`GET /sessions/{id}/artifacts*`) but no live
announcement. `RUN_ERROR` drops the frame's `kind`/`code`.

## Decisions

| # | Decision | Why | Cost if wrong |
|---|---|---|---|
| 1 | Five new AG-UI event types, local vocabulary: `APPROVAL_REQUEST`, `APPROVAL_RESOLVED`, `QUESTION_REQUEST`, `QUESTION_RESOLVED`, `CONFIRMATION_REQUIRED`. None is terminal. Field names are the internal frames' own. | Mirror the frames 1:1; the mapper stays pure. | A rename later costs a client update. |
| 2 | The SSE caller opts in per request: `POST /sessions/{id}/messages` body `"interactive": true` (default `false`). When true the request's `StreamingSink` advertises `supports_approvals = True`; attended-ness is derived from attached sinks exactly as today, never latched. | The manager already keys on sink capability; `false` keeps today's behavior byte-for-byte. | None. |
| 3 | **Disconnect policy: unchanged.** If the interactive client disconnects while a card is pending, the sink is pruned, `_renotify_unattended_approvals → _resolve_if_unattended` runs, and an `API`-origin session denies immediately as `unattended`; a non-API-origin session parks until the approval timeout (deny) unless a capable web client answers. The spec documents this; it does not promise a grace period. | Smallest correct change; both outcomes are denials; a "wait after disconnect" policy would need per-request state the resolver does not have. | A flaky client loses a card it would have approved; it can resend the prompt. |
| 4 | Two answer routes, `POST /api/v1/sessions/{id}/approvals/{request_id}` and `POST /api/v1/sessions/{id}/questions/{request_id}`, both `202 {"delivered": bool, "outcome": "accepted_local"\|"published"\|"no_destination"\|"failed"}`. No 409. `delivered` means "accepted by the runner's stdin or by the control stream", never "applied". | The manager cannot prove a runner exists or that a decision was applied; the route reports what it observed. | None. |
| 5 | Engine-provider approvals claim membership in a pending-approvals set before any await (mirroring `_resolve_question`); unknown or duplicate ids are dropped locally and reported as `outcome: "failed"` with `reason: "unknown_request"`; a question id sent to the approvals route is unknown there. Native gates already pop their future (first answer wins). | Today every non-empty id is posted upstream; a duplicate can produce `engine_approval_failed`, which terminates the stream. | None. |
| 6 | Turn admission lease renewal: `_event_stream` renews the session's turn lease every `_TURN_LOCK_RENEW_S` (60 s) while the response is open; a failed renewal emits `RUN_ERROR code=lease_lost` and closes. Disconnect still releases the lease. | The 600 s TTL is wall-clock and never renewed; the runner's idle watchdog pauses during human-input gates, so an interactive turn can legitimately outlive it and a competing POST would be admitted. | If the coordination backend has no renew primitive, re-acquire-if-held is the fallback; the plan checks `coordination()`'s API. |
| 7 | Liveness: the SSE response emits a comment line `: keepalive` every `_SSE_HEARTBEAT_S` (15 s) while waiting for a frame; comments are transport liveness only and never count as runner progress. Pending requests are tracked in `_event_stream` with monotonic deadlines (`now + timeout_seconds + HITL_GRACE_S`, 30 s), removed on the matching `*_RESOLVED`; the idle allowance is `max(_IDLE_TIMEOUT_S, latest pending deadline - now)` and is never shortened below `_IDLE_TIMEOUT_S`. One pending `__anext__` task is kept across heartbeat ticks (timing out an unshielded `__anext__` closes the generator). | Heartbeats keep the CLI's 320 s read timeout and proxies alive; deadlines cover overlapping cards and configurable timeouts. | A stalled runner with a pending card is detected `timeout_seconds + 30` s late, bounded. |
| 8 | Every terminal event retires all outstanding cards on the client. On the server, resolution frames are emitted **before** a terminal `error` (the engine provider's `_resolve_question` failure path is reordered). | `_event_stream` and the CLI stop on the first `RUN_ERROR`; a resolution after it never arrives. | None. |
| 9 | `RUN_ERROR.code`: `code` if it is a non-empty string, else `kind` if it is a non-empty string, else absent. Internal categories are forwarded unmapped; clients tolerate unknown codes and never infer execution state from them. | Clients need it; no collision or secret-bearing value found in current emitters. | A future provider category leaks as public vocabulary; document as "unstable, informational". |
| 10 | No live artifact event. Artifacts are harvested by a detached task after `done`; clients discover them by polling `GET /sessions/{id}/artifacts` after `TURN_END` with bounded backoff (1, 2, 4, 8 s, then stop; manual refresh always available) as best-effort eventual discovery. The JSONL `artifacts` op returns the server envelope `{data, has_more, next_cursor}` verbatim, and takes the route's own optional `cursor`/`limit` so a client can walk past the first page (added in review round 4, once the listing itself became paged). | A truthful "updated" event needs the harvest to finish first; delaying `done` is worse. | A slow harvest is seen on the next refresh. Follow-up: a harvest-generation marker on `GET /sessions/{id}`. |
| 11 | JSONL: `send` gains `interactive` (default `false`, opt-in); `HELLO.capabilities` lists `approve`, `answer`, `artifacts` (available ops, not a claim that the client implements cards). `approve`/`answer`/`artifacts` run on their own dedicated, bounded, single-flight answer lane (not the control worker) with a `CANCEL_DEADLINE_S` deadline; overflow is refused with `reason: "busy"`. (Task 9 ruling — see the CLI section below.) | A client that cannot answer must not park turns for five minutes after a CLI upgrade. | None. |
| 12 | REPL: interactive only when stdin is a TTY and not `--once`; SSE consumption stays active while a single cancellable input owner handles the prompt; one deadline per card (`timeout_seconds`); the prompt closes on the matching resolution or any terminal event; Ctrl-C keeps its whole-turn cancel semantics; EOF during a card denies/dismisses it. | Blocking inside `_send_turn` would miss resolutions and cancellations. | None. |
| 13 | Triple-surface: both routes join `_EXEMPT` with dedicated reasons (approval: a human authorization channel; question: a client interaction channel). No MCP tool. The artifact routes' exemption text is corrected (a CLI caller now exists). | Same judgment the repo already made; self-approval via MCP is authority widening. | None. |

## Wire contract

### New AG-UI events (SSE `data:`, verbatim through the CLI `EVENT.event`)

```jsonc
{"type": "APPROVAL_REQUEST", "request_id": "…", "tool": "Bash", "command": "…", "reason": "…", "timeout_seconds": 300}
{"type": "APPROVAL_RESOLVED", "request_id": "…", "decision": "allow|allow_session|deny|timeout|cancelled|unattended", "reason": "…"?, "remembered": true?}
{"type": "QUESTION_REQUEST", "request_id": "…", "questions": [{"question": "…", "header": "…", "options": [{"label": "…", "description": "…"}], "multiSelect": false}], "timeout_seconds": 300}
{"type": "QUESTION_RESOLVED", "request_id": "…", "decision": "answered|dismissed|timeout|cancelled|unattended", "answers": {"<question text>": "<label or free text>"}?, "reason": "…"?}
{"type": "CONFIRMATION_REQUIRED", "reason": "tool_call_budget", "budget": 25}
{"type": "RUN_ERROR", "message": "…", "code": "…"?}
```

`questions` items are forwarded verbatim; the shape above is what the web
composer consumes (`app/web/static/js/chat.js` question card) and the docs
reproduce it from `chat.js`, not from memory. Answers are keyed by the
question text; multi-select answers use the web's serialization (the plan
reads it from `chat.js` and pins it in a test). `budget` is the integer
`tool_calls_per_turn`. `attended` is server-internal and not forwarded.
`request_id` is opaque (native `appr-…`/`ques-…` or the engine's
toolCallId); clients use it, never the SSE envelope `id`.

`SSE_TERMINAL_TYPES` is unchanged. `CONFIRMATION_REQUIRED` is followed by
the runner's own `done`.

### `POST /sessions/{id}/messages` body

```jsonc
{"input": "…", "response_format": {…}?, "interactive": false}
```

### Answer routes

- `POST /api/v1/sessions/{id}/approvals/{request_id}` body
  `{"decision": "allow"|"allow_session"|"deny"}` → `202 {"delivered", "outcome"}`;
  `400 invalid_decision`; `404 session_not_found`; `403 chat_access_denied`
  (the dependency re-checks the grant).
- `POST /api/v1/sessions/{id}/questions/{request_id}` body exactly one of
  `{"answers": {…}}` or `{"dismissed": true}` (both or neither → `400
  invalid_answer`); answers hardened by `_harden_question_answers` (≤8
  pairs, key ≤2000, value ≤4000).
- Auth: `require_session_principal` (agent owner, session creator, or the
  matching agent PAT; co-session principals rejected). The authenticated
  sender is passed to the manager.
- Idempotency: a second answer for a native id is a no-op at the gate (the
  future is gone) and still reports `delivered: true`; a second answer for
  an engine id is dropped (`outcome: "failed"`, `reason: "unknown_request"`).
  Documented: `delivered` is acceptance, not application.
- Delivery: `ChatManager.deliver_approval_decision` /
  `deliver_question_answer` return `DeliveryOutcome` (`accepted_local`,
  `published`, `no_destination`, `failed`); the local helpers propagate
  write/drain success instead of swallowing it, and the stdin write is
  bounded by `_STDIN_DELIVERY_TIMEOUT_S` (5 s) → `failed`. The WS handlers
  ignore the value.

### Audit

New cataloged actions `agent.session.approval` and `agent.session.question`
(params: `request_id`, normalized `decision` or `dismissed`, `outcome`;
never answer text), posture entries for both routes. The manager keeps
writing `chat.approval_decision` / `chat.question_answer` as it does for the
WS path (attempts, not confirmed application).

### CLI

- JSONL (`cli/commands/chat_jsonl.py`): `send {input, interactive?}`;
  ops `approve {request_id, decision}`, `answer {request_id, answers |
  dismissed}` and `artifacts` all run on their own dedicated, bounded,
  single-flight answer lane — not the control worker — with a
  `CANCEL_DEADLINE_S` deadline; overflow past that lane's depth is refused
  with `CLI_ERROR reason="busy"` rather than queued, so `cancel`/`delete`
  latency on the control lane is unaffected. `OP_RESULT` carries
  `{delivered, outcome, reason?}` for `approve`/`answer`, and the server
  envelope verbatim for `artifacts`. (Task 9 ruling: the spec originally
  assigned `approve`/`answer` to the control worker with a bare
  `{delivered, outcome}` body; both halves changed during implementation and
  this amends the spec to match.) `OP_RESULT` and the corresponding
  `*_RESOLVED` event arrive in either order. Queue saturation and shutdown
  follow the existing `queue_full`/`closing` rules. Protocol major stays 1.
- REPL (`cli/commands/chat.py`): `_send_turn` keeps consuming the stream on
  its thread; an `APPROVAL_REQUEST` starts one input owner (a thread reading
  a line with the card's deadline) rendering `⚠ <tool> wants to run:
  <command>  [a]llow / [s]ession / [d]eny (deny in <timeout>s)`; a
  `QUESTION_REQUEST` renders numbered questions with options, an empty line
  dismisses the whole card; the owner is closed on the matching
  `*_RESOLVED` or a terminal event, and an abandoned `input()` thread must
  not consume the next REPL command (the owner reads through a dedicated
  line queue). `--once` never prompts.
- Docs: `docs/cli-chat-jsonl.md`, `docs/api-reference.md` (both routes, the
  body field, the event table, `RUN_ERROR.code` as informational), golden
  transcripts `approval_allow.jsonl`, `question_dismissed.jsonl`,
  `approval_timeout_after_disconnect` is documented, not recorded.

## Server changes

- `app/api/agent_sse.py`: five mapper branches; `RUN_ERROR.code` rule.
- `app/chat/streaming_sink.py`: `supports_approvals` constructor flag.
- `app/chat/kai_engine_provider.py`: pending-approvals claim; emit the
  remembered `approval_resolved` as a dict literal carrying `remembered`
  (the drift guard only sees literals); reorder `_resolve_question`'s
  failure path (resolution before error).
- `app/api/agent_sessions.py`: `interactive` on the body; sink flag; lease
  renewal; heartbeat + pending-deadline idle logic; two routes.
- `app/chat/manager.py`: `DeliveryOutcome`; local helpers report success;
  bounded stdin delivery; sender threading.
- `src/audit_events.py`, `src/audit_posture.py`,
  `tests/test_documentation_api_triple_surface.py` (`_EXEMPT` entries and the
  corrected artifact reason), `docs/api-reference.md`, OpenAPI snapshot.

## Tests

- `tests/test_agent_sse.py`: five branches; `RUN_ERROR.code` with `code`
  only, `kind` only, both, non-string; the drift guard's "sees both sides"
  assertion extended to the five types and exercised against genuine
  emitter output including the remembered variant.
- `tests/test_agent_sse_contract.py`: golden turns for approval allowed,
  question dismissed, confirmation, and the reordered engine failure
  (resolution then error) — run through the real `_event_stream`, not only
  the mirrored drain.
- `tests/test_agent_sessions_api.py`: `interactive` reaches the sink;
  attended vs unattended outcomes for API-origin and web-origin sessions;
  disconnect with a pending card (API-origin → immediate unattended deny);
  routes: 202 with each `outcome`, 400s, 404, 403; duplicate answer
  (native no-op, engine dropped); question id to the approvals route;
  heartbeat comments appear at the configured cadence and the CLI parser
  ignores them; idle allowance with two overlapping cards; lease renewal
  and a competing POST during a long interactive turn → 409 for the
  competitor; `lease_lost` on renewal failure.
- `tests/test_agent_stream_end_to_end.py`: an `approval_request` frame in
  `RUNNER_FRAMES`.
- CLI: unit tests for the new ops and the REPL input owner (deadline,
  close-on-resolution, EOF, Ctrl-C, non-TTY → no prompt); subprocess tests
  with the fake server emitting the new events; goldens.

## Risks accepted

- Delivery is best-effort by construction; the route says what it observed.
- Internal error categories become visible in `RUN_ERROR.code` (documented
  as unstable).
- Artifact discovery is eventual.

## Out of scope

- A pending-request registry / `GET /sessions/{id}/pending`; a harvest
  generation marker.
- Slack/Telegram answering wiring; a live artifact event; desktop cards
  (spec 2 reserves the UI).

## Review log (GPT-6 Astra, 2026-09-15)

| # | Finding | Decision |
|---|---|---|
| 1 | a disconnected API client does not leave its card parked; attended-ness is re-derived on detach | accepted: policy unchanged and documented (immediate unattended deny on API-origin) |
| 2 | engine approvals are posted for every non-empty id; duplicates can terminate the stream | accepted: claim pending membership before await; unknown/duplicate dropped |
| 3 | a boolean cannot back 202/409; local helpers swallow failures; `await drain()` blocks | accepted: `DeliveryOutcome`, no 409, bounded stdin delivery, `delivered` = acceptance |
| 4 | a valid interactive turn can outlive the 600 s lease | accepted: renewal every 60 s, `lease_lost` on failure |
| 5 | `timeout + 30` covers one race; CLI read timeout 320 s; unshielded `__anext__` | accepted: heartbeats + per-request deadlines, never shorten the idle allowance, one pending task |
| 6 | resolution hidden behind a terminal error | accepted: terminal retires cards; engine failure path reordered; real `_event_stream` test |
| 7 | two polls do not establish completion; web analogy wrong; envelope shape | accepted: bounded backoff, manual refresh, envelope verbatim |
| 8 | drift guard fails on dynamic `remembered` | accepted: literal emission; guard extended |
| 9 | `budget` is an int; answers keyed by question text; item schema | accepted |
| 10 | REPL must keep consuming; input-owner semantics; TTY | accepted |
| 11 | unconditional JSONL interactivity breaks older clients; control-worker FIFO | accepted: opt-in, lanes |
| 12 | `code`/`kind` forwarding contract | accepted: non-empty strings, `code` precedence, informational |
| 13 | keep `_EXEMPT` with dedicated reasons; auth text; artifact exemption stale | accepted |
