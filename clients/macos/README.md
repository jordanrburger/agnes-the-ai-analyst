# Agnes for macOS

Agnes for macOS is a native, CLI-backed client that mirrors the web app's
end-user surface. The rail follows the web's `_app_rail.html` order and words:
the brand row (orb, brand name, instance host, search, collapse), **New
chat**, **Inbox**, **Artifacts**, **Agents**, **Library**, then **Apps** and
**Wallet** when the account has them, the **Chats** section (pinned, recent
five, "View all chats"), the Getting started card and the account menu. There
are no admin surfaces. It uses an already configured Agnes CLI on the same
Mac; it does not manage accounts, tokens, or server configuration itself,
though the account menu can drive `agnes auth logout` and Settings can drive
`agnes auth login`.

Expert tools — the CLI log, the environment, the chat protocol inspector, the
one-shot runner and the diagnostics report — are **off by default**. They live
behind the "Expert mode" switch in Desktop settings (`Cmd+,`) and are meant
for debugging, not for everyday use.

## What it demonstrates

- **Chat** — one long-lived `agnes chat --jsonl` process per conversation: the
  web's empty state (greeting, orb, lead, composer, suggestion rows with their
  source), a streamed transcript whose tool calls fold into one "N steps" line
  per turn (the running step and its seconds while it works), the answer's
  `sources` block shown as Sources chips and a collapsible Assumptions row
  with each assumption's origin and why, and
  follow-up chips, a Files drawer, Copy transcript, Copy, Ask again, Stop, file
  upload, and resume of any conversation the CLI reports.
