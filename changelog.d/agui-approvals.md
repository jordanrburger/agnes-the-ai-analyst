### Added
- **A turn driven over the agent-session API can now ask a human.** Approval
  cards, AskUserQuestion cards and the tool-call-budget confirmation reach
  `POST /api/v1/sessions/{id}/messages`' SSE stream as five new AG-UI events
  (`APPROVAL_REQUEST`, `APPROVAL_RESOLVED`, `QUESTION_REQUEST`,
  `QUESTION_RESOLVED`, `CONFIRMATION_REQUIRED`) once the caller opts in with
  `"interactive": true`; without it, nothing changes. Answer them with
  `POST /api/v1/sessions/{id}/approvals/{request_id}` or
  `.../questions/{request_id}`. See `docs/api-reference.md`.
- `agnes chat <slug>` prompts for an approval or a question inline while the
  turn keeps streaming — `[a]llow / [s]ession / [d]eny`, numbered question
  options, an empty line dismisses. Only on a real terminal, never with
  `--once`.
- `agnes chat --jsonl` gains `send {"interactive": true}` plus the `approve`,
  `answer` and `artifacts` ops, and lists them in `HELLO.capabilities`. The
  three ops run on their own bounded, single-flight lane, separate from the
  `cancel`/`delete` control lane, so a burst of card answers can never delay
  those; an op past that lane's depth is refused with
  `CLI_ERROR reason="busy"` rather than queued. The protocol major stays
  `1`. There is no live artifact event on any surface: artifacts are harvested
  after the turn ends, so a client lists them once the turn's terminal event
  has arrived. See `docs/cli-chat-jsonl.md`.

