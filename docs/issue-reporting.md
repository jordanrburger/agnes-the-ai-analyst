# Issue reporting — "Report a problem"

Lets any signed-in user report a problem — a bug, a wrong answer, something
missing, or a question — from wherever they are in Agnes, with the context a
tracker needs (page, session, version, recent client errors, an optional
screenshot) attached automatically instead of re-typed into a chat thread.
Each capability on top of filing has its own switch, listed under
[Switches](#switches).

**Requires the Postgres app-state backend.** Issue reports are stored in a
Postgres-only table pair (`issue_reports`, `issue_comments` — the A3
PG-first ratchet described in [`migrations.md`](migrations.md)). On a
DuckDB-backed instance the "Report a problem" button and menu item do not
render at all — there is no button that would answer a 501.

## Switches

Each is off by default.

| Switch | Needs first | Section |
| --- | --- | --- |
| `issue_reports_enabled` | Postgres app-state | [What it does](#what-it-does) |
| `issue_triage` | A rubric, turned on | [Triage](#triage-who-answers-a-report) |
| `issue_responders` | `issue_triage` | [Responder queues](#responder-queues-who-works-a-report) |
| `issue_withdraw`, `issue_relink`, `issue_responder_reply_items` | `issue_responders` | [Responder queues](#responder-queues-who-works-a-report) |
| `issue_awaiting_reporter` | Nothing for admins; `issue_responders` for responders | [Waiting on the reporter](#waiting-on-the-reporter) |
| `issue_participants` | Nothing | [Participants](#participants-people-besides-the-reporter) |
| `issue_duplicates` | `issue_responders`, `issue_participants` | [Duplicates](#duplicates-the-same-problem-reported-twice) |
| `issue_connectors` | Nothing | [Issue connectors](#issue-connectors) |
| `issue_answer_first` | `issue_connectors`, `issue_triage` | [Automated answers](#automated-answers) |
| `admin_queue_skips_linked_reports`, `issue_reply_follow_up` | A support tracker | [Looking up your own reports](#looking-up-your-own-reports) |
| `support_pull_inbound` | A support tracker | [Pull](#when-the-support-tracker-cannot-reach-the-instance-pull) |
| `session_analysis.failure_issues.enabled` | Session analysis | [Recurring failures](session-analysis.md#recurring-failures-become-issues) |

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
optional operator webhook mirror (below) carries only a short summary:
issue number, title, an excerpt of the body, the page URL, the app version,
and a link to the screenshot — never the full body, the raw context JSON, or
the screenshot image itself. The link requires login, except on a Google Chat
webhook, where it is a signed link anyone holding it can open for 30 days
(see the mirror section).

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
that is not resolved**, which includes one moved to `awaiting_customer`, by
the support tracker or, inside Agnes, by staff
([Waiting on the reporter](#waiting-on-the-reporter)): that one badges as
**Waiting for your reply** (**Waiting on reporter** in the admin queue) and
means whoever answers it is waiting on you. It is deliberately not a fourth
tab, because a filter is the wrong place to learn that the ball is yours. The
status is named `awaiting_customer` rather than after the tracker's own
workflow state, so a rename over there never becomes a migration here. When the support tracker changes a
report, the reporter also gets a [notification](../app/user_docs/notifications.md) (kind
`issue_support_reply`, the item titled with the report's title) that opens
the report. Its second line is the news and the report's tracker key (or
`#number`):

- **Support replied**, or **Waiting for your reply** when the report is
  `awaiting_customer`, for a push that adds a support comment. One per ticket
  per push, however many replies it carries, keyed on the tracker's id for one
  of them, so a re-push never repeats it.
- **Resolved**, **Waiting for your reply** or **Replies closed** when an
  applied push moves the stored status to `resolved` or `awaiting_customer`,
  or flips `replies_closed` to true. Only a change from the stored value
  counts, so a push re-sending the same status says nothing, and the key
  carries the snapshot's `updated_at`, so a report resolved, reopened and
  resolved again tells the reporter twice. When both flip in one push,
  **Replies closed** wins: it is the one that changes what the reporter can
  do. When one ticket appears twice in a batch, the status before the first
  change is compared with the status after the last.

A report the support tracker resolved shows who resolved it there, on the
reporter's report sheet and in the admin panel's "Resolved by" line: the
person's name, or **Automation** when a tracker automation closed it. The
tracker sends the name with the resolution (`resolved_by` on
`/api/support/changes`); a report resolved before it did, or by a sender that
does not know, shows no name until the tracker pushes it again.

A push that carries both a support reply and one of those changes is one
notification, named after the change: a resolution nearly always comes with
a closing comment, so naming the reply would hide almost every resolution,
and the reply is on the report the notification opens. A reopen (back to
`open`) notifies nobody: nothing is asked of the reporter, and the support
reply that usually explains a reopen notifies on its own. The reporter's own
emailed replies notify nobody. A reminder from the tracker is a reply like
any other, so a tracker rule that nudges by posting a public comment reaches
the reporter this way. Notifications are sent after the push is answered,
and one that fails is logged and never fails the push.

Admins are told about each waiting report through the admin-queue
notifications (`app/services/admin_queue_notify.py`): the report's title,
then its tracker key or "Report #N", then the reporter. A report waits on an
admin while it is not resolved (`src/repositories/admin_queue_items_pg.py`,
the `issue_reports` queue), and the `/admin` "Needs you" count reads the same
predicate. With the rollout switch `admin_queue_skips_linked_reports` on
(`features.admin_queue_skips_linked_reports`, off by default, #5736), a report
with an `external_key` does not wait: the support tracker handles it, an item
already open for it is marked handled with "Sent to the support tracker", and
clearing the link on a still-open report brings it back as new. Linking, a
push from the tracker and an unlink each ask for a queue refresh, so the item
follows within seconds. The report's `kind`
is not shown: the report surfaces never set it, so it is `bug` on nearly
every report. The column and the API field stay.

Opening a report shows the
body, the auto-captured context rendered readably (page, version, browser,
chat session, recent client errors), the screenshot when there is one, the
comment thread, and a box to add a comment. It is a static page: everything
on it comes from the same JSON API the CLI and MCP tools use below, fetched
client-side — there is no separate web-only endpoint.

**A reply on a closed ticket.** When the support tracker closes a ticket for
good it pushes `replies_closed` (see [`api-reference.md`](api-reference.md)
under `/api/support/changes`). What a reply does then depends on the rollout
switch `issue_reply_follow_up` (`features.issue_reply_follow_up`, off by
default; turn it on only once the support intake answers `op: "rebind"`).

With the switch off, a closed report takes no more replies. The report stays
**Resolved**, its panel's badge row adds **Replies closed**, and its reply box
is replaced by an info alert: "This report is closed. If you still need help,
report a new problem.", with a **Report a new problem** button under it that
closes the report's panel and opens the same **Report a problem** dialog as
everywhere else, with nothing prefilled. The admin's report panel shows the
same badge and an alert reading "This report is closed in the support tracker,
so replies are turned off." instead, with no button. The API refuses a comment
or a comment upload on such a report with `409 replies_closed`, for the
reporter and for an admin, so `agnes issue comment`, `agnes admin issue reply`
and the MCP comment tools say the same; a panel that meets the refusal shows
it and swaps the reply box for the notice. A file uploaded after the close onto a
comment posted moments before it is refused, so the comment goes without it. The same refusal
holds with the switch on for a report the tracker closed without naming a
ticket, since there is no ticket to follow up.

With the switch on, a closed report that has a ticket keeps its reply box: the
reporter and an admin can comment and attach files as on any report, the box
reads "Support closed this ticket. A reply opens a follow-up ticket.", and the
admin's External tracker panel says the next reply moves the report on. The
detail response carries `replies_open`, which the panels read to choose
between the two. `agnes issue show` prints `ticket closed` in its header line
in both cases.

The reply is stored as usual and waits in the outbound queue. Before the sender
delivers any comment or comment file of a report with `replies_closed`, with the
switch on or off, it asks
the support intake to move the report (`op: "rebind"`, below) and waits for the
answer; the upload queue skips such a report until then. Only after the new key
is recorded does it deliver the queued replies, with the ordinary `comment` and
`comment_attachment` operations, which now land on the new ticket. So no reply
is in flight while the key changes, and the guard that refuses to record a
comment against a key the report no longer holds never fires for it. Both
senders (the write path's background task and the retry worker) do this; the
intake answers both with the same key and the write below makes the second a
no-op. The switch decides only whether a reply is accepted: a reply accepted
while it was on, and one posted moments before the close arrived, both go to
the follow-up ticket, even if the switch is off by the time they are sent.

The support contract operation:

```json
{ "contract_version": 1, "op": "rebind", "issue_id": "iss_4f2a...", "from_key": "AGNES-17", "issue_number": 42 }
```

`issue_number` is the report's local number, optional, so the intake's internal
notes on the two tickets can name the report.

answers `{ "ok": true, "issue_key": "AGNES-42", "replayed": false }`. The
intake files a follow-up ticket for the same report, links it to the closed
one, and answers its key; a retry on the same `issue_id` and `from_key` answers
the same key. When the old ticket turns out not to be closed it files nothing
and answers `from_key` itself. On the answer the sender writes, in one
statement guarded on the report still holding `from_key`: `external_key` set
to the answer, `from_key` appended to `external_key_history`, `replies_closed`
cleared, and a report showing **Resolved** reopened. Files of unsent replies
that already reached the old ticket are re-armed, so they are sent again to the
new one, and the list of files support removed is cleared with the old
ticket. When the answer is `from_key` itself, only `replies_closed` is cleared
and the reply goes to the same ticket. When the guard fails, another sender has
already moved the report, and this one delivers to whichever key the report
holds now. A retryable refusal leaves the replies queued and backs the thread
off like a failed comment; a refusal the intake marks non-retryable is stamped
on the reply as `external_error`, the way a refused comment is, for an admin to
see. Each move is audited as `issue.external_rebound`. Same report, same
number, same thread: only the key changes. The reporter's page and the admin
drawer show the earlier keys next to the current one ("#42 · follows
AGNES-17"), and so does `agnes issue show`.

Reports filed by session analysis (`app/worker/kinds_session_failure_issues.py`)
do not reply to a closed ticket: the repository refuses a comment on a closed
report unless its caller asks for the follow-up, and only the two API routes
do, so their evidence comment is still refused with `IssueRepliesClosed` and a
new report is filed instead, as before. Clearing the external link (`POST
/api/admin/issues/{id}/unlink-external`, the External tracker section of the
admin's report panel) clears the flag and `external_key_history` with the rest
of the link: the report may be filed again to a ticket that follows none of
them.

**Files over 3.5 MB reach support as a link.** A reply may carry up to five
files of up to 50 MB each. The link between Agnes and the support tracker is
capped at 5 MiB per request, so only a file up to 3.5 MB (3,500,000 bytes)
crosses as an attachment drawn on the ticket. A larger file stays on the
instance, shows in the reporter's thread like any other, and the copy of the
comment sent to the tracker (never the stored comment the reporter reads)
starts with one line per such file:

```
[capture.mp4 (12.3 MB, link valid until 2026-11-06)](https://<your-host>/api/issue-file-links/...)
```

The lines come before the reporter's words because the tracker shortens a
comment that is too long by cutting its tail, so a link can never be the part
that is cut. A reply that is only such files is sent with the link lines as
its whole text. A comment waits for the files its reply box announced for up
to 15 minutes after the latest of them landed (not after the comment was
written), so a slow 50 MB upload does not miss its comment. While the comment
carrying a link is on its way to the tracker, the file cannot be deleted
(`409 upload_in_flight`). Once the comment has gone the file counts as sent, and the
reporter can no longer delete it (`409 already_sent`, saying a copy support
saved would not be removed).

The link needs no login and works for 30 days from when the comment is sent.
Why that was accepted: a file mirrored into the tracker stays there
indefinitely, and a link that expires after 30 days is less exposure over
time. The trade is that anyone who holds a copied URL can download the file
until it expires. The guards that bound it:

- the URL carries an HMAC-SHA256 signature over the report, the upload and the
  expiry, under a key derived only for these links from the server's signing
  secret (not a transport secret such as the push secret), compared in
  constant time before anything is read from the database;
- a bad signature, an expired link, a deleted upload and a missing file all
  answer the same `404`, so the route reveals nothing about which ids exist;
- the file is always a download (`Content-Disposition: attachment`,
  `application/octet-stream`, `nosniff`, a sandboxing CSP), so an uploaded
  HTML or SVG never renders in the instance's origin, with
  `Cache-Control: private, no-store`;
- no session is read or written, and every download is audit-logged as
  `issue.file_link_download` with the upload id, never the bytes.

The link is built from the instance's public URL, resolved the way every
absolute link Agnes mints is (`PUBLIC_URL`, then `server.public_url`, then the
base URL the instance was deployed with), and only when that is `https`.
Without one the limit is 3.5 MB: `GET /api/issues/{id}` reports it as
`max_upload_bytes`, the reply box refuses a larger file when it is picked, and
the API answers `413 upload_too_large` naming 3.5 MB, rather than ever sending
a relative or cleartext link. If the URL disappears between the upload and the
send, the comment goes without that file, which is then stamped "not in the
thread: the comment was sent without it". Over 50 MB the
file is refused outright: "that file is over 50 MB, too large to attach
here", with no alternative offered. Rotating the server's signing secret
(`JWT_SECRET_KEY`) invalidates every link already sent.

**Disk.** These files live under `{DATA_DIR}/issues/<id>/uploads/` for the
life of the report, like every upload. What bounds the total today is only
the per-file cap and the five files per comment, so one comment can hold
250 MB; there is no per-reporter quota and no retention sweep. Size the data
disk for it, or watch its usage.

**Files support attaches.** A push from the support tracker names each file
on a support comment, and the instance fetches the bytes afterwards with the
outbound credentials: right after the push for up to three files and about a
minute, then on every `support-sync` tick for the rest. A file is fetched in
pieces, each one response of the tracker's (up to 3.5 MB), written to a
temporary file and published under `{DATA_DIR}/issues/<id>/attachments/` only
once the last piece has arrived and the total matches the size the push
declared. Every piece is checked: its offset, the file's size, that it does
not run past the end and that the next piece starts where it ended. A bad
piece or a failed request discards what arrived and the file is fetched again
from the start after a backoff; a refusal from the tracker stamps it
`fetch_error` and it is not asked for again. A fetch that runs into the end of
its time between two pieces is dropped the same way and starts again from the
beginning after the backoff, so a file that keeps running out of time does not
hold up the ones queued behind it. The instance holds up to 50 MB
(50,000,000 bytes) per file and stamps a larger one before asking for it. A
tracker that does not hand a file over in pieces sends it whole, which works
as before for a file of up to 3.5 MB. These files count toward the same data
disk as the uploads above.

**A file that keeps failing is given up on.** Every failed attempt backs
off, doubling from one minute to the six-hour cap (`attempts`). The file's
own failures are also counted apart (`fetch_faults`): a bad piece, a fetch
cut at the end of its time, and a request that fails after the tracker has
already answered a piece of this attempt. The 17th of those stamps the file
`fetch_error` with `not fetched: 17 attempts failed, so the instance stopped
trying`. A request that fails before the tracker answers anything (an outage,
a wrong secret, an address that does not reach the tracker) and a disk write
error back off but are not counted toward the give-up, so a problem with the
instance or the tracker as a whole never gives up the queue, during it or
after it. For a file that fails the same way every time, the stamp comes
about 50 hours after the first attempt, or about 52 at the default 15-minute
`support-sync` tick; a file that lands first is stored and both counts go
back to zero. From the 10th failed attempt on, each one is logged as a
warning naming the attachment and both counts (`support attachment <id>
failed (attempt <n>, <k> of 17 toward giving up); backing off`), and the
give-up as an error (`support attachment <id> failed <n> times (<k> of them
its own); giving up, it is stamped and not fetched again`). No log line
carries the file's bytes. The stamp is final: nothing fetches the file again, and a
re-push of the same comment does not reset it, so support has to attach it to
a new reply. The one exception is an instance running more than one process
(a role split, or `UVICORN_WORKERS` above 1), where two processes can fetch
one file at once: a stamp, from the give-up or from a refusal, never lands on
a row the other process has already stored, and a store that lands after a
stamp clears it.

**What the thread shows for a file that is not here.** A support comment
links its files by the tracker id, and the page draws a short note with the
filename in the place of a file the attachment route cannot serve, the same
way it draws a file support removed. Each comment of `GET
/api/issues/{issue_id}` carries the thread-wide lists the page reads, judged
per tracker id over every copy of the file (two comments can link one file):

| State | Rows of that tracker id | Thread shows |
| --- | --- | --- |
| Removed by support | any row has `removed_at` | the filename and "Removed by support" (`removed_attachments`) |
| Stored | any row has `stored_path` | the file |
| Given up | every row has `fetch_error` | the filename and "Not available" (`unavailable_attachments`) |
| On its way | otherwise | the filename and "On its way" (`pending_attachments`) |

Removed wins over the others, so a file that was stamped and then removed
reads as removed. The `fetch_error` text is never shown: it can carry the
tracker's own refusal (`400 invalid_payload from support intake`), which
means nothing to a reporter, so the note is the same for a file over the
50 MB ceiling, one the tracker refused and one given up after 17 failures.
An open report refreshes every 10 seconds, so "On its way" turns into the
picture or the link on its own once the file lands, and into "Not available"
once it is stamped. A file held back only by failures that do not count
toward the give-up (a tracker outage, a wrong secret, a full disk) stays "On
its way" for as long as they last, and so does one whose fetch never runs (the
outbound tracker settings were removed). A later comment that links a stamped
file adds a fresh copy that is fetched again, so the file reads "On its way"
until that copy lands or is stamped too. The admin page shows the same
thread. `agnes issue show` prints each body as written; its `--json` and the
`get_issue` MCP tool return the three lists.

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

agnes issue assigned [--status ...] [--limit N] [--json]   # reports assigned to your teams
agnes issue resolve ID --version N [--note TEXT]           # a report assigned to your team
agnes issue reassign ID --to RESPONDER --reason TEXT --version N
agnes issue await-reporter ID --version N [--undo]         # waiting on the reporter, or back to open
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
("#42 was already resolved by X at T") rather than a generic failure. The
reply box on both pages is the design system's `MarkdownEditor`
(`@keboola/design/markdown-editor`, wrapped in
`web/src/features/issues/IssueCommentEditor.tsx`): WYSIWYG, a floating
toolbar on selection, Markdown shortcuts, Cmd/Ctrl+Enter to send, and an
8,000-character counter; the send button is disabled past the limit. Same CLI and MCP surface underneath:

```bash
agnes admin issue list [--status active|open|awaiting_customer|resolved|all] [--limit N] [--json]
agnes admin issue show ID
agnes admin issue reply ID "some text"
agnes admin issue resolve ID [--note "fixed in 0.99.0"]
agnes admin issue await-reporter ID [--undo]
```

## Triage: who answers a report

Behind the `issue_triage` rollout switch. An admin defines the instance's
**rubric**: its **responders**, each an id, a name, a description of what it
takes, and who answers (an instance group, or the support tracker), plus the
**coordinators** group behind the **default responder**, which takes every
report nobody else does. With no coordinators group named, the default
responder is the system `Admin` group.

```bash
agnes admin issue rubric show [--json]
agnes admin issue rubric set rubric.json
```

`rubric.json` holds `responders` (`id`, `name`, `description`, `kind` of
`group` or `support_tracker`, and `group_id` for a group), an optional
`coordinators_group_id`, and `enabled`. Saving refuses a responder naming a
group that does not exist (`400`), and a coordinators group with no active
members (`409 coordinators_empty`), because reports nobody else takes would
reach nobody. The new-instance doctor's `issue-triage` check warns when that
group empties later. Switching the rubric on records the moment; switching it
off clears it.

**While the rubric is on**, a new report is written as waiting for triage in
the transaction that files it, together with an `issue-triage` job. The job
assigns the report a responder once: a responder whose group is gone, and a
decision that fails, both fall back to the default responder. A report the
instance withholds from outside services (filed from a transcript or audit
log page, or by session analysis with conversation links, while super admin
mode is on) skips the job and goes straight to the default responder. A report
session analysis files without conversation links (`source_surface =
'session_analysis_signals'`) is classified like a person's report, on its
identifiers alone: a platform code goes to whichever responder takes Agnes's
own problems, the support tracker when the rubric says so.

**How the job decides.** One structured LLM call per report, on the
instance's own `ai:` key, labelled with the `issue_triage` workload in the
`llm_calls` ledger. The rubric (each responder's id, name and description)
and the rules go in the system prompt; the report's title, body, surface,
page and context go in the user prompt, each fenced as untrusted text the
model must not take instructions from. The answer is a responder id from an
enum of the rubric's ids plus `default`, a confidence between 0 and 1 and a
one-sentence reason. A rubric with no responders makes no call. The model is
`issue_triage.model` in `/admin/server-config`; blank means
`claude-sonnet-5-5` on Anthropic or Vertex, falling back to the `ai:` block's
model when the provider lacks it, and the `ai:` block's model on any other
provider. Each job attempt makes one call of at most 60 seconds (two when the
default model is not available and the fallback model is tried). A rate limit,
a timeout or a provider 5xx fails the attempt, so the job retries a minute
later, while the report has waited less than the job's retry delay times its
attempts minus one (two minutes by default). The job's last attempt always
starts past that, so there such an error is a failed triage, and a report never
waits for the stale-triage sweep because of one. Any other error is a failed
triage at once.

Each outcome is a row in `issue_responder_moves`, so tuning has the data:

| Outcome | `issue_triage.state` | Move | Responder | Reason |
|---|---|---|---|---|
| Decided | `decided` | `triage` | the pick | the model's reason |
| Unsure: a responder other than `default` picked with confidence below `issue_triage.confidence_threshold` (default 0.6) | `decided` | `triage_unsure` | default | `` picked `<id>`: `` and the model's reason |
| Failed: no AI key, a timeout, a provider error, or an answer outside the schema | `failed` | `triage_failed` | default | `triage failed: <error type>` |
| The pick's group is gone | `decided` | `triage` | default | `` the chosen responder is gone: picked `<id>`: `` and the model's reason |
| Withheld from outside services | `skipped` | `triage` | default | `withheld from outside services` |

The confidence is stored on the move and the triage row in every case the
model answered. The doctor's `issue-triage` check warns when, over the last
7 days (or since the rubric was last saved, if later) and at least 10
triaged reports, more than half were unsure or failed: triage looks healthy
while every report lands with the coordinators. It also warns while the rubric
names no responder, since then no report is triaged at all.

**Only a report assigned to the support tracker is sent there**, from the
immediate send and from the retry worker alike; a report waiting for triage
is never sent, across a restart too. A report filed before the rubric was
switched on is sent as before. A report filed after that with no triage
record is not sent: it is given one, and its job, on the next send attempt.
Switching the rubric or the switch off changes only reports filed afterwards:
a report already assigned keeps its responder, and one still waiting is
released when its job runs and sent as before. A report waiting more than ten
minutes, because its job was lost or ran out of attempts, gets a new job from
the `issue-triage-sweep` job, which the scheduler runs every ten minutes while
the switch is on, with or without a support tracker, and hourly while it is
off, so a report left waiting when triage was switched off is still released
and sent. A rubric that is off saves even when its
coordinators group has no active members, so it can always be switched off.

**When the support tracker declines a report.** Support can hand a report
back instead of answering it: the tracker's push then carries `declined`
(the reason, who declined, when) beside status `resolved`. With the switch
and the rubric on, Agnes applies the push's public replies, keeps the report
open instead of resolving it, assigns it to the default responder as a
`decline` move (reason: the decline reason, or `no reason given`; the
decliner's name in `actor_name`, since they are not a person on this
instance), clears the tracker link with the key kept in
`external_key_history`, and **releases the key**, all in one transaction.
The report is then held from the tracker like any report assigned to a
group, so neither send path files it again, and its queued and later
replies stay queued: the reply queue only sends for a report with a key.
Every later push naming that key applies nothing and is listed as ignored
with reason `released`. The decline counts only while the report is the
support tracker's: one already assigned elsewhere takes the push's replies
and fields but keeps its status.
With the switch or the rubric off, `declined` is ignored and the report
resolves as before. The reporter sees the report open again with support's
replies and no tracker key; the decline reason is staff-only, kept on the
move.

A released key lives in `issue_released_keys` (report, key, cause
`decline` or `withdraw`, the move that released it, when), so a withdraw
reuses it. A report with a released key is held from the tracker whatever
its responder, so even an assignment back to the support tracker files
nothing, and a filing answer that lands after the decline does not link it
again. A relink (below) deletes the row first, in the move that sends the
report to support again.

The triage state and every assignment (with its reason, who made it and
when) live in tables of their own, `issue_triage`,
`issue_responder_moves` and `issue_released_keys`, never on the report: the reporter's analyst agent
reads `agnes_issues` with every column, and a reporter's SQL cannot reach
any of them.

## Responder queues: who works a report

Behind the `issue_responders` rollout switch, and only while `issue_triage`
and its rubric are on; with either off, only admins work other people's
reports, as before, and the routes below answer 404. With `issue_triage` on
and `issue_responders` off, reports are triaged and held as described above,
and only admins can open the ones assigned to a group.

**Who responds.** The rubric is the grant: a member of the group a rubric
responder names, or of the coordinators group behind the default responder,
responds to the reports assigned to that responder. The coordinators also take
reports whose responder left the rubric or whose group is gone, the same
fallback triage uses. Membership is read on every request, so adding a person
to the group is enough. Admins respond to every report.
When the reporter is the only member of the group triage picks who may see
the report, it goes to the default responder instead, with the reason in its
history; a reporter gets no Needs you item for their own report unless a
person assigns it to a group they alone are in.

**The queue.** `/me/issues` gets a second scope, **Assigned to my teams**, for
anyone who responds to at least one responder (`GET /api/issues/assigned`;
`/api/issues/mine` says whether to offer it, as `responder_queue`). It lists
the reports currently assigned to the caller's responders, with the same
restricted-report rights filter the admin queue applies, so a member without
the matching right does not see a report filed from a restricted page. A
responder sees a report in their queue as an admin does: the reporter's email,
the captured page context, the support tracker key and send error, and the
whole thread with its files. Only people (no service account) count as
members. A responder opens, replies to (author kind `admin`, as an admin's reply) and
resolves (`POST /api/issues/{id}/resolve`, the admin Resolve's rules plus the
`version` the caller read, as reassign takes it: a report reassigned, declined
or triaged since then answers `409 changed_meanwhile`, so a former responder
cannot resolve a report that moved after they read it) the reports in their
queue, and nothing else. Each report assigned to a group
gives the group's members, except those who get the admin queue's items, a Needs
you item in the Inbox (a report withheld from outside services included, which
goes to the coordinators when it is filed); it closes when the report is
resolved (here or by support) or moves on; with responder queues off, the
`issue-triage-sweep` job closes the ones still open, and reopens them once the
queues are back for reports still open with the same responder. Behind the
`issue_responder_reply_items` rollout switch, a reply by the reporter or a
participant on a report assigned to a group and not resolved gives the same
members, except the reply's author, a Needs you item of kind
`issue_responder_reply`, one open per report and person; a reply from a
responder or an admin, marking the report waiting on its reporter, a resolve or
a move closes it, and with the switch off the sweep closes the ones still open. The rubric names the
grant, not the past: changing which group a responder id names moves that
responder's reports, with its queue, to the new group.

**Reassign.** `POST /api/issues/{id}/reassign` with `to` (a rubric responder
id, or `default`), a required `reason` and the `version` the caller read from
the report's `triage`. A responder of the report or an admin may do it. Every
assignment (triage, reassign, and decline once it lands) bumps the version, so
a reassign made from a stale view answers `409 changed_meanwhile` and of two
people acting at once only the first wins. The move is recorded in
`issue_responder_moves` with its reason and actor. Moving a report to the
support tracker sends it there through the usual send path: the gate no
longer holds it, so the background send and the retry worker file it.
Refusals: `400 missing_reason`, `400 unknown_responder`, `409 not_triaged`,
`409 report_resolved`, `409 same_responder`, `409 restricted_report` (a report
withheld from outside services cannot go to the support tracker),
`409 tracker_unavailable` (the outbound mirror is not configured, or the report
was filed before its cutover, so the sender would never file it),
`409 declined_by_support` (support declined it and released its key; sending
it back needs a relink), `409 withdrawn_from_support` (the same, for a report
withdrawn from support), both only with `issue_relink` off,
`409 withdraw_pending` and `409 relink_pending` (see Relink below) and
`409 withdraw_not_available`: with the `issue_withdraw` switch off, a report
already linked to a support tracker ticket cannot move elsewhere, because that
withdraws it from the tracker. The filing write itself checks the hold, so a
report moved away while it was being filed is not linked to the ticket the
tracker created; the sender logs that ticket as one to check.

**Withdraw.** Behind the `issue_withdraw` rollout switch (on top of the two
above). Reassigning a report that the support tracker holds on a ticket to a
group or the coordinators withdraws it from support. The coordinators respond
to such reports while the switch is on, as to their own: they see them under
Assigned to my teams, read them as an admin does (thread, files, context),
reply to them (a reply is sent to support's ticket, author kind `admin`, as an
admin's is) and withdraw them; admins always could. In the
reassign transaction, with the same version check, the report gets a
`withdraw` move with the reason and actor, and the ticket's key a row in
`issue_released_keys` with cause `withdraw`. From that moment:

- nothing more goes to that ticket: the reply and file queues and the
  immediate send skip a report whose current key is released, so replies and
  their files stay queued here (they go to whichever ticket a later relink
  binds), and the report is never filed again;
- the ticket's later changes apply nothing: a push for the released key is
  listed as ignored with reason `released`, so a decline that support made
  after the withdraw was recorded never lands (and a decline already recorded
  makes the withdraw refuse, as the decline bumped the version and cleared
  the link); once the link is cleared, a push naming any other key is ignored
  the same way, so the report is not linked again until a relink (a declined
  report keeps today's rule: only its declined key is ignored);
- the report's responder can resolve it here, even while the link waits for
  the tracker's answer;
- the outbound sender sends the support intake `op: "withdraw"` with the
  report id and number, the key, `by` (the actor's display name, never an
  email) and the reason (first 1000 characters), right after the reassign
  and from the `support-sync` retry worker until it gets an answer, backing
  off like a report (the worker waits two minutes before its first try, so
  it does not race the immediate send; the tracker answers a repeated
  withdraw as a replay). A non-retryable refusal is recorded on the withdraw
  (`withdraw_error`) and stops the retries; the link then stays until an
  admin clears it with the unlink, and the report stays held and resolvable
  here.

A report reassigned away from the support tracker while its filing was in
flight is not linked to the ticket the tracker created (see Reassign above);
with withdraw on, that ticket gets the same release and withdraw message, so
support is not left holding it.

On the answer the link is cleared (`_detach`): the key moves into
`external_key_history`, and unsent replies' files are re-armed for the next
ticket. The answer's `outcome` is kept for staff: `withdrawn`; `declined`
(support had declined the ticket before the withdraw reached it; the report
stays with the responder the coordinator picked, since Agnes recorded the
withdraw first, and the decline's push is ignored whether it lands before or
after the answer, so both orders end the same); `already_resolved` or
`already_closed` (support had finished with it; it is still withdrawn here).
When the answer names another key (the intake followed a superseded ticket),
that key is released too. A report withdrawn from support cannot be
reassigned back to the support tracker (`409 withdrawn_from_support`) unless
`issue_relink` is on (Relink below). The reporter sees none of this: the report stays open, its
tracker key is gone from the page once the link is cleared, and the reason
lives in the responder history here and, on the support side, only in an
internal note on the ticket (the support intake never posts it publicly). A reply sent in the moment the withdraw
commits may still reach the ticket, where the intake refuses it for good once
the ticket is withdrawn.

**Relink.** Behind the `issue_relink` rollout switch (on top of responder
queues and triage). Reassigning a report whose key is released, because
support declined it or it was withdrawn, to the support tracker sends it to
support again. In the reassign transaction, with the same version check, the
report's release rows are deleted first, so every hold that reads them lets
go (the reply and file queues, the immediate send, the filing hold, the
resolve guard and the push's `released` check); the report gets a `relink`
move with the reason and actor, and a row in `issue_relinks` naming the
released key. While that row is unanswered the report has no key and no
release, so the filing queue and the filing write skip it explicitly: a
relink never files a second ticket for the report (the support intake refuses
`op: "file"` for a withdrawn ticket anyway).

- The outbound sender sends the support intake `op: "rebind"` with the report
  id and number, `from_key` (the released key) and `by` (the actor's display
  name, left out when the user has none or it looks like an email), right
  after the reassign and from the `support-sync` retry worker until it gets an
  answer, with the same two-minute first wait and backoff as the withdraw. A
  declined ticket still resolved is reopened and answers its own key; a
  declined ticket already closed, and any withdrawn ticket, get a follow-up
  with a new key.
- On the answer the report is linked to that key (`issue.external_relinked`
  in the audit log), the key leaves `external_key_history` when it is the one
  the report had, and the held replies and files are sent to it. A report
  resolved here while the relink waited is not linked; the answer is logged.
- A push of the reopened ticket, or of the follow-up, that lands before the
  answer links the report to the key it carries (a report without a key takes
  the key a push names); the answer then agrees with it.
- A decline that support sent before the relink and sends again (the sweep
  re-pushes it) is answered `stale` and changes nothing: the relink remembers
  when the key was released, and a decline at or before that time is not
  applied again. A new decline of the reopened ticket applies as usual.
- A withdraw still waiting for its answer refuses the relink with
  `409 withdraw_pending`: the withdraw's immediate send may already have
  reached support, and a relink racing it could link the report to a ticket
  that is withdrawn a moment later. Once support answers, the relink files a
  follow-up for the withdrawn ticket. A refused withdraw does not block it.
- While the relink waits, the report cannot move (`409 relink_pending`) and
  cannot be resolved here (`409 externally_managed`, naming the released key:
  support is taking it). A non-retryable refusal is recorded on the relink
  and shown to staff; the report stays out of the filing queue until it is
  reassigned to the support tracker again, which retries the relink (the
  support tracker is offered again although it is the report's responder;
  moved to a team meanwhile, it stays out too). A new relink from another key closes
  any older unanswered one.
- A push for the released key that says it is resolved, while the relink
  waits, is answered `stale` too: support either reopens that ticket (and
  pushes it open) or leaves it for a follow-up, so a resolved push of it is
  older than the relink. For a withdrawn ticket (a withdraw whose answer was
  not `declined`) every push for that key is answered `stale` until the
  answer, open ones included: support files a follow-up and never reopens a
  withdrawn ticket, so the report stays keyless and its held replies wait for
  the follow-up.
- A reply the support intake refused while a withdraw was landing is cleared
  of that refusal when the withdraw's answer clears the link, and waits
  unsent; a relink sends it to the ticket it binds, since the reporter wrote
  it for support.

The reporter sees the report linked again once support answers; the reason
stays in the responder history, shown there as "Sent to support again".

**What the filing tells the tracker.** While `issue_triage` is on, a report
filed to the support tracker carries up to four lines in its `context`, worked
out from the moves when it is sent (both send paths) and never stored on the
report: `triage_responder`, the name of the responder triage first picked
(for an unsure or failed decision, the default responder's; the responder id
when it has left the rubric, as in the history); and, when a person's reassign
sent it to the tracker, `passed_on_by` (their name; when it is empty or looks
like an email address, this line and the next two are left out),
`passed_on_at` (that reassign, ISO 8601 UTC) and `reported_at` (the report's
creation, ISO 8601 UTC). Never a triage reason or confidence, a reassign
reason, or an email address. The same keys in the reporter's captured context
are dropped before sending, so a reporter cannot put words in triage's mouth.
The lines are best effort: if they cannot be worked out (a database or
rubric error), the report is filed without them and the sender logs a
warning.

**Who sees the history.** The report's `triage` block (current responder,
version, moves with their reasons and actors, and the responders it can move
to: never one whose group is gone, nor the support tracker when it would be
refused; `withdraws` when moving it now withdraws it from support, and
`withdrawal` with the withdraw's key, state `sending`, `answered` or
`refused`, outcome and error) is in
`GET /api/issues/{id}` only for its responders and admins; the reporter
never gets it, and it stays off the analyst tables like the rest of the
triage state.

The history also records each resolve and reopen, in `issue_responder_moves`
next to the assignments, so one ordered list answers who had the report and
what happened to it: `resolve` (resolved here, by an admin or a responder, with
the actor), `support_resolve` and `support_reopen` (the support tracker's push
moved the report into or out of resolved; the push names nobody, so no actor),
and `support_follow_up` (a reply on a closed ticket moved a resolved report to
a follow-up ticket and reopened it; the reason names the new ticket). Admins
see the same history in the `/admin/issues` drawer.
These rows name the report's current responder and do not bump the version.
A move whose actor is not an Agnes user shows that name with
`actor_source: support_tracker` for a decline (the person who declined in the
support tracker) or `issue_connector` for an Issue Connector's answer or
escalation; moves that came from the support tracker carry
`from_support: true`. A report still waiting for triage has no responder to
record a resolve against, so it gets no entry.

**Triage health.** `/admin/issues/triage` (admin; linked from the Issue reports
page's menu while `issue_triage` is on) and `GET /api/admin/issue-triage/health`
show, for each live responder, its open reports, the oldest one's filing date
and links to the ten oldest; the reports still waiting for triage; and how
triage decided over the doctor's window (7 days, or since the rubric was last
saved): reports triaged, unsure and failed, with the rates. Reports from a
restricted page the admin has no right to read are left out. CLI:
`agnes admin issue triage-health`; MCP: `admin_issue_triage_health`.

**Responder history across reports.** The same page, below, and
`GET /api/admin/issue-triage/history` show the responder history of every
report over a chosen period (the last 30 days by default): per responder, how
many reports it received, passed on, had declined or withdrawn by the support
tracker, and resolved; then every move, newest first, with who made it and
when, each linking to its report, filtered by responder (the support tracker
included) and by move kind, and searchable by report title or `#number`. It reads the same `issue_responder_moves` rows as
the per-report history, so it is staff-only like them and never reaches the
analyst tables. CLI: `agnes admin issue triage-history`; MCP:
`admin_issue_triage_history`.

## Participants: people besides the reporter

Behind the `issue_participants` rollout switch (off by default). A
**participant** is a user of this instance who takes part in a report besides
its reporter. The reporter, a responder of the report or an admin adds one by
email (`POST /api/issues/{id}/participants`, `agnes issue participants add`,
MCP `issue_participant_add`, or the report's Participants section on `/me/issues`
and the `/admin/issues` drawer); anyone else who can see the report gets
`403 cannot_add_participants`. Only active users of this instance can be
added (`404 participant_user_not_found`), never the reporter
(`409 participant_is_reporter`), and on a report from a restricted page only
someone who holds that page's access right (`409 participant_cannot_see`). A
report takes at most 20 participants (`409 participants_full`). Adding someone
already on the report answers `added: false`. The web picker finds people by name or email
through `GET /api/issues/{id}/participant-search`, open to the same people who
may add, whether artifacts are on or off.

**What a participant gets.** The report as the reporter sees it: its comments,
the captured context (page, version, browser) and the screenshot, its files,
and the same reply and status notifications the support tracker's pushes send
the reporter, as kind `issue_participant` opening
`/me/issues?scope=shared&report=<id>`, plus one when they are added. They reply
on it as the reporter does: the same replies-closed rule applies, a reply is
stored with `author_kind: participant`, and it may carry files. Their reports
are listed under **Shared with me** on `/me/issues`
(`GET /api/issues/shared`, `agnes issue shared`, MCP `shared_issues_list`).
A participant does not resolve or reassign the report, and never gets its
`triage` block or the participant history; those stay with responders and
admins. While the switch is off a participant loses this access again;
participants already added are kept and get it back when it is turned on.

**The support tracker.** For a report the support tracker holds, a
participant's reply goes to the ticket as `author_kind: "participant"` with
their display name (their email when they have none), and reopens a resolved
ticket as the reporter's does. Each add and removal made here is sent as
`op: "participant"` (`action` `add` or `remove`, the person's email and
display name, and on a remove the `external_participant_id` an earlier add
answered), one person's changes in order and only once the report has a key,
retried with backoff like the other operations (`issue_participant_sends`, the
`support-sync` worker's participant phase). None is sent while a relink or a
follow-up's rebind is unanswered, and a change made while the report has no key
(support declined it, or it was withdrawn) waits for the key a relink answers.
An add and a remove of someone who never reached the ticket cancel out locally. An answer `no_account` means the person is
not on the ticket: it is recorded in the participant history as
`not_on_ticket`. The tracker's own request participants arrive on each push
as `participants` (the whole list): a listed person whose email is an active
user of this instance becomes a participant (`source: support_tracker`, no
send back), one the tracker dropped after listing them under that key is
removed, and a listed email that is no user, or one past the limit of 20, is
skipped and recorded once in the history as `skipped` (`not_a_user`,
`limit`, or `no_access` for a report from a restricted page and a user without
its right); the push answer names them in `skipped_participants`
(`index`, `email`, `reason`). No user is ever created. While the switch is off
the list is not applied and nobody is named back. A tracker comment
whose author is a request participant arrives as `author_kind: "participant"`
and shows as that person's comment.

**Leaving and removing.** A participant leaves with
`DELETE /api/issues/{id}/participants/me` (`agnes issue participants leave`);
the reporter, a responder or an admin removes anyone with their user id or
email (`agnes issue participants remove`, MCP `issue_participant_remove`). Every
add, removal and leave is recorded in `issue_participant_events`, shown to the
report's responders and admins as `participant_history` on
`GET /api/issues/{id}` and as "Who was added and removed" in the Participants
section.

**Analyst tables.** With the switch on, `agnes_issues` and
`agnes_issue_comments` also give a participant the rows of the reports they
take part in, except reports from session analysis with conversation links or
a restricted page. The
participant tables themselves are not exposed.

## Duplicates: the same problem reported twice

Behind the `issue_duplicates` rollout switch (off by default), which also needs
responder queues (`issue_triage`, `issue_responders` and the rubric) and
`issue_participants` on. A responder of a report, or an admin, marks it a
**duplicate** of another report, its original, with a reason
(`POST /api/issues/{id}/duplicate`, the Mark as duplicate form on the responder
panel in `/me/issues`, `agnes issue duplicate <report> --of <original>
--reason ... --version N`, MCP `issue_mark_duplicate`). The reporter cannot mark
their own report. The caller must also see the original and be allowed to add
people to it (its reporter, a responder of it, or an admin;
`403 cannot_add_participants` otherwise), since the mark adds people there. The
two must differ, the duplicate must be open and triaged, and the original must be
open (`409 original_resolved`). No chain forms: an original that is itself a
duplicate answers `409 original_is_duplicate` (naming its original when the
caller can see it), and a report other duplicates are tracked in cannot become a
duplicate itself (`409 has_duplicates`: mark the other report a duplicate of it
instead). `version` is the duplicate's `triage.version`, checked like a
reassign.

**What happens, in one transaction.**
- The duplicate is resolved here with the note "Tracked in #N". Its reporter
  sees that note and a "tracked there" notice with a button to open the
  original instead of the reply box (`duplicate_of` on `GET /api/issues/{id}`;
  for a viewer who cannot open the original, only its number with
  `can_open: false`, and the notice says they were not added). Every later reply
  or file on it, by anyone, answers `409 marked_duplicate` naming the original,
  so a reply never reopens it silently. There is no unmark: a wrong mark is fixed by replying on the
  original or filing a new report, as after any resolve.
- Its reporter, then its participants in the order they were added, join the
  original as participants, as if the marker had added them, and reach the
  support tracker through the original's participant sync. People already on
  the original and its reporter are skipped. Past the original's 20, or for
  someone without the access right a restricted original needs, the person is
  left out: listed in the answer's `left_out` (`limit` or `no_access`) and in
  the original's participant history as `skipped`. Each person added gets the
  usual "You were added" notification.
- The duplicate's responder history gets a `duplicate` move naming the
  original, with the reason and actor; the original's gets a
  `duplicate_received` move naming the duplicate. Both are staff-only, like
  every move.
- A duplicate the support tracker holds on a ticket is withdrawn through the
  withdraw path: its key is released at once, the move's release row queues
  `op: "withdraw"` with the reason "Duplicate of #N (KEY): <reason>" (the
  original's own ticket key, when it has one), and the
  report moves to the coordinators. Nothing else is sent for that key. This
  needs `issue_withdraw` on; with it off the mark answers
  `409 withdraw_not_available` and changes nothing. A duplicate with the
  support tracker but not yet filed also moves to the coordinators, so a ticket
  filed while the mark landed is withdrawn as an orphan ticket. The reason is
  at most 700 characters, so it arrives whole.

**Crossing a decline.** A decline push that lands before the mark bumps the
version, so a mark read before it answers `409 changed_meanwhile`; marked again,
the report has no key and nothing is withdrawn. A decline that lands after the
mark is ignored as `released`. Either way the duplicate ends resolved with its
old key in `external_key_history`.

**Switch off.** The action and its route are gone (`404 not_found`); reports
already marked stay resolved, keep `duplicate_of` and keep refusing replies, and
a withdraw already recorded is still sent.

**Analyst tables.** The mark lives in `issue_duplicates` and the moves table,
neither of which the analyst tables expose.

## Waiting on the reporter

Behind the `issue_awaiting_reporter` rollout switch (off by default). Whoever
can resolve a report can also mark it **waiting on its reporter**: an admin
(`POST /api/admin/issues/{id}/awaiting-reporter`, `agnes admin issue
await-reporter ID`, MCP `issue_await_reporter`, the button beside Resolve on
`/admin/issues`) and, with responder queues on, a responder of the report
(`POST /api/issues/{id}/awaiting-reporter` with the report's `version`, checked
like a resolve, `agnes issue await-reporter ID --version N`, MCP
`assigned_issue_awaiting_reporter`, the button beside Resolve on the responder
panel in `/me/issues`). It moves an `open` report to `awaiting_customer`, the
status the support tracker sets when it waits on the reporter. `{"waiting":
false}` (`--undo`) takes it back to `open`. `GET /api/issues/{id}` tells staff
which of the two is possible now in `awaiting_reporter` (`mark`, `undo` or
null), and the web shows the button only then.

**Refusals.** `409 report_resolved`, `409 already_awaiting` and
`409 not_awaiting` for a report in the wrong status; `409 changed_meanwhile` for
a stale `version`; `404 issue_not_found` for someone who cannot resolve the
report; `404 not_found` with the switch off. A report **the support tracker
holds** answers `409 externally_managed`: the tracker owns its status there and
its next push would overwrite the move. A report is held when its
`external_key` is set and not released (declined or withdrawn), when a relink to
the tracker is still waiting for its answer, when triage has it with the
support tracker responder or has not decided yet, or when it is still queued
to be filed (no key and
no send failure yet, filed at or after the cutover, not held from the tracker,
on an instance whose outbound credentials are set). The same rule
(`TRACKER_HOLDS_SQL`) guards the update, so a filing that lands between the
read and the write still wins.

**Back to `open`.** A reply from the reporter or a participant on a waiting
report moves it back to `open` in the same transaction as the comment; a reply
from staff does not. A report the support tracker holds is never moved this
way: its status still comes only from the tracker's pushes, so a reporter's
reply there waits for support to move the ticket. A waiting report that goes to
the support tracker returns to `open` when it does: when a reassign gives it to
the support tracker responder (including a relink), and when it is first filed
there, so a new or reopened ticket never starts as waiting. This
holds with the switch off too, and records no history row of its own: the
reassign, relink or filing is the record.

**Notification.** Marking it notifies the reporter and the report's
participants with the same `issue_support_reply` item a tracker push sends
for `awaiting_customer`, **Waiting for your reply**, once per move (keyed on
the report's `updated_at`). Taking it back and a reply notify nobody.

**History.** Each move is in the responder history with who and when, like a
resolve: `await_reporter`, `await_undone`, and `reporter_replied` (the reply
that reopened it, by its author). As for a resolve, a report with no responder
(triage off, or still waiting for triage) records no move. Every mark and undo
is audited as `issue.awaiting_reporter` with `waiting` true or false.

**Switch off.** The routes answer `404 not_found`, the tools are hidden, the
button is gone and a reply leaves the status as it is. Reports already waiting
stay waiting until staff resolve them or the switch is on again.

## When the support tracker cannot reach the instance (pull)

By default the support tracker pushes each change to
`POST /api/support/changes`. An instance on a private network, reached only
through a VPN or a zero-trust client, never receives that push, while its own
calls to the tracker still work. Such an instance can ask for its changes
instead: with the rollout switch `support_pull_inbound`
(`features.support_pull_inbound`, off by default, #7392) on and
`support.inbound` set to `pull`, the `support-pull` job calls the tracker's
`changes` op every `support.pull_interval` seconds (default 300, whole
minutes), authenticated with the intake secret. No push secret and no inbound
route are needed; `POST /api/support/changes` keeps answering
`503 not_configured` while the push secret is unset. Switching back to push
needs only the setting. Neither setting has an environment override.

The job applies each answer with the same code the push endpoint runs
(`apply_support_changes` in `app/api/support.py`): validation, per-change
results, deduplication, the fence on `updated_at` and the ignored-change rules
are one implementation for both paths. What keeps it lossless:

- **The cursor is stored only after the answer is applied.** Each change
  applies in its own transaction, as on a push; the answer's `next_cursor` and
  the results are then written in one statement (`support_pull_state`, a
  single Postgres row). A crash in between fetches the same answer again,
  which the deduplication absorbs. A failed apply (`409 apply_conflict` or an
  error) stores nothing, so the next poll asks for the same changes. A change
  that fails to apply every time therefore holds the cursor, as it would hold
  a push in the tracker's sweep; the tracker alerts on a cursor that stops
  moving. The store is fenced on the cursor the run started from: when two
  pulls overlap, the slower one finds the cursor moved and stores nothing, so
  it cannot replace a newer cursor or its results.
- **The per-change results ride with the cursor.** After an answer that
  carried changes, every call sends `results`, the 2xx body the receiver
  built for it (`rejected_changes`, `ignored_changes`,
  `skipped_participants`) plus that answer's `issue_keys`, until the next
  answer is applied. A restart does not lose them. `issue_keys` holds exactly
  one key per change, in the answer's order, because the tracker names each
  rejected, ignored or skipped entry by `issue_keys[index]`. An answer with a
  change that carries no usable `issue_key` is refused whole: nothing is
  applied, the cursor stays, the last error says so, and the next poll is at
  the interval.
- **The cursor is opaque**, sent back verbatim. With none stored the call
  sends `since`, the configured `support.cutover_at`, never the current time;
  with no cutover nothing is asked for and the last error says so.
- **`more: true` asks again at once**, up to 20 calls in one run; `false`
  waits for the interval. A `409 busy` answer waits for the interval too.

The notifications a push schedules after its answer (support replies,
participants who joined) run in the job as soon as the changes have applied,
before the cursor is stored, so a crash before the store cannot lose them and
the re-fetched answer, now stale, does not send them twice. One that fails is
logged and does not fail the poll. The job fetches up to three new attachments
once at the end of its run, within its time budget; `support-sync` fetches the
rest.

Each applied change that is new to the instance and older than the previous
answer's `cursor_at` less two minutes is logged as `support pull lag` with the
gap in seconds: only the tracker's look-back found it, so the log tells
whether that look-back is wide enough.

The Support mirror card in `/admin/server-config` shows, in pull mode, when
the instance last pulled changes and the last error (cleared by the next
success), and warns while that error stands; the support bundle and
`agnes doctor` carry the same. Saving `support.inbound: pull` is refused while
the switch is off.

## Issue connectors

An Issue Connector files reports and comments from a chat or ticketing tool's
threads, behind the `issue_connectors` switch; its routes are in the
[API reference](api-reference.md#issue-connector-api). A report it files is
linked to the thread in `issue_connector_links`, beside the support tracker's
own link on the report, so the tracker sees an ordinary report and ordinary
comments. Filing runs the same path as `POST /api/issues`: triage, the tracker
send and the operator webhook.

A poster is known by the connector's own user id (`issue_connector_people`).
They are matched to a user here only when they sent an email whose domain is on
the connector's `match_email_domains` and an active person has that email. The
match is made again on every call. A matched admin acts through a connector as
a non-admin: no admin right applies, and the Admin group does not make them a
responder.

| Poster | Report filed as | Comment written as |
|---|---|---|
| Matched, filed the report | that user | `reporter`, that user |
| Matched, responds to the report | | `admin`, that user |
| Any other matched user | | `participant`, that user, added as a participant while participants are on and the report has room |
| Matches no user, filed the report (the external reporter) | the connector's service account, no email | `reporter`, the name the connector sent |
| Any other poster who matches no user | | `participant`, the name the connector sent |

An external reporter's report reaches the support tracker with
`reporter.email: null`, so the tracker creates no customer account for an
address only the connector vouches for. Staff see the poster's name on the
report, and every report and comment a connector made shows "via" and its name.

Each message a connector sends is recorded once per connector by its
`message_id` (`issue_connector_messages`). A repeat is a replay and answers the
first result. A `message_id` the connector was given for a post it made from
this instance is an echo: it is answered and stored nothing.

The connector reads what happens to its reports from a feed
(`issue_connector_events`). Postgres triggers write an event when a comment is
added, the status changes or the responder changes, but only for a report that
has a connector link, so every write path is covered, the tracker's push
included, and an instance with no connector writes nothing. A report filed here
gets a `thread.requested` event for each enabled connector with
`opens_threads`, written in the filing transaction. A report filed from a page
that needs a right, and a session-analysis report, never get one, and the feed
leaves them out. Events hold ids only; bodies and names are read when the feed
is served.

An event gets its feed position after it commits: each feed read first numbers
the waiting events in insert order, under a lock, so a row that commits late
gets a later position and a reader that has already passed its place still
sees it. A connector acks the events it posted, with the id of the message it
posted, which makes that id an echo. The hourly `issue-connector-maintenance`
job numbers what is waiting and deletes events older than seven days, except a
thread request not acked yet while its report is open; a cursor
behind the deleted ones, or one taken before an admin's resync, is refused,
and the connector catches up from its links.

## Automated answers

Behind the `issue_answer_first` switch, one Issue Connector per instance can
answer each report before a person sees it: its `answers_first` setting (see the
[API reference](api-reference.md#issue-connector-api)). With `issue_connectors`
and triage (its rubric on) also on, the triage job that picks a responder starts
an answer hold in the same transaction, instead of routing the report
(`issue_answer_holds`, one row per report). A report is held only when the
answer-first connector is enabled, triage decided or failed (a restricted report
is skipped, so never held), the report is not withheld from connectors, it has
no tracker key, and the chosen responder is not marked `sensitive` in the rubric.
Any other report routes at once, as before.

While a hold is active the report has its responder but nothing acts on it: no
Needs you or reply item, no admin queue item, no send to the support tracker
(`held_from_tracker` and the send queue's predicate both see the hold), and no
`responder.changed` on the connector feed (the feed trigger skips it). The
responder queue leaves the report out; it can still be opened by link.

The hold asks the connector with an `answer.requested` event on its feed, which
carries the report, so a connector can answer a report that has no thread of
its own. The connector answers once, with a verdict (`POST /answer`, see the
[API reference](api-reference.md#issue-connector-api)); a late answer is refused
and nothing is stored. The answer is stored as a staff comment named after the
connector and marked automated. It reaches the report's other connector threads
as any comment does and, once the report has been routed and filed, the support
tracker as an ordinary staff comment. With `solved`, the report moves to
waiting on its reporter, the hold stays active (state `solved`, with an
`answer_solved` history move), and the reporter and participants get **Waiting
for your reply**. With `escalate`, the hold ends and routes the report, and a
body reaches them as **New reply**. While held, a connector sees `responder`
null and the held responder under `answer`.

While a hold is `solved`, the reporter's or a participant's reply decides, in
the comment's own transaction. A reply through a connector with a `verdict`
follows it: `resolved` resolves the report, `escalate` routes it, `none` leaves
the hold as it is. Any other reply, on any surface, follows the instance's rule:
a reply with no files whose text, lowercased with whitespace collapsed and
leading and trailing `.,!` and emoji trimmed, is on `issue_answer_first.thanks_phrases`
resolves the report, and anything else returns it to open and routes it. This is
Agnes reading the reporter's own reply; no route, button or tool lets a reporter
resolve a report. A resolve by a hold names the connector as the resolver, writes
a `resolve` move with no actor and notifies everyone but the reply's author.

With no reply, `issue-triage-sweep` resolves a `solved` hold at its
`resolve_after`: seven working days (Monday to Friday, UTC, no holidays) after
the answer, at the same time of day. Any later reply to a report a hold resolved
reopens it and routes it, unless a connector's verdict on it is `resolved` or
`none`. A report staff resolved never reopens this way.

The hold ends in one of these ways, each in the transaction that causes it:

- **An `escalate` answer**, which routes the report.
- **The reporter asking for a person** (`POST /api/issues/{id}/escalate`, the
  web **Ask for a person** button), which routes the report; while the
  connector answers, a reply alone does not end the hold.
- **A reply or the auto-resolve after a `solved` answer**, as above.

- **The timeout.** `issue-answer-timeout` runs at the hold's `answer_by`, which
  is stamped when the hold starts from the connector's `answer_timeout_minutes`
  (default 15). If the hold is still answering, it routes the report.
  `issue-triage-sweep` also routes holds more than five minutes past
  `answer_by`, in case that job was lost. A disabled or deleted connector
  answers nothing, so its holds time out.
- **A staff action.** A staff reply or marking the report as waiting on its
  reporter ends the hold and routes the report. A reassign, a resolve or
  marking it a duplicate ends the hold without routing: the reassign routes the
  report as usual, and the other two close it.
- **Routing.** It writes one `responder.changed` naming the current responder,
  for a linked report, and queues `issue-answer-route`, which gives a group
  responder its Needs you items or sends a support tracker pick to the tracker.

Each end writes an `answer_routed` history move with why it ended. While a
report is held, a triaged support tracker responder does not make the tracker
own it: nothing has been sent, so staff can resolve it here. Once routed, the
tracker owns its status as for any other report it holds.

## MCP tools

Available on both the HTTP foundation server and the stdio server the
sandbox agent runs: `report_issue`, `list_my_issues`, `get_issue`,
`issue_comment` — and, admin-only, `issue_queue_list`, `issue_reply`,
`issue_resolve`, and on the HTTP server `admin_issue_triage_health` and
`admin_issue_triage_history` (listed only while `issue_triage` is on). On the HTTP server only, for responders: `assigned_issues_list`,
`resolve_assigned_issue`, `issue_reassign`, listed only while responder queues
are on; `shared_issues_list`, `issue_participant_add` and
`issue_participant_remove`, listed only while `issue_participants` is on; and
`issue_await_reporter` (admin) and `assigned_issue_awaiting_reporter`
(responders, also needing responder queues), listed only while
`issue_awaiting_reporter` is on; and `issue_escalate`, listed only while
`issue_answer_first` is on.

In a chat, `report_issue(screenshot_file=...)` and
`issue_comment(attachment_file=...)` attach a file from the conversation's
workspace — a screenshot the user pasted (`uploads/<name>`) or a chart the
agent made (`outputs/<name>`). The server reads the file from the caller's own
conversation (the one its token belongs to), so the image never passes through
the model and no other user's file can be named. A screenshot in JPEG, WebP or
GIF is stored as a PNG; the limits are the screenshot's 3 MiB and the comment
upload's cap. Outside a chat the fields are refused (`400 not_in_a_chat`);
`agnes issue report --screenshot <file>` attaches a local PNG instead.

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

**Google Chat gets a card.** When the webhook URL is a Google Chat incoming
webhook (`https://chat.googleapis.com/...`), the summary is posted as a card
instead of plain text: the issue number and title as its header, the reporter,
the excerpt, the page and version, an **Open in Agnes (admin)** button and,
when the report has one, a **Screenshot** button. Any other webhook URL keeps
the plain-text message above.

The **Screenshot** button opens a signed link,
`/api/issue-screenshot-links/<id>/<expires>/<signature>`, that needs no login,
so everyone in the channel can see the picture with one click, not only the
reporter and admins. Why that was accepted: the people reading a team channel
are mostly neither, and the login-gated link answered them with a wall. The
trade is that anyone holding a copied URL can open the screenshot until the
link expires, 30 days after the report was mirrored. The guards are the same
as for the support file links: an HMAC-SHA256 signature over the report and
the expiry under a key derived only for these links, checked before anything
is read; one `404` for a bad, expired or deleted link; only the stored PNG,
served as `image/png` with `nosniff` and a sandboxing CSP; an
`issue.screenshot_link_view` audit row for every view; and the signature is
masked in the reverse proxy's access log and the app's own logs, so a log
reader cannot rebuild the link. The link is built from
the instance's public URL only when that is `https`; without one the button
falls back to the login-gated screenshot route. Rotating `JWT_SECRET_KEY`
invalidates every link already posted.

The picture is not shown inside the card itself: Google Chat would fetch it
from the instance, and an instance reachable only from a private network
cannot be fetched by Google. The button opens it in the reader's browser,
which works wherever the reader can reach the instance.

Env override: `AGNES_ISSUES_WEBHOOK_URL` (wins over the config value). The
record in the instance is always the source of truth — the report is stored
whether or not a webhook is configured, and whether or not delivery
succeeds; the webhook is a copy, delivered as a background task after the
report is filed so a down channel never blocks or loses a report. Leave
`webhook_url` empty (the default) to keep reports in the instance only.

## What comes next

- An "Ask the support agent first" path in the dialog.
- An unread badge on `/me/issues`.
- Metric feedback (`semantic_feedback`) folded into issue reports, with its
  routes kept as aliases.

## See also

- [`RBAC.md`](RBAC.md) — access control model (issue ownership is a simple
  owner-or-admin check, not a grantable resource type)
- [`migrations.md`](migrations.md) — the A3 PG-first ratchet that makes this
  a Postgres-only feature
- [`observability.md`](observability.md) — audit posture for the `issue.*`
  actions this feature writes
