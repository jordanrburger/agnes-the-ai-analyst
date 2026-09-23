# CLI chat: machine-readable session protocol (`--jsonl`)

**Date:** 2026-09-14 (revision 3, after two rounds of external design review)

**Status:** design, approved in conversation; revisions 2 and 3 incorporate
the GPT-6 Astra review (round 1: 15 findings, round 2: 11 findings, every
code claim verified against the repo before acceptance, see "Review log")

**Closes:** #1345 (CLI: expose a machine-readable multi-turn session lifecycle)

**Consumers:** the macOS desktop client (`clients/macos/`), any future
CLI-backed client (editor plugins, automation) that wants a real
multi-turn agent session without parsing terminal prose or calling REST
directly.

## Summary

`agnes chat` gains a `--jsonl` mode: one long-lived CLI process owns one
server session, reads JSON commands from stdin (one per line), and writes
JSON records to stdout (one per line, flushed immediately). A
`--session <id>` flag resumes an existing session, and a new
`agnes chat sessions` subcommand lists the caller's conversations the same
way the web history rail does.

Nothing changes on the server. Every call the new mode makes already
exists and already accepts the PAT `agnes login` mints:

| CLI action | Server route | Exists today |
|---|---|---|
| new session | `POST /api/v1/agents/{slug}/sessions` | yes |
| resume, history | `GET /api/v1/sessions/{id}` | yes |
| send turn | `POST /api/v1/sessions/{id}/messages` (SSE) | yes |
| cancel | `POST /api/v1/sessions/{id}/cancel` | yes |
| delete | `DELETE /api/v1/sessions/{id}` | yes |
| upload | `POST /api/chat/uploads` | yes |
| list sessions | `GET /api/chat/sessions` | yes |

Because the server does not change, the protocol must be honest about
what those routes do NOT guarantee (verified in `app/api/agent_sessions.py`
and `app/chat/manager.py`):

- The per-session turn lease is released in the SSE generator's `finally`,
  i.e. on client disconnect too, and its 600 s TTL is not renewed by the
  route. A later `POST /messages` after a disconnect is admitted and the
  manager replays the still-running turn's buffer before the new prompt is
  submitted. There is no server-side "turn still running" rejection a
  client can rely on after a transport failure.
- The SSE generator closes on the first `RUN_ERROR`. The runner's
  idle-watchdog partial save (`RUN_ERROR`, then `TEXT_MESSAGE_END`, then
  `RUN_FINISHED` on the bus) reaches this route only as the `RUN_ERROR`;
  the trailing text is persisted server-side and visible only via
  `GET /sessions/{id}`.
- `RUN_ERROR code=idle_timeout` means the SSE *reader* waited 300 s for a
  frame. It does not cancel the runner; the run may still be executing.
- `POST /cancel` addresses the session, not a turn. Before the sandbox
  handle exists it is a no-op; with a live handle it writes a cancel
  control frame and synthesizes a `cancelled` frame **without waiting for
  the runner to stop**. `RUN_ERROR code=cancelled` on the wire therefore
  proves the request was delivered, not that execution ended.
- `require_session_principal` answers the same `404 session_not_found` for
  a missing session, a session with no agent, a deleted agent, and a
  non-owner. The CLI cannot tell these apart.

Consequence for the whole design: **this mode cannot prove that a
session has no running execution.** It can only track what *this
process* did and fail closed when it does not know. The only fully safe
recovery from an uncertain state is a fresh session (`exit`, then a new
`agnes chat <slug> --jsonl`), which every client must support.

### Why a long-lived process, not `session create|send|…` subcommands

Issue #1345 proposed one process per operation. Measured on
a production instance (2026-09-14, three turns, prompt "reply pong"):

| Path | Session start | First turn | Warm turns |
|---|---|---|---|
| direct API, SSE | 0.25 s | first token 6.5 s, total 7.7 s | first token 1.8 to 2.5 s, total 3.0 to 3.4 s |
| CLI REPL, one process | 0.52 s | first token 8.0 s, total 9.1 s | first token 1.8 to 2.3 s, total 2.9 to 3.4 s |
| CLI `--once --json` per turn | every turn | 7.7 s | 8.5 to 10 s, nothing visible until the end |

The Python start-up cost (about 0.3 s) is paid once per process. A
process per turn would pay it on every message and make cancel a
cross-process problem. One process per session matches the desktop's
existing process runner, which only has to change from "spawn and wait"
to "spawn and read lines".

## Command surface

```text
agnes chat <slug> --jsonl [--protocol 1]        new session with agent <slug>, machine mode
agnes chat --agent <slug> --jsonl               same, unambiguous when <slug> collides with a subcommand
agnes chat --session <id> --jsonl               resume an existing session, machine mode
agnes chat --session <id>                       resume in the human REPL
agnes chat sessions [--limit N] [--json]        list my conversations (GET /api/chat/sessions)
```