- **Chats** — every conversation (not just the sidebar's Pinned/Recent slice),
  with an archived filter and per-row actions (pin, rename, archive, delete).
- **Library** — the web's tabs, sections, columns, and structured access
  model, replacing the desktop's old Marketplace screen. Search, a filter
  subset, sort, list/grid, and "+ Add" (including file upload) live in one
  toolbar; a row opens a detail sheet fetched from `library show`.
- **Agents** — the web's bands and cards: opening Chat with an agent, jumping
  to the web agent builder to manage one, and refreshing the list when the
  app regains focus.
- Account controls: the user menu shows who the CLI is signed in as (`agnes
  whoami`) and offers Sign out / Sign in, both run through the CLI. An
  expired or missing credential shows one "Sign in to Agnes" state everywhere
  instead of empty lists on every screen.
- Finds `agnes`, shows its version, and gives a clear executable-path/health
  state when the CLI or a request is unavailable. A CLI too old for a given
  surface shows "Update the Agnes CLI" for that surface only, never a raw CLI
  usage error (see [Minimum CLI version](#minimum-cli-version)).
- Renders agent Markdown as native selectable macOS content: headings, inline
  emphasis/code/links, lists, quotes, fenced code blocks, dividers, and
  horizontally scrollable tables.

The longer product direction is captured in the
[desktop/web IA parity spec](../../docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md)
and the earlier
[Agent Cockpit PRD](../../docs/superpowers/specs/2026-08-15-agnes-desktop-agent-cockpit-prd.md).

## Prerequisites

- macOS with Xcode or the Xcode Command Line Tools (Swift 6).
- Agnes CLI installed and configured for an Agnes instance. Verify the CLI
  before launching the app:

  ```bash
  agnes --version
  agnes whoami --json
  agnes library list --limit 1 --json
  ```

The app reuses that CLI configuration. Do not pass a token to the app or put a
token in a command line.

## CLI contract

The client invokes existing commands directly with argument arrays and no
shell. Read operations use JSON so the native UI can render their data:

```text
agnes --version
agnes whoami --json
agnes status --json
agnes auth status --json | agnes auth login | agnes auth logout --json
agnes library list [--tab …] [--section …] [--query …] [--filter …] [--sort …] [--in-stack] [--limit N] [--cursor C] --json
agnes library show <kind> <id> --json
agnes library add|remove <kind> <id> --json
agnes library upload <path> --json
agnes search <term> --limit N --json
agnes agent list --json
agnes chat suggestions --json
agnes chat sessions [--limit N] --json
agnes chat sessions pin|unpin|rename|archive|unarchive|delete <id> --json
agnes chat sessions files <id> --json
agnes chat sessions files download <id> <file-id> --to <path>
agnes chat transcript <id> [--json]
agnes chat --help                                   (once per CLI: does it offer --new?)
agnes chat --agent <slug> --jsonl [--new]           (New chat always passes --new when offered)
agnes chat --session <session-id> --jsonl
agnes chat --agent <slug> --once <prompt> --json    (Expert mode only)
```

CLI output is treated as data, never as instructions. The process adapter keeps
draining both pipes but retains at most 8 MiB stdout and 1 MiB stderr per
command; an overflow is surfaced as an incomplete/error state instead of
growing desktop memory without a bound. The app never uses `sh -c`, does not
interpolate a shell command, and does not log secrets. Raw run JSON (in
Expert mode) is displayed only for inspection and remains in memory for
the life of the app process.

### Loading and cancellation

Browse loads are owned by their model, not by the view on screen. A view asks
`ensureLoaded(executable:)`, keyed by the workspace, the executable and the
query: an identical request already in flight is joined rather than
re-spawned, a changed query supersedes the older one (latest wins), and
navigating away never cancels a load that is already running, so leaving a
page mid-load no longer surfaces the CLI's `KeyboardInterrupt` exit as an
error. `refresh(executable:)` is the explicit reload (a button, a filter
change, a mutation), and `RefreshCoordinator`'s sweeps use
`refreshSharingInFlight(executable:)`, which joins an identical in-flight load
instead of racing a second process. Owned loads are cancelled on sign-out, a
workspace change and quit. `AgnesCLIClient` checks cancellation before it
spawns and again when the child returns, before it reads the exit status, and
reports any cancelled call as `CancellationError`; every browse model ignores
that error without touching its data or its error message. A load cancelled
or superseded while in flight publishes nothing, even when its CLI call later
succeeds, and a new Library search term drops the old term's answer at once.

A refresh sweep reads the account first, then runs every other load side by
side. The composer's agent list is one shared load: until it has arrived, a
new chat's first message or suggestion waits for it, and "No default agent is
available yet" appears only once the list has loaded without one.

### Capabilities

The account's `features` object from `agnes whoami --json` is read as one
tri-state per key (`Capability` / `CapabilityState` in
`Models/AccountModels.swift`): `on`, `off`, or `unknown` when the key is
absent because the server predates it. Unknown never means off: a rail entry
or menu item that opens in the browser stays visible, and a native destination
whose capability is unknown falls back to its web page (Agents opens `/agents`
in the browser). The rail's rows and sections are data
(`Models/RailLayout.swift`), so a later native page replaces a browser row by
changing its target there.

### Expert mode

With Expert mode on, the rail gets an **Expert** section whose "Expert tools"
row opens a window with four tabs:

- **CLI log** — the last 200 invocations (and at most 2 MiB): command path,
  redacted arguments, start time, duration, outcome (running, ok, failed,
  cancelled, timed out), exit status, the typed error code, stdout byte count
  and a 2 KiB stderr tail. Prompt text, message bodies, file paths, tokens and
  any value after a content-carrying flag are replaced with
  `<redacted:N chars>` before an entry is kept (`Services/CLIRedaction.swift`),
  including the one-shot runner's prompt. "Capture responses for 5 minutes"
  keeps the redacted JSON of read commands and turns itself off. Nothing is
  re-run to show output, and the log is cleared on sign-out and on a
  workspace change.
- **Environment** — app version, CLI path and version, server URL and
  instance id (`agnes status --json`), credential kind, signed-in account,
  every capability with its tri-state, conversation slots, the last
  successful load per surface with its staleness, running CLI calls, and a
  read-only "Check connection" (`agnes status --json` + `agnes whoami
  --json`, timed).
- **Chat protocol** — the chat inspector for the open conversation and the
  one-shot runner, labelled as a real, potentially billable agent run with
  the user's normal authority.
- **Diagnostics** — "Copy diagnostics" puts an allowlisted report on the
  clipboard (`Services/ExpertDiagnostics.swift`): versions, capabilities,
  outcome counts and recent failures with error codes and durations, ids and
  email pseudonymized. It never carries prompts, replies, tool data, document
  bodies, file names, tokens, cookies or signed URL parameters.

Expert tools only read; the one exception is the one-shot runner, which
starts a real, possibly billable agent run. Expert mode adds no other
mutation and no arbitrary CLI execution.

### Icon and theme

`scripts/build-app.sh` derives the `.iconset` from `App/AppIcon-1024.png`
with `sips` and builds `Contents/Resources/AppIcon.icns` with `iconutil`;
nothing generated is committed. The rail's brand mark is
`Sources/AgnesDesktop/Resources/AgnesOrb.png`. `Views/AgnesTheme.swift`
carries the web's paper tokens for light mode and its navy dark palette, each
colour resolved per appearance; Settings → Appearance picks System (default),
Light or Dark. Type is the system font at the web's sizes.

### Minimum CLI version

Every command above requires a minimum CLI release, tracked one row per
command in [`CLIRequirements.swift`](Sources/AgnesDesktop/Services/CLIRequirements.swift)
(`CLICommandRequirement` → `AgnesCLIVersion`). A CLI whose reported
`--version` (or an unreadable one) does not satisfy a command's requirement
never shows that surface's data as empty — it shows "Update the Agnes CLI"
scoped to that one surface, so e.g. an older CLI without `chat sessions
files` hides only the Files drawer while the rest of Chat still works.

### Browser and deferred surfaces

Some rows deliberately open the web instead of rendering natively, and some
web surfaces have no desktop equivalent yet. This is spec 3.7's surface
matrix, browser and deferred rows only (every other row there is native);
every "browser" row below opens through `WebLinkOpener`, never a raw
`NSWorkspace` call elsewhere (`LinkOpeningGuardTests` enforces that in the
test suite).

**Opens in your browser:**

- Library file and collection pages, peek, matching files (`/library/{slug}…`)
  — a Library row's `detail_path` (`Views/LibraryView.swift`,
  `Views/LibraryDetailSheet.swift`).
- Semantic-layer browser (`/semantic-layer`) — reached the same way, when a
  row's `detail_path` points there.
- Build a skill / plugin / agent template (`/skills?type=…`) — Library's
  "+ Add" menu (`Views/LibraryView.swift`'s `buildSkill` / `buildPlugin` /
  `buildAgentTemplate` paths).
- Agent builder, New agent, Delete, schedules, webhooks, memory (the server
  refuses PATs for these) — an Agents card's Manage / New agent / Delete
  actions (`Views/AgentsView.swift`).
- Onboarding card: native as a card, but its individual steps open the
  browser (5.5 `journey`) — the rail's Getting started card
  (`Views/RailView.swift`, `Vocabulary.Path.howItWorks`).
- Inbox, Artifacts, Apps and Wallet — rail rows marked with an "opens in
  browser" glyph until their native pages land (`Models/RailLayout.swift`).
- Agents, when the server does not report `can_agent_profiles` (an older
  server) — the same rail row, pointed at `/agents`.
- Profile, Change password (only with password auth), My connections, What
  Agnes remembers, My watches, Your artifact agent, My reports, Activity
  center, Documentation, What's new, News and Take {brand} to your tools
  (`Vocabulary.Path.howItWorksConnect`) — the account menu
  (`Views/UserMenuView.swift`, items from `RailLayout.accountMenu`).

**Deferred** (present on the web, absent here):

- The `/` skills menu (`GET /api/chat/skills`).
- Library filters beyond kind / not-added / yours-or-shared
  (`GET /library/facets/*`) — the toolbar's Filter menu stays the v1 subset;
  the web's remaining facets are not offered at all, not even as a
  "more filters on the web" link.
- Start over onboarding (`PUT /api/chat/journey`).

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
  Expert-mode inspector;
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
  One-shot runs (Expert mode's One-shot window) get their own, much
  smaller escalation — SIGINT, then bounded SIGTERM/SIGKILL, ~6s worst case
  (`AgentRunShutdownEnvelope.worstCase`) — folded into the same coordinator
  deadline rather than awaited separately and unboundedly. Whichever finishes
  last, `applicationShouldTerminate` always replies exactly once, worst case
  with the outcome recorded as forced;
- an uncertain session offers "start a new conversation" as the safe recovery,
  and sending stays disabled until the marker is explicitly resolved.

Approval and question cards, and generated-artifact downloads in the Files
drawer, are gated on the signed-in account's reported capabilities: an older
CLI/server shows the notice named in the surface matrix above ("Update the
Agnes CLI to see generated files") instead of a half-working card, while an
uploaded file always appears regardless of CLI age.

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

## Sync behaviour

`RefreshCoordinator` (spec 3.9) is the one place that decides what refreshes,
when, and what a workspace (account) change invalidates first — no screen
runs its own timer. A refresh fires for one of four reasons:

- **foreground** — the app regains focus (including a return from the
  browser, e.g. after "Manage agent");
- **timer** — every `RefreshCoordinator.visibleRefreshInterval` (60s) while a
  screen is on screen;
- **mutation** — right after a local action that changes server state (add,
  remove, pin, rename, archive, upload, sign in/out);
- **workspaceChanged** — the signed-in account or instance changes, which
  invalidates every browse model's cache before anything re-fetches.
  `WorkspaceKey` (`Models/AccountModels.swift`) is `(accountId, instanceId)`
  only — re-authenticating as the *same* account on the *same* instance
  keeps the same key and is therefore NOT an invalidation on its own,
  despite `AccountIdentity.credential` sitting right next to the
  `workspaceKey` computed property in that file.

The currently open Chat conversation is reconciled against every refresh
regardless of which destination is on screen, so a rename or delete made on
the web shows up in the desktop within one cycle (60s, sooner on
foreground), and starting a turn on the web for a conversation the desktop
has open surfaces as "Agnes is answering this conversation elsewhere; wait
for it to finish" the next time the desktop tries to send.

## Vocabulary generation

Every user-facing string the desktop and the web share lives in
[`clients/shared/vocabulary.json`](../shared/vocabulary.json), one entry per
chrome string with the web location it is used at. `Generated/Vocabulary.swift`
is generated from that file by
[`scripts/gen-vocabulary.sh`](scripts/gen-vocabulary.sh) — do not hand-edit
the generated file. Run it after any change to the JSON:

```bash
clients/macos/scripts/gen-vocabulary.sh
```

It validates the catalog before writing anything (no duplicate key, no empty
`text`, every `{placeholder}` in `text` matches a declared `vars` entry) and
exits non-zero with the offending key on stderr on any violation, writing
nothing. `VocabularyTests` fails the suite on any user-facing string literal
found directly in a `View`, so a new piece of UI copy is added to the JSON
and regenerated rather than typed inline; `Models/VocabularyAliases.swift`
holds the small set of desktop-specific aliases (e.g. `desktopUpdateCLI` for
the generator's `desktopUpdateCli`) that keep call sites readable without
changing the JSON key.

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
  real `agnes chat --jsonl` child, and separately `agnes whoami` / `agnes
  library list` / `agnes search`, against `tests/chat_jsonl_fake_server.py`
  end to end. Prerequisites: a Python virtualenv with the repo's dependencies
  installed and an `agnes` executable on `PATH` (or discoverable the same way
  the app itself finds one) new enough to satisfy
  [Minimum CLI version](#minimum-cli-version) above. Skipped by default
  because a plain `swift test` cannot assume either exists.

  ```bash
  AGNES_DESKTOP_INTEGRATION=1 swift test --package-path clients/macos \
    --disable-sandbox --filter ChatIntegrationTests
  ```

- `AGNES_SKIP_SLOW_TESTS=1` skips `StrictConcurrencyTests`' from-scratch
  build (~35-75s) during local inner-loop iteration; CI always runs it
  unset.

## Manual acceptance checklist

Run side by side against a live instance: the web app open in a browser next
to the desktop app, both signed in as the same account. One numbered item per
release gate.

1. Sign in, then sign out from the user menu; confirm the copy names the
   scope, and that every screen then shows "Sign in to Agnes" rather than an
   empty list.
2. Rail order, labels and the collapsed strip match the web for the same
   account; Agents is absent for an account with `can_agent_profiles` off, and
   opens in the browser against a server that does not report it.
3. Library tabs, sections, columns, sort and the Access cell match the web
   row for row for the same account, including a locked row's reason label.
4. Add and remove a Library row; the web shows the same membership after a
   reload, and the chat suggestions refresh.
5. Upload a file from Library "+ Add"; it appears under Artifacts in both
   clients.
6. Agents bands and cards match the web; Chat opens a conversation with that
   agent; Manage agent opens the web builder and the list refreshes when
   focus returns.
7. A web-created agent-less conversation is resumed and continued in the
   desktop (#2487).
8. An approval and a question are answered from the desktop (#2489); with an
   older CLI the same conversation instead shows #2488's behaviour and no
   half-working card.
9. A generated artifact is downloaded from the Files drawer; with an older
   CLI the drawer shows only uploaded files plus "Update the Agnes CLI to
   see generated files".
10. Cancel and uncertainty flows from #2488 still behave as their README
    section describes.
11. Rename and delete a conversation on the web; the desktop reflects both
    within one refresh (60s or sooner on foreground).
12. Start a turn on the web for the conversation the desktop has open;
    sending from the desktop shows "Agnes is answering this conversation
    elsewhere; wait for it to finish."
13. Copy transcript copies the whole thread, not the capped in-memory
    history.
14. Turn Expert mode on: the Expert menu, the rail's Expert section, the
    Expert tools window, the One-shot run window and the chat inspector
    appear. Start a run, turn the switch off: the one-shot window and its
    Stop survive until the run ends, the menu does not.
15. Open Library and switch to Chat before it finishes loading: no "exited
    with status 2" error appears, and Library shows its rows when reopened.
16. Switch Settings → Appearance between Light and Dark: every window follows,
    and the rail, chat and composer keep their contrast.

## Build a local app bundle

```bash
scripts/build-app.sh
```

The script writes `Agnes.app` under `clients/macos/dist/` for the host
architecture and ad-hoc signs the finished bundle. `--universal` builds arm64
and x86_64 into one binary; `--version X.Y.Z` and `--bundle-version N[.N[.N]]`
set `CFBundleShortVersionString` and `CFBundleVersion`.

## Distribution

Every official server image (a push to `main`, a version tag, a manual run of
`release.yml`, and every `image-rich.yml` build) carries the app. The
reusable workflow `.github/workflows/macos-app.yml` runs
`scripts/package-app.sh` on `macos-15`, which builds the universal bundle,
checks both architectures with `lipo`, zips it with
`ditto -c -k --keepParent` into `Agnes-macOS.zip` and writes
`Agnes-macOS.json`:

```json
{"version": "1.6.0", "build_id": "2026.10.18765432109", "bundle_version": "18765.432109",
 "source_sha": "<commit>", "sha256": "<zip digest>", "size": 6015082,
 "architectures": ["arm64", "x86_64"], "min_macos": "14.0"}
```

`version` is the release version from `pyproject.toml`. `CFBundleVersion` is
the Actions run id split into two integers (run id div 1,000,000 and mod
1,000,000), so it grows with every build of every publishing workflow and
each component stays small. The image build downloads both files into
`desktop-dist/` at the repository root, the image's `COPY . .` places them at
`/app/desktop-dist/`. A failed, cancelled or timed-out macOS build (the job
stops after 30 minutes) never blocks the image: it is published without the
app, the metadata endpoint reports `available: false`, and the run carries a
`::warning::` plus the job-summary line "Official image published WITHOUT the
macOS app (macos-app: <result>)". `scripts/ci/check_desktop_dist.sh` makes that
call, also dropping a zip that does not match its metadata. A feature-branch image, a local `docker build` and an `image-rich.yml` build of a ref older than `scripts/package-app.sh` carry no app.

Downloading is off until an admin turns on the `desktop_app_download` switch
in `/admin/server-config`. Then a signed-in person gets it from the
**macOS app** block on `/how-it-works#cli` or with `agnes desktop download`,
which checks the SHA-256 and size before saving. `GET
/api/desktop/macos/latest` describes the build and `GET
/desktop/macos/{sha256}/Agnes-<version>-macOS.zip` serves only that digest.
An image without the app reports `available: false`.

The app is ad-hoc signed only: it is not Developer ID signed or notarized, so
macOS asks the person to allow it once in System Settings → Privacy &
Security. Any CLI that satisfies [Minimum CLI version](#minimum-cli-version)
works with it; the CLI from the same instance always does.
