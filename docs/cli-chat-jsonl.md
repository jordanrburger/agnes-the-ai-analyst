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
This page is the day-to-day protocol reference. `agnes chat --help` names the
mode with a one-line example.

A script that only needs to send one message does not need this mode: piped
(non-terminal) stdin to `agnes chat <slug>` or `agnes chat --session <id>` is
sent as one message, whatever its line breaks, and the command exits once the
answer has streamed.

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
agnes chat <slug> --jsonl [--protocol N] [--new]   machine mode: the main conversation with agent <slug> where agent
                                                  conversations are on (`SESSION.resumed` is true, `delete` answers
                                                  `409 main_conversation`), else a new session; `--new` always opens a new one
agnes chat --agent <slug> --jsonl               same, unambiguous when <slug> collides with a subcommand
agnes chat --session <id> --jsonl               resume an existing session, machine mode
agnes chat --session <id>                       resume in the human REPL
agnes chat sessions [--limit N] [--cursor T] [--json]   list my conversations (GET /api/chat/sessions)
```

- The human REPL (`agnes chat <slug>` with no `--jsonl`/`--once`) reads
  stdin through a single shared line queue, so a pending approval/question
  card can take a line without racing the ordinary prompt for it (Decision
  12). The queue's one reader thread still reads the real terminal through
  `input()`, so GNU readline line-editing (history, arrow-key recall,
  Ctrl-A/E/W) is unchanged — only the prompt text itself ("> ", or a card's
  own rendered text) is printed by whichever side is about to take a line,
  rather than by `input()`. Not a `--jsonl`-mode concern either way, since
  machine mode never used `input()`. GNU readline holds the tty for as long
  as the reader thread is inside it, which is effectively the whole session
  — typing while the agent's response is streaming can visibly garble the
  display (readline's own redisplay computes from a cursor position the
  streamed text has since moved), an inherent cost of the single-reader
  design rather than a bug to chase.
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
- `sessions --limit N` is, for now, a **local cut of the full response**:
  `GET /api/chat/sessions` takes no limit/cursor parameters yet, so every
  row is fetched and the command slices it — and says so (`source: server
  (showing N of M)`, or a `note:` line on stderr with `--json`), because a
  silent partial scope is forbidden. It switches to server-side paging when
  the route gains it, with no change in what the flag means.
- `sessions` is server-only and has no `--scope`: conversations live in the
  server's app-state and are never mirrored locally, so there is no local
  scope to select (see the command-UX playbook's server-only exemption
  list). Output ends with `source: server`.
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

Both directions: UTF-8, one JSON **object** per line, `\n`-terminated
(a client may send `\r\n`; exactly one terminator — `\r\n` or `\n`, never
a bare `\r` and never two — is stripped before parsing and is not counted
against `stdin_line_bytes`, so anything else, including a trailing bare
`\r`, is payload),
`ensure_ascii=False`, no ANSI escapes. stdout is flushed after every record.
Additive fields and unknown record types must be tolerated by clients — a
new protocol major is cut only for a breaking change.

| limit (published in `HELLO.limits`) | value | behavior when exceeded |
|---|---|---|
| `stdin_line_bytes` | 1 MiB | measured on the line's **payload**, excluding its `\n` or `\r\n` terminator; over it: `bad_request reason=line_too_long` and the rest of the line is discarded |
| `op_id_bytes` | 128 | `bad_request reason=op_id_too_long` (uncorrelated, `op_id: null`); the id is not remembered |
| `history_messages` | 200 | most recent kept, `history_truncated: true`; also the largest `limit` a paged `history` accepts |
| `message_content_bytes` | 256 KiB | per history message, `content` cut, `content_truncated: true` on that message |
| `event_payload_bytes` | 4 MiB | a single SSE payload above this is not emitted; replaced by `EVENT{event:{type:"<original type>", truncated:true, bytes:N}}` and counted in `TURN_END.dropped_records` |

Every stdin command carries a required, non-empty, process-unique string
`op_id` of at most `op_id_bytes` UTF-8 bytes. Uniqueness is checked against
a **window of the last 4096 accepted ids**, not the whole session: an id
recycled after more than 4096 later commands is accepted again (it is no
longer a correlation handle anything can be waiting on), which is what
keeps the duplicate memory bounded on both axes. Forgetting is end to end —
when the window drops an id the CLI drops every trace of that op with it,
so the recycled command behaves exactly like a fresh one. An id still
referenced by live state (the running turn, a queued `history`/`upload`,
the uncertain turn, a pending cancel or its target) is never forgotten
while it still means something, and stays a `duplicate_op_id`. Records not caused by a command (`HELLO`, `SESSION`, `CLI_EXIT`,
`FATAL`, uncorrelated validation errors) carry `op_id: null`. `op_id` gives
correlation only — it is not an idempotency key and never triggers a retry.
Responses to different commands may arrive in any order; only records of one
`send` are ordered among themselves.

## Startup

1. `HELLO` (`protocol`, `cli_version`, `capabilities`, `limits`) is always
   the first line, written before any network call `run_jsonl` itself
   makes. `HELLO` precedes every session call in that sense, but the CLI's
   own cached auto-update-check probe (`cli/main.py`'s root callback, once
   per 24h) can still run *before* `agnes chat` even reaches `run_jsonl` —
   it is a separate network call outside this protocol's control. Clients
   that spawn `--jsonl` and expect `HELLO` immediately should set
   `AGNES_NO_UPDATE_CHECK=1` in the child's environment to rule that probe
   out entirely.
2. Then exactly one of:
   - `SESSION` (`session_id`, `agent_id`, `agent_slug`, `state`, `resumed`,
     `messages`, `history_truncated`, and when known `agent_post_seq` and
     `before` — see [History watermark and paging](#history-watermark-and-paging))
     on success.
   - `FATAL code=startup_failed|protocol_unsupported` followed by `CLI_EXIT
     reason=fatal`. `session_id` is set when the POST created a session but
     the following GET failed, so the client can resume it later instead of
     leaking it.
3. Commands may be sent from the moment `HELLO` is read. The CLI reads
   stdin from before the first session call, so early commands buffer and
   are executed in order, exactly as if they had been typed after
   `SESSION`, once the session is up. An over-eager client is
   **backpressured, never rejected**: the reader's hand-off queue is
   bounded (64 lines) and, once it is full, the reader stops reading, so
   the writer blocks on the OS pipe like it would on any slow consumer.
   There is no `startup_queue_full` response — `bad_request.reason` has no
   such value. `exit`, EOF and signals
   during startup abort it: startup is checked for a buffered **valid**
   `exit` — valid by the very same parser the main loop uses, so every
   limit applies (a line with no `op_id`, an `op_id` over `op_id_bytes`,
   or one that is not JSON is not a shutdown trigger; it stays a
   `bad_request` the main loop emits once the session is up, and a
   command's validity never depends on when it arrived) — or EOF around
   each session call, signal first, and an abort emits `CLI_EXIT` (`reason=exit`
   or `eof`, exit code 0) with **no** `SESSION` record — the created
   session, if any, is reported in `CLI_EXIT.session_id` so the client can
   resume or delete it rather than leak it. An abort supersedes anything
   else buffered: commands queued before the `exit` get no records at all.
   Clients should wait for `SESSION` before ordinary work — early
   submission exists only so a client need not special-case the startup
   window.

## stdin commands

| `op` | Fields | Effect |
|---|---|---|
| `send` | `input` (non-empty str), `interactive` (bool, default `false`) | one turn: `POST /sessions/{id}/messages`, streamed |
| `cancel` | `target_op_id` (str, the `send` to cancel) | see [Cancel](#cancel) |
| `upload` | `path` (str), `kind` (`data`\|`image`\|`document`, default `data`), `as_table` (str, optional) | `POST /api/chat/uploads` |
| `history` | `before`? (string), `limit`? (int 1–200) | `GET /sessions/{id}`; with either field, one page read backward — see [History watermark and paging](#history-watermark-and-paging) |
| `approve` | `request_id` (str), `decision` (`allow`\|`allow_session`\|`deny`) | answer a pending approval card: `POST /sessions/{id}/approvals/{request_id}` |
| `answer` | `request_id` (str), exactly one of `answers` (non-empty object) or `dismissed: true` | answer or dismiss a pending question card: `POST /sessions/{id}/questions/{request_id}` |
| `artifacts` | `cursor`? (string), `limit`? (int 1–200) | `GET /sessions/{id}/artifacts` |
| `delete` | none | exclusive: refuse further `send`s, `DELETE /sessions/{id}`, then shutdown |
| `exit` | none | shutdown, **session kept** |

`interactive: true` on a `send` tells the server this client can answer a
card. Without it (the default) an approval or an AskUserQuestion raised
mid-turn is resolved server-side as `unattended` — a deny — exactly as
today, so a client that has not implemented cards is never parked waiting
for a human that does not exist. `HELLO.capabilities` listing
`approve`/`answer`/`artifacts` says the OPS are available in this CLI, not
that the client on the other end draws cards; that claim is `interactive`
on each `send`.

`history` and `upload` each run on a background worker lane rather than the
main loop: two shared daemon threads for `history`, plus `upload`'s own
dedicated single-thread lane — each lane has its own bounded queue (8 deep).
A command that would overflow its lane's queue is refused immediately with
`bad_request reason=queue_full` rather than blocking the stdin reader.
`upload` having exactly one thread is what makes "at most one upload in
flight" hold without a separate semaphore — a second `upload` simply queues
behind the first. At its deadline (see the env-var
table below — every lane's deadline is a wall clock from dispatch) the lane
is freed for the next queued upload and this one is abandoned, which is the
one case where a previous upload's request may still be in flight — its
late result is discarded and writes nothing. A `send` whose prompt depends on a file an `upload` is
still registering as a table must wait for that upload's `OP_RESULT` first:
`send` has no visibility into a still-running upload, so sequencing that
dependency is the client's job.

`approve`, `answer` and `artifacts` do **not** run on the control lane
(`cancel`/`delete`'s unbounded FIFO) and are not pool ops either: they get
their own bounded, single-flight lane (one daemon thread, queue depth
`ANSWER_QUEUE_MAX = 4`) so a burst of them can never delay a `cancel`/
`delete` dispatch, and so a `cancel`/`delete`'s own latency is unaffected by
how many approval/question cards are in flight. Past that depth the op is
refused outright — never queued — with `bad_request reason=busy`, since a
human looking at a card needs a prompt answer, not a silently growing
backlog. `approve`/`answer` use the same deadline as `cancel`
(`CANCEL_DEADLINE_S`, default 10 s): a card the user already answered on
screen must not sit for a minute waiting on a stalled server. `artifacts`
uses the `history`/`upload` pools' deadline (`HISTORY_DEADLINE_S`, default
60 s) and returns the server's envelope verbatim.

An `APPROVAL_RESOLVED`/`QUESTION_RESOLVED` event means the card is retired and
carries the decision that was SUBMITTED for it, never that the runtime applied
it. On the embedded engine it is emitted as soon as the decision is claimed,
before the hand-over to the engine — so a tool line never completes under a
card that still has live buttons. If that hand-over fails, a following
`RUN_ERROR` event carries the same `request_id` with
`card_state: "delivery_failed"`; the card stays retired, and re-answering it is
not possible.

An answer's `OP_RESULT` and the matching `APPROVAL_RESOLVED`/
`QUESTION_RESOLVED` `EVENT` arrive **in either order** and a client must
tolerate both: the `OP_RESULT` is an HTTP response on the answer lane, the
event rides the SSE stream of the turn, and there is no ordering between two
connections. Reconcile by `request_id`; the event is the authoritative
outcome, the `OP_RESULT` only says what the server accepted.

`result.delivered` is **acceptance, not application**: the server took the
decision onto the runner's stdin or the cross-gateway control stream. It is
never proof a runner was still parked on that request. `outcome` is one of
`accepted_local`, `published`, `no_destination`, `failed`; a `failed` means
delivery was not confirmed within the bound — it may already have been
applied; do not re-POST; wait for the matching `APPROVAL_RESOLVED`/
`QUESTION_RESOLVED` event. A `failed` outcome may carry
`reason: "unknown_request"` (the card was already resolved, or the id
belongs to the other card kind), passed through from the server verbatim
when present.

Artifacts are harvested by a detached server-side task AFTER the turn's
`done`, so there is no live "artifacts updated" event. Poll `artifacts`
after `TURN_END` with bounded backoff — 1, 2, 4, 8 s, then stop — and offer
a manual refresh. Two empty polls do not prove the turn produced nothing;
discovery is eventual by design.

The listing is **paged**: `artifacts` takes an optional `cursor` and `limit`
(1–200), both forwarded to the route, and both omitted asks for the server's
own first page at its own default size. When a result has `has_more: true`,
send its `next_cursor` back as `cursor` on the next `artifacts` op to read
the rest — a client that ignores the cursor sees only the first page. A
malformed `cursor`, or a `limit` outside the range, is rejected at parse time
as `bad_request reason=invalid_field`, like every other op's fields.

Validation precedence for a stdin line: line length, UTF-8, JSON object,
`op_id` present (string, non-empty), `op_id` within `op_id_bytes`, `op_id`
unique, `op` known, fields present with the right type and non-empty,
unknown fields ignored. The first failure wins; its `bad_request` record
carries `reason` from the closed list: `line_too_long`, `invalid_utf8`,
`not_json_object`, `missing_op_id`, `op_id_too_long`, `duplicate_op_id`,
`unknown_op`, `missing_field`, `invalid_field`, `queue_full`, `busy`,
`unavailable`, `closing` (`busy` is the answer lane's own overflow reason —
see above — never `queue_full`, which is the `history`/`upload` pools'
reason; `unavailable` is the answer lane not existing at all, distinct from
`busy` so a client does not retry forever against a lane that was never
wired up — normally unreachable outside tests). Lines failing before `op_id`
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
| `SESSION` | `session_id`, `agent_id`, `agent_slug`, `state`, `resumed`, `messages`, `history_truncated`, `agent_post_seq`?, `before`? | second line on success |
| `EVENT` | `sse_id` (str or null), `event` (the server's AG-UI object, verbatim) | one per SSE record of an admitted `send` |
| `TURN_END` | `outcome`, `request_state`, `remote_state`, `stream_complete`, `dropped_records`, `error` (object or null) | exactly once per admitted `send`, always its last record |
| `OP_RESULT` | `op`, `ok: true`, `result` (object) | `cancel`, `upload`, `history`, `approve`, `answer`, `artifacts`, `delete` success |
| `CLI_ERROR` | `op` (nullable — `null` for a rejection caught before `op` is known, e.g. `not_json_object`, `missing_op_id`, or a `duplicate_op_id` whose `op_id` is also `null` with `rejected_op_id` set instead), `code`, `message`, `reason`?, `status`?, `body`?, `rejected_op_id`? | one per failed command (never for an admitted `send` — those end in `TURN_END`) |
| `FATAL` | `code`, `message`, `status`?, `body`?, `session_id`? | a process-fatal condition; always followed by `CLI_EXIT` |
| `CLI_EXIT` | `reason`, `exit_code`, `session_id` | the last record whenever stdout is writable |

`EVENT.event` is the server's AG-UI object unchanged (`RUN_STARTED`,
`TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END`, `TOOL_CALL_START`,
`TOOL_CALL_END`, `CONTEXT_CLEARED`, `RUN_FINISHED`, `RUN_ERROR`).
`CONTEXT_CLEARED` answers a `send` of exactly `/clear` where the instance
turned that on; its `RUN_FINISHED` follows with no answer text. `sse_id` is that record's own
`id:` line, reset per record — a record without one gets `null`, never the
previous record's value.

`OP_RESULT.result` schemas:

- `history`: `{state, agent_id, messages:[…], history_truncated}` (same item
  shape and caps as `SESSION`), plus `agent_post_seq` when the snapshot includes the newest message and the server reports
  it, plus `has_more` (bool) and `before` (string or null) when the op asked
  for a page.
- `upload`: the server's JSON body verbatim.
- `cancel`: `{request_sent: bool, applied: bool|null}` (`applied` is `null`
  when the CLI cannot tell — see Cancel).
- `delete`: `{confirmed: bool}`.
- `approve`/`answer`: `{delivered: bool, outcome: str, reason?: str}` — the
  answer route's `202` body, `reason` present only when the server sent one.
- `artifacts`: `{data: [...], has_more: bool, next_cursor: str|null}` — the
  server's artifact-listing envelope verbatim.

`approve`/`answer`/`artifacts` fail closed on a malformed server body: if the
`202`/`200` response is missing a required field or mistypes one (`delivered`
not a bool, `outcome` not a string, `data` not a list, `has_more` not a bool,
`next_cursor` neither a string nor null), the op ends in
`CLI_ERROR code=http_error reason="malformed_response"` instead of a
defaulted re-projection — a client must never read a fabricated `delivered:
false` or an invented empty `data: []` as if the server had actually said so.

`CLI_ERROR.code` (closed): `bad_request`, `turn_in_flight`,
`session_uncertain`, `session_archived`, `session_deleting`, `stale_target`,
`cancel_pending`, `upload_failed`, `http_error`, `transport_error`.
`status`/`body` accompany `http_error` and any code that wraps a server
response. A `transport_error`'s `reason` distinguishes *why* the op ended:
`deadline` only when the wall-clock deadline expired, `abandoned_backlog`
when the op was refused without being sent, `internal` for an unexpected
exception, `closing` for shutdown — a plain httpx failure
(connection refused, reset, DNS) carries **no** `reason`, so a client can
tell an immediate network failure from an abandoned one. This is one
vocabulary across every lane: `approve`, `answer` and `artifacts` follow it
exactly as `cancel`/`history`/`delete`/`upload` do. Non-JSON error bodies are passed as `{"text": "<first 4 KiB>"}`.
`http_error`'s `reason` is unset for most cases (the status/body already say
enough) except `reason="malformed_response"` above.
`CLI_ERROR code=transport_error reason="internal"` is a narrower case than
the ordinary `transport_error` (`AgnesTransportError`, an httpx failure): it
is a `cancel` whose `POST /cancel` call raised some other unexpected
exception (notably `RedirectHardStop`). The coordinator still resolves that
cancel's pending slot first — so a later `send`/`cancel` is not refused
`cancel_pending` forever — before re-raising, and the process then exits
with `FATAL code=internal` right after; a client sees both records, in that
order. A `delete` whose `DELETE` call raises the same kind of unexpected
exception has no equivalent `CLI_ERROR`: it goes straight to `FATAL
code=internal` on the control worker's own catch-all.

`FATAL.code` (closed): `startup_failed`, `protocol_unsupported`,
`version_floor` (the client's hard version-floor stop), `redirect_hard_stop`,
`broken_pipe`, `internal` (any other unexpected exception in a worker,
traceback to stderr).

## `TURN_END` classification

`stream_complete` is `false` when any SSE record was skipped as malformed or
replaced for size (`dropped_records > 0`) — the client must then treat the
answer as possibly incomplete even on `outcome=finished`. It is also `false`
on every `outcome=cancelled_locally`: shutdown claimed the turn before the
stream reached a terminal event, so by definition the CLI does not have the
whole answer. `dropped_records` is counted as records are dropped, not
summarised at the end, so a `TURN_END` written by shutdown reports the drops
that already happened rather than zero.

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
| `cancelled_locally` | `admitted` or `unknown` | `unknown` | shutdown began while this send was in flight (always `stream_complete: false`) |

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
  `CLI_ERROR transport_error` on failure). This is intentionally lenient: a
  failed HTTP status from `/cancel` itself is not a transport failure, so it
  still counts as "the request was delivered" — `request_sent` stays `true`
  and, if this cancel's target was the session's uncertain turn,
  `uncertain` is still cleared. This is spec-sanctioned, not an oversight:
  the CLI cannot distinguish "the server rejected the cancel" from "the
  server accepted it and it simply had no effect" once the POST itself
  didn't raise. The turn's stream is expected to end with `RUN_ERROR
  code=cancelled`, but **ordering between the `OP_RESULT` and the final
  `EVENT`/`TURN_END` is not guaranteed** — both orderings are legal and
  both appear in the golden transcripts below. Between scheduling and
  actually running on the control worker, the target may also finish first
  (the turn completes, or goes uncertain, before the dispatch gets to run):
  the admission gate re-validates under the lock right before the network
  call and resolves `CLI_ERROR code=stale_target` with **no server call**
  in that case, even though the cancel was a valid target when it was
  submitted.
- Target is the current turn, still **starting** (headers not back yet): the
  cancel is *latched* and dispatched as soon as the turn is admitted. If the
  turn ends first (transport failure, 4xx/5xx, truncation, shutdown, fatal),
  the latch resolves on that terminal path instead, with
  `request_sent:false` and `applied:false` when that terminal path is a
  **rejected** send (the turn never reached the server, so the cancel
  plainly did not apply); `applied:null` for every other terminal path,
  where the CLI genuinely cannot tell either way.
- While a pending cancel is unresolved, a new `send` is refused with
  `cancel_pending`.
- If shutdown resolves a pending cancel, `request_sent` reports whether the
  `POST /cancel` was actually going out — a cancel still queued behind
  another control job (or still latched) resolves with
  `request_sent: false`, so a client is never told the server was asked to
  stop a turn that is in fact still running.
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
best-effort under backpressure. During startup that same deadline writes
`CLI_EXIT` itself before exiting, so a signal sent while a session call is
still in flight (which can outlast the deadline by a lot) is framed rather
than looking like an unhandled process death. `exit`/EOF/signals **keep the session** and
do **not** cancel a running turn (a REPL disconnect does the same today); a
client that wants the run stopped sends `cancel` with the turn's `op_id`,
waits for that turn's `TURN_END`, then `exit`.

On `EPIPE` nothing further is written to stdout; `CLI_EXIT` is skipped and
the process exits 1. A crash, `SIGKILL`, or `EPIPE` therefore cannot
guarantee a final record — see the `death_without_exit` golden below.

Shutdown is idempotent and the first trigger to reach the coordinator's lock
wins: if `delete`'s own confirmation loses that race to some other trigger
(EOF, a signal, a `FATAL`) that already ran shutdown to completion,
`delete`'s `OP_RESULT` may never arrive at all — `CLI_EXIT` from whichever
trigger won is authoritative regardless, and a client must not wait on the
`delete`'s own result to consider the session closed.

### `CLI_EXIT.reason` and exit codes

| `reason` | exit code |
|---|---|
| `exit` | 0 |
| `eof` | 0 |
| `deleted` | 0, or 1 if the `DELETE` was not confirmed |
| `sigint` | 130 |
| `sigterm` | 143 |
| `fatal` | 1 for `FATAL.code` in `startup_failed`, `broken_pipe`, `internal`; 2 for `FATAL.code` in `protocol_unsupported`, `version_floor`, `redirect_hard_stop` |

## History watermark and paging

`agent_post_seq` is the agent-post counter of the conversation or topic as
the server read it before it read the messages, so it never covers a post
that is not in the record. To mark what the user saw as read, send that
value: `agnes chat conversation read <agent> --seq N` for a main
conversation, `agnes chat topic read <topic-id> --seq N` for a topic.
Acknowledging the main conversation never clears a topic. A post can arrive
between the counter and the messages; it then shows in `messages` while the
counter still predates it, and it stays unread until a later snapshot is
acknowledged. The field is present only when the record includes the
newest message of the conversation: the most recent page, or a whole history
the server did not cut. An older page (`history` with `before`) and a history
cut at the server's row limit carry none, because acknowledging the latest
counter there could mark a post the record does not hold. It is also absent
from an older server, and `0` for a session that is not an agent conversation.

A long conversation is read backward one page at a time. A `SESSION` that
opened an agent's main conversation carries its most recent messages and,
when older ones exist, `before`: send it back as `before` on a `history` op
to get the page just older. A `history` op with `before` or `limit` reads
one page of up to `limit` messages (default and maximum 200), oldest first
within the page, and answers `has_more` and the next `before`; `before:
null` means the start of the conversation was reached. Without either field
`history` keeps its original behavior: the whole history, the most recent
200 messages kept, `history_truncated: true` when older ones were cut.
Paging needs the Postgres app-state backend; on the frozen DuckDB backend a
paged `history` ends in `CLI_ERROR code=http_error status=501`. A CLI that
predates paging ignores the two fields and answers the whole history with
no `has_more`, which is how a client can tell.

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
| `AGNES_CHAT_JSONL_CANCEL_DEADLINE_S` | `10.0` | control-worker deadline for `POST /cancel`; also the answer lane's deadline for `approve`/`answer` |
| `AGNES_CHAT_JSONL_DELETE_DEADLINE_S` | `60.0` | control-worker deadline for `DELETE /sessions/{id}` |
| `AGNES_CHAT_JSONL_HISTORY_DEADLINE_S` | `60.0` | pool-worker deadline for `GET /sessions/{id}` |
| `AGNES_CHAT_JSONL_UPLOAD_DEADLINE_S` | `600.0` | upload-lane deadline for `POST /api/chat/uploads` |
| `AGNES_CHAT_JSONL_HARD_EXIT_S` | `2.0` | the shutdown hard-deadline timer |
| `AGNES_CHAT_JSONL_STDIN_POLL_S` | `0.25` | how often the main loop checks for a pending signal while stdin is idle (the stdin reader thread itself blocks in `readline`, not on this poll) |

Every override must be a finite, strictly positive number; anything else
(`nan`, `inf`, `0`, a negative, unparsable text) is ignored and the default
above applies.

Every one of these deadlines is a **wall clock measured from dispatch**, not
an httpx inactivity timeout (which a response that keeps trickling resets
forever). A deadline expiry yields `CLI_ERROR transport_error
reason=deadline` with `side_effects: "possible"`: the request is cancelled
as far as a client can cancel one — that call's own HTTP connection is
closed so the blocked request unwinds instead of holding a thread, a socket
and (for `upload`) an open file — but the server may already have acted on
it, so its late result is discarded rather than trusted, and the lane
(control worker, pool thread, upload lane) is freed for the next command
immediately. If a request somehow survives even that, it is counted: once
8 such calls are still unwinding, the next command on any lane is refused
outright with `CLI_ERROR transport_error reason=abandoned_backlog` and
nothing is sent. `delete` is the one
exception to the record shape: because a `delete` always ends the process,
its expiry resolves as `OP_RESULT {confirmed: false, error: {message,
side_effects}}` followed by `CLI_EXIT reason=deleted exit_code=1`, not a
bare `CLI_ERROR`.

A request that FAILS at the transport level (connection refused, reset, TLS
error) is a different thing from one that outran its wall clock, and on the
`approve`/`answer`/`artifacts` lanes it is labelled as such: `CLI_ERROR
transport_error reason=transport`, still with `side_effects: "possible"`
(a POST can fail after the server accepted it). `reason=deadline` means only
"abandoned at the deadline, possibly still running".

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
- **Drain stderr continuously with bounded retention.** It carries the
  malformed-SSE warning (`cli/client.py::api_post_sse`) and crash
  tracebacks (`fatal_from_worker`'s `internal` path); an undrained 64 KiB
  pipe can wedge the child the same way an undrained stdout can.
- **Tolerate the five card events** (`APPROVAL_REQUEST`, `APPROVAL_RESOLVED`,
  `QUESTION_REQUEST`, `QUESTION_RESOLVED`, `CONFIRMATION_REQUIRED`) inside
  `EVENT.event` — none is terminal, and `CONFIRMATION_REQUIRED` is followed
  by the turn's own `RUN_FINISHED`. Retire every outstanding card on any
  terminal event.
- **Never send `send.interactive: true` unless you will actually render the
  cards and answer them.** A card nobody answers parks the turn until the
  server-side timeout.
- **Treat `RUN_ERROR.code` as informational and unstable.** Tolerate unknown
  values; never infer execution state from one.
- **Expect `: keepalive` SSE comment lines on the server stream.** The CLI
  already drops them; they never appear as a stdout record.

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
| `validation_errors.jsonl` | three rejected stdin lines back to back — `not_json_object`, `missing_op_id`, `duplicate_op_id` (`op` and `op_id` both `null`, `rejected_op_id` set) — proving none of them disturb the loop, then `exit` |
| `approval_allow.jsonl` | an interactive turn, an `APPROVAL_REQUEST`, an `approve` op, its `OP_RESULT`, the `APPROVAL_RESOLVED` event, `TURN_END` |
| `question_dismissed.jsonl` | same shape for a `QUESTION_REQUEST` dismissed via an `answer` op with `{"dismissed": true}` |

Both cancel files share the same scenario and differ only in which of the
fake server's held responses (the `/cancel` reply vs. the turn's own
stream) is released first — proving both legal orderings the spec allows.

The macOS desktop client copies these fixtures (all ten, including the two
new ones) into its own test suite rather than hand-authoring equivalents —
that copy is what keeps its parser honest against protocol drift here.

There is deliberately **no** `approval_timeout_after_disconnect` fixture.
The outcome of a client disconnecting with a card pending is server-side and
time-dependent (the sink is pruned, attendance is re-derived, and an
API-origin session denies immediately as `unattended`), so a recorded
transcript would pin a race rather than a contract. The behavior is
documented above (see `interactive`) and asserted in
`tests/test_chat_manager.py` instead.
