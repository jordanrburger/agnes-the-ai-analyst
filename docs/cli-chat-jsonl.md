# agnes chat: machine mode (`--jsonl`)

`agnes chat <slug> --jsonl` runs one long-lived CLI process that owns one
server session: it reads JSON commands from stdin (one per line) and writes
JSON records to stdout (one per line, flushed immediately). It exists for
non-interactive clients — the macOS desktop app, editor plugins, other
CLI-backed automation — that want a real multi-turn agent session without
parsing terminal prose or calling the REST API directly.

Nothing on the server changes for this mode: every call it makes already
exists and already accepts the PAT `agnes login` mints (session create/
resume, send a turn over SSE, cancel, delete, upload, list sessions). Full
design rationale, the server-behavior caveats this protocol is built around,
and the review history are in
[`docs/superpowers/specs/2026-09-14-cli-chat-jsonl-session-protocol-design.md`](superpowers/specs/2026-09-14-cli-chat-jsonl-session-protocol-design.md).
This page is the day-to-day protocol reference.

## Cannot prove no running execution

The server does not guarantee that a client can tell whether a turn is still
executing after something goes wrong: the per-session turn lease is released
on client disconnect (not just on completion), `POST /cancel` writes a
control frame and returns without waiting for the runner to stop, and a
handful of routes collapse distinct failure conditions into the same generic
error. Because of this, **`--jsonl` mode cannot prove that a session has no
running execution.** It can only track what *this process* did and fail
closed (`session_uncertain`, see below) when it does not know. The only
fully safe recovery from an uncertain session is a fresh one: `exit`, then a
new `agnes chat <slug> --jsonl`. Every client must support that path.

## Command surface

```text
agnes chat <slug> --jsonl [--protocol N]        new session with agent <slug>, machine mode
agnes chat --agent <slug> --jsonl               same, unambiguous when <slug> collides with a subcommand
agnes chat --session <id> --jsonl               resume an existing session, machine mode
agnes chat --session <id>                       resume in the human REPL
agnes chat sessions [--limit N] [--json]        list my conversations (GET /api/chat/sessions)
```

- `--jsonl` is mutually exclusive with `--once` and `--json` (exit 2).
- `--session <id>` is mutually exclusive with a positional slug and with
  `--agent` (exit 2). On resume the agent comes from the server; a `SESSION`
  record's `agent_slug` is `null` on resume (the route only returns
  `agent_id` — map it through `agnes agent list --json`, the same call a
  picker UI already needs).
- `--protocol N` (only with `--jsonl`) states the protocol major the client
  expects. A mismatch is refused **before any network call**: `HELLO`, then
  `FATAL code=protocol_unsupported`, `CLI_EXIT`, exit 2. Without the flag the
  CLI speaks its current major (`1`) and the client decides after `HELLO` —
  by then a session may already exist, so a client that cares should pass
  the flag.
- `sessions` is a subcommand name, like `skills` and `upload`; an agent whose
  slug collides with a subcommand name is addressed with `--agent <slug>`.
  Rows with `agent_id: null` are web conversations that cannot be resumed
  through this mode.

**Implementation note:** `--session` must be the **leading** option —
`agnes chat --session <id> --jsonl`, not `agnes chat --jsonl --session <id>`.
The dispatcher resolves a leading `--session`/`--session=` the same way it
resolves a leading `--agent`, before any subcommand name is matched; passed
after another flag it is parsed as an ordinary option on the REPL command
instead and does not get that early-resolution treatment.

## Framing

Both directions: UTF-8, one JSON **object** per line, `\n`-terminated,
`ensure_ascii=False`, no ANSI escapes. stdout is flushed after every record.
Additive fields and unknown record types must be tolerated by clients — a
new protocol major is cut only for a breaking change.

