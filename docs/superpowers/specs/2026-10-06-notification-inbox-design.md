# Notification inbox — design

Status: approved 2026-10-06; implemented 2026-10-06 (deviations folded in below). Second opinion: OpenAI gpt-6-astra (findings folded in below).

## Problem

`app/notifications.py::publish_notification(user, payload)` is the one call
most producers already make to "tell a user something" (access requests,
@mentions, artifact watches, agent schedule attention, store verification,
artifact code-review hold, wallet notices, corporate-memory pending items).
It is fire-and-forget pub/sub to a desktop WebSocket: nothing is stored, the
web UI never shows it, and an offline user loses it. Three producers do not
call it at all (artifact shared / role raised, access request declined,
artifact expiry reminders) and reach users only by email or chat. An owner on
an instance without SMTP or a chat link never learns that someone asked for
access.

## Outcome

A persistent per-user inbox: a bell with an unread count in the rail, a
`/notifications` page, and the same inbox over REST, CLI and MCP so the
user's own agent can read and act on it. Each item says what happened, why
the user gets it, and links to where they act.

## Non-goals (v1)

Per-user channel preferences, routing email/Slack/Telegram through the inbox,
grouping or digests, live push to the browser, admin broadcast, acting on an
item inline (approve/decline from the inbox; brought in by v2 below), guaranteed delivery.

## Design

### Storage

One Postgres-only table `notifications` (Alembic revision, SQLAlchemy model in
`src/db_pg.py`, `src/repositories/notifications_inbox_pg.py` registered
PG-only in `_REGISTRY`, reached through its `*_repo()` factory):

| column | type | notes |
|---|---|---|
| id | text PK | |
| user_id | text not null | `users.id` |
| kind | text not null | e.g. `artifact_access_request` |
| title | text not null | bounded (200 chars) |
| body | text null | bounded (500 chars), no quoted user content |
| url | text null | validated, see *Links* |
| target_type | text null | e.g. `artifact_access_request`, `artifact`, `agent_run` |
| target_id | text null | |
| event_key | text not null | producer-supplied identity of the event |
| created_at | timestamptz not null | |
| read_at | timestamptz null | |

Unique `(user_id, event_key)`; insert is `ON CONFLICT DO NOTHING` and never
resets `read_at`. Indexes: `(user_id, created_at desc)`, partial
`(user_id) WHERE read_at IS NULL` for the count, `(created_at)` for pruning.
Rows older than 90 days are deleted by the existing daily retention sweep.

### Write path

`publish_notification` keeps its signature and desktop behavior and, in
addition, persists the item when the payload carries the inbox envelope
(`kind`, `title`, `event_key`; optional `body`, `url`, `target_type`,
`target_id`) and `user` is a real `users.id`. A keyword `inbox=False` skips
persistence. Persistence is best-effort: its own short transaction, a failure
is logged and counted, never raised into the producer, and is independent of
the pub/sub publish (one failing does not skip the other). Callers running on
the event loop (`async def` handlers, e.g. in `app/api/store.py`) call it via
a threadpool so the insert never blocks the loop.

The inbox is best-effort history, not the system of record. Pending work is
still decided on its own page (access-request panel, Schedules, store review);
reading a notification resolves nothing.

### Producers

Every producer passes the envelope, with an `event_key` derived from the
underlying record and its transition (e.g. `access_request:<id>:created`,
`mention:<mention_id>`, `watch:<channel_id>:<job_id>`, `wallet_notice:<id>`,
`artifact_expiry:<notice_id>`, `store_submission:<id>:<decision>`).
Where the record has no id for the transition, the key carries a date or a
timestamp instead: a share is `artifact_share:<artifact>:<level>:<UTC date>`
(one item per grantee, level and day), a store verdict is
`store_verification:<entity>:<state>:<timestamp>`, and a Corporate Memory
queue notice is `corporate_memory_pending:<timestamp>` (shared by every admin
of that run). `kind`, `event_key`, `target_type` and `target_id` are bounded
to 200 characters: an oversized `kind` or `event_key` drops the item (the
live publish still happens), an oversized target field is stored empty.
Wallet notices keep their own dotted kinds (`wallet.low_balance`,
`access.expiring`, …); the reason mapping matches them by prefix.

