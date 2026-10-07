# Issue reporting — "Report a problem"

Lets any signed-in user report a problem — a bug, a wrong answer, something
missing, or a question — from wherever they are in Agnes, with the context a
tracker needs (page, session, version, recent client errors, an optional
screenshot) attached automatically instead of re-typed into a Slack thread.

This is step 1 of a three-step effort — file, store, look up your own
reports, and mirror a summary to an operator's chat channel — plus the
`/me/issues` and `/admin/issues` web pages pulled forward from step 3. Later
steps add a support agent that tries to help first, and status/comments
flowing back from an external tracker. See "What comes next" below.

**Requires the Postgres app-state backend.** Issue reports are stored in a
Postgres-only table pair (`issue_reports`, `issue_comments` — the A3
PG-first ratchet described in [`migrations.md`](migrations.md)). On a
DuckDB-backed instance the "Report a problem" button and menu item do not
render at all — there is no button that would answer a 501.

## What it does

Click **Report a problem** — the button at the foot of the rail, or the same
entry in the account (avatar) menu — and a dialog opens with:

- A **title** (required, one line) and an optional **"What happened"**
  description.
- A row of chips showing exactly what will be **attached automatically**:
  the current page path, the app version, your browser, the chat session id
  (when the page URL carries `?session=…`), and a count of recent client
  errors, when there are any.
- A checkbox, **on by default**, to **include a screenshot** of the page as
  you see it right now.

Nothing is sent until you click **Report**. On success you see a toast
naming the issue number ("Reported as #42 — you'll hear back."); the dialog
closes and clears itself for next time.

## Using your own feedback widget instead (Marker.io)

If the instance already injects a **Marker.io** widget through
`instance.custom_scripts` (the example snippet in `instance.yaml.example`),
the same **Report a problem** button opens **that widget** instead of the
native dialog. The reporter fills one form — the widget's — and Marker files
it wherever you connected it (Linear, Jira, Slack, …). Nothing is stored in
the instance on this path; the widget is the record.

What the native dialog attached automatically travels along as the widget's
**custom data**, one key per chip, prefixed `agnes_` so it cannot collide with
custom data your own snippet sets: `agnes_page`, `agnes_app_version`,
`agnes_browser`, `agnes_viewport`, `agnes_language`, `agnes_chat_session_id`,
`agnes_recent_errors_count`, `agnes_recent_errors` (the most recent client
errors, up to five, as a JSON array that is always complete: when five would
exceed 2 000 characters the oldest are dropped, never the closing bracket)
and `agnes_captured_at`. The
signed-in user is set as the widget's **reporter** (email + display name), and
the widget takes the **screenshot** itself.

Notes:

- The hand-off is decided **at click time** by the presence of `window.Marker`.
  Marker's loader installs it synchronously as a command queue, so a click
  before the widget script has finished loading is replayed once it has — the
  same behaviour as the widget's own floating button. If the script never
  loads (a browser extension blocks it, the CDN is unreachable), the click
  waits up to four seconds for Marker's `load` event, then cancels the queued
  capture and opens the native dialog instead — a report is never left with
  no UI at all.
- The `agnes_*` keys are Marker custom data; the Marker.io project settings
  decide which of them are mapped into the connected tracker's fields.
- The rail button is the only entry point: when it hands off to Marker it
  hides Marker's own floating launcher (`Marker.hide()` on the widget's
  `load` event, and again on every `show`, because Marker re-shows the
  launcher after a capture closes). Nothing to configure. Note that
  `silent: true` in `window.markerConfig` does **not** hide the launcher — it
  only mutes Marker's console logging.
- The native dialog and `POST /api/issues` stay as the fallback: an instance
  without a widget, or a hand-off whose widget method throws, gets the dialog.
  `agnes issue report` and the `report_issue` MCP tool always file into the
  instance — they have no widget to hand to.

## What is attached, and what is not

The context envelope sent with every report:

| Key | Source | Notes |
|---|---|---|
| `page_url` | the page you were on | sensitive query parameters (`token`, `access_token`, `code`, `state`) are stripped **client-side** before the report is ever sent; the server accepts only http, https, mailto or a relative path (`400 invalid_page_url` otherwise), because the issue drawer renders it as a link |
| `app_version`, `app_commit` | the server | the server fills these in from its own build info if the client didn't send them |
| `user_agent`, `viewport`, `language` | the browser | standard `navigator`/`window` values |
| `chat_session_id` | the page URL's `?session=` | omitted when you weren't on a chat page |
| `recent_errors` | a client-side ring buffer (`client_diag.js`) | the **last 20** JS errors, unhandled promise rejections, and failed (non-2xx) `fetch()` calls seen on the page **since it loaded** — kept in memory only, capped at 300 characters per message, and never sent anywhere until you click Report |
| `request_id` | the server | the request id of the create call, for cross-referencing server logs |
| `captured_at` | the browser | timestamp of when the dialog was submitted |