| limit (published in `HELLO.limits`) | value | behavior when exceeded |
|---|---|---|
| `stdin_line_bytes` | 1 MiB | `bad_request reason=line_too_long`; the rest of the line is discarded |
| `history_messages` | 200 | most recent kept, `history_truncated: true` |
| `message_content_bytes` | 256 KiB | per history message, `content` cut, `content_truncated: true` on that message |
| `event_payload_bytes` | 4 MiB | a single SSE payload above this is not emitted; replaced by `EVENT{event:{type:"<original type>", truncated:true, bytes:N}}` and counted in `TURN_END.dropped_records` |

Every stdin command carries a required, non-empty, process-unique string
`op_id`. Records not caused by a command (`HELLO`, `SESSION`, `CLI_EXIT`,
`FATAL`, uncorrelated validation errors) carry `op_id: null`. `op_id` gives
correlation only — it is not an idempotency key and never triggers a retry.
Responses to different commands may arrive in any order; only records of one
`send` are ordered among themselves.

## Startup

1. `HELLO` (`protocol`, `cli_version`, `capabilities`, `limits`) is always
   the first line, written before any network call.
2. Then exactly one of:
   - `SESSION` (`session_id`, `agent_id`, `agent_slug`, `state`, `resumed`,
     `messages`, `history_truncated`) on success.
   - `FATAL code=startup_failed|protocol_unsupported` followed by `CLI_EXIT
     reason=fatal`. `session_id` is set when the POST created a session but
     the following GET failed, so the client can resume it later instead of
     leaking it.
3. Commands may be sent from the moment `HELLO` is read; until `SESSION` is
   out they are queued (bounded: 64 commands, beyond that `bad_request
   reason=startup_queue_full`). `exit`, EOF and signals during startup abort
   it (the created session, if any, is reported in `CLI_EXIT.session_id`).
   Clients should wait for `SESSION` before ordinary work — early submission
   exists only so a client need not special-case the startup window.

## stdin commands

