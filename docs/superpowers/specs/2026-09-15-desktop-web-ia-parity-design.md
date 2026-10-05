# Agnes for macOS: information-architecture parity with the web — design

Status: rev 2, for product-owner review. Author: PS. Date: 2026-09-15.
Rev 2 folds in the external design review (OpenAI Codex, gpt-6-astra,
2026-09-15): authorization-aware parity, a structured access model, the real
PR dependency graph, global search in v1, account controls through the CLI,
Library upload semantics, conversation command semantics, cross-client
synchronization rules, a semantic vocabulary catalog.

Builds on: `2026-09-15-desktop-chat-over-jsonl-design.md` (PR #2488), the CLI
`--jsonl` protocol (PR #2486), agent-less sessions (PR #2487), approvals and
artifacts (PR #2489). Supersedes, for the main window only, the
"Information architecture" section of
`2026-08-15-agnes-desktop-agent-cockpit-prd.md`; the cockpit ideas (agent as
code, inspectable runs, isolation) stay valid as a *developer layer* that this
design keeps off by default, never as the primary map.

## 1. Problem

A user who knows the web app opens the desktop app and does not find what they
know. Measured on 2026-09-15 against a production instance (v0.101.0) and the
desktop build from PR #2488:

| Web (rail order) | Desktop (sidebar order) |
|---|---|
| New chat, Pinned / Recent chats, View all chats | Chat |
| Library (Knowledge: Data packages, Artifacts, Apps, Recipes, Memory; Capabilities: Skills, Plugins, Agent templates; Definitions strip) | Marketplace ("Plugin Marketplace", hero banner, Browse / My Stack) |
| Agents (Ready / Drafts cards, New agent, Chat, Delete) | (agent picker inside Chat only) |
| user card: Profile, My connections, My activity, How Agnes works, Logout | Settings (CLI path, "MVP command surface") |
| (none) | One-shot runs ("Agent Runs MVP v2", Run / Agent / Events inspector) |
| Chat: "Ask Agnes anything", greeting, "Suggested for you", Files, Copy transcript, Copy, Ask again | Chat: empty grey pane, Turn / Session / Raw inspector, "Not connected to the Agnes CLI." |

"Marketplace" in the desktop is exactly Library → Capabilities → Plugins (the
same 17 rows) under a different name, layout and vocabulary. "One-shot runs"
has no web counterpart. The chat inspector speaks in protocol terms (`idle`,
`pending cancel`, `execution may continue`) the web never shows.

## 2. Principles

1. **The web is the source of truth for the map and the words.** Every rail
   item, page, tab, section, column, button and empty state in the desktop
   has the same name, order and grouping as the web, for the same
   authorization context. Where the web string is templated with the brand
   name, the desktop substitutes the same brand name (5.6).
2. **The CLI stays the only boundary.** The desktop never calls REST and never
   reads the token (unchanged from #2488). When a web surface has no CLI
   equivalent, this design extends the CLI, and the server where the web
   computes something client-side; it does not let the desktop diverge.
   Decision taken by the product owner on 2026-09-15 over the alternatives
   "deep-link the gap to the web" and "omit the gap".
3. **Parity by construction, with authorization as an explicit input.** Every
   derived model the web renders (Library rows, suggested actions, agent
   cards, rail visibility) is produced by one server function whose inputs
   are the effective authorization context (credential kind: interactive
   session, full-surface PAT, stack PAT; group membership; admin elevation
   state), the instance feature flags (`can_chat`, `can_agent_profiles`,
   data apps, news) and the query. The web page and the CLI `--json` command
   call the same function with their own context. Equal contexts give equal
   output; a weaker credential gives a documented, tested subset, never a
   guess. Extracting a template model must not expose session-only fields to
   a PAT caller: the function's output is typed and the API serializer is
   the one place that decides what leaves the server.
4. **A surface matrix, not a blanket promise.** Section 3.7 lists every web
   surface with one of three states: native (same in the desktop),
   browser (the desktop opens the web at the right place and says so), or
   deferred (absent, with the endpoint it would need). "Same as the web"
   in this document means "native" in that matrix.
5. **Developer surfaces exist but are hidden.** The `--jsonl` inspector, raw
   AG-UI events, the one-shot runner and the command surface list move behind
   an explicit developer switch, off by default.
6. **Honest about the browser.** Agent management needs an interactive session
   token that a PAT-backed CLI does not hold (the server answers 403 to any
   PAT). Those controls keep their task labels ("New agent", "Manage agent")
   with an external-link indicator and the explanation "Opens in your
   browser"; the desktop never claims the browser is signed in as the CLI
   user.

## 3. Target information architecture

### 3.1 Rail (left column, 240 px expanded / 56 px collapsed)

Order, labels and gating follow `_app_rail.html` for a non-admin user:

1. Brand row (mark + brand name, collapse toggle, Cmd+\).
2. Search field, placeholder "Search data, knowledge, documents…", backed by
   `agnes search <term> --json` (5.9, the web's `GET /api/knowledge/search`).
   Results open in the same grouped popover the web shows.
3. **New chat** (icon plus).
4. **Pinned** and **Recent** conversation lists, then **View all chats**
   (5.3). Empty and error rows "No conversations yet." and "Couldn't load
   your conversations" verbatim. In the collapsed rail the single **Chats**
   icon replaces the lists, as on the web.
5. **Library** (icon document), 3.3.
6. **Agents** (icon robot), shown only when the account has
   `can_agent_profiles` (5.5), 3.4.
7. Foot: **Take Agnes to your tools** (browser, `/how-it-works#connect`); the
   onboarding card "Set up Agnes" / "Continue setup" with the progress ring
   when the journey reports incomplete steps (5.5, browser on click); the
   **user card** (initials, name, "Admin" tag when elevated) whose menu is
   the web's menu with the same conditional rules: Profile, Change password
   (only when password auth is enabled), My connections, My activity, News
   (only with `can_news`), separator, How Agnes works (all browser), then
   the desktop-specific block: **Desktop settings…** (3.6) and **Sign out**
   (3.8). "Start over onboarding" is deferred (3.7).

Removed from the rail: Marketplace, One-shot runs, Settings as a
destination.

### 3.2 Chat

Empty state (no conversation selected or after New chat), verbatim from
`chat.html`:

- Greeting "Good morning / afternoon / evening, {first name}" (local clock,
  first name from `agnes whoami`).
- Heading "Ask Agnes anything", lede "Agnes answers from your company's own
  data, documents and shared memory — and shows you where each answer came
  from."
- "Suggested for you" chips from `agnes chat suggestions --json` (5.4);
  empty state "No suggested actions yet" / "Ask Agnes anything below, or add
  more relevant sources and capabilities to your Stack."; a failed fetch
  shows "Couldn't load suggestions" and a retry, never the empty state.
- The two door cards: "See what Agnes knows" → Library destination; "Take
  Agnes to your tools" → browser.
- Trust line "Secure. Private. Always in sync." with "See how Agnes works".
  The desktop shows this line only while the last refresh succeeded; after a
  failed refresh it shows the web's offline wording from the same catalog
  (4) instead.

Composer: placeholder "Ask Agnes anything... (try: summarize revenue trends)",
circular send button, attachment button (the #2488 upload lane, chat-scoped,
3.3 explains the difference from Library upload), and the **agent selector
below the composer** labelled with the current agent ("Agnes" for the
default), a filterable menu and the footer link "Manage agents" → Agents
destination. The `/` slash menu is deferred (3.7).

Thread: title, optional agent badge, header buttons **Files** (drawer from
`agnes chat sessions files <id> --json`, with per-file download through
`agnes chat sessions files download`, 5.3) and **Copy transcript** (copies
the markdown output of `agnes chat transcript <id>`, so the layout has one
owner, never the capped in-memory history; while the fetch runs the button shows
"Copying…"). Per message: timestamp, **Copy**, and **Ask again** on the
latest assistant message only. Ask again re-submits the last user message
text exactly as the web does: same text, no attachments re-sent, disabled
while a turn is starting, running or uncertain. Follow-up suggestion chips
from the `next_actions` trailer stay.

Approval and question cards render natively once the CLI reports the
`approve` and `answer` ops in `HELLO.capabilities` (PR #2489); artifacts
generated by a turn appear in the Files drawer's "Generated" group through
the `artifacts` op. Without those capabilities the composer shows the
#2488 behaviour and the Files drawer shows only uploaded files, with the
note "Update the Agnes CLI to see generated files".

Uncertainty banner, upload lane, Stop, gated Send with reason, reconnect
notice: unchanged from #2488. The Turn / Session / Raw inspector is hidden
unless Developer mode is on (3.6).

Agent-scoped intro when a conversation was opened from Agents → Chat:
eyebrow "You're chatting with", heading "{agent name} agent", role line.

### 3.3 Library

Header "Library", lede "Everything here is what your agents can draw on. Your
admin decides what data you can reach; you choose what your agents can do
with it."

Definitions strip: "Definitions", counts "{n} semantic models, {n} metrics,
{n} glossary terms", "Browse definitions →" opens the web semantic-layer page
in the browser (browser state in 3.7).

Toolbar: search "Search library…" (server-side through `library list
--query`), **Filter** (kind, "Not added yet", "Yours or shared"; the other
web facets are deferred and the menu says "More filters on the web"),
**Agents use it** toggle with the server-provided count, sort (the web's eight
options: Recently added, Oldest first, Name A-Z / Z-A, Owner A-Z / Z-A,
Sharing A-Z / Z-A), list / grid toggle (list default), **+ Add** menu with the items a
non-admin sees: "Upload a file" (native, 5.10) and the three "Build a …"
items (browser).

Tabs, sections and columns exactly as the web:

- **Knowledge**: Artifacts, Data packages, Apps, Recipes, Memory.
- **Capabilities**: Skills, Plugins, Agent templates, Connections (MCP
  sources the caller's agents can reach; read-only, see
  `2026-09-30-mcp-connections-library-and-builder-chat-design.md`).
- Columns Name (kind icon, title, description), Owner, Sharing, Access.
- Access cell rendered from the structured access model (5.1): the pill "Your
  agents use this" when the row is a member, the button **Add to my agents**
  when `actions.add.available`, a lock with the server's reason label when
  neither. Remove lives in the row's overflow menu when
  `actions.remove.available`.

Membership means membership in the **default agent's** stack, which is what
the web's "Agents use it" tooltip ("Only what your default agent can already
use") describes; per-agent membership is edited in the web builder.

Row click opens `library show <kind> <id>` (5.1) in a detail sheet with the
same fields the web detail hero shows for that kind (plugins: version,
tagline, use cases, contained skills, agents, commands, MCP servers; data
packages: tables and sync state; apps: state and URL). The web's file and
collection detail pages themselves are browser state in 3.7.

Empty states "Your library is empty" and "Nothing matches these filters"
verbatim.

### 3.4 Agents

Header "Agents" with the web lede. Bands **Ready** ("Click one to open its
builder — Chat starts a conversation.") and **Drafts** ("Still being built —
click one to keep going."), empty state "No agents yet" with "+ Build an
agent".

Card: glyph, name (or "Untitled"), status pill "● Ready" / "○ Draft", role
line (or "No role yet — open to configure."), footer "{n} knowledge · {n}
tools · {n} surfaces", **Chat** (only when the agent has a usable slug; opens
New chat with that agent selected), and the trailing control from the
structured `management` field (5.7):

- `ownership`: `mine`, `shared` ("Shared with you" / "Owned by {name}"),
  `default` ("Default" lock).
- `edit` and `delete`: `{available, location, reason}`. With a PAT the
  location is `browser` and the reason `interactive_session_required`; the
  card shows **Manage agent ↗** and, for owners, **Delete ↗**, both opening
  the web builder for that agent with the explanation "Opens in your
  browser". **New agent ↗** opens `/agents?new=1`. When the app regains
  focus after a browser jump, the list refreshes (3.9).

The desktop never performs an agent mutation itself in v1.

### 3.5 Chats page ("View all chats")

Same rows as the rail in a full list with the web's columns (Title, Agent,
Last message, Messages), the archived filter, and row actions Pin / Unpin,
Rename, Archive / Unarchive, Delete (soft; "Delete permanently" only from
the archived view, with the web's confirmation copy), all through 5.3.

### 3.6 Desktop settings and Developer mode

"Desktop settings…" opens from the user menu and from the macOS application
menu (Cmd+,), and is reachable before the CLI is configured or signed in. It
keeps the CLI executable path, the status badge and the "Authentication
stays with Agnes CLI" card, and shows the account and instance (5.5) with
**Sign out** (3.8). Below it a **Developer** section with one switch, "Show
developer tools", off by default, persisted per machine. When on:

- a **Developer** menu appears in the menu bar with "One-shot run…",
  "Show chat inspector" (toggles the Turn / Session / Raw column) and
  "Command surface";
- the One-shot run window (the existing screen, header "One-shot run",
  subtitle "Runs one prompt in an isolated session through `agnes chat
  --once`; not a conversation.") opens as a separate window.

Turning the switch off while a one-shot run is active keeps that window and
its Stop control until the run ends; only the menu disappears.

### 3.7 Surface matrix

| Web surface | v1 state | Mechanism / endpoint |
|---|---|---|
| New chat, empty state, greeting, doors | native | 5.4, 5.5 |
| Suggested for you | native | 5.4 |
| Composer, agent selector, Stop, uploads | native | #2488 |
| `/` skills menu | deferred | `GET /api/chat/skills` |
| Files drawer, download | native | 5.3 |
| Generated artifacts | native when the CLI reports `artifacts` | #2489 |
| Approval and question cards | native when the CLI reports `approve`/`answer` | #2489 |
| Copy transcript, Copy, Ask again | native | 5.3 |
| Pinned / Recent / View all chats, pin, rename, archive, delete | native | 5.3 |
| Global search | native | 5.9 |
| Library tabs, sections, rows, Add / remove, Agents use it, sort, search | native | 5.1, 5.2 |
| Library filters beyond kind / not-added / yours-or-shared | deferred | `GET /library/facets/*` |
| Library row detail (plugin, package, app) | native (sheet) | 5.1 `show` |
| Library file and collection pages, peek, matching files | browser | `/library/{slug}…` |
| Definitions strip | native | 5.1 |
| Semantic-layer browser | browser | `/semantic-layer` |
| Upload a file (Library) | native | 5.10 |
| Build a skill / plugin / agent template | browser | `/skills?type=…` |
| Agents list, bands, cards, Chat | native | 5.7 |
| Agent builder, New agent, Delete, schedules, webhooks, memory | browser | server refuses PATs |
| Onboarding card | native (card), browser (steps) | 5.5 `journey` |
| Profile, My connections, My activity, News, How Agnes works | browser | web routes |
| Change password | browser, only when password auth is enabled | 5.5 |
| Start over onboarding | deferred | `PUT /api/chat/journey` |
| Sign out | native through the CLI | 3.8, 5.8 |
| Admin | absent (out of scope) | |

### 3.8 Account and sign-out

The desktop shows the account (name, email, instance web URL) from `agnes
whoami --json` and offers **Sign out**, which runs `agnes auth logout` and
then shows the signed-out state with **Sign in…**, which runs `agnes auth
login` (browser-based, as the CLI already does) and re-bootstraps. The
confirmation copy is explicit: "This signs the Agnes CLI out on this Mac,
including your terminal. Your token is removed from this machine, not
revoked on the server." When the CLI reports an expired or missing
credential (typed error from any command), every screen shows the same
"Sign in to Agnes" state instead of empty lists. Switching instance is done
in the CLI (`agnes init` / config); the desktop displays the active instance
and refreshes everything when the account or instance identifier changes.

### 3.9 Synchronization rules (daily web and desktop switching)

- The desktop refreshes the rail lists, the Library counts and the
  suggestions when the app becomes active again (foreground), after any of
  its own mutations, after a browser jump returns focus, and on a timer while
  visible (interval a named constant, default 60 s).
- Every cached list and command result is keyed by `(account_id,
  instance_id)` from 5.5; a change of either drops the cache before any
  refresh, so a CLI configuration switch can never mix workspaces.
- If the selected conversation was renamed, archived or deleted on the web,
  the next refresh updates the title, moves it to the archived view or shows
  the note "This conversation was deleted on the web" and disconnects.
- Navigating to Library or Agents keeps the one live conversation connected
  and streaming; returning shows it where it was. Quit and disconnect rules
  are #2488's.
- A turn started on the web for the conversation the desktop has open
  surfaces as the server's `409` on send, rendered as "Agnes is answering
  this conversation elsewhere; wait for it to finish." with a refresh.
- "Always in sync" is shown only after a successful refresh (3.2).

## 4. Vocabulary contract

One catalog, `clients/shared/vocabulary.json`, holds every chrome string
the desktop and the web share, keyed by a semantic id
(`rail.new_chat`, `library.access.in_stack`, …) with the English text, the
required interpolation variables (`{brand}`, `{n}`) and, per key, the web
location (template file or JS module) where the same key is used.

- Swift side: `Vocabulary.swift` is generated from the catalog (a script
  under `clients/macos/scripts/`, checked in output); views use keys, never
  literals. A build-time test fails on any user-facing string literal in a
  view outside the catalog or the exception registry.
- Web side: templates and JS keep their own rendering; a test renders each
  covered page for a seeded user and asserts the catalog text for each key
  appears in the rendered HTML at the recorded location (selector), with
  interpolation variables substituted. This is a rendered check, not a
  substring grep over sources, so escaping and markup changes do not fail it
  and an unused template cannot pass it.
- Server-provided labels (Library access pills and reasons, sharing and
  owner labels, suggestion labels) are not in the catalog; they arrive with
  the data and take precedence over any local text.
- Desktop-only strings live in an exception registry inside the catalog
  (`desktop_only`), each with a rationale; the test prints the registry so
  a review sees every addition. Initial entries: Desktop settings, Developer,
  Show developer tools, One-shot run, Opens in your browser, Manage agent,
  Sign out and the sign-out confirmation, Sign in, Update the Agnes CLI to
  see generated files, Copying…, Couldn't load suggestions, the reconnect
  and uncertainty copy from #2488.

## 5. CLI and server extensions

Every new command follows the command-UX standard (`--json`, `--limit`,
positional search term, "not found" hints via `cli/query_hints.py`), the
triple-surface rules, audit posture, OpenAPI snapshot, `changelog.d`
fragment and tests. Shapes are normative; unknown fields must be ignored by
clients and unknown enum values rendered as their `label`, so a newer server
never breaks an older desktop.

### 5.1 `agnes library list|show` and `GET /api/library`

`agnes library` is a **façade**: it presents the unified Library view and
wraps the same server services the specialist commands use. `agnes stack`,
`agnes marketplace`, `agnes my-stack` and `agnes catalog` stay as they are;
their help text cross-links `agnes library` and the reverse. The façade
never shells out to other CLI commands.

`agnes library list [--tab knowledge|capabilities] [--section <key>]
[--query <term>] [--filter kind=<k>,not_added,yours|shared] [--sort <key>]
[--in-stack] [--limit N] [--cursor C] [--json]` calls
`GET /api/library` with the same parameters. Server implementation: the
page model builder in `app/web/router.py` is extracted into
`app/library_model.py::build_library_model(auth_context, query)`; the
template route and the API call it; the API serializer strips session-only
fields (3, principle 3). Response:

```json
{
  "generated_for": {"account_id": "u_…", "instance_id": "i_…", "credential": "stack_pat"},
  "definitions": {"semantic_models": 3, "metrics": 78, "glossary_terms": 18, "browse_path": "/semantic-layer?tab=all_metrics"},
  "counts": {"knowledge": 13, "capabilities": 17, "in_stack": 5},
  "tabs": [
    {"key": "knowledge", "label": "Knowledge", "sections": [
      {"key": "data_package", "label": "Data packages", "lede": "Governed data you can query.", "total": 5,
       "rows": [{
         "key": "data_package:crm",
         "kind": "data_package",
         "id": "crm",
         "backing": {"service": "stack", "type": "data_package"},
         "name": "CRM — Customers, Contracts & Sales",
         "description": "…",
         "owner": {"kind": "workspace", "label": "Your workspace", "name": null, "is_me": false},
         "sharing": {"kind": "shared_with_me", "label": "Shared with you"},
         "access": {
           "member": true,
           "requirement": "required",
           "label": "Your agents use this",
           "actions": {
             "add": {"available": false, "reason": "already_member", "label": null},
             "remove": {"available": false, "reason": "required_by_admin", "label": "Required by your admin"}
           }
         },
         "detail_path": "/library/crm"
       }]}
    ]},
    {"key": "capabilities", "label": "Capabilities", "sections": ["…"]}
  ],
  "next_cursor": null,
  "load_errors": []
}
```

- `owner.kind`: `me`, `user`, `workspace`, `organization`; `sharing.kind`:
  `private`, `everyone`, `shared_with_me`, `group`. Labels come with them.
- `access.requirement`: `required`, `available`, `none`; `member` is
  membership in the default agent's stack; `actions.*.reason` is a closed
  vocabulary (`already_member`, `not_member`, `required_by_admin`,
  `admin_only`, `unsupported_kind`, `interactive_session_required`).
- `kind` distinguishes `agent_template` from a runnable agent (which never
  appears in Library). `total` per section counts all authorized matches for
  the current query, not the returned page; `counts.in_stack` is the
  "Agents use it" number.
- `--tab` restricts the response to that tab; sections are stable and
  ordered as the web.
- `load_errors`: additive (ruling, fix round 1) — a list of
  `{"section": str, "error": str}` for a backing service the page/API
  could not read (mirrors `library_load_errors` on the web page). An empty
  list is the normal case; a non-empty one means the rest of the response
  is genuinely partial, not wrong — everything else in it is still up to
  date. `agnes library list` prints one warning line per entry to stderr.

`agnes library show <kind> <id> [--json]` returns the kind's detail model
(the same the web detail hero renders, incl. for plugins the fields
`agnes marketplace detail` shows today: version, tagline, use cases, skills,
agents, commands, MCP servers) plus the same `access` block.

Dispatch table for backing services (normative for 5.2 and for the
extraction):

| kind | list source | add | remove |
|---|---|---|---|
| data_package, memory_domain | stack browse | `POST /api/stack/subscribe` | `DELETE /api/stack/subscription/{type}/{id}` |
| files (Artifacts), collections | stack artefacts candidates + owned collections | `POST /api/stack/artefacts/{id}` | `DELETE /api/stack/artefacts/{id}` |
| data_app | data-apps list | none (`unsupported_kind`) | none |
| mcp_source | visible passthrough tools grouped by MCP source | none (`unsupported_kind`) | none |
| recipe | recipes | recipe stack route | recipe stack route |
| skill, plugin, agent_template (curated) | marketplace curated | marketplace install | marketplace uninstall |
| skill, plugin, agent_template (store) | store items | store add | store remove |

### 5.2 `agnes library add <kind> <id>` and `agnes library remove <kind> <id>`

Dispatch by the table above. The server re-authorizes and returns the
authoritative resulting row (`--json`: the full row from 5.1). Unsupported
actions answer the typed error `unsupported_action` with the row's
`actions.*.reason`; unknown kind or id answers `not_found` with the hint to
run `agnes library list`.

### 5.3 Conversation commands

`agnes chat sessions --json` keeps its current rows and gains guaranteed
`pinned` and `archived` booleans and `--archived` / `--all` filters,
`--limit` and `--cursor` paging, and the web's default ordering (pinned
first, then last message time). New subcommands over the existing
`/api/chat/sessions/{id}/…` routes, each `--json` returning the updated row:

- `pin <id>`, `unpin <id>`, `rename <id> <title>`, `archive <id>`,
  `unarchive <id>`;
- `delete <id>` (soft, the web's default) and `delete <id> --permanent`
  (the web's "Delete permanently", only for archived conversations, with a
  confirmation prompt outside `--json`);
- `files <id> [--json]` (the Files drawer list, uploaded and generated) and
  `files download <id> <file-id> [--to <path>]`;
- `agnes chat transcript <id> [--json]` returns the whole thread through
  paging on `GET /api/chat/sessions/{id}/messages`, never capped, in the
  markdown layout the web's Copy transcript produces (`--json` gives the
  messages).

The `--jsonl` protocol is unchanged; these are one-shot commands the desktop
runs on its pool lane.

### 5.4 `agnes chat suggestions --json` and `GET /api/chat/suggestions`

Migration contract, in this order: (1) document the current derivation in
`chat_dashboard.js` (inputs: the caller's stack membership by kind, the
task templates, eligibility per template, ordering, cap); (2) implement
`app/chat/suggestions.py::build_suggestions(auth_context)` from that
document; (3) capture the JS output for the seeded users and assert the
Python output is identical; (4) switch the web page to the endpoint, JS
keeps rendering only; (5) add the CLI command. Filtering to the caller's
stack happens inside the function, before any caching; the response is
never cached across users. Shape:

```json
{"items": [{
  "id": "who-has-access:data_package:crm",
  "label": "Who has access to which data?",
  "icon": "users",
  "action": {"kind": "prompt", "text": "…"},
  "sources": [{"kind": "data_package", "id": "crm"}]
}]}
```

`action.kind` is `prompt` today; the enum exists so a future "open Library"
suggestion does not change the shape. `id` is stable per template and
source set. A failed fetch is distinguishable from an empty result (typed
error vs `items: []`). The desktop refreshes suggestions after Library
membership changes (3.9).

### 5.5 `agnes whoami [--json]` and `agnes status --json`

`agnes whoami --json`:

```json
{"account_id": "u_…", "name": "Petr Šimeček", "first_name": "Petr", "email": "…",
 "is_admin": true, "admin_elevated": false,
 "credential": "stack_pat",
 "features": {"can_chat": true, "can_agent_profiles": true, "can_news": false, "password_auth": false, "data_apps": true},
 "brand": {"name": "Agnes"},
 "instance": {"id": "i_…", "web_url": "https://agnes.example.com"},
 "journey": {"started": true, "completed_steps": 5, "total_steps": 6}}
```

Served by a new `GET /api/me` that composes the session principal, the
feature flags the rail template already evaluates and the journey. The
`web_url` is the canonical externally reachable base URL configured on the
server (`instance.yaml`), not the CLI's API URL. `agnes status --json` gains
`api_url`, `account_id` and `instance_id` so the desktop can key its cache
before `whoami` succeeds.

### 5.6 Brand and links

Every "Opens in your browser" link is `instance.web_url` plus a web path
from the data (`detail_path`, `browse_path`, agent builder paths). The
desktop never hardcodes a host and never appends credentials.

### 5.7 `agnes agent list --json` card fields

The v1 list response is produced by the same server function that builds
the web Agents page cards (extracted from the agents route into
`app/agents_model.py`), so status, role and counts cannot diverge. Added
fields: `status` (`ready` | `draft`), `role`, `counts` (`knowledge`,
`tools`, `surfaces`), `slug` nullability made explicit, `ownership`
(`mine` | `shared` | `default`, with `owner_name`), and
`management: {"edit": {"available": false, "location": "browser", "reason":
"interactive_session_required", "path": "/agents/…"}, "delete": {…}}` computed
from the caller's credential. Existing fields stay; the snapshot change is
additive.

### 5.8 `agnes auth status|login|logout`

`agnes auth status --json` reports `{signed_in, credential, account_id,
instance_id, expires_at}`; `login` runs the existing browser flow; `logout`
removes the local credential and reports whether the server token was also
revoked. Typed errors `not_signed_in` and `credential_expired` are shared by
every command so the desktop can map them to one state (3.8).

### 5.9 `agnes search <term> [--limit N] [--json]`

Wraps `GET /api/knowledge/search`; the response keeps the web's result
groups and each result carries `open: {"native": {"destination": "library",
"key": "data_package:crm"}}` or `open: {"path": "/library/crm/f/…"}` so the
desktop opens natively when it can and in the browser otherwise.

### 5.10 Library upload

The Library "+ Add → Upload a file" is not the chat upload: the chat upload
(#2488) puts a file into one conversation's workspace. Library upload calls
the web's upload route for Artifacts (the same one the "+ Add" menu posts
to), which stores the file as the user's artifact, visible to the user in
Library → Artifacts and to their default agent per the server's rules.
CLI: `agnes library upload <path> [--json]` returning the new row. The two
uploads keep their distinct labels: "Attach a file" in the composer (web
wording) and "Upload a file" in Library.

## 6. Desktop changes

- `AppModel.Destination` becomes `chat`, `chats`, `library`, `agents`;
  settings and the one-shot runner leave the destination list.
- `MarketplaceView` and `MarketplaceDetailView` are replaced by `LibraryView`
  (tabs, sections, table, access cell, detail sheet); the CLI adapter drops
  `marketplace search|detail` and `my-stack show` in favour of
  `library list|show` (the specialist commands remain in the CLI for users).
- New `AgentsView`, `ChatsView`, `UserMenu`, `DesktopSettingsView`,
  `DeveloperMenu`, `SignedOutView`, `SearchPopover`.
- `ChatView` gains the empty state, the door cards, the placeholder, the
  agent selector below the composer, header Files and Copy transcript,
  per-message Copy and Ask again, capability-gated cards; the inspector
  column is conditional.
- `AgnesTheme` aligns to the web tokens (rail 240 / 56, row 34, primary
  `#0284c7`, primary-light `#e0f2fe`, Inter when available, kind colours
  mapped to `--ds-kind-*`), as a baseline: native Dynamic Type, keyboard
  navigation and accessibility sizing are allowed to enlarge it.
- `AgnesCLIProviding` gains typed calls for 5.1 to 5.10 with parsers and
  recorded golden fixtures; `HELLO.capabilities` gates the #2489 features.
- Cache keyed by `(account_id, instance_id)` (3.9).

## 7. Testing

- Server: unit tests for `build_library_model`, `build_suggestions`, the
  agents model, `/api/me`; parity tests that render the page and call the
  API for the same seeded user and assert identical rows, and that assert
  the documented subset for a stack PAT and for a non-admin; the suggestion
  capture-and-compare test (5.4); OpenAPI snapshot; triple-surface rows;
  audit posture.
- CLI: per-command tests against the fake server with golden `--json`
  fixtures under `tests/fixtures/cli/`; typed errors and hints; the shared
  auth errors.
- Desktop: parser tests over the fixtures; view-model tests for Library
  filtering and access rendering per `reason`, Agents grouping and
  management rendering, Chat empty state selection, capability gating,
  Developer mode; the vocabulary tests (4); the strict-concurrency ratchet;
  the real-CLI integration test extended with `whoami`, `library list` and
  `search`.
- Release gates (manual, side by side with the web): a web-created
  agent-less conversation resumed and continued in the desktop (#2487); an
  approval and a question answered from the desktop (#2489); a generated
  artifact downloaded from the Files drawer; cancel and uncertainty flows
  from #2488; rename and delete on the web reflected in the desktop within
  one refresh; sign out and sign in.

## 8. Rollout and dependencies

Dependency graph (all four PRs are drafts today):

- #2486 CLI `--jsonl` protocol → #2488 desktop chat, #2489 approvals and
  artifacts (both stacked on it).
- #2487 agent-less sessions (independent, against `main`) → required for
  ordinary web conversations to be writable in the desktop.
- This design: step 1 (server and CLI, 5.1 to 5.10 except the `--jsonl`
  capabilities) is a branch against `main`, independent of the four PRs;
  step 2 (desktop, 3, 4, 6) is stacked on #2488 and needs step 1's CLI;
  approvals, questions and generated artifacts in the desktop need #2489.

Supported combinations: the desktop reads `HELLO.capabilities` and
`agnes --version`; each CLI command the desktop needs has a minimum CLI
version in a table in the desktop's `CLIRequirements.swift`; a missing
command or capability renders the "Update the Agnes CLI" state for that
surface only. Server and CLI stay backward compatible across one minor
version.

Order of landing: #2486, #2487, step 1, #2488, #2489, step 2.

## 9. Non-goals for v1

`/` skills menu, extra Library filters, Library file and collection pages,
semantic-layer browser, agent builder in the desktop, start-over
onboarding, admin, dark mode, multiple live conversations, notarisation.
Each has its state and endpoint in 3.7.

## 10. Decisions

| # | Decision | Alternatives considered | Cost if wrong |
|---|---|---|---|
| 1 | Web IA and vocabulary are normative; the desktop mirrors them per the surface matrix (3.7). | Keep a desktop-specific IA (cockpit PRD) | Users learn two maps; support burden. |
| 2 | Gaps are closed by extending the CLI and the server, not by desktop-only logic. | Deep links only; omit | Longer v1; no drift. |
| 3 | Derived models are one server function with the authorization context as input, used by web and CLI; parity tests cover equal and weaker credentials. | Duplicate derivation; "same seeded user" only | A refactor of three web pages now versus permanent drift or leaked fields. |
| 4 | Library access is a structured model (member, requirement, actions with reasons) with server-provided labels. | Three-state enum | Ambiguous locks and wrong buttons. |
| 5 | `agnes library` is a façade beside the specialist commands, with `show` preserving detail fields. | Replace `marketplace`/`stack` | Breaks scripts and loses detail. |
| 6 | Developer surfaces behind one switch, reachable from a Developer menu; Settings via Cmd+, and the user menu. | Remove them; user menu only | Loses a debugging aid; awkward access. |
| 7 | Agent mutations open the web with task labels and an external indicator until the CLI holds a session token. | PAT-scoped builder subset | Would present a half-builder; the 403 is server policy. |
| 8 | Sign out and sign in are offered and run through the CLI with explicit copy about scope. | No account controls | Users cannot change who they are. |
| 9 | Global search is in v1 through the CLI. | Local filter under the web placeholder | Misleading empty results. |
| 10 | Suggestions move server-side under a capture-and-compare migration. | Reimplement in Swift | Drift at the first rule change. |
| 11 | Vocabulary is a shared semantic catalog with generated Swift constants, rendered web checks and an exception registry. | Substring guard | Silent drift or brittle failures. |
| 12 | Cross-client synchronization rules (3.9) are part of the design, keyed by account and instance. | Initial-screen parity only | Stale or mixed state for daily switchers. |
