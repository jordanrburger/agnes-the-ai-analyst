# Agnes for macOS

Agnes for macOS is a native, CLI-backed cockpit whose default screen is Chat
(see [Chat](#chat) below), alongside Marketplace browsing and a One-shot runs
screen. It uses an already configured Agnes CLI on the same Mac; it does not
manage accounts, tokens, or server configuration itself.

## What it demonstrates

- Drives a real chat screen over one long-lived `agnes chat --jsonl` process
  per conversation: a conversation list, an agent picker, a streamed
  transcript with tool activity and follow-up suggestion chips, Stop, file
  upload, and resume of any conversation that has an agent. See
  [Chat](#chat) below.
- Finds `agnes`, shows its version, and gives a clear executable-path/health
  state when the CLI or a request is unavailable.
- Browses Marketplace results, searches by keyword/type/source, inspects an
  item, and confirms add/remove actions. **My Stack** comes from the account's
  authoritative CLI response rather than filtering the current search.
- Runs a manually entered agent slug as an isolated one-shot task ("One-shot
  runs") and retains a local, in-memory run record with answer, lifecycle,
  tool activity, duration, raw AG-UI JSON, token usage, and budget.
- Renders agent Markdown as native selectable macOS content: headings, inline
  emphasis/code/links, lists, quotes, fenced code blocks, dividers, and
  horizontally scrollable tables.
- Keeps Marketplace and agent execution in separate process lanes. Stop sends
  SIGINT only to the selected run's subprocess, not to an unrelated CLI read.
- Shows the exact, read-only CLI runtime contract in the UI so the current
  limitations remain inspectable.

The app is intentionally not a general administration client. Approval and
question cards, multiple live conversations at once, history paging,
rename/pin/delete, dark mode, and signing/notarization remain out of scope.
The longer product direction is captured in the
[Agent Cockpit PRD](../../docs/superpowers/specs/2026-08-15-agnes-desktop-agent-cockpit-prd.md).

## Prerequisites

- macOS with Xcode or the Xcode Command Line Tools (Swift 6).
- Agnes CLI installed and configured for an Agnes instance. Verify the CLI
  before launching the app:

  ```bash
  agnes --version
  agnes marketplace search --limit 1 --json
  agnes my-stack show --json
  ```

The app reuses that CLI configuration. Do not pass a token to the app or put a
token in a command line.

### CLI contract notes

`agnes agent list --json` now works with the CLI's own PAT (since 0.86.0) and
is the agent picker's discovery source; it no longer requires an interactive
web session.

`agnes chat --agent <slug> --once <prompt> --json` still emits a complete
AG-UI event array only after the child process exits, with no reconnectable
session handle — each one-shot desktop prompt is an honest isolated run, and
local run records do not imply shared model context. A real multi-turn
lifecycle now exists as `agnes chat <slug> --jsonl`: one long-lived process,
JSON commands on stdin, JSON records (including live AG-UI events) on
stdout. See [`docs/cli-chat-jsonl.md`](../../docs/cli-chat-jsonl.md) for the
full protocol reference. A client driving it must: stream-parse stdout
continuously with no lifetime byte cap (the 8 MiB cap below is for the
one-shot `--once`/`--json` runner only and must not be reused here); discard
an unterminated final line rather than parse it; drain stderr continuously
with bounded retention too (it carries the malformed-SSE warning and crash
tracebacks; an undrained 64 KiB pipe can wedge the child the same way an
undrained stdout can); on window close with a running turn, send `cancel`
for that turn's `op_id`, wait for its `TURN_END`, then `exit` — never just
kill the process; and start a fresh session rather than keep using one the
server reports as `uncertain` (see "Cannot prove no running execution" in
that doc). `--session <id>` must be the **leading** option when combined
with `--jsonl` (`agnes chat --session <id> --jsonl`, not `agnes chat
--jsonl --session <id>`) — see that doc's "Command surface" section. The
desktop app now implements every one of these client obligations; see
[Chat](#chat) below.

When opened from Finder, the MVP uses the CLI's default on-disk configuration
under `~/.config/agnes`. Shell-only overrides such as `AGNES_CONFIG_DIR`,
`AGNES_SERVER`, and `AGNES_TOKEN` are inherited only when the app is launched
from that shell; the desktop app never stores them.

## CLI contract

The client invokes existing commands directly with argument arrays and no
shell. Read operations use JSON so the native UI can render their data:

```text
agnes marketplace search [<query>] [--type skill|agent|plugin] \
  [--source curated|flea] [--sort recent|most_used|trending] \
  [--limit <1..100>] --json
agnes marketplace detail --json <item-id>
agnes my-stack show --json
agnes agent usage <agent-slug> --json
agnes agent list --json
agnes chat --agent <agent-slug> --once <prompt> --json
agnes chat <agent-slug> --jsonl
agnes chat --session <session-id> --jsonl
agnes chat sessions --json
```

The item's `id` from search is passed unchanged to the state-changing command:

```text
agnes marketplace add <item-id>
agnes marketplace remove <item-id>
```

Add and Remove always show a native confirmation naming the item and action.
After a successful add, the detail sheet can copy `/update-agnes-plugins`, the
existing Claude Code activation step; stack membership is not presented as
immediate project installation.

CLI output is treated as data, never as instructions. The process adapter keeps
draining both pipes but retains at most 8 MiB stdout and 1 MiB stderr per
command; an overflow is surfaced as an incomplete/error state instead of
growing desktop memory without a bound. The app never uses
`sh -c`, does not interpolate a shell command, and does not log secrets. Raw
run JSON is displayed only for inspection and remains in memory for the life
of the app process.

## Chat

The Chat screen runs **one** `agnes chat --jsonl` child process at a time.
Selecting another conversation detaches from the current one: the CLI is asked
to `exit`, the session is kept, and a server run that was in flight keeps going
without a local view — that conversation is then marked "execution may
continue" until you resolve it.

What the app guarantees, per `docs/cli-chat-jsonl.md`'s client obligations:

- stdout is stream-parsed continuously, one JSON object per line, with no
  lifetime byte cap (the 8 MiB cap applies only to the one-shot runner);
- an unterminated final line is discarded, never parsed — an in-flight turn is
  then resolved locally as `cancelled_locally / unknown`;
- stderr is drained continuously into a bounded 64 KiB tail, shown in the
  inspector;
- closing the window or quitting cancels an in-flight turn, waits for its
  `TURN_END`, sends `exit`, and waits for the process to exit, escalating to
  SIGTERM and SIGKILL only on a bounded timer. One gate run's real worst case
  is ~14.5s (2s cancel send + 3s TURN_END wait + 2s exit send + 3s exit wait +
  0.5s settle + 2s SIGTERM wait + 2s SIGKILL wait, `ChatShutdownEnvelope.
  worstCase`) — but `TerminationCoordinator`'s single deadline bounds the
  *whole* quit, not just one gate run: quitting mid-launch or mid-switch can
  run the gate twice (a detach's shutdown, then either a hung launch's own
  reap or a fresh connection's own final shutdown) with a startup attempt
  (`ChatSessionController.defaultStartupTimeout`, 10s) in between. The
  coordinator's deadline is therefore `2 * worstCase + startupTimeout` plus a
  2s scheduling margin — **~41s** (`TerminationCoordinator.defaultDeadline`,
  every term a named constant, no separately-chosen literal on either side).
  One-shot runs (the Runs screen) get their own, much smaller escalation —
  SIGINT, then bounded SIGTERM/SIGKILL, ~6s worst case
  (`AgentRunShutdownEnvelope.worstCase`) — folded into the same coordinator
  deadline rather than awaited separately and unboundedly. Whichever finishes
  last, `applicationShouldTerminate` always replies exactly once, worst case
  with the outcome recorded as forced;
- an uncertain session offers "start a new conversation" as the safe recovery,
  and sending stays disabled until the marker is explicitly resolved.

Interactive approvals are **off** in this build: `send` is issued without
`interactive`, so a turn can never park waiting for an answer this client
cannot give. Approval and question cards ship with the change that implements
them.

The conversation list and agent picker refresh together, keyed by a directory
epoch; a refresh crossed by a conversation switch is re-issued once rather
than applied stale. A conversation row shows message count and pinned state
when the CLI reports them, and shows neither indicator at all when the CLI
omits the field — a missing value never renders as a false "0 messages" or
"not pinned". Send and Stop are disabled during startup, shutdown, and after
a fatal record, with the disabled Send control naming the reason; a
conversation row in the sidebar (Switch) is never disabled by connection
state — the one control gated on it is "New chat", which is disabled only
while a conversation switch is already in flight. Changing the CLI executable
path in Settings disconnects the active chat and shows a reconnect notice
rather than silently switching processes underneath it. Uploads offer a kind
picker (data, image, or document, inferred by default) and an optional table
name in the composer; only one upload runs at a time, with no automatic retry.

Known limits: only one live conversation runs at a time; a web-originated
conversation without an agent attached is resumable only once the server-side
change proposed in PR #2487 lands, and until then such rows show as
read-only. Text deltas are throttled to the spec's ≤30 Hz, but activity rows
(tool calls/results, unknown events, refusals) and item-list changes are not
— a tool-call-heavy turn can republish the transcript snapshot faster than
30 Hz, a deviation from the spec's "snapshots are published at ≤30 Hz"
wording that batching every kind of update would close but is not done here.

### Manual acceptance checklist

Run against a real instance with `agnes auth login` already done.

1. **Discovery** — open Chat. The conversation list populates and the agent
   picker lists your agents. A row with no agent shows "read-only" and refuses
   to resume.
2. **New conversation** — pick an agent, send a message. Text streams in,
   tool calls appear as activity rows, and follow-up chips appear when the turn
   ends. Clicking a chip sends it.
3. **Stop** — send a long request and press Stop. The button disables until the
   cancel result arrives; the transcript reports honestly whether the cancel
   applied.
4. **Resume** — switch to another conversation and back. History reappears;
   your unsent draft is still in the composer.
5. **Upload** — attach a CSV. The chip says either "registered as <table>" or
   "not registered: <hint>"; a reference line is inserted into the draft.
6. **Uncertainty** — stop the Agnes server mid-turn. The turn ends
   `transport_error`, the banner appears, sending is disabled, and "New
   conversation" recovers.
7. **Disconnection** — `kill -9` the `agnes chat --jsonl` child. The transcript
   survives, the in-flight message is tagged "interrupted (no CLI_EXIT)", and
   the stderr tail is still readable in the inspector.
8. **Quit with a turn running** — press ⌘Q mid-turn. The app waits (worst case
   ~41s, see the client obligations above), then quits; `ps` shows no
   orphaned `agnes` process.
9. **Bad executable path** — put a non-executable path in Settings. Chat shows
   a clear error and does **not** silently fall back to another `agnes`.

## Run locally

From this directory:

```bash
swift test --disable-sandbox
swift run AgnesDesktop
```

`swift run AgnesDesktop` launches the development executable (the package also builds `ChatFakeChild`, a test-only helper, so the product name is required). Ensure the same shell can
find `agnes` on `PATH`; the app also checks common Homebrew locations and lets
you enter an absolute executable path.

Two environment variables gate slower or environment-dependent tests:

- `AGNES_DESKTOP_INTEGRATION=1` runs `ChatIntegrationTests`, which drives a
  real `agnes chat --jsonl` child against `tests/chat_jsonl_fake_server.py`
  end to end. Prerequisites: a Python virtualenv with the repo's dependencies
  installed and an `agnes` executable on `PATH` (or discoverable the same way
  the app itself finds one). Skipped by default because a plain `swift test`
  cannot assume either exists.

  ```bash
  AGNES_DESKTOP_INTEGRATION=1 swift test --package-path clients/macos \
    --disable-sandbox --filter ChatIntegrationTests
  ```

- `AGNES_SKIP_SLOW_TESTS=1` skips `StrictConcurrencyTests`' from-scratch
  build (~35-75s) during local inner-loop iteration; CI always runs it
  unset.

## Build a local app bundle

```bash
scripts/build-app.sh
```

The script writes an unsigned local `.app` bundle under `clients/macos/dist/`.
It is intended for development and manual evaluation only; signing,
notarization, installer packaging, and distribution remain out of scope.
