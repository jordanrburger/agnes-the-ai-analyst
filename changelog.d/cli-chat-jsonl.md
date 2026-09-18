### Added
- `agnes chat <slug> --jsonl`: a machine-readable, long-lived session mode for
  desktop and editor clients — JSON commands on stdin (`send`, `cancel`,
  `upload`, `history`, `delete`, `exit`), AG-UI events and `TURN_END`
  completion records on stdout, one per line. Fails closed
  (`session_uncertain`) when the server cannot confirm a run stopped. See
  `docs/cli-chat-jsonl.md`. Closes #1345.
- `agnes chat --session <id>`: resume an existing agent session (REPL or
  `--jsonl`); a resumed session is never deleted on exit.
- `agnes chat sessions [--limit N] [--json]`: list your conversations, the
  same rows as the web history rail.
- `agnes chat --session <id>` prints the last 20 persisted messages before the prompt, so a resumed conversation (even one continued on the web) opens with its context visible.

### Fixed
- `agnes chat --jsonl`: a signal sent the moment the client reads `HELLO` —
  the documented way to abort a slow startup — could race the signal-handler
  install and kill the process with the raw signal instead of emitting
  `CLI_EXIT`. Handlers are now armed before `HELLO` is written, so reading
  `HELLO` is proof they are in place.
- `agnes chat --jsonl`: an over-long stdin line is now rejected without being
  read into memory first, and the reader's hand-off queue is bounded, so a
  client that floods stdin can no longer grow the CLI's memory without limit.
- `agnes chat --jsonl`: a redirect refusal or a server-enforced version floor
  hit while the session is being opened now produces `FATAL` + `CLI_EXIT`, the
  same framing the identical response produces mid-turn, instead of `HELLO`
  followed by EOF.
- `agnes chat --jsonl`: `exit` or a closed stdin sent right after `HELLO` now
  aborts startup instead of being applied only after the session was created,
  resumed and announced; the created session, if any, is reported in
  `CLI_EXIT.session_id`.
- `agnes chat --jsonl`: a `SIGINT`/`SIGTERM` during a startup request slower
  than the shutdown deadline now still writes `CLI_EXIT`, instead of exiting
  silently as if the process had died.
- `agnes chat --jsonl`: every published operation deadline (`cancel`,
  `history`, `delete`, `upload`) is enforced as a wall clock from dispatch,
  so a slowly progressing response can no longer leave a cancel pending
  (blocking later sends), occupy a worker, or leave a `delete` that never
  ends the process.
- `agnes chat --jsonl`: an operation that hits its deadline now has its HTTP
  request cancelled, so a slow server can no longer leave one blocked thread,
  socket and upload file handle behind per command.
- `agnes chat --jsonl`: `op_id` has a published 128-byte limit
  (`bad_request reason=op_id_too_long`) and the duplicate check keeps a
  documented window of the last 4096 ids, so a long session's memory no longer
  grows with every completed command.
- `agnes chat --jsonl`: a malformed `exit` line sent during startup is rejected
  as `bad_request` instead of shutting the process down cleanly.
- `agnes chat --jsonl`: a non-finite or non-positive `AGNES_CHAT_JSONL_*`
  deadline override falls back to the documented default instead of failing the
  first operation with `FATAL internal`.
- `agnes chat --jsonl`: only an actual deadline expiry is reported as
  `reason=deadline`; an immediate network failure is no longer disguised as one.
- `agnes chat --jsonl`: an `op_id` reused after the duplicate-check window now
  behaves like a fresh one end to end, instead of being accepted by the parser
  and then silently ignored, which left the session unable to run further turns.
- `agnes chat --jsonl`: a `cancel` still queued when shutdown begins reports
  `request_sent: false`, so a client is no longer told the server was asked to
  stop a turn that is in fact still running.
- `agnes chat --jsonl`: a `TURN_END` written while shutting down reports the SSE
  records already dropped and `stream_complete: false`, instead of claiming a
  complete stream for an answer the CLI knows is partial.