Rules:

- `--jsonl` is mutually exclusive with `--once` and `--json` (exit 2,
  `Error: --jsonl cannot be combined with --once or --json.`). The existing
  `--once --json` output is byte-for-byte unchanged.
- `--session <id>` is mutually exclusive with a positional slug and with
  `--agent` (exit 2). On resume the agent comes from the server.
- `--protocol N` (only with `--jsonl`) states the protocol major the
  client expects. A mismatch is refused **before any network call**:
  `HELLO`, then `FATAL code=protocol_unsupported`, `CLI_EXIT`, exit 2.
  Without the flag the CLI speaks its current major and the client
  decides after `HELLO`; by then a session may already have been created,
  so clients that care pass the flag.
- Dispatcher change: `_ChatGroup.parse_args` today forwards only a
  positional slug or a leading `--agent`; a leading `--session` (or
  `--session=`) must be forwarded to `_repl` the same way, and `_repl`'s
  `slug` argument becomes optional (validated: exactly one of slug /
  `--agent` / `--session`). Option order after the first token is Typer's.
- `sessions` is a subcommand name like `skills` and `upload`; an agent
  whose slug is `sessions` is addressed with `--agent sessions`.
- `sessions`: `GET /api/chat/sessions` takes no parameters and returns
  pinned-first, then recency. `--limit N` is client-side slicing in server
  order (documented in help; it does not reduce the response). Human
  columns: `id`, `agent_id`, `title`, `last message`, `messages`,
  `surface`; trailer `source: server`; empty list hints
  `agnes chat <slug>`. `--json` prints the server rows verbatim as a bare
  array (same convention as `agnes agent list --json`). Rows with
  `agent_id: null` are web conversations that cannot be resumed through
  `/api/v1` (see "Resume" below).
- Human REPL with `--session`: the REPL's `/exit` and EOF today delete the
  session. A resumed session is never deleted by the REPL; cleanup
  policy becomes a parameter of `_run_interactive` (`owned: bool`).

## Protocol

### Framing

Both directions: UTF-8, one JSON **object** per line, `\n` terminated,
`ensure_ascii=False`, no ANSI. stdout is flushed after every record.

Limits (published in `HELLO.limits`):

| limit | value | behavior when exceeded |
|---|---|---|
| `stdin_line_bytes` | 1 MiB | `bad_request reason=line_too_long`; the rest of the line is discarded |
| `history_messages` | 200 | most recent kept, `history_truncated: true` |
| `message_content_bytes` | 256 KiB | per history message, `content` cut, `content_truncated: true` on that message |
| `event_payload_bytes` | 4 MiB | a single SSE payload above this is not emitted; it is replaced by `EVENT{event:{type:"<original type>", truncated:true, bytes:N}}` and counted in `TURN_END.dropped_records` |

stdout records are never split. Clients must parse stdout continuously as
a stream and must not apply a lifetime byte cap to it (the desktop's
current 8 MiB cap is for one-shot runs and must not be reused for the
session runner). An unterminated final line (process died mid-write) is
discarded, never parsed; outstanding commands are resolved from process
exit (see Shutdown). stderr carries only the existing malformed-SSE
warning and Python tracebacks on a crash; a client drains it
independently with bounded retention.

### Correlation

Every stdin command carries a required, non-empty, process-unique string
`op_id`. An `op_id` is consumed the moment a line carrying it is accepted
as a command (valid or not, as long as the line parsed as an object with
an `op_id`); a later line reusing it is rejected with an **uncorrelated**
record `CLI_ERROR{op_id:null, code:"bad_request", reason:"duplicate_op_id",
rejected_op_id:"…"}` so the original command's correlation slot is never
touched. Every stdout record produced for a command carries that
command's `op_id`. Records not caused by a command (`HELLO`, `SESSION`,
`CLI_EXIT`, `FATAL`, uncorrelated validation errors) carry `op_id: null`.
`op_id` gives correlation only; it is not an idempotency key (the server
has none) and never triggers a retry. Responses to different commands may
arrive in any order; only records of one `send` are ordered among
themselves.

### Startup

1. `{"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1","capabilities":["send","cancel","upload","history","delete","exit"],"limits":{…}}`
   is always the first line, written before any network call. Additive
   fields and unknown record types must be tolerated by clients; a new
   major is only cut for a breaking change.