### Fixed
- A long agent-session turn no longer loses its exclusivity: the per-session
  turn lease is renewed every 60 s while the response is open (its TTL is
  wall-clock, and the runner's idle watchdog pauses while a human decides). A
  renewal that proves the lease is gone (expired, released, or another
  holder's) ends the stream with `RUN_ERROR{code: "lease_lost"}` immediately,
  instead of letting a second turn run on the same runner alongside it; only an
  unreachable coordination backend — where ownership is unknown — is retried
  for the lease's remaining lifetime before giving up with the same error.
- An agent-session stream emits a `: keepalive` comment every 15 s and stretches
  its idle window while a card is pending, so a turn waiting on a person is no
  longer cut off as a wedged turn — nor left unbounded.
- A duplicate approval decision on the embedded engine no longer terminates the
  stream: the request id is claimed once, and a second decision for it is
  dropped instead of being posted upstream a second time.
- A turn's lease is renewed from the moment it is acquired, not from the first
  byte of the response, so a slow sandbox spawn can no longer let it lapse and
  admit a second turn.
- Shutdown no longer lets a turn finishing mid-drain start a harvest against a
  sandbox being torn down, and it settles harvests until none are left rather
  than in a single pass.
- A turn stopped by the idle watchdog delivers its partial answer to the caller:
  the saved text is emitted before the terminal error instead of after it, where
  no client could still read it.
- Correcting the same deliverable over and over no longer exhausts a session's
  artifact budget — only the newest version of each filename counts against it,
  with a looser ceiling on the whole version history. A session that has hit
  the cap still harvests rewrites of the files it already has (a rewrite
  replaces its predecessor rather than adding to the set, and one that shrinks
  a file frees room); only genuinely new files are refused there.
- A large deliverable rewritten to the same length is harvested again: the
  cheap "unchanged" check needs the file's size AND its modification time to
  match what was stored, not the size alone.
- An artifact listing cursor whose timestamp was altered is refused, not paged
  from — both halves of the key are checked, not just the id.
- A long turn keeps its lease while a slow client drains the stream: renewal
  runs on its own task instead of between the stream's own yields, so
  backpressure can no longer let the lease lapse and admit a second turn.
- An approval decision that cannot be handed to the engine now says so against
  the card it belongs to (`card_state: "delivery_failed"` on the error event).
  The resolution event means the decision was submitted, which is now written
  down in the API reference and the `--jsonl` protocol doc.
- A deliverable the agent rewrites in a later turn is harvested again instead
  of being skipped by filename, so downloads stop serving the first version
  forever. Each version is stored under its own key, and the listing shows
  them oldest-first.
- Deleting a session no longer races its own artifact harvest: the background
  turn-end harvest is joined, and no new one starts, before the sandbox is
  torn down.
- Shutdown waits for in-flight artifact harvests (within the existing drain
  budget) instead of tearing storage down under them.
- An artifact listing cursor that names a row this session does not have is
  refused with `invalid_cursor` instead of paging from a position that means
  nothing.
- Downloading a session artifact no longer stalls the rest of the API while it
  transfers, and no longer holds the whole file in memory: the object store is
  read lazily, a chunk at a time, off the event loop.
- A turn that lost its lease can no longer cancel the turn that replaced it —
  the turn it means is now verified inside the runner's own lock, together with
  the cancel.
- An approval card is retired the moment the decision is taken, ahead of the
  round trip to the engine, so a tool line can never complete on screen under a
  card that still has live buttons. A decision that then fails to reach the
  engine still ends with the error frame that says so.
- An answer that cannot be delivered to the engine now resolves its card BEFORE
  the terminal error, so the card is retired on screen instead of sitting there
  with live buttons over a tool call that will never be answered.
- A human-input card is no longer published into an agent-session stream that
  has already overflowed (a client that stopped reading): the stream reports
  that it can no longer carry cards, so the card is resolved immediately with
  the typed `unattended` decision instead of parking the turn until the card's
  own timeout — up to 30 minutes for a question.
- `agnes chat`'s REPL never sends two decisions for one card. If a newer card
  supersedes one whose answer is still being submitted, the answer stands
  instead of racing an automatic decline.
- `GET /api/v1/sessions/{id}/artifacts` is paged (`limit`, default 50/max 200,
  plus an opaque `cursor`). The per-harvest file cap never bounded a session's
  total, so a long interactive session's listing grew without a ceiling. The
  page is fetched by the database query, so one request costs one page rather
  than the session's whole artifact history.
- `agnes chat --jsonl`'s `artifacts` op takes the same `cursor` and `limit`, so
  a client can read past the first page instead of seeing only its first 50
  artifacts.
- A question answered promptly on the embedded engine no longer leaves its
  timeout backstop running for the rest of the (up to 30-minute) window.
- An agent-session turn that provably loses its lease now also stops the runner
  it started — but only while that runner is still on this turn, never a newer
  holder's.
- An approval or question answered the instant its card appears is no longer
  lost. The runner's gate now registers the pending request before it emits
  the card, and the session registers it before the card is sent to any
  client, so an answer can never arrive "too early" and leave the turn parked
  until its timeout.
- An answer for a card the session is not holding — never raised, or already
  resolved — is refused with `outcome: "failed", reason: "unknown_request"` on
  both runtimes, instead of a hollow acceptance for a write the gate drops.
- Answering an AskUserQuestion card the engine no longer holds (already
  answered, timed out, or never raised by this turn) now comes back as
  `outcome: "failed", reason: "unknown_request"` on
  `POST /api/v1/sessions/{id}/questions/{request_id}` and on the CLI's
  `answer` op. It used to report a clean acceptance for an answer the engine
  drops silently, leaving the caller waiting for a resolution that could never
  arrive — the approval route already refused unknown ids this way.
- A transport failure on the `approve`/`answer`/`artifacts` lane of
  `agnes chat --jsonl` carries NO `reason`, the same as every other lane —
  `reason="deadline"` means the op outran its wall clock and may still be
  running, and the two mean opposite things to a client deciding whether to
  retry. An expired card op is also actively cancelled (its HTTP client is
  closed) rather than left unwinding, and is refused up front with
  `reason="abandoned_backlog"` when too many earlier ones are still doing so.
- When a second card arrives while `agnes chat`'s REPL is still holding the
  first, the earlier card is now declined explicitly (deny for an approval,
  dismiss for a question) and said so on screen — it used to be left open on
  the server with no way to answer it from the terminal until it timed out.
- `agnes chat`'s REPL no longer drops a queued command when a card is
  resolved at the same moment: lines set aside for the prompt are kept in
  order instead of the newest overwriting the one already waiting.
- `RUN_ERROR` carries the frame's `code` (falling back to its `kind`) instead of
  dropping both. Informational and unstable — clients must tolerate unknown
  values.
- `agnes chat --jsonl`: `approve`, `answer` and `artifacts` enforce their
  published deadline as a wall clock from dispatch too. Their lane is
  single-flight, so a slowly progressing response used to hold the only
  answer thread indefinitely and every card behind it was refused
  `CLI_ERROR reason="busy"`.