**Privacy.** The report body, the context envelope, and the screenshot (when
attached) stay in the instance — they are not sent to any third party. The
optional operator webhook mirror (below) carries only a short text summary:
issue number, title, an excerpt of the body, the page URL, the app version,
and a link to the screenshot (which still requires login to view) —
never the full body, the raw context JSON, or the screenshot image itself.

The screenshot, when included, is a same-page render of `document.body`
captured client-side by the vendored [html-to-image](https://github.com/bubkoo/html-to-image)
(MIT license, `app/web/static/vendor/html-to-image.min.js`; the browser paints the
page into an SVG `<foreignObject>`, so modern CSS renders as on screen) — it never crosses
an iframe boundary or captures anything outside the current tab, and the
dialog itself is hidden for the moment of capture so the screenshot never
shows the report form asking for a screenshot. The library is fetched lazily,
only the first time a report is filed with the screenshot checkbox on — a
caller who never attaches one never downloads it.

## Looking up your own reports

**`/me/issues`** lists every report you've filed — status, replies and age
at a glance — with a filter for open/resolved/all. **Open means every report
that is not resolved**, which includes one the support tracker has moved to
`awaiting_customer`: that one badges as **Waiting for you** (**Waiting on
reporter** in the admin queue) and means support has answered and is waiting
on you. It is deliberately not a fourth tab, because a filter is the wrong
place to learn that the ball is yours. When support replies, the reporter
also gets a [notification](../app/user_docs/notifications.md) (kind
`issue_support_reply`) that opens the report: "Support replied on AGNES-8
“…”", or "Support is waiting for your reply on …" when the report is
`awaiting_customer`. One per ticket per push from the tracker,
however many replies it carries, keyed on the tracker's id for one of them,
so a re-push never repeats it. The reporter's own emailed replies and status
changes alone notify nobody. A reminder from the tracker is a reply like any
other, so a tracker rule that nudges by posting a public comment reaches the
reporter this way.

Opening a report shows the
body, the auto-captured context rendered readably (page, version, browser,
chat session, recent client errors), the screenshot when there is one, the
comment thread, and a box to add a comment. It is a static page: everything
on it comes from the same JSON API the CLI and MCP tools use below, fetched
client-side — there is no separate web-only endpoint.

**A closed report takes no more replies.** When the support tracker closes
a report for good (it pushes `replies_closed`, see
[`api-reference.md`](api-reference.md) under `/api/support/changes`), the
report stays **Resolved** and its reply box is replaced by "This report is
closed. If you still need help, report a new problem.", where "report a new
problem" closes the report's panel and opens the same **Report a problem**
dialog as everywhere else, with nothing prefilled. The admin's report panel
shows "This report is closed in the support tracker, so replies are turned
off." instead. The API refuses a comment or a comment upload on such a report
with `409 replies_closed`, for the reporter and for an admin, so `agnes issue
comment`, `agnes admin issue reply` and the MCP comment tools say the same; a
panel that meets the refusal shows it and swaps the reply box for the notice.
A resolved report the tracker has not closed keeps taking replies, and a
reply there reopens it. A comment posted moments before the close arrived is
still sent, but a file uploaded onto it after the close is refused, so the
comment goes without it. `agnes issue show` prints `replies closed` in its
header line. Clearing the external link (`POST
/api/admin/issues/{id}/unlink-external`, the External tracker section of the
admin's report panel) clears the flag with the rest of the link.

**What identifies a row.** Once the outbound send lands, the support
tracker's own key (`external_key`) is the identifier shown on the list and in
the detail drawer; until then — and for every report filed before a tracker
was connected — it is the local `#42`. Nothing in between: a report still
sitting in the outbound queue has no ticket, so nothing on the row claims one.
The drawer keeps the local `#42` in its sub-line whenever the title is showing
a tracker key, because the local number is the one identifier a report has
from the moment it is filed and never loses. Either will resolve: `agnes issue
show`, the `get_issue` MCP tool and the `?report=` deep link all take a
number, an `iss_…` id, or the tracker key. The local number is the one that
always works: a purely numeric ref is read as the local number, a tracker key
that somehow labels two reports resolves to neither (rather than to a guess,
since the same lookup serves `comment` and `resolve`), and a key containing a
`/` cannot travel in a URL path segment at all. In any of those cases the
`iss_…` id reaches the report.

The **Category** column is the tracker's classification after triage
(`external_category`). Empty means no verdict has been reached, which covers
two ordinary cases: a report filed minutes ago that nobody has triaged yet,
and a legacy row that predates the tracker sending categories at all.
Neither gets a placeholder. The column is left off the table altogether when
the instance has no tracker configured to push (`AGNES_SUPPORT_PUSH_SECRET`, from
the environment or the vault) AND no
report carries a category — the second half matters because retiring a
tracker must not hide the classifications it already wrote. There is no kind picker
on any surface: the classification is the tracker's, applied by whoever
triages. `agnes issue list` mirrors both as `TICKET` and `CATEGORY` columns,
keeping `#` as its first column because that is the id its own `show` and
`comment` subcommands take.

A single report has a URL: **`/me/issues?report=<id>`** opens the list with
that report's panel already open, so a link can point at one report instead
of at the list. `<id>` is the same thing `agnes issue show` takes — `42`,
`iss_...`, or the tracker key the row is showing (`TEAG-123`, matched
whatever case you type it in). One resolver serves all of them, so an
identifier that works in a link works in the CLI and the MCP tools too.
`/admin/issues?report=<id>` does the same on the admin queue. Opening a report by clicking it puts the link in the address bar,
ready to copy (as `?report=iss_...`, so one report has one link however you
reached it). A link to a report you cannot see lands on the list with "That
report isn't available" — the same sentence whether it does not exist or
belongs to someone else, so a link is never a way to find out which. Any
other failure leaves the panel and the link in place: it is worth reloading.

```bash
agnes issue report "Tables render raw markdown while streaming" \
    --body "During streaming I see raw | and --- until the answer completes." \
    [--url URL] [--screenshot PATH] [--attach-doctor] [--json]

agnes issue list [--status active|open|awaiting_customer|resolved|all] [--limit N] [--json]
                                    # active (the default) = everything not resolved
agnes issue show ID                 # ID accepts 42, #42, iss_..., or a tracker key
agnes issue comment ID "some text"
```

Any agent (the sandbox's own assistant, or an agent profile) can also answer
"what have I reported?" through the internal-table mechanism, no different
from any other Agnes data:

```sql
SELECT number, title, status, last_activity_at FROM agnes_issues WHERE status <> 'resolved';
SELECT body FROM agnes_issue_comments WHERE issue_id = 'iss_...';
```

`agnes_issues` and `agnes_issue_comments` are row-filtered per caller — a
reporter sees only the issues they filed and every comment (including an
admin's reply) on those issues; an admin sees every row. Server-side only
(Postgres backend); not synced by `agnes pull`.

## The admin queue

**`/admin/issues`** ("Content" in the sidebar) lists every report across
every reporter — the same shape as `/me/issues` plus who filed it. Opening
one adds a reply box and a **Resolve** action with an optional note; a
second Resolve on an already-closed report surfaces the exact 409 message
("#42 was already resolved by X at T") rather than a generic failure. Same
CLI and MCP surface underneath:

```bash
agnes admin issue list [--status active|open|awaiting_customer|resolved|all] [--limit N] [--json]
agnes admin issue show ID
agnes admin issue reply ID "some text"
agnes admin issue resolve ID [--note "fixed in 0.99.0"]
```

## MCP tools

Available on both the HTTP foundation server and the stdio server the
sandbox agent runs: `report_issue`, `list_my_issues`, `get_issue`,
`issue_comment` — and, admin-only, `issue_queue_list`, `issue_reply`,
`issue_resolve`.

## Mirroring reports to your team's chat

Configure an incoming webhook URL that accepts `{"text": "..."}` (Slack,
Mattermost, Google Chat, Discord, or anything with that shape) and every
filed report posts a one-message summary there — issue number, title, a
short excerpt, the page and version, a login-gated link to the screenshot
when there is one, and a `Show:` line carrying both ways to open the report:
a direct link to it in the admin queue (`/admin/issues?report=<number>`) and
the CLI command. The line is marked `(admin)` because neither route answers
an arbitrary reader: the page requires the `Admin` group, and the command
shows the caller's own report or, as an admin, any report.

```yaml
# config/instance.yaml
issues:
  webhook_url: "https://hooks.example.com/services/..."
```

Env override: `AGNES_ISSUES_WEBHOOK_URL` (wins over the config value). The
record in the instance is always the source of truth — the report is stored
whether or not a webhook is configured, and whether or not delivery
succeeds; the webhook is a copy, delivered as a background task after the
report is filed so a down channel never blocks or loses a report. Leave
`webhook_url` empty (the default) to keep reports in the instance only.

## What comes next

Named here so nobody accidentally re-designs them as part of step 1:

- **Step 2** — a `support` agent profile, opened from the dialog with the
  captured context already loaded, that tries to help before a human has
  to; the dialog grows an "Ask the support agent first" path.
- **Step 3** — the `/me/issues` and `/admin/issues` web pages shipped early
  (above); still open: an unread badge, comments and status flowing back
  from an external tracker (e.g. Linear or Jira) via webhook, and the
  existing `semantic_feedback` ("that answer looked wrong") mechanism
  folded in as `kind='wrong_answer'` with its old routes kept as aliases.

## See also

- [`RBAC.md`](RBAC.md) — access control model (issue ownership is a simple
  owner-or-admin check, not a grantable resource type)
- [`migrations.md`](migrations.md) — the A3 PG-first ratchet that makes this
  a Postgres-only feature
- [`observability.md`](observability.md) — audit posture for the `issue.*`
  actions this feature writes
