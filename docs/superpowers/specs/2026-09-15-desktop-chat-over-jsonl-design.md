# Agnes Desktop: chat over the CLI session protocol

**Date:** 2026-09-15 (revision 2, after external review)

**Status:** design; revision 2 folds in the GPT-6 Astra review (20 findings,
all accepted, see "Review log")

**Depends on:** `docs/cli-chat-jsonl.md` (the `agnes chat --jsonl` protocol,
PR #2486) and its spec. Approval and question cards depend on
`2026-09-15-agui-approvals-artifacts-design.md`; this revision ships with
interactivity **off** (`send.interactive: false`) and renders the future
request/resolution events as generic rows.

**Scope:** the macOS client in `clients/macos/` gains a real multi-turn chat
surface: a conversation list, an agent picker, a streamed transcript, tool
activity rows, Stop, resume of any conversation the user can see on the web,
and file upload. Marketplace, Settings and the one-shot Agent Runs screen
stay; Agent Runs is renamed "One-shot runs" and demoted below Chat.

## Summary

The desktop is a thin, honest client of one CLI process per conversation.
It never calls REST, never reads the token, never parses terminal prose.
Everything it knows about a conversation arrives as JSON records on the
child's stdout; everything it does is a JSON command on the child's stdin.
The CLI is the only credential boundary and the only protocol authority.

## Product decisions (rulings)

| # | Decision | Why | Cost if wrong |
|---|---|---|---|
| 1 | One live **chat session process** at a time (list, Marketplace and one-shot commands keep using their own short-lived children). Selecting another conversation **detaches** from the current one: `exit` keeps the session, the server run (if any) continues without a local view. | Matches the protocol; one composer. | A detached running conversation shows an "execution may continue" marker on return and is not silently resumable (ruling 11). |
| 2 | Agent picker from `agnes agent list --json` (owned + shared), manual slug field as a fallback in the same popover. New sessions launch with `--agent <slug>` (never positional: a slug equal to a subcommand name would be dispatched as the subcommand). | Discovery works with the CLI's own PAT since 0.86.0. | None. |
| 3 | Conversation list from `agnes chat sessions --json`, refreshed on screen entry, after every `CLI_EXIT`, and on demand. Rows with `agent_id: null` are read-only until the agent-less-sessions change lands. | Same rows as the web. | Some rows read-only for a while. |
| 4 | History on resume is `SESSION.messages` (last 200, content capped at 256 KiB, per-message `content_truncated`), items `{id, role, content, tool_calls, created_at}`; no paging. | Protocol limit. | Long conversations start truncated, with a visible cap marker distinct from the per-message marker. |
| 5 | A new `@MainActor final class ChatModel: ObservableObject` beside `AppModel`; a `ChatSessionController` (plain class owned by `ChatModel`, one per live connection) owns the lifetime consumer task; the transport is a Swift `actor ChatSessionRunner` behind a `ChatSessionRunning` protocol + factory so tests substitute a fake. | Consistency with the existing code; the actor isolates the only concurrent piece; the protocol is the test seam. | None. |
| 6 | `swiftLanguageMode(.v5)` stays; the new transport/model files compile warning-free under `-strict-concurrency=complete` (package `swiftSettings` adds `.enableExperimentalFeature("StrictConcurrency")`; existing files may warn, new ones may not — a test greps the build log for the new files). | Flipping the package now churns reviewed files. | Later flip is cheaper. |
| 7 | Executable: the single path `ExecutableLocator` resolves; for a checkout, Settings points at `<checkout>/.venv/bin/agnes`. A **non-empty invalid override is an error**, never a silent fallthrough. Launch configuration (path, env) is snapshotted per connection; Settings changes apply to the next launch. `HELLO.protocol` must be 1 and `HELLO.capabilities` must contain `send`, `cancel`, `exit`, else the connection fails with a clear message. | Zero new surface; the shim exists. | None. |
| 8 | `next_actions` trailers become suggestion chips; a shared `NextActionsTrailer.parse(text) -> (text, actions)` replaces the private stripper (incomplete or malformed fences are left in the text, no actions). Applied to streamed answers and to resumed history alike. | The model emits them; the web renders them. | None. |
| 9 | Unknown `EVENT.event.type` values render as generic activity rows with raw JSON in the inspector; unknown top-level record types are kept as inspectable entries; nothing is dropped. | Forward compatibility. | None. |
| 10 | Interactivity is **off** in this revision: `send` is sent without `interactive` (default false). Capabilities announced in `HELLO` are available ops, not a claim the client implements them. | A client that cannot answer must never park turns. | Cards come with the follow-up that implements them. |
| 11 | Uncertainty is a per-conversation marker retained outside the process (`executionMayContinue`), set on `TURN_END` with `request_state != rejected && remote_state == unknown`, on detach while a turn runs, and on process death with a turn in flight. It is never cleared by history refresh or by a best-effort cancel (`applied: null`); it is cleared only by starting a fresh conversation or by an explicit user "I checked on the web, continue" action. Sending is disabled while the marker is set. | The CLI's admission flag is about its own process; the desktop's warning is about the server. | A user who knows the run is over clicks one button. |
| 12 | Window close and app quit: the app is a single `Window` scene (no multi-window). `applicationShouldTerminate` returns `.terminateLater`, runs the bounded shutdown coordinator (optional cancel-and-wait for a running turn ≤3 s, `exit`, wait for process exit ≤3 s, SIGTERM, ≤2 s, SIGKILL, drain), then `reply(toApplicationShouldTerminate:)` exactly once. Window close = app quit. | AppKit's supported deferred-termination mechanism; `applicationWillTerminate` cannot await. | None. |

## Information architecture

Three columns inside the existing `NavigationSplitView`:

```text
┌────────────────┬─────────────────────────────────┬──────────────────────┐
│ Conversations  │ Transcript                      │ Inspector            │
│ [New chat ▾]   │ user / agent messages           │ Turn · Session · Raw │
│ Agent picker   │ activity rows (tool calls)      │ outcome, request/    │
│ Search         │ suggestion chips                │ remote state, sse    │
│ ○ title  agent │ banners (uncertain, read-only,  │ ids, dropped, stderr │
│ ○ title  agent │  fatal, disconnected)           │ tail, raw lines      │
│ …              │─────────────────────────────────│ (lazy pretty-print)  │
│                │ composer [+ upload] [Send/Stop] │                      │
└────────────────┴─────────────────────────────────┴──────────────────────┘
```

Sidebar: **Chat** (default), **Marketplace**, **One-shot runs**, **Settings**.

## Transport: `ChatSessionRunner` (actor) behind `ChatSessionRunning`

```swift
protocol ChatSessionRunning: Sendable {
  func start(launch: ChatLaunch) async throws -> ChatConnection   // throws on Process.run() failure
}
struct ChatConnection: Sendable {
  let records: AsyncStream<ChatRecord>       // one consumer, see controller
  let commands: ChatCommandWriter            // bounded, serialized stdin writer
  let shutdown: (ShutdownPolicy) async -> ShutdownOutcome   // idempotent
  let stderrTail: @Sendable () async -> String
}
```

- **Byte pumps.** One ordered pump per pipe, driven by `FileHandle.
  readabilityHandler` (a `@Sendable` callback; it never touches actor
  state directly but appends to a `Data` buffer owned by a small serial
  `DispatchQueue`). stdout is framed on byte `0x0A` and each complete line
  is decoded as UTF-8 **after** splitting (split Unicode across chunks is
  safe). stderr is drained into a 64 KiB ring buffer. Handlers are removed
  and handles closed deterministically at shutdown.
- **EOF contract.** The stream finishes only after process termination
  **and** both pipes are drained: every complete line is delivered, the
  final unterminated fragment is discarded, then exactly one
  `.processExited(status)` local record is yielded and the stream ends.
  `CLI_EXIT` is a protocol record, not proof of OS exit; `shutdown` waits
  for the real exit.
- **Buffering policy.** No lifetime cap on delivered bytes. The stream's
  consumer (the controller's lifetime task) runs off the main actor and does
  decode-and-append only; it never awaits the UI, so the `AsyncStream`
  (unbounded buffering, no drop policy) is bounded by decode speed, not by
  rendering. Retained state per connection: raw lines (for the inspector,
  pretty-printed lazily on selection) plus decoded records; a 20 MiB replay
  retains ~2× that. A spool-to-disk mode is out of scope; the budget is
  documented (`retainedBytes` shown in the inspector).
- **Commands.** `ChatCommandWriter.send(_ cmd: ChatCommand) async throws`
  assigns a process-unique `op_id` to **every** command (send, cancel,
  upload, history, exit), encodes it, validates the UTF-8 byte length
  against `HELLO.limits.stdin_line_bytes`, and writes on a dedicated
  serialized writer with a bounded queue (16). A write failure (EPIPE,
  process gone) is thrown to the caller; the caller never auto-retries a
  `send`.
- **Shutdown.** `ShutdownPolicy` = `.graceful(cancelRunningTurn: Bool)` or
  `.forced`. Sequence: optional `cancel` + wait for that turn's `TURN_END`
  (≤3 s); `exit`; wait for process exit (≤3 s); SIGTERM; wait (≤2 s);
  SIGKILL; drain; result `ShutdownOutcome` = `.graceful`, `.forced`,
  `.remoteExecutionUnknown`. Timers are bound to the process instance and
  cancelled on exit. Reading continues throughout. Idempotent.

## Records: `Models/ChatRecords.swift`

A recursive `enum JSONValue: Equatable, Sendable, Codable` carries arbitrary
payloads. Records:

```swift
enum ChatRecord: Equatable, Sendable {
  case hello(Hello)                       // protocol, cliVersion, capabilities, limits
  case session(SessionInfo)               // sessionID, agentID?, agentSlug?, state, resumed, messages: [HistoryMessage], historyTruncated
  case event(opID: String, sseID: String?, event: AGUIEvent)
  case turnEnd(TurnEnd)                   // opID, outcome, requestState, remoteState, streamComplete, droppedRecords, error: JSONValue?
  case opResult(opID: String, op: String, result: JSONValue)
  case cliError(CLIError)                 // opID?, op?, code, message, reason?, status?, body?, rejectedOpID?
  case fatal(Fatal)                       // code, message, status?, body?, sessionID?
  case cliExit(reason: String, exitCode: Int, sessionID: String?)
  case unknownRecord(type: String, raw: JSONValue)
  case malformedLine(String)
  case processExited(Int32)               // local
}
enum AGUIEvent: Equatable, Sendable {
  case runStarted, textDelta(String), textEnd(String), toolCallStart(name: String, args: JSONValue?), toolCallEnd(result: JSONValue?)
  case runFinished, runError(message: String, code: String?)
  case truncated(type: String, bytes: Int)        // the CLI's oversized-payload placeholder
  case other(type: String, raw: JSONValue)
}
```

Known events keep their additive fields in `raw`. Vocabularies are
string-backed enums with an `.other(String)` case.

**Malformed lifecycle recovery:** a `malformedLine` while a turn is in
flight does not change turn state, but the controller arms a 30 s watchdog:
if no `TURN_END`, `CLI_ERROR` for that op, `CLI_EXIT` or `FATAL` arrives,
the turn is marked `interrupted (malformed record)`, the conversation gets
`executionMayContinue`, and the composer is released with a "Restart
connection" action (graceful shutdown + resume). The same watchdog covers
a `TURN_END` that never comes after the process died.

## `ChatModel` + `ChatSessionController`

### Retained state (survives the process)

`conversations: [ConversationRow]`, `agents: [AgentRow]`,
`selectedConversationID`, per-conversation `ConversationState` (transcript
items, draft text, attachment chips, `executionMayContinue`, last fatal /
disconnection reason, stderr tail, retained-bytes counter), `live:
LiveConnection?` (controller + `SessionInfo` + `connectionGeneration`).

### Transition coordinator

`select(conversationID)` and `openNew(agentSlug)` go through one
coordinator: requests are coalesced (latest wins), the current connection's
`shutdown(.graceful(cancelRunningTurn: false))` is awaited to **real
process exit** before the next launch, `connectionGeneration` increments,
and every record, stderr read, upload result, history result and list
refresh is stamped with its generation and discarded if stale. On detach
from a conversation with a turn in `.starting/.running`, that conversation's
`executionMayContinue` is set.

### Turn and command state

```text
turn:     idle → starting(opID) → running(opID) → idle
pending:  cancel(opID, target), upload(opID), history(opID)   // tracked separately
canSend = live != nil && session.state == active && !readOnly
          && turn == idle && pending.cancel == nil && pending.upload == nil
          && !executionMayContinue && !shuttingDown
```

`canSend` is evaluated **inside** `send()` after reserving
`turn = .starting(opID)` before the first suspension; keyboard shortcuts,
chips and direct calls all go through `send()`. Uploads reserve
`pending.upload` the same way. Control commands (`cancel`, `exit`) are
always allowed during an upload.

Transitions:

| Input | Effect |
|---|---|
| `send` accepted → `EVENT runStarted` for opID | `running` |
| `EVENT textDelta` | append to the open agent item (create one if none) |
| `EVENT textEnd(content)` | if `content` non-empty it **replaces** the accumulated text of the open item (no double-append); the item closes; later deltas open a new item |
| `EVENT toolCallStart/End` | activity rows, in order, no pairing by id (not on the wire) |
| `EVENT other/truncated` | generic activity row |
| `TURN_END` for the current opID | finalize open item (trailer parse → chips; `streamComplete == false` → "possibly incomplete" tag; `outcome != finished` → tag with outcome); `turn = idle`; set `executionMayContinue` iff `requestState != rejected && remoteState == unknown` |
| `CLI_ERROR` correlated to the send opID (rejected, no `TURN_END`) | the optimistic user item is marked "not sent: <code>" and its text restored to the draft; `turn = idle` |
| `CLI_ERROR bad_request` | shown in the inspector **and**, when it correlates to a user action (oversized prompt), as an inline error |
| `OP_RESULT`/`CLI_ERROR` for `pending.cancel` (incl. `stale_target`) | clear `pending.cancel`; a late result for a target older than the current turn is ignored |
| `TURN_END` while `pending.cancel` is set (`cancel_turn_end_first`) | turn → idle, `canSend` stays false until the cancel result arrives |
| `RUN_ERROR code=cancelled` | not proof of stopping; `TURN_END.remoteState` decides |
| `FATAL` | commands disabled, consumption continues (the fatal golden has `TURN_END` after `FATAL`) |
| `CLI_EXIT` | reconcile: unresolved send → local `cancelled_locally / unknown` (sets the marker), other pending ops failed; retain everything; `live = nil`; refresh list; a `sessionID` in `FATAL`/`CLI_EXIT` for a startup-created session is recorded in the list |
| `processExited` without `CLI_EXIT` | as `CLI_EXIT`, plus the in-flight item tagged "interrupted (no CLI_EXIT)"; an idle death shows "disconnected", never an uncertain turn |

`stop()` = `cancel` targeting the current turn (or, in `.starting`, latched
by the CLI; `request_sent:false` results are handled like any other cancel
result). `startFresh()` resolves the agent through `agent_id → agents`; if
unknown, opens the picker instead of guessing.

### Uncertainty UI

Banner text: "The previous request may still be running on the server.
Cancel it (best effort), start a new conversation, or check on the web and
continue." Actions: **Cancel** (sends `cancel` for the uncertain op; keeps
the banner, shows the ack `applied: null`), **New conversation** (default),
**Refresh history** (never clears the marker), **Continue anyway** (clears
the marker; explicit user policy).

### History

`SESSION.messages` → transcript items keyed by server `id`; `role`
`user`/`assistant`/other preserved (other roles rendered as inspectable
entries); `content_truncated` → per-message marker; `history_truncated` →
conversation-level cap marker at the top. Reconciliation on resume: the
persisted list replaces persisted items; local items that never got a
server id (interrupted or unconfirmed) are kept **after** the persisted
ones, flagged "unconfirmed", never deduplicated by text. A stale history
result (older generation) is rejected.

### Uploads

`upload(url, kind, asTable)`: kinds `data`/`image`/`document` (picker
infers from extension, user can change), optional table name. Result
decoding: `filename`, `workspace_path`, `table_name` (nullable), `hint`.
Chip shows the workspace path and, for data, "registered as <table>" or
"not registered: <hint>". The composer inserts a reference line ("Attached:
<workspace_path>") the user can edit. No automatic retry after
`side_effects: "possible"`. Switching conversations during an upload
detaches; the upload result of the old generation is discarded.

## Rendering

- Agent messages: parsed Markdown blocks cached per message id and content
  revision; parsing runs off the main actor, at most one outstanding parse
  per message, stale results discarded. While streaming, a message above
  32 KiB renders as plain text and is parsed once at close. Snapshots are
  published at ≤30 Hz with stable row identity; unchanged rows are not
  republished.
- Auto-scroll follows only when the reader is at the bottom.

## Settings

`commandCard` gains the three invocations; help points at
`docs/cli-chat-jsonl.md`.

## Testing

- **Framer/records** (`ChatRecordsTests`, `LineFramerTests`): every golden
  in `tests/fixtures/chat_jsonl/*.jsonl` (copied into the test bundle as
  resources; a test asserts the copy is byte-identical to the repo
  fixtures) decodes to the expected sequence; byte-framer cases: split
  delimiters, split multi-byte Unicode, many records per chunk, a 60 MiB
  synthetic `SESSION` line, partial EOF; `unknownRecord`, `truncated`,
  `malformedLine`; two new populated-history fixtures (one with
  `history_truncated`, one with a per-message `content_truncated`).
- **Runner** (`ChatSessionRunnerTests`): a `/bin/sh` fake with a real
  shebang using `IFS= read -r` and `printf`, replying **per received
  command** (replay a golden for `send`, echo `OP_RESULT` for others, exit
  on `exit`), plus a tiny Swift helper executable for exact byte writes,
  signal resistance, closed stdin and pipe floods. Cases: full delivery and
  ordering under a deliberately slow consumer, stderr tail, launch failure
  (`start` throws), both EOF/termination orderings, graceful and forced
  shutdown escalation to SIGKILL, a child that ignores SIGTERM, a
  descendant holding the pipe.
- **Model** (`ChatModelTests`, fake `ChatSessionRunning`): every `TURN_END`
  row; both cancel orderings; pending-cancel gating; correlated and
  uncorrelated rejections; upload gating and failures; rapid A→B→C
  switching with stale results; populated history reconciliation; `FATAL`
  then `TURN_END`; death without `CLI_EXIT`; future request/resolution
  events as generic rows; the malformed-record watchdog.
- **Lifecycle**: an XCTest driving `applicationShouldTerminate` through the
  coordinator with a fake connection.
- **Integration** (gated by `AGNES_DESKTOP_INTEGRATION=1`): `swift test`
  launches the real CLI (`.venv/bin/agnes` from the checkout) against the
  Python fake server `tests/chat_jsonl_fake_server.py` started by the test.
- Manual acceptance recorded in the desktop README.

## Out of scope

- Approval/question cards (follow-up on the approvals spec); multiple live
  conversations; history paging; rename/pin/delete UI; dark mode; signing.

## Review log (GPT-6 Astra, 2026-09-15)

| # | Finding | Decision |
|---|---|---|
| 1 | readabilityHandler ordering/EOF contract | accepted: ordered byte pump, byte split then decode, finish after exit + drain |
| 2 | "no lifetime cap" is not a buffering policy | accepted: off-main decode-only consumer, lazy inspector, retained-bytes counter; spool out of scope |
| 3 | stream ownership | accepted: one lifetime consumer on the controller; startup/shutdown as awaitable results; runner protocol + factory |
| 4 | `[String: Any]` breaks Equatable/Sendable; unknown/truncated/malformed cases | accepted: `JSONValue`, new cases, watchdog recovery |
| 5 | stdin/launch failure semantics | accepted: throwing start, bounded serialized writer, ids for all commands, byte-length validation, no auto-retry |
| 6 | `TURN_END` alone cannot enable Send | accepted: pending commands tracked, `canSend` predicate |
| 7 | upload gating at UI level only; rejected send leaves items unfinished | accepted: reservation before suspension; rejection restores the draft |
| 8 | process death destroys evidence | accepted: retained state separate from transport; `FATAL` continues consumption |
| 9 | graceful shutdown unbounded | accepted: policy enum, SIGKILL, process-bound timers |
| 10 | app quit needs `applicationShouldTerminate` | accepted; single window |
| 11 | switching is detachment, not reconnection | accepted: `executionMayContinue` marker, no silent resume |
| 12 | switching across awaits | accepted: coordinator + generation stamping |
| 13 | uncertainty recovery undefined | accepted: transition table, fresh session default, explicit continue |
| 14 | positional slug collides with subcommands; invalid path fallthrough; `agent_slug: null` on resume | accepted: `--agent`, override is an error, agent via id |
| 15 | history schema and reconciliation | accepted; populated fixtures added |
| 16 | text finalization and trailer extraction | accepted: `textEnd` replaces, shared trailer parser |
| 17 | 30 Hz does not bound Markdown cost | accepted: cache, off-main parse, plain text while streaming large messages |
| 18 | upload is not an attachment contract | accepted: kinds, decode, honest chips |
| 19 | interactivity must be opt-in | accepted: off in this revision |
| 20 | tests insufficient | accepted: framer tests, command-driven fake, Swift helper, slow consumer, lifecycle, integration, strict-concurrency check |