| `op` | Fields | Effect |
|---|---|---|
| `send` | `input` (non-empty str) | one turn: `POST /sessions/{id}/messages`, streamed |
| `cancel` | `target_op_id` (str, the `send` to cancel) | see [Cancel](#cancel) |
| `upload` | `path` (str), `kind` (`data`\|`image`\|`document`, default `data`), `as_table` (str, optional) | `POST /api/chat/uploads` |
| `history` | none | `GET /sessions/{id}` |
| `delete` | none | exclusive: refuse further `send`s, `DELETE /sessions/{id}`, then shutdown |
| `exit` | none | shutdown, **session kept** |

Validation precedence for a stdin line: line length, UTF-8, JSON object,
`op_id` present (string, non-empty), `op_id` unique, `op` known, fields
present with the right type and non-empty, unknown fields ignored. The first
failure wins; its `bad_request` record carries `reason` from the closed
list: `line_too_long`, `invalid_utf8`, `not_json_object`, `missing_op_id`,
`duplicate_op_id`, `unknown_op`, `missing_field`, `invalid_field`,
`startup_queue_full`, `queue_full`, `closing`. Lines failing before `op_id`
is known produce an uncorrelated error (`op_id: null`, plus
`rejected_op_id` for a duplicate). Rejected commands have exactly one
`CLI_ERROR` and no lifecycle.

**Implementation note:** an `upload` with an invalid `kind` is rejected
**at parse time** as `bad_request reason=invalid_field` — stricter than an
earlier draft's `upload_failed`, since an unknown `kind` is a malformed
command, not a failed HTTP call.

## stdout records

| type | Fields beyond `op_id` | When |
|---|---|---|
| `HELLO` | `protocol`, `cli_version`, `capabilities`, `limits` | first line |
| `SESSION` | `session_id`, `agent_id`, `agent_slug`, `state`, `resumed`, `messages`, `history_truncated` | second line on success |
| `EVENT` | `sse_id` (str or null), `event` (the server's AG-UI object, verbatim) | one per SSE record of an admitted `send` |
| `TURN_END` | `outcome`, `request_state`, `remote_state`, `stream_complete`, `dropped_records`, `error` (object or null) | exactly once per admitted `send`, always its last record |
| `OP_RESULT` | `op`, `ok: true`, `result` (object) | `cancel`, `upload`, `history` success; `delete` success |
| `CLI_ERROR` | `op`, `code`, `message`, `reason`?, `status`?, `body`?, `rejected_op_id`? | one per failed command (never for an admitted `send` — those end in `TURN_END`) |
| `FATAL` | `code`, `message`, `status`?, `body`?, `session_id`? | a process-fatal condition; always followed by `CLI_EXIT` |
| `CLI_EXIT` | `reason`, `exit_code`, `session_id` | the last record whenever stdout is writable |

`EVENT.event` is the server's AG-UI object unchanged (`RUN_STARTED`,
`TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END`, `TOOL_CALL_START`,
`TOOL_CALL_END`, `RUN_FINISHED`, `RUN_ERROR`). `sse_id` is that record's own
`id:` line, reset per record — a record without one gets `null`, never the
previous record's value.

`OP_RESULT.result` schemas:

- `history`: `{state, agent_id, messages:[…], history_truncated}` (same item
  shape and caps as `SESSION`).
- `upload`: the server's JSON body verbatim.
- `cancel`: `{request_sent: bool, applied: bool|null}` (`applied` is `null`
  when the CLI cannot tell — see Cancel).
- `delete`: `{confirmed: bool}`.

`CLI_ERROR.code` (closed): `bad_request`, `turn_in_flight`,
`session_uncertain`, `session_archived`, `session_deleting`, `stale_target`,
`cancel_pending`, `upload_failed`, `http_error`, `transport_error`.
`status`/`body` accompany `http_error` and any code that wraps a server
response. Non-JSON error bodies are passed as `{"text": "<first 4 KiB>"}`.

`FATAL.code` (closed): `startup_failed`, `protocol_unsupported`,
`version_floor` (the client's hard version-floor stop), `redirect_hard_stop`,
`broken_pipe`, `internal` (any other unexpected exception in a worker,
traceback to stderr).

## `TURN_END` classification

`stream_complete` is `false` when any SSE record was skipped as malformed or
replaced for size (`dropped_records > 0`) — the client must then treat the
answer as possibly incomplete even on `outcome=finished`.

| `outcome` | `request_state` | `remote_state` | Meaning |
|---|---|---|---|
| `finished` | `admitted` | `stopped` | `RUN_FINISHED` seen |
| `run_error` | `admitted` | `unknown` | `RUN_ERROR` seen; the stream closes on it. Includes `code=cancelled` (delivery of the cancel, not proof of stopping) and `code=idle_timeout` |
| `http_error` | `rejected` | `not_started` | the POST answered 4xx other than 409: the server refused before admission (`error.status`, `error.body`) |
| `http_error` | `rejected` | `not_started` | 409 `turn_in_flight`: refused because *another* execution holds the session. This send never ran; the session is **not** marked uncertain on its account, and it is not a cancel target |
| `http_error` | `unknown` | `unknown` | 5xx or any response the CLI cannot classify (a 504 from a proxy may have forwarded the request) |
| `transport_error` | `unknown` | `unknown` | httpx failure before the response headers: the request may or may not have been delivered |
| `transport_error` | `admitted` | `unknown` | httpx failure after the stream started |
| `truncated` | `admitted` | `unknown` | the stream closed without a terminal event |
| `cancelled_locally` | `admitted` or `unknown` | `unknown` | shutdown began while this send was in flight |

`TURN_END` means "the CLI has finished handling this send" — `remote_state:
stopped` is asserted only on `RUN_FINISHED`; everything else is `unknown` or
`not_started`. When a `TURN_END` carries `request_state != rejected` and
`remote_state == unknown`, the session enters **uncertain** with that send's
`op_id` as the uncertain turn.

### While uncertain

- `send` is refused with `CLI_ERROR code=session_uncertain
  uncertain_op_id=…`.
- `history` does **not** clear it — a snapshot of persisted messages proves
  nothing about execution.
- `cancel` targeting the uncertain `op_id` calls `/cancel`, then clears the
  flag. This is a **best-effort policy, not admission protection**: `/cancel`
  is a no-op before the sandbox handle exists and does not wait for the
  runner to stop, so a run may still execute afterwards. The `OP_RESULT`
  says `applied: null` in that case, and the client should tell the user the
  previous request may still be running server-side.
- The strictly safe recovery is a fresh session (see "Cannot prove no
  running execution" above). Clients must offer it — the desktop app shows
  "start a new conversation" on the uncertain banner.

## Cancel

`cancel` requires `target_op_id`, the `op_id` of the `send` to cancel.

- Target is the **current turn**, running: the cancel is reserved, `POST
  /cancel` is dispatched on a dedicated control worker (10 s deadline), and
  the client gets `OP_RESULT{request_sent:true, applied:null}` (or
  `CLI_ERROR transport_error` on failure). The turn's stream is expected to
  end with `RUN_ERROR code=cancelled`, but **ordering between the
  `OP_RESULT` and the final `EVENT`/`TURN_END` is not guaranteed** — both
  orderings are legal and both appear in the golden transcripts below.
- Target is the current turn, still **starting** (headers not back yet): the
  cancel is *latched* and dispatched as soon as the turn is admitted. If the
  turn ends first (transport failure, 4xx/5xx, truncation, shutdown, fatal),
  the latch resolves on that terminal path instead, with
  `request_sent:false`.
- While a pending cancel is unresolved, a new `send` is refused with
  `cancel_pending`.
- Target is the **uncertain** turn: dispatch `/cancel`, clear `uncertain`,
  `OP_RESULT{request_sent:true, applied:null}`.
- Target was **rejected** (including a 409), already **finished**
  (`remote_state: stopped`), or is **unknown**: `CLI_ERROR
  code=stale_target`, no server call. A 409-rejected send is never a cancel
  target precisely because `/cancel` is session-wide and would stop a
  *different* client's run.

`/cancel` isolates nothing server-side: `target_op_id` validates *local*
intent only, and the server call still addresses the whole session. There is
no session-wide "cancel whatever is running" op.

## Shutdown

Triggers: `exit`, `delete`, stdin EOF, `SIGINT`, `SIGTERM`, `EPIPE` on
stdout, and any `FATAL`. A daemon hard-deadline timer (`AGNES_CHAT_JSONL_
HARD_EXIT_S`, default 2.0s) is armed the instant a trigger fires and force-
exits regardless of a stuck writer or lock — final records are therefore
best-effort under backpressure. `exit`/EOF/signals **keep the session** and
do **not** cancel a running turn (a REPL disconnect does the same today); a
client that wants the run stopped sends `cancel` with the turn's `op_id`,
waits for that turn's `TURN_END`, then `exit`.

On `EPIPE` nothing further is written to stdout; `CLI_EXIT` is skipped and
the process exits 1. A crash, `SIGKILL`, or `EPIPE` therefore cannot
guarantee a final record — see the `death_without_exit` golden below.

### `CLI_EXIT.reason` and exit codes

| `reason` | exit code |
|---|---|
| `exit` | 0 |
| `eof` | 0 |
| `deleted` | 0, or 1 if the `DELETE` was not confirmed |
| `sigint` | 130 |
| `sigterm` | 143 |
| `fatal` | 1 for `FATAL.code` in `startup_failed`, `broken_pipe`, `internal`; 2 for `FATAL.code` in `protocol_unsupported`, `version_floor`, `redirect_hard_stop` |

## Resume

`--session <id>` calls `GET /sessions/{id}`. On 404 the `FATAL` message is
deliberately generic ("session unavailable: it does not exist, is not
yours, has no agent, or its agent was deleted") — the CLI cannot
distinguish those cases. Web conversations without an agent are
identifiable only from the `sessions` listing (`agent_id: null`) and are not
resumable through this mode. On a `200` with `state: archived` the `SESSION`
record says so and `send` is refused with `session_archived`.

Resume attaches no lease and detects no other client: if another client is
mid-turn on the same session, the first `send` either gets a server `409`
(`TURN_END http_error rejected`, not uncertain) or, after that client
disconnected, is admitted and the replayed buffer of the other turn arrives
as `EVENT`s under this `send`'s `op_id` — the CLI cannot distinguish
replayed events from fresh ones. This is a documented limitation of the
current route.

## `AGNES_CHAT_JSONL_*` environment overrides

| variable | default | controls |
|---|---|---|
| `AGNES_CHAT_JSONL_CANCEL_DEADLINE_S` | `10.0` | control-worker deadline for `POST /cancel` |
| `AGNES_CHAT_JSONL_DELETE_DEADLINE_S` | `60.0` | control-worker deadline for `DELETE /sessions/{id}` |
| `AGNES_CHAT_JSONL_HISTORY_DEADLINE_S` | `60.0` | pool-worker deadline for `GET /sessions/{id}` |
| `AGNES_CHAT_JSONL_UPLOAD_DEADLINE_S` | `600.0` | pool-worker deadline for `POST /api/chat/uploads` |
| `AGNES_CHAT_JSONL_HARD_EXIT_S` | `2.0` | the shutdown hard-deadline timer |
| `AGNES_CHAT_JSONL_STDIN_POLL_S` | `0.25` | how often the stdin reader thread polls for the next line |

A deadline expiry yields `CLI_ERROR transport_error reason=deadline` with
`side_effects: "possible"` — the underlying request is not cancelled
(Python cannot kill a blocked thread), only abandoned; its late result is
discarded.

## Client obligations

A client driving `--jsonl` must:

- **Stream-parse stdout continuously**, one JSON object per line — never
  buffer to EOF or apply a lifetime byte cap. (The desktop's one-shot
  `--once`/`--json` runner caps retained stdout at 8 MiB; that cap must
  **not** be reused for the session runner, which can legitimately emit far
  more over a long-lived session.)
- **Discard an unterminated final line.** A partial line means the process
  died mid-write (the hard shutdown deadline won, or a crash) — never parse
  it, and resolve any outstanding command from process exit instead (a
  `send` in flight becomes `TURN_END cancelled_locally remote_state:unknown`
  in the client's own bookkeeping; everything else outstanding is treated as
  failed).
- **On close with a running turn, `cancel` then `exit`** — never just kill
  the process. Send `cancel` for the in-flight `op_id`, wait for that turn's
  `TURN_END`, then send `exit` (or let EOF do it). An idle session can just
  detach.
- **Start a fresh session on `uncertain`.** Offer "start a new conversation"
  rather than trying to keep using a session the client cannot prove has
  stopped running.

## Golden transcripts

`tests/fixtures/chat_jsonl/*.jsonl` are complete, real recorded stdout
transcripts (generated by real `--jsonl` subprocesses against a scriptable
local fake server, never hand-written) that a client-side parser test
should accept:

| file | Scenario |
|---|---|
| `success.jsonl` | one clean turn, `outcome=finished`, then `exit` |
| `cancel_ack_first.jsonl` | `cancel` during a running turn where the `OP_RESULT` ack arrives before the turn's `TURN_END` |
| `cancel_turn_end_first.jsonl` | the other legal ordering: `TURN_END` arrives before the cancel's `OP_RESULT` |
| `transport_uncertain.jsonl` | a transport failure right after headers (`TURN_END transport_error admitted unknown`), which marks the session uncertain; the next `send` is refused with `session_uncertain` |
| `rejected_409.jsonl` | a `409`-rejected `send` (not uncertain, not cancellable — `stale_target`), then a normal second turn |
| `fatal_version_floor.jsonl` | the server's version-floor headers on a second `send` produce `FATAL code=version_floor`, `exit_code=2` |
| `death_without_exit.jsonl` | the process is killed (`kill -9`) mid-turn: the transcript ends after an `EVENT`, no `CLI_EXIT` is ever written — the case client obligation #2 above exists for |

Both cancel files share the same scenario and differ only in which of the
fake server's held responses (the `/cancel` reply vs. the turn's own
stream) is released first — proving both legal orderings the spec allows.