2. Then exactly one of:
   - `{"type":"SESSION","op_id":null,"session_id":"…","agent_id":"…","agent_slug":"…"|null,"state":"active"|"archived","resumed":false|true,"messages":[…],"history_truncated":false}`
     `messages` come from `GET /sessions/{id}` (also on a new session, so
     the record has one shape); items are `{id, role, content, tool_calls,
     created_at, content_truncated?}`. `agent_slug` is known on a new
     session and null on resume (the route returns `agent_id` only;
     clients map it through `agnes agent list --json`, which they already
     call for the picker).
   - `{"type":"FATAL","op_id":null,"code":"startup_failed"|"protocol_unsupported","message":"…","status":404,"body":{…},"session_id":"…"|null}`
     followed by `CLI_EXIT reason=fatal`. `session_id` is set when the
     POST created a session but the following GET failed, so the client
     can resume it later instead of leaking it.
3. Commands may be sent from the moment `HELLO` is read. Until `SESSION`
   is out they are queued, and an over-eager client is **backpressured,
   never rejected**: the CLI's reader hand-off queue is bounded (64), and
   once it is full the reader simply stops reading, so the writer blocks
   on the OS pipe exactly as it would on any other slow consumer. There is
   no `startup_queue_full` rejection — an earlier draft of this spec
   promised one; it was dropped because backpressure is what a pipe
   already gives us and a rejection would add an error case in the one
   window where a client has nowhere to put the command back. `exit`, EOF
   and signals during startup abort it (the created session, if any, is
   reported in `CLI_EXIT.session_id`). Clients should wait for `SESSION`
   before ordinary work; early submission exists only so a client need not
   special-case the startup window.

Dispatch order: commands are *dispatched* in input order, except that
`cancel` and `exit` are handled by the coordinator ahead of anything
queued. Responses are correlated by `op_id` and may complete out of
order.

### stdin commands

| `op` | Fields | Effect |
|---|---|---|
| `send` | `input` (non-empty str) | one turn: `POST /sessions/{id}/messages`, streamed |
| `cancel` | `target_op_id` (str, the `send` to cancel) | see "Cancel" |
| `upload` | `path` (str), `kind` (`data`/`image`/`document`, default `data`), `as_table` (str, optional) | `POST /api/chat/uploads` |
| `history` | none | `GET /sessions/{id}` |
| `delete` | none | exclusive: refuse further sends, `DELETE /sessions/{id}`, then shutdown |
| `exit` | none | shutdown, **session kept** |

Validation precedence for a stdin line: line length, UTF-8, JSON object,
`op_id` present (string, non-empty), `op_id` unique, `op` known, fields
present with the right type and non-empty, unknown fields ignored. The
first failure wins; its `bad_request` record carries `reason` from the
closed list `line_too_long`, `invalid_utf8`, `not_json_object`,
`missing_op_id`, `duplicate_op_id`, `unknown_op`, `missing_field`,
`invalid_field`, `op_id_too_long`, `queue_full`, `closing`. `op_id` is
capped at `op_id_bytes` (128, published in `HELLO.limits`) and the
duplicate check remembers a window of the last 4096 accepted ids, so
neither the size nor the number of retained ids is client-controlled
without limit. Eviction is shared with the coordinator's own per-op state
(`consumed`/`finished_ops`), so a recycled id past the window is a fresh
op end to end; an id still referenced by live state is not evicted. Lines failing before
`op_id` is known produce an uncorrelated error (`op_id: null`). Rejected
commands have exactly one `CLI_ERROR` and no lifecycle.

### stdout records

| type | Fields beyond `op_id` | When |
|---|---|---|
| `HELLO` | see Startup | first line |
| `SESSION` | see Startup | second line on success |
| `EVENT` | `sse_id` (str or null), `event` (the server's AG-UI object, verbatim) | one per SSE record of an admitted `send` |
| `TURN_END` | `outcome`, `request_state`, `remote_state`, `stream_complete`, `dropped_records`, `error` (object or null) | exactly once per admitted `send`, always its last record |
| `OP_RESULT` | `op`, `ok: true`, `result` (object) | `cancel`, `upload`, `history` success; `delete` success |
| `CLI_ERROR` | `op`, `code`, `message`, `reason`?, `status`?, `body`?, `rejected_op_id`? | one per failed command (never for an admitted `send`; those end in `TURN_END`) |
| `FATAL` | `code`, `message`, `status`?, `body`?, `session_id`? | a process-fatal condition; always followed by `CLI_EXIT` |
| `CLI_EXIT` | `reason`, `exit_code`, `session_id` | the last record whenever stdout is writable |

`EVENT.event` is the server's object unchanged (`app/api/agent_sse.py`
vocabulary: `RUN_STARTED`, `TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END`,
`TOOL_CALL_START`, `TOOL_CALL_END`, `RUN_FINISHED`, `RUN_ERROR`). Nesting
keeps the server payload separate from CLI metadata, so a future server
field named `id` cannot collide with the SSE id. `sse_id` is the record's
own `id:` line, reset per record: a record without one (the server's
synthetic `idle_timeout` error, historical frames) gets `null`, never the
previous record's value. `api_post_sse` gains `with_ids=False` for this;
the default path is unchanged. SSE payloads that are not a JSON object
with a string `type` are counted as malformed and skipped.