- Persistence happens regardless of email/chat outcome: a producer that
  raises on email failure before publishing (mentions,
  `app/worker/kinds_artifact_mentions.py`) is reordered so the inbox write
  comes first.
- The access-request owner cap (20/day) limits email and chat only; the
  inbox gets every request.
- Producers today missing title/url (watches, store verification/submission,
  wallet, code review) get them.
- The email/chat-only producers (share / role raised, access request
  declined, artifact expiry) add a `publish_notification` call.
- `sync completed` to every active user passes `inbox=False`. The Telegram
  script-result producer (keyed by Telegram username, not `users.id`) is not
  persisted.
- A mention's comment excerpt still reaches the desktop push under its own
  `excerpt` key; the inbox stores only the envelope, so it never keeps it.
- Titles and bodies describe the event ("Jana mentioned you in “Q3 plan”");
  they never copy comment text, agent answers or request messages, so nothing
  survives in the inbox after the user's access to the source is revoked.

### "Why you get this"

Derived from `kind` by one mapping at read time (e.g. access request → "You
own this artifact"; mention → "You were mentioned"; watch → "You watch this
artifact"; schedule attention → "You own this schedule"). Producers do not
supply it. The API returns it as `reason`.

### Links

`url` is stored only if it is an absolute path within Agnes (`/…`, not `//`)
or an `https://` URL whose origin is a configured Agnes origin (app host or
the artifacts reader host). Protocol-relative URLs, credentials, backslashes,
control characters and other schemes are dropped (the item is still stored,
without a link). Text is always rendered escaped.

### Access

Every surface is scoped to the authenticated caller's own rows; no admin view
of other users' inboxes. The REST routes use
`require_session_or_user_pat(allow_stack_surface=True)`: an interactive
session, a user PAT and the user's own analyst workspace / MCP connector
token are allowed; a restricted principal (an agent profile, its PAT, a
scheduler token, a Storage API token) is refused, because an inbox aggregates
information outside any agent's scope. MCP tools apply the same rule.

### REST

- `GET /api/notifications?unread=true&limit=50&before=<cursor>` — newest
  first, deterministic order `(created_at desc, id desc)`, `limit` capped at
  200, cursor pagination. Each item: `id, kind, title, body, url, reason,
  target_type, target_id, created_at, read_at`.
- `GET /api/notifications/unread-count` → `{"count": n}`.
- `POST /api/notifications/{id}/read` — idempotent; 404 for another user's id.
- `POST /api/notifications/read-all` — marks unread items created at or before
  the database clock's `now()` in the UPDATE itself (never the application
  clock, which may be skewed against the `created_at` default), so items
  arriving concurrently stay unread.

On the frozen DuckDB app-state backend the repo raises
`RequiresPostgresBackend` → typed 501; the bell is hidden.

### CLI

`agnes notifications list [--unread] [--limit N] [--json]`,
`agnes notifications read <id>`, `agnes notifications read --all`.

### MCP

`notifications_list` (unread flag, limit) and `notification_mark_read` (id or
all), defined once in `app/api/mcp/foundation_tools.py`. Items carry
`target_type`/`target_id` so an agent can act through the existing domain
tools (e.g. `artifact_access_request_decide`).

### Web

- Rail row "Notifications" with a bell and a server-rendered unread badge
  (same pattern as the agent-attention badge, capped "9+", 0 on any failure),
  hidden on the DuckDB backend.
- `/notifications` — a React page (`"legacy": false`): list newest first,
  unread emphasized, each item shows title, body, reason, relative time and
  one action that opens `url` and marks the item read (POST, never a mutating
  GET); "Mark all as read"; "Load more". The rail badge updates after read
  mutations without a full reload.

### Audit and docs

Read routes and mutations declare their audit posture; mark-read actions are
cataloged. A user-guide page under `app/user_docs/`, a `GLOSSARY.md` entry
for **Notification inbox**, a CHANGELOG fragment, `docs/api-reference.md`.

