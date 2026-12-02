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
  source), a streamed transcript that shows "Working…" with the seconds
  since sending right after your message, whose tool calls fold into one
  "N steps" line per turn (the running step and its seconds while it works),
  the answer's `sources` block shown as Sources chips and a collapsible Assumptions row
  with each assumption's origin and why, and
  follow-up chips, a Files drawer, Copy transcript, Copy, Ask again, Stop, file
  upload, and resume of any conversation the CLI reports.
- **Chats** — every conversation (not just the sidebar's Pinned/Recent slice),
  with an archived filter and per-row actions (pin, rename, archive, delete).
- **Library** — the web's tabs, sections, columns, and structured access
  model, replacing the desktop's old Marketplace screen. Search, a filter
  subset, sort, list/grid, and "+ Add" (including file upload) live in one
  toolbar; a row opens a detail sheet fetched from `library show`.
- **Agents** — the web's bands and cards: Chat continues your main
  conversation with the agent, Details opens a sheet with your standing
  instructions for it (add, edit, remove, undo the last change) and a link to
  its schedules and runs on the web, Manage jumps to the web agent builder,
  and the list refreshes when the app regains focus.
- **Agents rail section** — above Chats, your main conversation with each
  agent (`agnes chat conversations`), the personal agent first and marked. An
  agent with an unread main conversation or topic reads bold with a dot; the
  disclosure lists its open topics with their own dots, "+" opens a topic,
  a topic's menu renames or closes it, and All topics lists open and closed
  topics with Reopen. See [Agent conversations](#agent-conversations).
- **Inbox** — a native two-pane page (list | detail) with Needs you and
  Updates tabs and their counts, grouped by kind like the web; see
  [Inbox](#inbox).
- **Artifacts** — a home with Continue reading, Spaces and a grid or list of
  cards with preview images, the web's views, search, filters and sort; an
  in-app reader with Pages, Back/Forward, Space indexes and a comments
  inspector; and the Details sheet for versions, Watch and a text view; see
  [Artifacts](#artifacts) and [Reader](#reader).
- **Channels** — a rail section below Agents with your team channels, and a
  native channel view: team topics, the topic's messages, Mark done and
  Reopen, a message box that asks the channel's agent only when you choose
  to, and the agent's working state with Stop; see [Channels](#channels).
- Account controls: the user menu renders from the account state
  (`AccountModel.State`), never from whether an identity happens to be loaded.
  `agnes whoami --json` is the one authoritative probe, and its outcome maps
  to the state as follows:

  | CLI evidence | State | Menu offers |
  |---|---|---|
  | typed `not_signed_in` / `credential_expired` | signed out: the full-pane "Sign in to Agnes" | Sign in (runs `agnes auth login`, which opens the browser) |
  | typed `credential_rejected` | rejected: an "Access rejected" pane with the server's reason | Sign in, Try again, Sign out |
  | `request_failed` (5xx, non-auth 4xx), `source: cached_token` (timeout, DNS, connection) | unavailable: a "Can't reach <host>" banner above the content already loaded, retried after 5, 15 and 30 s, then with every regular refresh while the window is open | Try again, Sign out |
  | invalid JSON, crash, untyped nonzero exit (a malformed stored token included) | CLI unavailable: a banner | Sign in, Try again |
  | missing executable, too-old CLI | CLI unavailable: a banner | Try again |
  | cancellation | unchanged | — |

  The probe runs on focus, on Try again and on the 60 s cadence in every
  state, signed out included, so a sign-in done in a terminal heals the app on
  its own; content refreshes run only when the probe did not end signed out,
  rejected or unavailable. While unavailable or CLI unavailable, `identity`
  keeps the last confirmed one (`lastConfirmedIdentity`), so the rail's
  sections, the Inbox row and capability-gated content do not jump, but only
  while the CLI's own local output positively confirms the same workspace:
  `agnes status --json` reporting the same `(account_id, instance_id)`, or,
  when it cannot reach the server, the same `profile` and `api_url` as the
  status read at sign-in (and, for whoami's `cached_token` answer, the same
  email too). When that cannot be confirmed, after sign-out or a rejected
  credential, the identity is dropped and the workspace's cached data is
  purged.
  A typed authentication error from any other command
  re-runs the probe instead of signing out, so a late error from an earlier
  login cannot overwrite a newer one. `agnes auth status` is not used for this:
  it exits 0 when signed out and reports `verified: null` when it could not
  check. The account state is always the state of the active Server (one CLI
  profile); see [Several servers](#several-servers).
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

## Architecture

The package has two library-style layers and one executable:

- `Sources/AgnesCore` (library product `AgnesCore`, macOS 14 and iOS 17): the
  transport-independent chat code, Foundation only and without resources
  (except `Passages/`, which also uses WebKit and Observation). It
  holds the AG-UI event decoding (`AGUIEvent`), the transcript model
  (`TranscriptItem`) and the reducer that applies events to it
  (`TranscriptReducer`), the markdown parser, interactive cards, tool-step
  grouping, the agent conversation rows, `JSONValue`, the generated
  `Vocabulary`, the platform-neutral colour tokens (`AgnesPalette`) and the
  passage engine both apps' readers share (`Passages/`: `PassageText`,
  `PassageScript`, `PassageReader`; see the iPhone README, *Passages in the
  reader*). An
  iPhone app links this and supplies its own transport and views. CI builds it
  for the iOS Simulator so it cannot grow a macOS-only dependency.
- `Sources/AgnesDesktop` (the app): everything that spawns or talks to the
  CLI (`AgnesCLIProviding`, `ChatSessionRunner`, the `--jsonl` records), the
  view models, and every AppKit and SwiftUI view. `AgnesTheme` bridges
  `AgnesPalette` to `Color`; fonts, images and `AgnesTheme.resourceURL` stay
  here, because `AgnesCore` has no resources and `Bundle.module` is banned.
- `Sources/ChatFakeChild`: a scripted stand-in for the CLI used by tests.

`TranscriptReducer` keeps no reference to a view or a process: the host passes
the items array to each call, decides when to publish (`flushBufferedText`
coalesces streamed text), and acts on the returned `TranscriptEffects` (cards
to time out or retire). `ChatModel` is one such host.

## Prerequisites

- macOS with Xcode or the Xcode Command Line Tools (Swift 6).
- For a packaged app nothing else: it carries its own CLI (see
  [Bundled CLI](#bundled-cli)). For `swift run` and for bundles built with
  `--no-cli-runtime`: an Agnes CLI installed and configured for an Agnes
  instance. Verify the CLI before launching the app:

  ```bash
  agnes --version
  agnes whoami --json
  agnes library list --limit 1 --json
  ```

The app reuses the CLI's configuration, bundled or not. Do not pass a token to
the app or put a token in a command line.

### Bundled CLI

A packaged app resolves its CLI in this order (`Services/ExecutableLocator.swift`):

1. the executable chosen in Settings. A path that is set but not executable is
   an error naming it; nothing else is tried;
2. the bundled launcher `Contents/Resources/cli/bin/agnes`, when `Info.plist`
   has `AgnesBundledCLI = true`. A launcher or interpreter that is missing is
   reported as a damaged installation (download the app again), never replaced
   by a `PATH` lookup. An Apple Silicon or Intel package carries one runtime
   tree, so a tree missing for the architecture the app process runs as is told
   apart from damage: the app names the version to download, and for an Apple
   Silicon package started under Rosetta (`sysctl.proc_translated`) it says to
   open the app without Rosetta;
3. a search of `PATH` and the usual directories, only for builds without a
   bundled runtime.

Signed out with no instance configured (`agnes auth status --json` reports
`"server": null`), the signed-out pane asks for the instance address, validates
it (https, or http only for localhost, 127.0.0.1 and [::1]; no credentials,
path, query or fragment) and runs
`agnes --profile <profile> auth login --server <origin>`. The CLI owns the PKCE
flow and the token. A CLI that does not report `server` at all behaves as before.

`agnes://connect?server=<origin>` (declared in `Info.plist`) proposes a
sign-in. The whole outer URL is validated (scheme, host `connect`, no path,
exactly one `server` item, no fragment or credentials, then the origin by the
rules above) and the app always shows a confirmation. It re-reads
`agnes profile list --json` and `auth status` first, and decides against the
active Server:

| The link names | The app offers |
|---|---|
| no server configured on the active profile | Sign in, on the active profile |
| the active Server, signed in | nothing; it only brings the window forward |
| the active Server, signed out | Sign in |
| a Server another profile is signed in to | Switch to it; nothing is signed in or out |
| a Server another profile has, signed out | Sign in on that profile, then switch to it |
| a Server no profile has | Add it: a new profile named after the host, signed in, then made active |

No case replaces the sign-in of an existing profile, so the other Servers stay
signed in. When confirmed, the decision is made again and a changed answer is
shown instead of acted on. Links arriving while a sign-in runs are ignored. The
link never carries a code or token and is not an authorization callback. A CLI
without `agnes profile list` keeps the earlier single-server behaviour: for a
different instance it names the CLI profile, the current account and instance
and runs `agnes --profile <profile> auth login --server <origin> --replace`.

### Several servers

The app can be signed in to several Servers at once and shows one at a time.
Each Server is one Agnes CLI profile (`agnes profile list --json`); the CLI
stays the only writer of credentials. The rail's brand row is the server menu:
every profile with a server (host, email, a check on the active one and, with
more than one Server, its Needs you count from
`GET /api/notifications/unread-count`), then Add server… and Sign out of
<host>. A profile whose sign-in is missing, belongs to another server, or was
answered 401 by a REST call shows Sign in again instead.

- **Active profile.** The app keeps its own choice in its defaults
  (`agnesActiveProfile`) and never changes the CLI's default profile. On first
  launch it adopts the profile the CLI itself resolves (`active` in
  `agnes profile list`); a stored profile that no longer exists (removed with
  `agnes profile remove` in a terminal) falls back the same way and is
  replaced at the next refresh. While the active profile has no server yet
  (a first sign-in), every refresh reads the profile list again, so the REST
  surfaces get the account as soon as the CLI recorded the server. The app's
  built-in CLI runs `profile list` and refuses the other `profile`
  subcommands (`cli/edition.py`, `APP_EDITION_SUBCOMMANDS`).
- **Every command is bound.** `AgnesCLIClient` prefixes every command with
  `--profile <active profile>` (a global option the CLI strips before
  dispatch), read when the command starts: `agnes --profile work whoami --json`.
  `agnes --version` and `agnes profile list --json` run unbound. A sign-in runs
  `agnes --profile <name> auth login --server <origin>` for the profile it signs
  in, sign-out `agnes --profile <active> auth logout --json`. The chat child is
  spawned as `agnes --profile <active> chat … --jsonl` and keeps that profile
  for its whole life.
- **Switching.** Choosing a Server binds the new profile, drops the account
  state and announces a workspace change at once, synchronously, so every
  cache is invalidated, the chat child of the old Server is shut down and any
  result still arriving from it is dropped by the existing workspace fences;
  then `whoami` runs for the new Server and the usual sign-in sweep reloads
  every page. The window subtitle and the brand row name the active Server.
- **Add server.** Asks for the address (the same validation as above), reuses
  a profile that already has that Server, reuses the active profile when it has
  no server yet, or derives a new profile name from the host
  (`agnes.example.com` becomes `agnes-example-com`, `-2` and on when that name is
  taken, valid by the CLI's own name rule), runs the browser sign-in with a
  Cancel, and makes it active only after it succeeded.
- **REST reading surfaces.** `Sources/AgnesCore/Remote` holds the
  platform-neutral REST client the new reading surfaces use: `AgnesAccount`
  (profile, origin, email), `AgnesProfileTokenReader`, which reads that
  profile's `token.json` fresh for every request (`$AGNES_CONFIG_DIR` or
  `~/.config/agnes`, `profiles/<name>/` for a profile other than `default`) and
  refuses it when its `server` is not the profile's origin, and
  `AgnesRESTClient`: bearer auth, `X-Agnes-Client: macos`, a cookie-less
  ephemeral session, the token dropped on a cross-origin redirect, typed errors
  (not signed in, unauthorized, forbidden, not found, conflict, server,
  offline, too large, decoding) and the artifact, Space, cover, embed code,
  recent-artifacts, by-share, by-code and comment endpoints with lenient JSON
  models, plus the reader's link classification, embed URL and navigation
  policy and the list query building, ported from the iPhone app. The token is never logged, never
  put in a URL and never given to page JavaScript.

## CLI contract

The client invokes existing commands directly with argument arrays and no
shell. Read operations use JSON so the native UI can render their data:

```text
agnes --version
agnes profile list --json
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
agnes chat conversations --json
agnes chat conversation read --seq N --json -- <agent-slug>
agnes chat topic read --seq N --json -- <topic-id>
agnes chat topics [--closed] [--cursor C] --json -- <agent-slug>
agnes chat topic new --json -- <agent-slug> <title>
agnes chat topic rename --json -- <topic-id> <title>
agnes chat topic close|reopen --json -- <topic-id>
agnes notifications list --needs-you|--updates --limit N [--before C] --json
agnes notifications count --json
agnes notifications read --json -- <id> | read --all --needs-you|--updates --json
agnes notifications unread --json -- <id>
agnes notifications seen --json
agnes agent instructions list --json -- <agent-slug>
agnes agent instructions add --json -- <agent-slug> <text>
agnes agent instructions edit --json -- <agent-slug> <instruction-id> <text>
agnes agent instructions remove --json -- <agent-slug> <instruction-id>
agnes agent instructions undo --json -- <agent-slug> <revision-id>
agnes artifact list --view all|mine|shared [--watching] [--status draft|final] --sort updated|created|title --limit N --offset O --exclude-trashed --envelope --json [-- <search>]
agnes artifact show --json -- <artifact-id>
agnes artifact versions --json -- <artifact-id>
agnes artifact comments --json -- <artifact-id>
agnes artifact comment --file <private temp file> [--thread <thread-id>] --json -- <artifact-id>
agnes artifact read --limit 200000 --json -- <artifact-id>
agnes artifact channel list --json
agnes artifact watch add --channel <channel-id> --json -- <artifact-id>
agnes artifact watch list --json -- <artifact-id>
agnes artifact watch remove -- <artifact-id> <watch-id>
agnes channel rail --json
agnes channel show --json -- <channel-id>
agnes channel thread list [--closed] --json -- <channel-id>
agnes channel member list --json -- <channel-id>
agnes channel thread create --json -- <channel-id> <title>
agnes channel thread close|reopen --json -- <thread-id>
agnes channel messages <thread-id> --after-seq N --limit N --json
agnes channel post [--file <0600 temp file>] --json [--ask] -- <thread-id> [<text>]
agnes channel read <thread-id> --seq N --json
agnes channel turn [--stop] --json -- <turn-id>
agnes <command path> --help                          (once per CLI binary, see below)
```

Free text (a topic title, an instruction) always follows `--`, so a title
that starts with `-` is never read as an option. The CLI log redacts those
positional values by position, whatever their length or shape, and keeps the
slugs and ids around them.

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
side: the chat sessions, the agent list, the agent conversations, the inbox
counts, the channel rail and the artifacts probe never wait on each other.
Until the account has answered the rail keeps the slots of Inbox, Artifacts
and Agents as placeholder rows, and the Agents, Channels and Chats sections
show two (Chats three) placeholder rows until their own first load lands. A
section that failed shows its error; Agents and Channels are left out only
once a successful load returned nothing, the capability is off, or the CLI
lacks the command, so sections never reorder or jump as data arrives. The composer's agent list is one shared load: until it has arrived, a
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
`Sources/AgnesDesktop/Resources/AgnesOrb.png`. `AgnesPalette` (in `AgnesCore`)
carries the Agnes design system's colour roles (`ds-*` tokens, light and dark), and
`Views/AgnesTheme.swift` resolves each colour per appearance; Settings → Appearance picks System (default),
Light or Dark. Type is the system font at the web's sizes.

### Minimum CLI version

Every command above requires a minimum CLI release, tracked one row per
command in [`CLIRequirements.swift`](Sources/AgnesDesktop/Services/CLIRequirements.swift)
(`CLICommandRequirement` → `AgnesCLIVersion`). A CLI whose reported
`--version` (or an unreadable one) does not satisfy a command's requirement
never shows that surface's data as empty — it shows "Update the Agnes CLI"
scoped to that one surface, so e.g. an older CLI without `chat sessions
files` hides only the Files drawer while the rest of Chat still works.

The agent conversation, topic, inbox and standing-instruction commands are
gated by command availability instead of a version number (`CLIFeature` /
`CLIFeatureProbe` in the same file): a build of `main` carries a stamped
local version (`1.6.0+<build>`) that a version comparison cannot tell apart
from the release before them. Once per CLI binary (keyed by its path and
modification time), the app runs `agnes chat conversations --help`,
`agnes notifications count --help` or `agnes agent instructions list --help`
and accepts the feature only when the help's usage line names that command
(an older `agnes chat` routes an unknown word to its REPL and prints the REPL's
usage instead). Only a definite answer is cached: "No such command" or the
REPL's usage means missing, the command's own usage line means present; any
other failure is asked again on the next refresh. The app never sends a CLI a
command it lacks: without
`chat conversations` the Agents rail section is left out, without
`notifications count` the Inbox row opens the web Inbox (its tooltip says an
updated CLI brings it into the app), and without `agent instructions` the
Details sheet shows a one-line "Update the Agnes CLI" note in place of the
instructions. Artifacts runs `agnes artifact list --help` and needs it to
offer `--envelope`; without it the Artifacts row opens the web page. Channels
runs `agnes channel rail --help`; without the command the Channels section is
left out, with no error.

### Agent conversations

The Agents rail section shows when `can_agent_conversations` is on or
unknown; against a server that does not report it, a refusal of `chat
conversations` hides the section rather than showing an error, and a
successful listing with no conversations leaves it out too. Topic controls
follow `can_agent_topics`. The list refreshes with every `RefreshCoordinator`
sweep (60 s while the app is active, and on focus regain), immediately after
a topic change, a read acknowledgement and the end of a chat turn; one request
runs at a time, and after a failure the timer waits 1, 2, 4… minutes (capped
at 15) before trying again. Nothing refreshes in the background.

An agent row opens its main conversation with `--session <id>` when the rail
knows it, else `agnes chat --agent <slug> --jsonl` without `--new` (New chat
alone passes `--new`, when `agnes chat --help` offers it; that check is the
same once-per-binary `CLIFeatureProbe`). Main conversations and topics are
not listed by `chat sessions`, so every one the app opens is remembered as an
agent thread and never reported as deleted on the web.

Read acknowledgements follow the "never more than displayed" rule: the
conversation's `agent_post_seq` is taken from the same snapshot as the
messages (`SESSION`, or a `history` result), the app acknowledges at most that
value, only once the newest message is on screen and the window is key, and
never when the snapshot carried no counter. When the rail reports a newer
counter for the open conversation, the app first reloads the transcript with
the live child's `history` op and acknowledges what that snapshot carries. A
long conversation shows "Load earlier messages" at the top, paging backward
with `history`'s `before` cursor.

### Inbox

`can_notifications` on makes Inbox a native page; unknown keeps it a browser
link; off hides it. The badge is `notifications count`'s `needs_you`, with a
dot for `updates_unread`. Showing the page sends `notifications seen` (which
moves only the "new" count). Opening an item marks it read and shows its
details; Open routes a `/chat?session=` or `/chat?agent=` target (or a
`chat_session` target) to the native chat, and any other relative instance
path through the link opener; a URL that is not a relative instance path is
never opened. Mark all read is per tab and never marks anything handled.

### Artifacts

`can_artifacts` on plus a CLI whose `artifact list --help` offers
`--envelope` makes Artifacts a native page; on with an older CLI, or unknown,
keeps it a browser link; off hides it. The page talks to the active server's
REST API with the active profile's sign-in (see [Several servers](#several-servers)),
like the iPhone app, and the CLI is used only for the Details sheet.

The home has three parts. **Continue reading** (`GET /api/me/recent-artifacts`)
shows what you opened last, with a dot on the ones someone else changed since
you opened them (`changed_since_opened`; the same dot marks those cards in the
grid). **Spaces** shows up to eight Space tiles (`is_space=true`) and an All
Spaces view with a name search, only when `GET /api/page-data/artifacts`
reports `space_reader_enabled`. Then the main **grid or list** (the choice is
remembered) of `GET /api/artifacts`: All I can see, My work, Sent to me and
Watching; a debounced server-side search (Relevance joins the sort while
searching); the sort (updated, created, title); and the filters the iPhone
has, Space, Owner, Status, My label, Tag and Data, with the counts of
`GET /api/artifacts/facets` and the active ones as removable chips. A page
holds 48 cards and Load more asks for the next offset until `total`. Sent to
me keeps only rows sent to you directly, after the server paginated, so a
page whose rows are all hidden is followed by the next one (up to five pages
per load) and Load more stays offered while the server has more. With
Artifacts on screen and no reader open, the 60-second refresh reloads the
home in the background exactly as a manual reload does (the first page, plus
the paging past hidden rows), keeping the cards on screen until the answer
lands. Once you used Load more it stops, so the rows you loaded stay; a
search, a filter, Retry or bringing the app back to the front reloads as
usual and turns it on again. Without a REST account for
the active profile the home shows its failure state instead of loading.
All Spaces pages through every Space (200 a request) until `total`, with
its own generation, so a home refresh never orphans its load. A newer
query always wins: every load carries a generation and the account it was
asked for, and an answer for an older query or another server is dropped.
Every card shows its content preview image, title, owner, relative date, the
Final status, the open comments count and the Space badge. Keyboard: the
arrows move the selection, Return opens it, Cmd+F focuses the search. A
card's context menu offers Open, Open in browser and Details.

**Preview images.** `cover_url` is an authenticated, same-origin path. The
image is fetched with the REST client, decoded off the main thread into a
thumbnail of at most 960 pixels (a very large cover never holds its full
size in memory; the client refuses one over 4 MB), and kept in memory (240
images) and on disk under the app's Caches folder (`covers/`, trimmed to
256 MB once per launch). The key is a hash of server, profile and path, so two
servers with the same artifact id never share an image. Until it arrives, or
when it fails, a calm placeholder shows, never a broken image.

**Details** (the share menu in the reader, or the card's context menu) is the
CLI detail sheet: status, owner, sharing, the versions (`artifact versions`),
the comment threads (`artifact comments`), Watch, and "Read as text", which
shows `artifact read --json`'s agent text through the native Markdown
renderer. Watch adds a watch through the default watch channel
(`artifact channel list` → `default_channel_id`, then `artifact watch add
--events version,comment`); with no default channel it points to My watches
on the web; Stop watching removes every watch of yours on the artifact.
Opened from the reader, whose `GET /api/artifacts/{id}` has no `i_watch`, the
sheet reads `artifact watch list` first and offers Watch or Stop watching only
once it knows. A
comment's text never goes on the command line: it is written to a `0600`
temporary file passed as `artifact comment --file <path> [--thread T]` and
deleted as soon as the call returns. Links in the text view and the sheet's
comments go through `WebLinkOpener.artifactURL`, which accepts only an
`https` URL without credentials on the artifact's reader origin or the
instance's own origin.

### Reader

An artifact opens in the main content area, not in the browser. The toolbar
has Back and Forward (Cmd+[ and Cmd+]) across everything opened in this
reader, Pages and Space indexes included (Back on the first one returns to
the home), the title, a Pages menu (Home Page and every Page, only when the
artifact has Pages), the version shown, Reload (Cmd+R), the Comments toggle
with the open count, and a share menu: Copy link, Open in browser, Details.

Opening an artifact reads `GET /api/artifacts/{id}`, its Pages
(`/pages`) and, for the home, whether it is a Space whose home is its index
(`/space-index?limit=1`, `home_mode`). The version is the pinned one, else
the Page's or the artifact's head. The app mints an embed code
(`POST /embed-codes` with the purpose `view`, falling back to `embed` on a
422 or a 409 `artifact_viewer_disabled`, as the iPhone does) and loads
`<reader url>[/pages/<page>]/v/<version>/embed?c=<code>[&view=1]` in a
`WKWebView` with a non-persistent data store: the web view gets no bearer
token and no cookie of the app. Every load mints a new code, so Reload, Back
and a Page switch never reuse an expired one. A code is used once: when the
reader's web view is built again (back to Artifacts from another page) it
mints a fresh code for the same entry, Page and the version on screen
instead of loading the spent one; the entry stays unpinned, so a newer head
still shows the newer-version notice, and only Reload moves to the head. When
that version is gone (a 404), the restore falls back to the head like Reload. A main-frame answer that is not
a success shows the failure with Try again. The open is reported with
`POST /opened` once per artifact you move to. Every 60 seconds the reader
reads the head again; when it moved past the shown version (and the version
is not pinned) a banner says a newer version exists and offers Reload.

Navigation follows the iPhone's `ReaderPolicy`, ported as `RemoteReaderPolicy` (`Sources/AgnesCore/Remote/ArtifactLinks.swift`):
a link to another Page of the same artifact shows that Page in the reader; a
link to another artifact in any of its shapes (`/artifacts/<id>`,
`/artifacts/open?share=`, `/a/<words>`, `/p/<share>` on this server's reader
host) opens it in the reader and is pushed on Back/Forward (a share id or a
word code is resolved with `/api/artifacts/by-share/<id>` or
`/by-code/<words>`, a Page slug with `/pages/<ref>`); any other `https` or
`mailto` link opens in the browser through `WebLinkOpener.openExternal`;
nothing else navigates. Links that open a new window follow the same rules.
Loading, failure with Try again, no access (403 or 404), a missing Page, no
published version, a server without a reader host, an expired sign-in (with
Sign in again) and "Agnes is updating" (a 502-504 with `server_upgrading`)
each have a calm, plain-language state.

Artifacts opened from anywhere else in the app open in this reader when the
link belongs to the active server: Inbox items whose target is an artifact,
search results whose browser path is one, and artifact links in chat answers,
channels and comments. A link to an artifact on another server opens in the
browser.

**Spaces.** A Space whose home mode is `index` opens its native index
(`/space-index`, 50 at a time with Load more, `include_locked=true`), grouped
by label like the iPhone, with preview images; a locked item says so and can
request access in the browser. Any other Space home renders in the reader
with its Pages. With the Space reader switched off on the server the home
page renders instead and the Spaces shelf is hidden.

**Comments inspector.** The Comments toggle opens a panel on the right with
the threads of the artifact, or of the current Page
(`GET /comments?origin=comment[&page_id=]`), filtered by status (Open,
Addressed, Dismissed, with counts) and grouped "On passages" (with the quoted
passage, and a note when it has changed) and "On the whole document". Bodies
render as Markdown. You can reply, write a new comment on the document (to
the version shown) and, when the API allows you to, change a status:
an Editor marks addressed (`addressed_in_version` = the shown version),
dismisses or reopens; an author withdraws their own open comment
(`PATCH /comments/{thread}`). It says when you see only your own comments.
A link to a comment (`#rv-thread-<id>`, `#rv-reply-<id>`, `?comments=1`)
opens the inspector on that thread: when the thread is on another Page the
reader moves to that Page first (looked up with `all_pages=true`), the status
filter follows the thread, the thread is scrolled to and outlined, and a
thread that cannot be found says so. The inspector belongs to the document
on screen: while another one loads or fails it shows nothing and offers no
composer, so a comment can never land on the previous artifact. Hiding the
inspector keeps what you typed for the same document and Page; another
document, Page or account starts empty. A pending comment link is revealed
after whichever comments load succeeds first, a Try again included.
@mentions are not in this version.

**Passages.** `ReaderWebView` installs the shared `PassageScript` (content
world `agnes-passages`, one boolean selection message) and attaches the
reader's `PassageReader`; every navigation commit, web content process crash
and removal of the web view starts a new `PassageReader.generation`, so
nothing read from one document acts on the next, and the actions wait for
the load of the current attempt to finish. With text selected, **Comment on selection** appears in the
reader toolbar and at the top of the web view's context menu. The anchor
(`{exact, prefix, suffix}`, 2,000 and 32 characters, as on the web) is
captured when the action is chosen and bound to the artifact, Page and
version on screen; it is dropped if the reader moved to another document,
Page, version or load meanwhile. The inspector opens with the quote above
the comment box, read-only, and **Comment on the whole document instead**;
Post sends the selector with that version (`POST /comments {body, version,
page_id?, selector}`, a passage comment at most 10,000 characters) and
deselects the text; `422 anchor_not_found` keeps the text and says the
quote is not in this version. A selection the script cannot place (over its
text limits) is quoted into the document comment instead. While the
inspector shows the comments of the document on screen, their passages are
highlighted (CSS Custom Highlights in the isolated world); a single click on
one, not on a link or control, opens its thread in the inspector after 350
ms. The click point (view points divided by `pageZoom`, plus the scroll
read in the isolated world) is in the script's page coordinates.
**Show in text** on a passage thread scrolls to the passage and emphasises
it; when it is not in the text on screen, appears more than once, has
changed or is hidden, the thread says so.

Switching server, or another account signing in on the same profile (the
workspace change), closes the reader, clears the home and the comments and
drops every load in flight; covers are keyed per server and profile.

### Channels

The Channels section shows when `can_chat_channels` is on or unknown and the
CLI has `agnes channel rail`; off hides it, and against a server that does
not report the key a refusal of `channel rail` hides it too. It refreshes
with every `RefreshCoordinator` sweep (60 s while the app is active, and on
focus regain), one request at a time, waiting 1, 2, 4… minutes (capped at 15)
after a failure. A row reads `# name` with "with <agent>", a dot for unread
messages, an @ when an unread message mentions you, and "paused" / "hidden"
when the agent is paused or the history is sealed. New channel opens
`/channels/new`, Settings opens `/channels/<id>/settings`.

A channel view loads `channel show` and the open topics (`channel thread
list`; Done team topics adds `--closed`) side by side, then the selected
topic's messages; `channel member list` runs alongside them and again with
every refresh of the channel's details and topics, never holds up the view,
and a failed member refresh keeps the list that is shown. A topic loads its last 100 messages
(`--after-seq` = message count − 100, pages of 200 until `has_more` is
false); "Load earlier messages" reads the 100 before the first one shown.
Collapsing Done team topics drops their list, so expanding it again reads
it fresh. Leaving the channel (navigating to another destination) cancels a
refresh still in flight, discards its answer and drops the cached topics,
members and transcript; switching to another app is not leaving: it only
pauses polling, the transcript stays on screen, and coming back to the app
polls at once while the foreground sweep re-reads the channel and its topics
quietly. Coming back after leaving reloads
the channel (`channel show`, topics, messages) before anything is shown
again, so an access change in between is honoured, and a refusal (removed,
sealed, data access lost) purges what was shown. A topic whose first load
fails shows the error with Try again and keeps polling with backoff, so it
recovers on its own. After a read acknowledgement the rail drops the
channel's @ marker and refreshes at once, so the marker follows the server
rather than the unread total. A failed load of the channel or its topics shows the error with Try again;
"No team topics yet" appears only after a list that loaded empty. A topic
that another member marks done while it is open stays selected, read-only
with Reopen, even with Done team topics collapsed.
Messages are kept by `seq`, so a page that overlaps what is shown adds
nothing twice. The agent's answers render through the native Markdown
renderer; system notes (`turn_failed:<code>` and the like) show as one line.
Links inside them open only on the instance's own host.

While the view is on screen and the app is active, the topic is re-read with
`channel messages --after-seq <newest>`: every 5 s while an agent turn runs
or for 30 s after posting, every 20 s otherwise, doubling (up to 8×) after a
failure; nothing is polled when the view is hidden or the app is in the
background. After three failed refreshes the topic says so and stops showing
another member's turn as running.

Plain text is a message to the team. The post carries `--ask` only when the
text names the agent as `@<agent-slug>` (the server's own mention rule) or
"Ask <agent>" is ticked; the choice is disabled, with the reason, while the
agent is answering, the topic is done or the agent is paused. The turn a
post returns is followed with `channel turn <id>` on every poll: done clears
it, failed / cancelled / refused shows that outcome (until the server's own
note for that turn arrives), and three failed status reads or fifteen
minutes of "running" show that the status could not be read, so the working
row never spins forever. Stop (`channel turn --stop`) is offered to the
person who asked and to owners and managers. A refused post counts as posted
only when the CLI's error carries the stored message (its `message` object
with a `seq`): then the message is shown, the draft is cleared and the topic
says "Your message was posted." with the reason. Any other refusal keeps the
draft and says the message was not posted. A failure that is not a server
refusal (a lost answer, a timeout, a crashed process) is uncertain: the app
re-reads the newest messages at once. The draft is never cleared by itself:
if a message from you with exactly the submitted text appeared after the
last one it had, the app says so and offers Discard draft (that message may
come from another of your devices), which removes only the submitted text and
keeps anything typed since; once the draft no longer starts with that text,
the offer disappears. Otherwise it says the message may have been posted and
to check before sending again. The app never re-sends by itself. A refusal
the CLI makes before contacting the server (an unreadable `--file`, a usage
error, a missing command, a temporary file that could not be written) is
"not sent", never uncertain. When `agnes channel post
--help` offers `--file`, the text travels in a private (0600) temporary file
that is deleted after the call, never on the command line; an older CLI
gets it as an argument. Only the submitted text is
cleared, so whatever was typed while the post was in flight stays in the box.
The message box starts at two lines and grows to eight, with the "Ask
<agent>" choice, the @ hint and the round Send button on one row under it.
As on the web, Return sends and Shift- or Option-Return starts a new line
(Cmd+Return sends too); while an input method is composing (marked text),
Return is left to the input method and never sends. A vertical `TextField`
on macOS would otherwise submit on Shift-Return as well, so the composer
intercepts Return and inserts the line break itself. The private chat
composer follows the same rule. Typing `@` opens a menu above the box with
the channel's agent and the other members (from `channel member list`). The
active mention is the `@token` that ends at the caret, its `@` at the start
of the text or after any character but a letter, digit, `_`, `@` or `.`
(the server's own rule); a selected range or a caret anywhere else closes
the menu and the keys behave as usual. An option matches when the token is a
prefix of its handle or of a word of its name, ignoring case and accents;
arrow keys move, Return or Tab picks, Esc closes until the text changes.
Picking replaces only the token, keeps the text after the caret and puts
the caret after the inserted token and one space. The agent's token is `@<agent-slug>` (shown
disabled, with the reason, when it cannot be asked); a member's is their
email's local part, or the full email when two members share it or it
equals the agent's slug, as the server resolves it. The header shows the
agent and up to four member avatars with "+N" and the head count; a click
opens the full list (name, email, role) with a filter past six people and
Manage members, which opens `/channels/<id>/settings`. Each topic
keeps its own draft while you switch topics; a send still in flight finishes
against the topic it was sent from, and its refusal or "may have been
posted" note is shown when you come back to that topic. A topic's caution
(the "may have been posted" note, or the possible duplicate with Discard
draft) travels with its draft. Every channel selection carries a token: a
reload queued for an earlier channel, and any load whose channel is no
longer the selected one, stops before it touches the view.

Read acknowledgements follow the same "never more than displayed" rule as
agent conversations: `channel read <thread> --seq N` with N at most the
newest message the view has actually shown while the window is key, and
never across a gap of unread messages that is not loaded. A done topic or an
archived channel is read-only; a channel you can no longer read (removed,
sealed, data access lost) shows the reason instead of its topics. Renaming a
topic is web-only (the CLI has no command for it), as are creating a channel
and managing its members.

The CLI log redacts the posted text and a new topic's title by position, and
keeps the thread, channel and turn ids.

### Approval and question cards

With a CLI whose `HELLO` lists `approve` and `answer`, every `send` carries
`interactive: true` and `APPROVAL_REQUEST` / `QUESTION_REQUEST` render as
cards in the transcript. A card is answered once (`approve` with allow, allow
for this session or deny; `answer` with the chosen options or the typed
"Other" text keyed by question, or `dismissed: true`) and then locks. Its
outcome comes from the matching `APPROVAL_RESOLVED` / `QUESTION_RESOLVED`
event, in whichever order it and the op's `OP_RESULT` arrive; a resolution
made on another device resolves the card too. `outcome: failed`, a deadline or
transport failure shows "may already have arrived" and never re-sends; `busy`
(the answer lane's depth limit) re-opens the card for another try; a
`delivery_failed` run error, `no_destination` or `unknown_request` retires
it. Any card still open when its turn ends, the connection closes or its
`timeout_seconds` pass is shown as closed or timed out.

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
- Build a skill / plugin (`/skills?type=…`) — Library's "+ Add" menu
  (`Views/LibraryView.swift`'s `buildSkill` / `buildPlugin` paths).
- Agent builder, New agent, Delete, schedules, webhooks, memory (the server
  refuses PATs for these) — an Agents card's Manage / New agent / Delete
  actions (`Views/AgentsView.swift`).
- Onboarding card: native as a card, but its individual steps open the
  browser (5.5 `journey`) — the rail's Getting started card
  (`Views/RailView.swift`, `Vocabulary.Path.howItWorks`).
- Creating a channel and a channel's settings (members, scope, rename,
  archive) — the Channels section's New channel and the channel view's
  Settings (`/channels/new`, `/channels/<id>/settings`); renaming a team
  topic, which the CLI cannot do.
- Apps and Wallet — rail rows marked with an "opens in browser" glyph until
  their native pages land (`Models/RailLayout.swift`); Inbox too when the
  server does not report `can_notifications`, and Artifacts when the server
  does not report `can_artifacts` or the CLI predates `artifact list
  --envelope`.
- Creating, editing, publishing and sharing an artifact — the Artifacts
  page's New artifact and the reader's Open in browser (see [Reader](#reader)).
  Artifacts on another server than the active one open in the browser too.
- Setting up where watched changes go — the detail sheet's My watches link
  (`/me/artifact-watches`), when Watch finds no default channel.
- An agent's schedules, webhooks and runs — the Agents Details sheet's
  "Open schedules and runs" (`/agents?open=<id>`).
- An Inbox item whose target is not a chat conversation — its relative `url`.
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
- Restart getting started (`PUT /api/chat/journey`).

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
  `workspaceKey` computed property in that file. Switching Servers is
  always a workspace change, announced before the new Server answers.

The currently open Chat conversation is reconciled against every refresh
regardless of which destination is on screen, so a rename or delete made on
the web shows up in the desktop within one cycle (60s, sooner on
foreground), and starting a turn on the web for a conversation the desktop
has open surfaces as "Agnes is answering this conversation elsewhere; wait
for it to finish" the next time the desktop tries to send.

## Vocabulary generation

Every user-facing string the desktop and the web share lives in
[`clients/shared/vocabulary.json`](../shared/vocabulary.json), one entry per
chrome string with the web location it is used at. `Sources/AgnesCore/Generated/Vocabulary.swift`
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
and regenerated rather than typed inline; `AgnesCore/Models/VocabularyAliases.swift`
holds the small set of desktop-specific aliases (e.g. `desktopUpdateCLI` for
the generator's `desktopUpdateCli`) that keep call sites readable without
changing the JSON key.

## Keeping the app at parity

The web gains features every day; the desktop follows on purpose, not
automatically. [`parity.json`](parity.json) is the ledger: one entry per
user-facing feature (finer than a page: `agents.topics`,
`artifacts.comments`, `library.facets`, …) with what the desktop has now
(`current`: `native`, `browser`, `missing`), where it should end up
(`intent`: `native`, `browser`, `out_of_scope`), the web sources it follows
(route records, rail anchors, CLI commands, switches, user-guide pages,
OpenAPI operations, vocabulary keys, implementation paths) and the evidence.
Every difference between `current` and `intent` is an entry in `gaps`, with
the change it came from and whether it is open, deferred or blocked.
`reviewed_through_sha` is the `main` commit up to which every web change was
reviewed.

```bash
python3 scripts/dev/desktop_parity.py check            # what landed on main since the checkpoint, plus every open gap
python3 scripts/dev/desktop_parity.py check --json     # the same, machine-readable
python3 scripts/dev/desktop_parity.py validate         # schema, ids and references of the ledger
```

`check` walks `main`'s first-parent history from the checkpoint and sorts
each landed change into *needs review* (a feature the desktop has, or a gap
whose CLI or API changed), *unmapped* (a new end-user surface no feature
names) and *ignored* (admin, internal, out of scope). It exits non-zero only
when it could not finish: an invalid ledger, missing history (a shallow
clone, or a checkpoint that is not an ancestor) or a failed collector. The
same report runs on demand in the **macOS desktop parity** workflow
(`.github/workflows/macos-desktop-parity.yml`, run it from the Actions tab)
and lands in the job summary. `scripts/verify_syncmap.py` validates the
ledger on every change, so a reference the web removes shows up as a warning
before the next review.

The review itself is the explicit-only
[`macos-desktop-parity`](../../.claude/skills/macos-desktop-parity/SKILL.md)
skill: pin a target commit, run the check, triage each candidate read-only,
ship the desktop changes with live evidence from the native app, then move
`reviewed_through_sha` to the pinned target in the last PR. A review that
finds nothing still lands a small PR that moves the checkpoint.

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
17. The Agents rail section matches the web's agent conversations: the
    personal agent first, unread dots on agents and topics; open a topic,
    create, rename, close and reopen one, and see the web follow.
18. An agent posts into a conversation while the desktop shows it: the
    transcript reloads and the unread dot clears only once the newest post is
    on screen with the window in front; with the window in the background it
    stays unread.
19. Inbox counts and tabs match the web; opening an item marks it read on the
    web too, Mark all read on Needs you leaves the items there, and an item
    pointing at a chat opens it in the desktop.
20. An approval card is allowed and a question card answered (and another
    dismissed) from the desktop; answering one on the web while the desktop
    shows it resolves the desktop card.
21. With a CLI that predates `agnes chat conversations`, the Agents section
    is absent and the Inbox row opens the web Inbox.
22. Artifacts views, search, filters (with counts) and sort match the web for
    the same account; every card shows its preview image or a placeholder;
    Continue reading lists what you opened; Spaces show when the server has the
    Space reader on; Load more reaches the last card; arrows, Return and Cmd+F
    work.
23. Open an artifact: it renders in the app as on the web, Pages and Back/
    Forward work, a link to another artifact opens it in the reader and an
    outside link opens the browser; a Space with an index home shows its
    index; comments match the web, a comment, a reply and a status change made
    in the inspector appear on the web; Details still shows versions, Watch
    and Read as text. With a CLI that predates `artifact list --envelope`, the
    Artifacts row opens the web instead.

## Build a local app bundle

```bash
scripts/build-app.sh
```

The script writes `Agnes.app` under `clients/macos/dist/` for the host
architecture and ad-hoc signs the finished bundle. `--universal` builds arm64
and x86_64 into one binary; `--version X.Y.Z` and `--bundle-version N[.N[.N]]`
set `CFBundleShortVersionString` and `CFBundleVersion`.

`--bundle-dir PATH` (a folder called `Agnes.app`) chooses where it is built,
`--cli-runtime-from DIR` bundles a runtime already built by
`build-cli-runtime.sh` instead of building one, `--cli-arch arm64|x86_64|both`
chooses which of its trees to copy and `--skip-signing` leaves the signing to
the caller (`sign-adhoc.sh` is the ad-hoc step).

By default it also bundles the CLI runtime and so needs `uv`, network access
(the first run downloads the two pinned Python archives into
`.build/cli-runtime-cache`) and `--build-id YYYY.MM.RUN_ID`, the build id the
CLI wheel is stamped with. `--no-cli-runtime` builds without it for a fast
development loop: the bundle then has no `AgnesBundledCLI` key and uses the
installed CLI.

## Distribution

Every official server image (a push to `main`, a version tag, a manual run of
`release.yml`, and every `image-rich.yml` build) carries the app. The
reusable workflow `.github/workflows/macos-app.yml` runs
`scripts/package-app.sh` on `macos-15`. It builds the Swift app (one universal
binary, arm64 and x86_64, checked with `lipo`) and the two CLI runtime trees
once, assembles three bundles from them and signs, smoke-tests and zips each on
its own with `ditto -c -k --keepParent`:

| File | Contents | `architectures` | `bundled_cli` |
|---|---|---|---|
| `Agnes-macOS-arm64.zip` | app + the arm64 runtime tree | `["arm64"]` | `true` |
| `Agnes-macOS-x86_64.zip` | app + the x86_64 runtime tree | `["x86_64"]` | `true` |
| `Agnes-macOS-lite.zip` | app, no runtime and no `AgnesBundledCLI` key; uses the CLI from Settings or `PATH` | `["arm64", "x86_64"]` | `false` |

The Swift binary stays universal in all three, so a wrong download still
launches and can explain itself. `architectures` lists the Macs a package is
meant to run on, not the slices of its executable. `Agnes-macOS.json` describes
them; each variant's `sha256` and `size` are those of its final zip:

```json
{"version": "1.6.0", "build_id": "2026.10.18765432109", "bundle_version": "18765.432109",
 "source_sha": "<commit>", "min_macos": "14.0",
 "variants": {
   "arm64": {"file": "Agnes-macOS-arm64.zip", "sha256": "<digest>", "size": 0,
             "architectures": ["arm64"], "bundled_cli": true},
   "x86_64": {"file": "Agnes-macOS-x86_64.zip", "sha256": "<digest>", "size": 0,
              "architectures": ["x86_64"], "bundled_cli": true},
   "lite": {"file": "Agnes-macOS-lite.zip", "sha256": "<digest>", "size": 0,
            "architectures": ["arm64", "x86_64"], "bundled_cli": false}}}
```

`version` is the release version from `pyproject.toml`. `CFBundleVersion` is
the Actions run id split into two integers (run id div 1,000,000 and mod
1,000,000), so it grows with every build of every publishing workflow and
each component stays small. The image build downloads both files into
`desktop-dist/` at the repository root (the metadata and the three zips), the
image's `COPY . .` places them at `/app/desktop-dist/`. A failed, cancelled or timed-out macOS build (the job
stops after 45 minutes) never blocks the image: it is published without the
app, the metadata endpoint reports `available: false`, and the run carries a
`::warning::` plus the job-summary line "Official image published WITHOUT the
macOS app (macos-app: <result>)". `scripts/ci/check_desktop_dist.sh` makes that
call and hashes all three zips against their metadata there, once, in the build
gate; the server checks only the metadata's shape and the zips' sizes when it
renders a page, never their digests. It drops the whole app if any zip is
missing or does not match. A feature-branch image, a local `docker build` and an `image-rich.yml` build of a ref older than `scripts/package-app.sh` carry no app.

#### The bundled CLI runtime

`scripts/build-app.sh` (and so `package-app.sh`) adds
`Contents/Resources/cli/` through `scripts/build-cli-runtime.sh`:

- [`cli-runtime.json`](cli-runtime.json) pins the python-build-standalone
  release, CPython 3.13.x and the sha256 of the `aarch64-apple-darwin` and
  `x86_64-apple-darwin` `install_only_stripped` archives. The script downloads
  them (cached under `.build/cli-runtime-cache`), refuses an archive whose
  digest differs and extracts only after the check.
- The dependencies are `uv export --locked --no-default-groups --no-emit-project`
  from `uv.lock`, with hashes. The app edition leaves out seven packages the
  app's commands never use, declared once in `build-cli-runtime.sh`
  (`excluded_distributions`: `duckdb`, `pyarrow`, `numpy`, `pillow`,
  `anthropic`, `openai`, `pydantic-ai-slim`); each is passed as
  `--prune <package>`, so uv also
  drops the packages only they needed. The `uv` version is pinned by
  `uv_version` in the pin file (the script refuses another) and by the
  `setup-uv` step of both macOS workflows. The requirements are installed per
  platform with
  `uv pip install --target … --python-platform <triple> --only-binary :all:
  --require-hashes` under `MACOSX_DEPLOYMENT_TARGET=14.0`. The CLI wheel is
  built from the same commit, stamped with the build id exactly as the image's
  wheel is (`scripts/ci/stamp_build_version.py`), and installed `--no-deps`:
  its metadata still declares the full CLI's requirements, which is the one
  place `scripts/check_closure.py` tolerates an excluded package. For each
  architecture that script reads the installed metadata, evaluates markers and
  extras for that platform and fails the build if an excluded package is
  installed, if any other retained distribution requires one, or if a retained
  requirement is not installed.
  `resolved_per_platform` in the pin file lists the packages whose locked
  version is not the right one for that platform and are resolved again for
  it, wheel-only: `cryptography` 49 and later publish no Intel macOS wheel, so
  the Intel tree gets the newest release that has one (48.x at the time of
  writing). The published wheel caps `cryptography` below 49 on Intel Macs so
  that `pip` finds a wheel there; the lock overrides that cap with
  `cryptography>=50.0.2` (`[tool.uv] override-dependencies`), so neither tree
  takes the locked version and both are resolved again here, the Apple Silicon
  tree getting the newest arm64 wheel. The per-platform `uv pip compile` and
  `uv pip install` run with `--no-config`, because the repository's override
  would otherwise demand a 50.x release that has no Intel wheel. An empty list is the goal; a package
  missing a wheel that is not listed fails the build.
- `arm64/` and `x86_64/` are complete interpreter trees, byte-compiled with
  `--invalidation-mode unchecked-hash`, each with an `agnes-app-bundle.json`
  marker (`app_version`, `build_id`, `arch`, `edition: "app"`) that the CLI reads
  to know it ships inside the app and must not upgrade itself, and to run only
  the app's commands: any other command (`agnes query`, `pull`, `snapshot`,
  `describe`, the admin data commands) fails with `command_unavailable_in_app`
  and a pointer to installing the full CLI from How it works. `bin/agnes` is a `/bin/sh`
  launcher (`App/agnes-launcher.sh`) choosing the tree by `uname -m` and running
  the interpreter isolated (`-I -B`); when that tree is not in this package it
  prints which version to download (or to open the app without Rosetta) and
  exits 1.
- Signing is inside-out and ad hoc: every Mach-O file under the bundle is
  signed first, then the app, then `codesign --verify --deep --strict` runs.
- Signing is one step per package (`sign_variant` in `package-app.sh`, which
  calls `sign-adhoc.sh`), run on each finished bundle before it is zipped.
- `scripts/smoke-cli.sh <app> --expect arm64|x86_64|both|lite` runs on each
  final package: it checks the app executable carries both slices and that
  exactly the expected trees (none for `lite`, which also must not declare
  `AgnesBundledCLI`) are present; for a package with a CLI it runs, natively and
  under Rosetta, from a directory outside the repository against a throwaway
  `AGNES_CONFIG_DIR`: `agnes --version`; a native import check (`ssl`,
  `cryptography`, `httpx`, `rich`, `typer`) per tree and a check that none of
  the packages in `OMITTED_PACKAGE_ROOTS` can be imported; the marker's edition;
  then three scenarios with a per-command expectation, none of which may print
  a traceback or a missing-module error. Signed out, `auth status` and `status`
  succeed, `whoami` answers `not_signed_in` and the desktop's server commands
  end in a typed JSON error. With an unreachable server and a placeholder
  token, `auth status` and `status` still succeed and the server commands end in
  `transport_error`. `agnes query "select 1"`, `pull`, `snapshot list` and
  `describe` answer `command_unavailable_in_app`. It then runs the launcher as
  each absent architecture and requires the wrong-architecture explanation, and
  proves nothing inside the bundle changed and the signature still verifies.
  `macos-desktop.yml` runs the whole packaging on a pull request that changes
  `clients/macos/`, `clients/shared/`, the desktop fixtures or
  `scripts/ci/stamp_build_version.py`, or that carries the `macos` label, and
  every night. A dependency that loses a macOS wheel is therefore found by the
  nightly run or by the app build of the next push to `main`, not on the pull
  request; label a dependency pull request `macos` to check it before merging.

Size, measured on a packaging run: the Apple Silicon zip is about 102 MB (278 MB
unpacked), the Intel zip about 103 MB (281 MB unpacked) and the light zip about
9 MB (33 MB unpacked). Before the app edition left out `duckdb`, `pyarrow`,
`numpy`, `pillow`, `anthropic` and `openai` they were 183 MB (547 MB unpacked),
191 MB (565 MB unpacked) and 9 MB. A person downloads one of the three; the
page renders the sizes from the metadata. What remains is mostly the server
packages the CLI wheel carries (`app/web/static` is still included), CPython and
the remaining dependencies. The job timeout is 45 minutes.

Developer ID signing and notarization remain the operator's distribution step.
They need hardened-runtime signing with only the entitlements the dependency
set proves it needs: start with none, run the smoke test on a notarized build
and add an entitlement only for a failure it shows (the bundled interpreter
loads native extensions from the bundle). Until then the app is ad-hoc signed
as described below.

Downloading is off until an admin turns on the `desktop_app_download` switch
in `/admin/server-config`. Then a signed-in person gets it from the
**macOS app** block on `/home#cli` or with `agnes desktop download`,
which checks the SHA-256 and size before saving. `GET
/api/desktop/macos/latest` describes the build (`variants`; the top-level
digest, size and path are the light package's, for CLIs that predate
`variants`) and `GET /desktop/macos/{sha256}/{filename}` serves only a pair of
digest and file name that belongs to that build:
`Agnes-<version>-macOS-arm64.zip`, `-x86_64.zip`, `-lite.zip`, and the legacy
`Agnes-<version>-macOS.zip`, which serves the light zip. An image without the
app, or with metadata that is not exactly the three valid variants, reports
`available: false`.

On the page, both full buttons are rendered as plain links and a small script
promotes one only when `navigator.userAgentData.platform` is `macOS` and
`getHighEntropyValues(['architecture'])` answers `arm` or `x86`; a missing API,
a rejection or an empty answer leaves two equal buttons, and no option is ever
hidden. `agnes desktop download` selects `arm64` or `x86_64` from
`platform.machine()`, treating a translated x86_64 process
(`sysctl.proc_translated`) as Apple Silicon, `--lite` selects the light one,
and against a server with no `variants` it uses the top-level fields, saying so
when `--lite` was asked for.

The app is ad-hoc signed only: it is not Developer ID signed or notarized, so
macOS asks the person to allow it once in System Settings → Privacy &
Security. Any CLI that satisfies [Minimum CLI version](#minimum-cli-version)
works with it; the CLI from the same instance always does.