`OP_RESULT.result` schemas:

- `history`: `{state, agent_id, messages:[…], history_truncated}` (same
  item shape and caps as `SESSION`).
- `upload`: the server's JSON body verbatim.
- `cancel`: `{request_sent: bool, applied: bool|null}` (`applied` is null
  when the CLI cannot tell; see Cancel).
- `delete`: `{confirmed: bool}`.

`TURN_END`:

| `outcome` | `request_state` | `remote_state` | Meaning |
|---|---|---|---|
| `finished` | `admitted` | `stopped` | `RUN_FINISHED` seen |
| `run_error` | `admitted` | `unknown` | `RUN_ERROR` seen; the stream closes on it. Includes `code=cancelled` (delivery of the cancel, not proof of stopping) and `code=idle_timeout`. A trailing partial answer, if any, is only in `history` |
| `http_error` | `rejected` | `not_started` | the POST answered 4xx other than 409: the server refused before admission (`error.status`, `error.body`) |
| `http_error` | `rejected` | `not_started` | 409 `turn_in_flight`: refused because *another* execution holds the session. This send never ran; the session is **not** marked uncertain on its account, and it is not a cancel target |
| `http_error` | `unknown` | `unknown` | 5xx or any response the CLI cannot classify (a 504 from a proxy may have forwarded the request) |
| `transport_error` | `unknown` | `unknown` | httpx failure before the response headers: the request may or may not have been delivered |
| `transport_error` | `admitted` | `unknown` | httpx failure after the stream started |
| `truncated` | `admitted` | `unknown` | the stream closed without a terminal event |
| `cancelled_locally` | `admitted` or `unknown` | `unknown` | shutdown began while this send was in flight |

`stream_complete` is `false` when any SSE record was skipped as malformed
or replaced for size (`dropped_records` > 0); the client must then treat
the answer as possibly incomplete even on `outcome=finished`.

`TURN_END` means "the CLI has finished handling this send". `remote_state:
stopped` is asserted only on `RUN_FINISHED`. Everything else is
`unknown` or `not_started`. When a `TURN_END` carries
`request_state != rejected` and `remote_state == unknown`, the session
enters `uncertain` with that send's `op_id` as the uncertain turn.

While `uncertain`:

- `send` is refused with `CLI_ERROR code=session_uncertain
  uncertain_op_id=…`.
- `history` **does not** clear it: a snapshot of persisted messages
  proves nothing about execution.
- `cancel` targeting the uncertain `op_id` calls `/cancel`, then clears
  the flag. This is a **best-effort policy, not admission protection**:
  `/cancel` is a no-op before the sandbox handle exists and does not wait
  for the runner to stop, so a run may still execute afterwards. The
  `OP_RESULT` says `applied: null` in that case and the client should
  tell the user that the previous request may still be running on the
  server.
- The strictly safe recovery is a fresh session. Clients must offer it
  (the desktop: "start a new conversation" on the uncertain banner).

`CLI_ERROR.code` (closed): `bad_request`, `turn_in_flight`,
`session_uncertain`, `session_archived`, `session_deleting`,
`stale_target`, `cancel_pending`, `upload_failed`, `http_error`,
`transport_error`. `status`/`body` accompany `http_error` and any code
that wraps a server response. Non-JSON error bodies are passed as
`{"text": "<first 4 KiB>"}`.

`FATAL.code` (closed): `startup_failed`, `protocol_unsupported`,
`version_floor` (the client's `_check_version_headers` hard stop, exit 2
preserved), `redirect_hard_stop` (`RedirectHardStop`, exit 2 preserved),
`broken_pipe`, `internal` (any other unexpected exception in a worker,
traceback to stderr).

`CLI_EXIT.reason` (closed): `exit`, `eof`, `deleted`, `sigint`,
`sigterm`, `fatal`. Exit codes: 0 for `exit`/`eof`/`deleted` (1 for a `deleted` whose DELETE was not confirmed), 130
`sigint`, 143 `sigterm`; `fatal` uses 1 (`startup_failed`,
`broken_pipe`, `internal`) or 2 (`protocol_unsupported`, `version_floor`,
`redirect_hard_stop`).

### Turn lifecycle and local state machine

One `threading.Lock` (the *state lock*) guards the whole local state:
`phase` (`starting_up`, `idle`, `turn:starting`, `turn:running`,
`deleting`, `closing`), the current turn generation and `op_id`, the
`uncertain` marker, the pending-cancel slot, and the set of outstanding
commands. **Every** admission decision and **every** terminal record
(`TURN_END`, `OP_RESULT`, `CLI_ERROR` for a queued command, `CLI_EXIT`)
is produced under that lock, which is also the stdout lock: the write of
a terminal record and the state transition it implies are one critical
section. Ordinary `EVENT` writes take the lock per record too (they are
small; the 4 MiB cap bounds the hold time). Nobody performs network or
file I/O under the lock.

