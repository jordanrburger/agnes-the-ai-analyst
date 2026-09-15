# Agnes for macOS: information-architecture parity with the web — design

Status: draft for review (rev 1). Author: PS. Date: 2026-09-15.

Builds on: `2026-09-15-desktop-chat-over-jsonl-design.md` (PR #2488), the CLI
`--jsonl` protocol (PR #2486), agent-less sessions (PR #2487), approvals and
artifacts (PR #2489). Supersedes, for the main window only, the
"Information architecture" section of
`2026-08-15-agnes-desktop-agent-cockpit-prd.md`; the cockpit ideas (agent as
code, inspectable runs, isolation) stay valid as a *developer layer* that this
design keeps off by default, never as the primary map.

## 1. Problem

A user who knows the web app opens the desktop app and does not find what they
know. Measured on 2026-09-15 against `agnes.keboola.dev` (v0.101.0) and the
desktop build from PR #2488:

| Web (rail order) | Desktop (sidebar order) |
|---|---|
| New chat, Pinned / Recent chats, View all chats | Chat |
| Library (Knowledge: Data packages, Artifacts, Apps; Capabilities: Skills, Plugins, Agent templates; Definitions strip) | Marketplace ("Plugin Marketplace", hero banner, Browse / My Stack) |
| Agents (Ready / Drafts cards, New agent, Chat, Delete) | (agent picker inside Chat only) |
| user card: Profile, My connections, How Agnes works, Logout | Settings (CLI path, "MVP command surface") |
| (none) | One-shot runs ("Agent Runs MVP v2", Run / Agent / Events inspector) |
| Chat: "Ask Agnes anything", greeting, "Suggested for you", Files, Copy transcript, Copy, Ask again | Chat: empty grey pane, Turn / Session / Raw inspector, "Not connected to the Agnes CLI." |

"Marketplace" in the desktop is exactly Library → Capabilities → Plugins (the
same 17 rows), under a different name, layout and vocabulary. "One-shot runs"
has no web counterpart. The chat inspector speaks in protocol terms (`idle`,
`pending cancel`, `execution may continue`) that the web never shows.

## 2. Principles

1. **The web is the source of truth for the map and the words.** Every rail
   item, page, tab, section, column, button and empty state in the desktop
   has the same name, order and grouping as the web. Where the web string is
   templated with the brand name, the desktop substitutes the same brand name
   (from the CLI, see 5.6).
2. **The CLI stays the only boundary.** The desktop never calls REST and never
   reads the token (unchanged from #2488). When a web surface has no CLI
   equivalent, this design **extends the CLI** (and the server where the CLI
   would otherwise have to re-derive web logic), it does not let the desktop
   diverge. Decision taken by the product owner on 2026-09-15 over the
   alternatives "deep-link the gap to the web" and "omit the gap".
3. **Parity by construction, not by copy.** Anything the web computes
   (Library rows, "Suggested for you", agent card fields) is served by one
   server function that both the web page and the CLI `--json` command call.
   A desktop reimplementation of web logic is a defect.
4. **Developer surfaces exist but are hidden.** The `--jsonl` inspector, raw
   AG-UI events, the one-shot runner and the command surface list move behind
   an explicit developer toggle, off by default.
5. **Honest about what only the web can do.** Two flows need an interactive
   session token that a PAT-backed CLI does not hold (agent builder mutations,
   admin). The desktop shows them as "Open in your browser" links with that
   exact wording, never as a disabled control with no reason.

## 3. Target information architecture

### 3.1 Rail (left column, 240 px expanded / 56 px collapsed, same as web)

Order, labels and gating are the web's `_app_rail.html` for a non-admin user:

1. Brand row (mark + "Agnes", collapse toggle, Cmd+\).
2. Search field, placeholder "Search data, knowledge, documents…" — v1
   searches conversations and Library rows already loaded; the web's
   `GET /api/knowledge/search` gets a CLI command in a later revision (see
   9, non-goal for v1, the field is still present so the map matches).
3. **New chat** (icon plus) — opens the empty chat state.
4. **Pinned** and **Recent** conversation lists, then **View all chats** —
   from `agnes chat sessions --json` (5.3); "No conversations yet." and
   "Couldn't load your conversations" empty and error rows verbatim.
5. **Library** (icon document) — 3.3.
6. **Agents** (icon robot) — 3.4.
7. Foot: **Take Agnes to your tools** (opens the web `/how-it-works#connect`
   in the browser), then the **user card** (avatar initials, name) whose menu
   holds Profile, My connections, My activity, How Agnes works (all open in
   the browser), a separator, **Desktop settings** (the only desktop-specific
   item; 3.6), and Logout is *not* offered (the CLI owns auth; the item reads
   "Signed in through the Agnes CLI" as a disabled row with the account
   email).

Removed from the rail: Marketplace, One-shot runs, Settings as a top-level
destination.

### 3.2 Chat

Empty state (no conversation selected or after New chat), verbatim from
`chat.html`:

- Greeting "Good morning / afternoon / evening, {first name}" (local clock,
  first name from `agnes whoami`).
- Heading "Ask Agnes anything", lede "Agnes answers from your company's own
  data, documents and shared memory — and shows you where each answer came
  from."
- "Suggested for you" chips from `agnes chat suggestions --json` (5.4), empty
  state "No suggested actions yet" / "Ask Agnes anything below, or add more
  relevant sources and capabilities to your Stack."
- The two door cards: "See what Agnes knows" → Library destination; "Take
  Agnes to your tools" → browser.
- Trust line "Secure. Private. Always in sync." with "See how Agnes works".

Composer: placeholder "Ask Agnes anything... (try: summarize revenue trends)",
circular send button, attachment button (uploads from #2488 stay), and the
**agent selector below the composer** labelled with the current agent
("Agnes" for the default), with a filterable menu and the footer link
"Manage agents" → Agents destination. The `/` slash menu is a non-goal for v1
(needs `GET /api/chat/skills`; listed in 9).

Thread: title, optional agent badge, header buttons **Files** (drawer listing
session files from `agnes chat sessions files <id> --json`, 5.5) and **Copy
transcript**. Per message: timestamp, **Copy**, and **Ask again** on the
latest assistant message only. Follow-up suggestion chips from the
`next_actions` trailer stay (they are the same chips the web renders).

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
in the browser (the definitions browser itself is a non-goal for v1).

Toolbar: search "Search library…", **Filter** (v1: kind and "Not added yet"
only), **Agents use it** toggle with count, list / grid toggle (list default),
**+ Add** menu with only the items a non-admin sees and that the desktop can
honour: "Upload a file" (the #2488 upload lane) and the three "Build a …"
items opening the web builder in the browser.

Tabs, sections and columns exactly as the web:

- **Knowledge**: Artifacts, Data packages, Apps, Recipes, Memory.
- **Capabilities**: Skills, Plugins, Agent templates.
- Columns Name (kind icon, title, description), Owner, Sharing, Access.
- Access cell: pill "Your agents use this" (locked) or button **Add to my
  agents**; after adding, the same row shows the pill and a remove action in
  its overflow menu, as on the web.

All rows come from `agnes library list --json` (5.1); add and remove go
through `agnes library add|remove` (5.2). Empty states "Your library is
empty" and "Nothing matches these filters" verbatim.

### 3.4 Agents

Header "Agents" with the web lede. Bands **Ready** ("Click one to open its
builder — Chat starts a conversation.") and **Drafts** ("Still being built —
click one to keep going."), empty state "No agents yet" with "+ Build an
agent".

Card: glyph, name (or "Untitled"), status pill "● Ready" / "○ Draft", role
line (or "No role yet — open to configure."), footer "{n} knowledge · {n}
tools · {n} surfaces", **Chat** (opens New chat with this agent selected),
and the trailing control: "Owned by {name}" / "Shared with you" / "Default"
lock, or **Delete**.

Constraints from the CLI auth model (5.7): card click, **New agent**,
**Delete** and everything else that mutates an agent need a session token.
The desktop offers them as "Open in your browser" (card click opens the web
builder for that agent; New agent opens `/agents?new=1`; Delete is shown
only when the CLI reports the session can delete, otherwise the row shows the
lock with the reason "Manage on the web"). Fields come from
`agnes agent list --json` extended per 5.7.

### 3.5 Chats page ("View all chats")

Same rows as the rail, full list with pin / rename / archive / delete row
actions (5.3), matching the web `/chats` page: columns Title, Agent, Last
message, Messages.

### 3.6 Desktop settings and Developer mode

"Desktop settings" (from the user menu) keeps the CLI executable path, the
status badge and the "Authentication stays with Agnes CLI" card. Below it a
**Developer** section with one switch, "Show developer tools", off by
default, persisted per machine. When on:

- the Chat inspector (Turn / Session / Raw) appears as a collapsible third
  column;
- a **One-shot run** item appears in the user menu (the existing screen,
  renamed from "One-shot runs", header "One-shot run", subtitle "Runs one
  prompt in an isolated session through `agnes chat --once`; not a
  conversation.");
- the "Command surface" list appears in Desktop settings.

Nothing else in the app changes with the switch.

## 4. Vocabulary contract

The desktop keeps every user-facing string in one catalog,
`clients/macos/Sources/AgnesDesktop/Vocabulary.swift`, keyed by web origin
(template file and string). A Python guard
(`tests/test_desktop_web_vocabulary.py`) parses that catalog and asserts each
string occurs verbatim in the web templates or JS (brand placeholder
normalised). A string the web does not have is allowed only in the
`desktopOnly` group, which the test prints and caps: Desktop settings,
Developer, Show developer tools, One-shot run, Open in your browser, Signed in
through the Agnes CLI, Manage on the web, and the reconnect / uncertainty
copy inherited from #2488. Adding to that group is a review item.

## 5. CLI and server extensions

Every new command follows the repo's command-UX standard (`--json`,
`--limit`, positional search term, "not found" hints) and the triple-surface
rules; each gets a `changelog.d` fragment, OpenAPI snapshot update, audit
posture and tests. Shapes below are normative.

### 5.1 `agnes library list [--tab knowledge|capabilities] [--json]`

Server: `GET /api/library?tab=` returns the same model the web page renders.
Implementation: the Library page's model builder in `app/web/router.py` is
extracted into `app/library_model.py::build_library_model(principal, tab)`
and both the template route and the new API call it. That single function is
the parity guarantee; a test renders the page and calls the API for the same
seeded user and asserts identical section and row lists.

```json
{
  "definitions": {"semantic_models": 3, "metrics": 78, "glossary_terms": 18, "browse_href": "/semantic-layer?tab=all_metrics"},
  "tabs": [
    {"key": "knowledge", "label": "Knowledge", "count": 13,
     "sections": [
       {"key": "data_package", "label": "Data packages", "lede": "Governed data you can query.",
        "rows": [
          {"kind": "data_package", "id": "crm", "name": "CRM — Customers, Contracts & Sales",
           "description": "…", "owner": "Your workspace", "sharing": "Shared with you",
           "access": {"state": "in_stack", "label": "Your agents use this"},
           "detail_href": "/library/crm"}
        ]}
     ]},
    {"key": "capabilities", "label": "Capabilities", "count": 17, "sections": ["…"]}
  ]
}
```

`access.state` is one of `in_stack`, `addable`, `locked` (admin-required),
with `label` carrying the web's pill or button text. Rows never carry
endpoints; the CLI knows the per-kind add and remove routes (5.2).

### 5.2 `agnes library add <kind> <id>` and `agnes library remove <kind> <id>`

Thin wrappers over the existing per-kind stack endpoints the web's "Add to my
agents" uses (data packages and memory domains through `/api/stack/subscribe`,
skills, plugins and agent templates through their store endpoints). Prints
the resulting access state; `--json` returns `{"kind", "id", "access": {…}}`.
Unknown kind or id is a typed error with the hint to run `agnes library list`.

### 5.3 Conversation actions

`agnes chat sessions --json` already returns the rail rows; it gains
`pinned` as a guaranteed boolean and `archived`. New subcommands:
`agnes chat sessions pin|unpin|rename|archive|unarchive|delete <id>` over the
existing `/api/chat/sessions/{id}/…` routes, `--json` returning the updated
row. `agnes chat sessions files <id> --json` returns the Files drawer list
(`GET /api/chat/sessions/{id}/files`). The `--jsonl` protocol is unchanged;
these are one-shot commands the desktop runs on its pool lane.

### 5.4 `agnes chat suggestions --json`

Server: `GET /api/chat/suggestions` returns the "Suggested for you" chips.
The task model that `app/web/static/js/chat_dashboard.js` derives on the
client today moves into `app/chat/suggestions.py` and the web page switches
to the endpoint (the JS keeps only rendering). Shape:

```json
{"items": [{"id": "who-has-access", "label": "Who has access to which data?", "prompt": "…", "icon": "users", "source": {"kind": "data_package", "id": "crm"}}]}
```

Alternative rejected: reimplementing the derivation in Swift (drift the
moment the web changes a rule).

### 5.5 `agnes whoami [--json]`

`{"name", "email", "is_admin", "brand": {"name": "Agnes"}}` from the existing
`/api/auth/me`-style route (or the session principal endpoint the web rail
uses) plus the instance brand name. Feeds the greeting, the user card and
brand substitution in every templated string.

### 5.6 Brand and instance

The brand name and the web base URL (for every "Open in your browser" link)
come from `agnes whoami --json` and the CLI's configured server URL
(`agnes status --json` gains `server_url`). The desktop never hardcodes a
host.

### 5.7 `agnes agent list --json` card fields

The v1 list response gains the builder fields the Agents cards show:
`status` (`ready` | `draft`), `role`, `counts` (`knowledge`, `tools`,
`surfaces`), `owner` (`{name, is_me}`), `shared_with_me`, `is_default`, and
`can_delete` computed server-side from the caller's credential (false for any
PAT). Existing fields stay; the OpenAPI snapshot changes are additive.

### 5.8 What stays web-only in v1 and why

- Agent builder (create, edit, delete, schedules, webhooks, memory approval):
  the server refuses any PAT (`403`) and the CLI runs on a PAT; the desktop
  opens the web. Revisit when the CLI holds an interactive session.
- Global knowledge search, `/` slash skills menu, semantic-layer browser,
  Library file and collection detail pages, admin: listed as non-goals with
  their endpoints so the next revision can add CLI commands the same way.

## 6. Desktop changes

- `AppModel.Destination` becomes `chat`, `chats`, `library`, `agents`;
  `settings` and `runs` move to the user menu (`runs` only in Developer mode).
- `MarketplaceView` and `MarketplaceDetailView` are replaced by `LibraryView`
  (tabs, sections, table, Access cell) reusing the table and pill components;
  the marketplace CLI calls (`marketplace search|detail`, `my-stack show`)
  are removed from `AgnesCLIProviding` because `library list` covers them.
- New `AgentsView` (bands and cards), `ChatsView` (full list), `UserMenu`,
  `DesktopSettingsView` (renamed from `SettingsView`), `DeveloperMode`
  (persisted flag).
- `ChatView` gains the empty state, the door cards, the composer placeholder,
  the agent selector below the composer, header Files and Copy transcript,
  per-message Copy and Ask again; the inspector column is conditional.
- `AgnesTheme` aligns to the web tokens: rail 240 / 56, row height 34,
  primary `#0284c7`, primary-light `#e0f2fe`, canvas and text as today
  (already the web's slate scale), Inter when available; kind colours for the
  Library sections map to the web's `--ds-kind-*` family.
- `AgnesCLIProviding` gains `libraryList`, `libraryAdd`, `libraryRemove`,
  `chatSuggestions`, `whoami`, `sessionFiles`, `sessionPin/Rename/Archive/
  Delete`, `serverURL`; each with a typed parser and golden JSON fixtures
  recorded from the real CLI.
- The Settings "MVP command surface" card lists the new commands and moves
  under Developer.

## 7. Testing

- Server: unit tests for `build_library_model`, `suggestions`, the agent list
  fields; the page-vs-API parity test (5.1); OpenAPI snapshot; triple-surface
  rows for every new route; audit posture.
- CLI: per-command tests against the fake server (`--json` shapes are golden
  fixtures under `tests/fixtures/cli/`), typed errors, hints.
- Desktop: parser tests over the recorded fixtures; view-model tests for
  Library filtering, Agents grouping (Ready / Drafts), Chat empty state
  selection, Developer mode gating; the vocabulary guard (4); the existing
  strict-concurrency ratchet and the real-CLI integration test extended with
  `library list` and `whoami`.
- Manual acceptance checklist in `clients/macos/README.md` rewritten screen
  by screen with the web page open beside it.

## 8. Rollout

1. Server and CLI (5.1 to 5.7) — one branch off `main`, mergeable on its own;
   the web keeps working through the extracted functions.
2. Desktop IA (3, 4, 6) — branch stacked on #2488 and on step 1's CLI;
   lands after #2486 and #2488.
3. Follow-ups (9) as separate specs.

## 9. Non-goals for v1

Global knowledge search, `/` skills menu, semantic-layer browser, Library
detail pages, agent builder in the desktop, admin pages, dark mode, multiple
live conversations, notarisation. Each is recorded with the endpoint it would
need so it can follow the same "extend the CLI" path.

## 10. Decisions

| # | Decision | Alternatives considered | Cost if wrong |
|---|---|---|---|
| 1 | Web IA and vocabulary are normative; desktop mirrors them 1:1. | Keep a desktop-specific IA (cockpit PRD) | Users learn two maps; support burden. |
| 2 | Gaps are closed by extending the CLI and server, not by desktop-only logic. | Deep links; omit | Longer v1; but no drift. |
| 3 | Library rows and suggestions are served by one server function used by web and CLI. | Duplicate derivation | A refactor of two web pages now versus permanent drift. |
| 4 | Developer surfaces stay behind one switch, off by default. | Remove them | Loses a debugging aid the team uses. |
| 5 | Agent mutations open the web until the CLI can hold a session token. | Ship a PAT-scoped builder subset | Would present a half-builder; the 403 is server policy. |
| 6 | Logout is not offered in the desktop; auth belongs to the CLI. | Wrap `agnes auth logout` | A desktop logout that leaves the CLI logged in would mislead. |
| 7 | Vocabulary guard test ties desktop strings to web templates. | Review discipline only | Strings drift silently; the guard costs one small test. |