## v2 — Inbox: act without leaving the list (2026-10-07)

v1 kept "acting on an item inline" out of scope. v2 brings it in, the way
Linear's inbox does it: the list on the left, and the page where the selected
item is handled on the right. The full plan, with the item-by-item audit of
where each producer's link points, is the "Agnes Inbox" plan page
(claude.ai artifact `EUV6vFtXgamo85ZXpe24Js`). Decisions, by the product owner on 2026-10-07:

- The page is renamed **Inbox** and moves to `/inbox`; `/notifications`
  answers `308` to it with the query kept. The API, CLI and MCP keep their
  `notifications` names, since what they list are still Notifications.
- The tabs stay **Needs you** and **Updates**, each with a count (items
  waiting on you; unread updates).
- The rail entry keeps its place at the bottom of the sidebar, beside the
  account menu, and keeps the bell icon, the count and the
  highlighted / grey / dot rule. Only its name changes.
- Scope across the effort is the plan's "First release" plus "Next". No
  snooze, no badge-count settings, no custom Needs-you rules.

### Step 1 — the shell

- **Layout.** List and pane side by side; on a phone the list is the screen
  and an item opens full screen with Back. The open item, the tab and the type
  filter live in the URL (`?tab=updates&type=Mention&item=<id>`), so a reload
  or a link keeps them.
- **Rows.** Compact, Linear-style: type icon, title (bold with a dot while
  new), one line of context (type and why you got it; an admin queue's area;
  a handled item's outcome), time, and a New or Handled chip. Admin queues
  group apart from your own work in Needs you; Updates group by day.
- **Filter by type.** One facet over the type labels in
  `web/src/features/notifications/kinds.ts`, within the active tab. It
  filters what is loaded; Updates keeps Load more for older pages.
- **The pane.** One decision, `paneContent()` in
  `web/src/features/notifications/paneContent.ts`, says what the pane shows:
  - *native* — the link is same-origin and its path is a React route the
    server serves (`servedAsSpa` over the bootstrap's route list). The pane
    mounts a second router over the same route tree with an in-memory history
    at the link, so the page renders exactly as on its own, with the same API
    client and query cache. The bootstrap's route list carries each React
    page's own stylesheets, which the pane loads while the page is open, and
    the tab title is restored when it closes. A navigation inside it to another path leaves the
    Inbox for that page in the main window; one to a non-React page is a full
    navigation, as from any React page.
  - *summary* — everything else: title, body, why you got it, when, handled
    state and **Open page**.
  A hosted page gets **Open full page** (its current location); a summary
  carries **Open page** itself, so the two never appear together. Both are
  links, so a modified click opens a new tab. Every pane has close (Back on a
  phone or a window narrower than 1024px, where the item opens full screen).
  After any successful action inside the pane the lists refetch.
- **Keyboard.** ↑/↓ moves through the list and, while the pane is open, the
  pane follows; Enter opens the highlighted item; → moves focus into the open
  item; Esc closes the pane. Keys are ignored while typing, inside a dialog or
  menu, and once the person has clicked or focused into the pane the arrows
  belong to the hosted page. The open row carries `aria-current` and a polite
  live region announces what opened.
- **Layout.** On desktop the Inbox fills the window below the shell: the list
  and the pane each scroll on their own, so a hosted page scrolling an element
  into view never moves the list.
- **Reading.** Opening an item marks it read, once, including when the Inbox
  opens on a linked item; the row updates at once and only the counts refetch. Opening the Inbox keeps the v1
  "looked" rule: Needs you counts as seen, the rail number turns grey, and
  New chips stay until you leave.

### Step 2 — older pages in the pane (separate PR)

A third pane case, *framed*: each notification item gains `frame_url`, set by
the server from one reviewed per-path framing allowlist (the same list the
security headers read) to the item's link with `embedded=1`. The pane's order
becomes native → framed (`frame_url` set) → summary. Framed pages navigate the
top window for links that leave the item.

### Step 3 — rows, filters and Done (separate PR)

Who caused each notification (stored with new items), the From filter,
display options and Done on an update.