- A `send` in `idle`, with no `uncertain` marker and no pending cancel, is
  admitted: phase → `turn:starting`, generation += 1, the worker thread
  starts the POST. Otherwise it is refused with `turn_in_flight`
  (`turn:*`), `session_uncertain`, `cancel_pending`, `session_archived`
  (`SESSION.state == archived`, v1 policy: archived is read-only through
  this mode), or `session_deleting`.
- `turn:starting` → `turn:running` when the SSE response headers arrive
  (`post_session_message` awaits prompt delivery before returning the
  streaming response, so headers are the earliest proof of admission).
- Normal completion: the worker hands its outcome to the coordinator,
  which under the state lock sets phase `idle`, updates `uncertain`,
  resolves any pending cancel for this generation, and writes `TURN_END`.
  A `send` read the instant after `TURN_END` is therefore admitted, and
  no record of a later turn can precede an earlier turn's `TURN_END`.

### Cancel

`cancel` requires `target_op_id`. Resolution, under the state lock:

- target is the current turn, generation G:
  - in `turn:running`: reserve the pending-cancel slot for G (a second
    `cancel` for G gets `cancel_pending`), dispatch `POST /cancel` on the
    **control worker** (a dedicated thread, never the pool, never the
    coordinator) with a 10 s deadline, then `OP_RESULT{request_sent:true,
    applied:null}` or `CLI_ERROR transport_error`. The turn's stream is
    expected to end with `RUN_ERROR code=cancelled`. Ordering between the
    `OP_RESULT` and the final `EVENT`/`TURN_END` is not guaranteed.
  - in `turn:starting`: the slot is reserved and the cancel is *latched*;
    the control worker dispatches it as soon as the turn reaches
    `turn:running`. If the turn ends before that (transport failure,
    4xx/5xx, truncation, shutdown, fatal), the latch is resolved exactly
    once on that terminal path with `OP_RESULT{request_sent:false,
    applied:null}` (rejected send: `applied:false`, since nothing was
    admitted).
  - **admission gate:** while a pending cancel for G is unresolved, a new
    `send` is refused with `cancel_pending`. The control worker
    re-validates under the lock that G is still the current or uncertain
    generation before dispatching; if not, it resolves the cancel as
    `stale_target` without a server call. This closes the window in which
    a delayed cancel for G could reach the server after G finished and
    hit the next turn.
- target is the uncertain turn (see above): dispatch `/cancel`, clear
  `uncertain`, `OP_RESULT{request_sent:true, applied:null}`.
- target was rejected (`request_state: rejected`, including 409), or
  finished with `remote_state: stopped`, or is unknown: `CLI_ERROR
  code=stale_target`, no server call. A 409-rejected send is never a
  cancel target precisely because `/cancel` is session-wide and would
  stop the other client's run.

`/cancel` isolates nothing server-side: `target_op_id` validates *local
intent*, and the server call still addresses the whole session. There is
no session-wide "cancel whatever is running" op in v1.

### Non-turn commands and the control channel

The stdin reader thread never performs network or file I/O. `upload` and
`history` run on a pool of 2 workers with a bounded queue (8; beyond that
`bad_request reason=queue_full`). Deadlines are measured from dispatch,
not from enqueue: upload 10 min, history 60 s. A deadline expiry yields
`CLI_ERROR transport_error reason=deadline`, and the record says
`side_effects: "possible"`; the worker thread is not killed (Python
cannot), its late result is discarded under the `closing`/consumed check,
and the pool slot is released only when the thread returns (so the pool
can be temporarily exhausted; further commands wait in the queue). At
most one `upload` runs at a time. A client that references an upload in
a prompt must wait for its `OP_RESULT` first.

`delete` is exclusive: under the state lock phase → `deleting` (a running
turn gets `TURN_END cancelled_locally` first; further `send`s get
`session_deleting`), then `DELETE /sessions/{id}` on the control worker
with a 60 s deadline. Success → `OP_RESULT{confirmed:true}`, `CLI_EXIT
reason=deleted`. Failure or deadline → `OP_RESULT{confirmed:false}` with
`error` and **still** `CLI_EXIT reason=deleted exit_code=1`: an ambiguous
delete never returns the process to normal operation; the client resumes
by `sessions` + `--session` if the row is still there.

### Shutdown

One coordinator owns shutdown; triggers are `exit`, `delete`, stdin EOF,
SIGINT, SIGTERM, EPIPE on stdout, and any `FATAL`. Signal handlers only
set the trigger; they never write records or take locks.

0. **Hard deadline first.** On the trigger, before touching any lock, a
   daemon `threading.Timer(2.0, os._exit, [exit_code])` is armed. It
   fires regardless of a writer blocked on an undrained stdout pipe or a
   coordinator waiting for the state lock. Final records are therefore
   best-effort under backpressure.
1. Under the state lock: phase → `closing`; ordinary producer writes are
   disabled (the `EVENT` path checks the phase under the lock and drops);
   the coordinator **claims terminal-record ownership** of every
   outstanding command: the in-flight turn (`turn:starting` →
   `TURN_END cancelled_locally request_state=unknown`; `turn:running` →
   `request_state=admitted`), a latched or dispatched cancel
   (`OP_RESULT{request_sent:<what is known>, applied:null}`), queued or
   running pool work (`CLI_ERROR transport_error reason=closing
   side_effects:"possible"`), and writes them in that order. A worker
   that later finishes finds its command consumed and writes nothing.
2. Stdin is no longer read; a line already parsed after step 1 gets
   `bad_request reason=closing`.
3. `FATAL`, when the trigger was one, is written before the records of
   step 1 (it explains them).
4. `CLI_EXIT{reason, exit_code, session_id}` is written, stdout and
   stderr are flushed, and the process exits via `os._exit(exit_code)`.
   The worker thread is a daemon and is never joined; its generator is
   never closed from another thread (a generator cannot be closed while
   executing, and its read may be blocked up to 320 s). `os._exit` skips
   `atexit` and `finally` blocks; nothing in this process needs them
   (httpx connections are closed by the OS, there is no log file). A
   partial final line is possible when the hard deadline wins; clients
   discard it.

On EPIPE nothing further is written to stdout; `CLI_EXIT` is skipped and
the process exits 1. A crash, SIGKILL or EPIPE therefore cannot guarantee
a final record: a client must treat process exit without `CLI_EXIT` as
`TURN_END cancelled_locally remote_state=unknown` for any turn it had in
flight, and as failed for every other outstanding command.

`exit`/EOF/signals keep the session and do NOT cancel a running turn (a
REPL disconnect does the same today). A client that wants the run stopped
sends `cancel` with the turn's `op_id`, waits for that turn's `TURN_END`,
then `exit`. This is the intended desktop behavior on window close for a
session with a running turn; an idle session just detaches.

### Resume

`--session <id>`: `GET /sessions/{id}`. On 404 the `FATAL` message is
generic ("session unavailable: it does not exist, is not yours, has no
agent, or its agent was deleted"); the CLI does not guess which. Web
conversations without an agent are identifiable only from the `sessions`
listing (`agent_id: null`) and are not resumable through this mode. On a
200 with `state: archived` the `SESSION` record says so and `send` is
refused with `session_archived`.

Resume attaches no lease and detects no other client: if another client
is mid-turn on the same session, the first `send` gets a server 409
(`TURN_END http_error rejected`, not uncertain) or, after that client
disconnected, is admitted and the replayed buffer of the other turn
arrives as `EVENT`s under this `send`'s `op_id`. The CLI cannot
distinguish replayed from fresh events (the server does not mark them).
This is a documented limitation of the current route.

## Code changes

- `cli/commands/chat.py`
  - `_ChatGroup.parse_args`: forward leading `--session`/`--session=`;
    `_repl`: optional slug, `--session`, `--jsonl`, `--protocol`,
    exclusivity checks; `_run_interactive(session_id, label, *, owned)`.
  - Extract `_iter_turn_events(session_id, text, *, with_ids) ->
    Iterator[dict]` from `_send_turn`: yields wire events and raises the
    same `ApiSseError`/`AgnesTransportError`; the caller decides
    truncation from the absence of a terminal event. `_send_turn` renders
    over it; the JSONL worker serializes over it. `_send_turn`'s existing
    "drain after `RUN_ERROR`" loop stays as-is for the human path.
  - `_open_session(slug)` / `_resume_session(session_id)` helpers with the
    404 hint, shared by REPL and JSONL.
  - `sessions` subcommand.
- `cli/commands/chat_jsonl.py` (new): `Coordinator` (state machine, the
  single state/stdout lock, shutdown with the hard timer), `StdinReader`
  thread, `TurnWorker` thread, `ControlWorker` thread (cancel, delete),
  the 2-worker pool (upload, history), record builders, validation. Every
  thread body is wrapped in `except BaseException` that reports to the
  coordinator (`SystemExit` from the version floor and `RedirectHardStop`
  become `FATAL`). The worker signals `turn:running` to the coordinator
  when the SSE response headers arrive; `api_post_sse` exposes that
  moment via an optional `on_headers` callback (default none).
- `cli/client.py`: `api_post_sse(path, json, *, with_ids=False,
  on_headers=None)`; with ids on, each yielded dict is
  `{"id": <str|None>, "event": <payload>}`.
- `changelog.d/cli-chat-jsonl.md`.
- `clients/macos/README.md`: replace the #1345 gap paragraph with the
  contract summary and the desktop obligations (stream-parse stdout, no
  lifetime cap, `cancel` then `exit` on close with a running turn, fresh
  session on `uncertain`, discard an unterminated last line).
- CLI docs page for `agnes chat`: the tables above.

## Testing

Two layers.

**Unit** (`tests/test_cli_chat.py` style, patched `api_*`, canned events)
for pure logic: dispatcher forwarding, flag exclusivity (exit 2 texts),
`_iter_turn_events` extraction (every existing `_send_turn` test passes
unchanged), `api_post_sse(with_ids=True, on_headers=…)` shape with the
default unchanged, stdin validation precedence (each `reason` once,
duplicate `op_id` uncorrelated with `rejected_op_id`), `sessions --json`
bare array / human trailer / empty hint / client-side `--limit`,
`TURN_END` classification table (409 → rejected, other 4xx → not_started,
5xx → unknown, transport before/after headers, truncation, malformed and
oversized payloads → `stream_complete:false`).

**Subprocess** (`tests/test_cli_chat_jsonl.py`): `python -m cli.main chat
… --jsonl` as a real child over pipes, `AGNES_SERVER` pointing at a
**real local HTTP server** started in the test (a `ThreadingHTTPServer`
with hand-written handlers for the seven routes; `httpx.MockTransport`
cannot reach a subprocess), `AGNES_TOKEN=test`, `AGNES_CONFIG_DIR` to a
temp dir. The fake server is scriptable per test and uses
`threading.Event` barriers (never sleeps) to hold a stream open, delay a
response, or keep "running" after an event. Assertions read stdout line
by line with a per-line deadline; a hung child fails the test, never the
suite.

- Startup: `HELLO` first (before the server sees any request), then
  `SESSION` (new: `resumed=false`, DELETE never called; resume: history,
  `resumed=true`, caps and `content_truncated`); `--protocol 2` → `FATAL
  protocol_unsupported` with zero server requests; `exit` during a slow
  session POST aborts and reports `session_id` in `CLI_EXIT`.
- Turn: `EVENT`s with `sse_id`, one `TURN_END finished`; a `send` written
  the instant `TURN_END` is read is admitted; no record of turn 2 precedes
  turn 1's `TURN_END`; 20 MiB across turns is read completely.
- Cancel: latched before headers (dispatched after headers, `/cancel`
  seen by the server), during streaming (`OP_RESULT` and `TURN_END
  run_error unknown` in either order), after `RUN_FINISHED`
  (`stale_target`), targeting a 409-rejected send (`stale_target`, server
  sees **no** `/cancel`), second cancel for the same turn
  (`cancel_pending`), `send` while a cancel is pending (`cancel_pending`),
  delayed cancel crossing natural completion (server holds `/cancel`
  until after `RUN_FINISHED`; the next turn is not admitted until the
  cancel resolves, and the server's `/cancel` arrives before the next
  `/messages`), every no-headers latch path (transport error, 4xx, 5xx,
  truncation, shutdown, fatal) resolves the cancel exactly once.
- Uncertain: transport error mid-stream → `TURN_END transport_error
  admitted unknown`; next `send` → `session_uncertain`; `history` does
  **not** clear it; `cancel` of that op clears it (server sees `/cancel`)
  and the fake runner "still running" afterwards is invisible, which the
  test documents by asserting `applied: null`; `RUN_ERROR cancelled` →
  `remote_state unknown`; `idle_timeout` → `unknown`.
- Non-turn: `upload` (success, missing file, invalid kind, 10 min deadline
  shortened via an env override for the test, late completion discarded),
  `history` result schema, a `cancel` issued while an upload is in
  progress is answered before the upload finishes, `delete` (confirmed,
  failed → `confirmed:false` + `CLI_EXIT deleted exit_code=1`, `send`
  during delete → `session_deleting`).
- Shutdown: `exit` mid-turn writes `TURN_END cancelled_locally` then
  `CLI_EXIT` within 2 s while the server holds the stream open; nothing
  after `CLI_EXIT`; EOF; SIGINT (130); SIGTERM (143); parent closes
  stdout mid-turn (EPIPE → exit 1, no hang); parent keeps stdout open
  but stops draining while the server streams 8 MiB of events → the
  child still exits within the hard deadline after SIGTERM; pending
  upload and latched cancel during `FATAL` each get their terminal
  record, in the documented order.
- Worker fatal: version-floor header on the second send → `FATAL
  version_floor`, exit 2; injected unexpected exception → `FATAL
  internal`, exit 1, traceback on stderr.
- Golden transcripts (`tests/fixtures/chat_jsonl/*.jsonl`) shared with the
  desktop's Swift tests: success, cancel (both orderings as two files),
  transport error → uncertain, 409, fatal, process death without
  `CLI_EXIT`. The Swift parser test must accept every file.

Run: `--lane impacted` on the diff, then `--lane fast` before push.

## Out of scope (tracked separately)

- Server-side turn admission that survives disconnect (would replace
  `session_uncertain`); marking replayed events; renewing the lease TTL;
  a `/cancel` that waits for the runner and reports whether it stopped.
- Delivering the watchdog's trailing partial answer through the v1 route
  (needs a non-terminal error event on the server).
- Approvals and agent questions in the stream (`approval_request`,
  `question_request`, `confirmation_required` are dropped by
  `frame_to_agui`; needs new AG-UI events and an approvals route).
- Agent-less web conversations through `/api/v1/sessions/{id}`.
- Restoring an archived session; paging `history`.
- Reconnect to a running turn with replay from `sse_id`.
- `response_format` on `send`.
- A `GET /api/v1/sessions` route: `GET /api/chat/sessions` already returns
  every conversation of the caller and accepts the PAT (verified against
  a production instance).

## Review log (GPT-6 Astra, 2026-09-14)

Round 1 (15 findings, all accepted after verification): 409-after-
disconnect guarantee false (`_event_stream` finally, `_seat_sink` replay);
`RUN_ERROR` closes the route so the watchdog partial cannot arrive (note:
`tests/test_cli_chat.py::EVENTS_ERROR_THEN_PARTIAL` models a wire shape
the v1 route cannot produce, pre-existing, left as-is); no local
completion barrier → `TURN_END`; session-wide cancel races startup →
`target_op_id` + latch; cross-thread generator close and unbounded join →
coordinator + daemon worker + hard exit; uploads block the control
channel → pool; backpressure and the desktop 8 MiB cap → limits table;
`id` ambiguity → nested `EVENT` + required `op_id`; no handshake → `HELLO`;
`sys.exit(2)`/`RedirectHardStop` bypass → `FATAL`; keep-on-exit right,
REPL resume must not delete → `owned`; 404 undiagnosable → generic
message; validation and SSE shape → precedence list; dispatcher and
`--limit`; tests too weak → subprocess tests.

Round 2 (11 findings, all accepted):

| # | Finding | Decision |
|---|---|---|
| 1 | `history` cannot clear uncertainty; `/cancel` does not wait for the runner | `history` never clears; targeted `cancel` clears as a documented best-effort policy with `applied:null`; fresh session is the safe path |
| 2 | non-409 → `not_started` is wrong for 5xx/504 | 4xx except 409 → `not_started`; 409 → `rejected`/`not_started` without uncertainty; 5xx and unclassifiable → `unknown`; `request_state` separated from `remote_state` |
| 3 | targeted cancel can hit another client's run (409 case) or the next local turn | 409-rejected sends are never cancel targets; pending cancel blocks admission (`cancel_pending`); control worker re-validates the generation before dispatch |
| 4 | latch resolution incomplete | latch dispatches on SSE response headers (`on_headers`), resolved exactly once on every terminal path with `request_sent`/`applied` |
| 5 | stdout lock can defeat the 2 s deadline | hard `Timer → os._exit` armed before any lock; undrained-pipe test; final records best-effort |
| 6 | exactly-once under shutdown | coordinator claims terminal-record ownership for every outstanding command under the state lock, which is also the stdout lock and gates all admission |
| 7 | pool deadlines do not stop side effects; delete needs exclusivity | `deleting` phase, ambiguous delete still exits; deadlines from dispatch, `side_effects:"possible"`, late results discarded; cancel on a dedicated control worker |
| 8 | duplicate `op_id` clobbers the original's slot; schema gaps | uncorrelated error with `rejected_op_id`; `HELLO.op_id:null`; `reason=closing` added; `CLI_EXIT.reason` vocabulary with `sigint`/`sigterm` |
| 9 | startup ordering and version rejection | dispatch-order wording; bounded startup queue; `exit`/signals abort startup; `--protocol N` refuses before network |
| 10 | history and record byte limits; malformed-stream ambiguity | `message_content_bytes`, `event_payload_bytes`; `history` result schema; `before` paging removed; `stream_complete` + `dropped_records`; Swift discards an unterminated line |
| 11 | tests encode the errors; MockTransport cannot reach a subprocess | adversarial barriers (runner continues after history / cancel / cancelled; delayed cancel; delayed delete; undrained pipe); real local HTTP server; failure transcripts and both orderings in the goldens |

Final whole-branch review fix wave (2026-09-14): startup queue: early
commands are backpressured (bounded reader hand-off queue plus the OS
pipe), never rejected; `startup_queue_full` is removed from the
`bad_request` vocabulary rather than reserved, so the spec, the protocol
reference (`docs/cli-chat-jsonl.md`) and the implementation state one
contract.
