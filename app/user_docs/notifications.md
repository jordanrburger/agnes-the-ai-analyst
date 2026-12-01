---
title: Inbox
summary: Where {{ brand }} keeps what needs you and what happened while you were away — access requests, schedules, expiring artifacts, mentions and shares — and how to act on it without leaving the list.
section: Getting started
order: 40
requires: notifications
---

Your [Inbox](/inbox) holds your notifications in two tabs:

- **Needs you** is work waiting on you: someone asked for access to an artifact you own, an artifact you own is about to expire, live data on your artifact is held for review, a company decision was recorded in your name and waits for you to confirm it, something waits on a metric you own, an issue report was assigned to a team you are in, an issue report you filed or were added to waits for your reply (until you reply or it stops waiting), and, if you are an admin, the admin queues and a semantic source sync that kept its stored models because one of its documents failed validation (the item resolves itself after the next sync without problems). An item stays here until the work is done, even after you have read it. Your agents that failed or ask you something are listed here too, grouped under **Agents** at the head of the tab.
- **Updates** is everything that asks nothing of you: mentions, shares, news about issue reports you filed or were added to (a reply from support or from the team that answers it, or the report resolved or closed to replies), a SharePoint folder reindex you started that finished or failed, a report action you ran that ended (it opens the run page), store verdicts, Agent Wallet notices and work that has already been handled. A handled item sits at the time it was handled.

Each tab shows its count: how many things need you, and how many updates you have not read. A row that sums up a whole admin queue counts as everything waiting in it, and as one new item when it grows. Both tabs are one list, newest first. Where push notifications are set up, new items also reach the {{ brand }} iPhone app; see [Push notifications on your iPhone](/documentation/push-notifications).

The Inbox fills the page and never scrolls as a whole: the list and the open item scroll on their own. The header has two rows: the title with an actions menu (**···**) next to it and the **Filter** and **Display** buttons, and under it the two tabs. A small dot beside **Updates** means there are unread updates.

- **Mark all as read**, in the **···** menu, is offered only on Updates, and only while something there is unread. It marks every update you have so far as read and never touches Needs you.
- **Delete all read**, in the same menu, is offered only on Updates, and only while some update has been read. It asks you to confirm, naming how many updates it will delete, and keeps unread updates and work that needs you.
- **Filter** (the funnel icon) narrows a tab to one kind of notification, such as access requests, mentions or store submissions. The filter stays in the page address, so a reload or a shared link keeps it.
- **Display** (the sliders icon) changes the order (newest or oldest first), groups the list, and can show unread items first. Needs you and Updates each remember their own choice in this browser, and a dot on the icon reminds you that the current tab differs from its default. Needs you is grouped as **Sections** by default, and Updates by day (Today, Yesterday, This week, Last week, Earlier). Both can also be grouped by type or not at all.

## What the Inbox entry tells you

The **Inbox** entry with the bell, beside your account, shows how many things need you, up to "99+".

- A **highlighted** number means something in Needs you is new since you last opened the Inbox.
- A **grey** number means the same work is still waiting, but you have seen all of it.
- A small **dot** means there are unread updates.

The number stays current while the page is open. On a phone or tablet, a dot on the menu button tells you there is something new. Opening the Inbox counts as having looked: the number turns grey. Looking does not mark anything as read: the rows themselves stay bold until you open them or mark them read, in Needs you as in Updates. An item that comes back after being handled is new again.

## What each row tells you

Each row has two lines, the same icon and colour the rest of {{ brand }} uses for that kind of thing (an artifact, a store entry, an agent, an issue report, a Studio suggestion), and the time:

- **The name of the thing**, such as the artifact, schedule, agent, store entry or issue, for example "Q3 plan". It is never a sentence. There is no dot: a bold name means the row is unread, and a grey name means you have read it, in both tabs. Work that still needs you turns grey once you have read it; it stays in Needs you until it is handled.
- **What happened**, in a few words, followed by the person involved by name where there is one, for example "Wants access · Jana Nováková", "Expires in 3 days · Oct 14", "Mentioned you · Marek Svoboda" or "Shared with you · Jana Nováková · Editor". Other examples are "Live data on hold · security check", "Blocked by AI review", "Support replied · AGNES-17", "Resolved · AGNES-17" and, for the Agent Wallet, "Agent Wallet" with "Topped up · 5 USD". When there is nothing more to say, this line says why you got the notification, for example "You own this artifact". A handled item shows how it ended instead.
- **When** it happened, in short form: "5m", "3h", "2d", then the date. Hover it for the exact time.
- **A status mark** after the name only when it matters: a green check mark means the work is handled, a red mark means something is blocked or failed (a store submission waiting for you, live data on your artifact that is on hold, a store submission of yours that was blocked), and an amber mark means something is about to expire.

A person is always shown by name, never by email address.

A notification describes the event only. It never repeats the text of a comment, a request message or an agent's answer, so open the item to read those.

## Acting on a notification

On a wide screen, the Inbox shows the list beside the selected item. Select a row and it opens there, so you can act without leaving the Inbox; with nothing selected, the empty panel says how many things need you (for an admin, how many are for you and how many are in admin queues) or that there is nothing new in Updates (with a link to Needs you when something needs you there), and reminds you of the keys below. On a narrower screen, such as a phone, the list and the item take turns: the item replaces the list, and the back arrow above it returns to the list. Opening an item marks it as read.

- When the page where you act is one of the newer {{ brand }} pages, such as Schedules, [My reports](/me/issues), Agent Wallet, or the store, agent sharing, Studio suggestion and issue report queues, that page opens right there in the panel and you work in it as usual.
- An artifact's page, the store submissions and a submission's detail, and a store entry also open in the panel, in a compact form. Their buttons work as usual; a link that leaves the item opens in the main window.
- An item about a conversation, such as an agent's question to you or a task that could not be finished, opens that conversation in the panel. You read what happened and reply right there.
- A **mention** opens the comment thread it is in, right in the panel: who wrote it, when, and the replies so far. Write your answer in the reply box and send it with **Reply**; **Open in document** goes to the original page in a new tab. The notification itself never holds the comment, so the panel reads it live with your own access.
- A **share** opens with the artifact's name, who shared it with you, your role, when it was last updated and a short preview. **Open** takes you to the artifact in a new tab, and **View details** shows the artifact's page in the panel (**Back** returns).
- If you can no longer open a mention or a share, for example because your access was removed or the artifact was deleted, the panel says "You can’t open this page any more. You may have lost access, or it was deleted."
- Any other item shows a summary: what happened, to what and by whom, when, and how it ended if it has been handled, with one next step where there is one: **Open page**, **Open agent** for agent sharing, **Open the chat** for a watch answer or **Open the store** for a removed store submission. The line at the bottom says why you got it. A page that cannot be shown in the panel, for example because you were signed out, falls back to this summary.
- **Open full page**, in the panel's header, opens that page on its own. The close button (or Esc) closes the panel.
- After you act on a page in the panel, the list catches up right away. If that handles the item you have open, it stays in its place in the list, marked handled with how it ended (for example "Approved by you"), and a toast says "Handled · moved to Updates". It moves to Updates when you select another item, switch tab or leave. An admin queue's count is checked every few minutes.
- If you can no longer open a page, because you lost access or it was deleted, the panel says so instead of showing an error, and offers no **Open page** button.
- When a tab has nothing in it, the list says so ("Nothing needs you right now", "No updates yet") and the panel stays blank, without the keyboard hints.
- On a phone or a narrow window the list fills the screen. Opening an item shows it full screen, and **Back** returns to the list.
- **Load more** shows older items.

### Row actions

Point at a row and a **···** button appears in place of its status mark, or right-click the row, to get a menu:

- **Mark as unread** or **Mark as read** (U) flips the read state. Opening an item marks it read again unless you marked it unread while it was open.
- **Open full page** (O) goes to the page where you act.
- **Copy link** (⌘C, or Ctrl+C elsewhere) copies the full address of the item's page, or of the item in the Inbox when it has no page of its own.
- **Delete** (Delete or Backspace) appears only on Updates. Work that still needs you cannot be deleted, and the {{ brand }} says so if you try; once it is handled it is an update like any other.

Deleting hides the row at once and shows a toast with **Undo**. The item is removed for good only when the toast goes away, about five seconds later, so leaving the page does not lose the deletion but Undo does cancel it.

On a phone, press and hold a row for about half a second to open the same actions from the bottom of the screen. Moving your finger cancels it. Swipe a row to the left, starting away from the screen edge, to do the tab's main action: delete in Updates, mark read or unread in Needs you. The row slides to show the action, and a toast with **Undo** follows. Scrolling the list works as usual.

### Keyboard

- **↓** and **↑** move through the list. While an item is open, the panel follows.
- **Enter** opens the highlighted item.
- **→** moves into the open item, so you can work in it with the keyboard.
- **Esc** closes the panel.
- **U**, **O**, **Delete** and **⌘C** (or **Ctrl+C**) do the row actions above on the highlighted item.

These keys do nothing while you are typing in a field or have a dialog open.

Reading a notification does not approve, decline or resolve anything. To settle work, use the row's own buttons (below) or the page where the work lives.

## Resolving right in the Inbox

Many rows in **Needs you** can be settled without opening anything:

- An **access request** has **Approve** and **Decline** on the row. With the row highlighted, **A** approves and **D** declines.
- An **agent question** opens a small answer box under the row. Write your answer and send it.
- A **failed agent task** has **Retry**.
- An **agent that needs you** offers its one fix (**Retry**, **Allow tool**, or **Sign in again**, which opens a sign-in window) and **Done** to dismiss it.

The row slides away and the counts drop at once. **Approve**, **Decline** and **Done** wait five seconds before anything is sent, with **Undo** in the toast, so a slip costs nothing. For artifact access requests, the Inbox confirms the outcome when the server answers. If the request closes while you are answering it, the Inbox refreshes and removes it from **Needs you**.

**J** and **K** move through the list like the arrow keys, and **Enter** acts only on the row that has focus.

## When the work is handled

Once the work behind an item is done, by you or by someone else, it moves to Updates and is marked **Handled**, with how it ended:

- an access request: "Approved by Petr Novák", "Declined by …", "They already had access", "No longer needed", "Artifact moved to the bin" or "Artifact deleted";
- an expiring artifact: "Expiry date changed", "Expiry removed", "Moved to the bin" or "Replaced by a newer reminder";
- live data held for review: "Approved by …" or "Approved by the automatic review".

When you are the one who handled it, the name reads "by you": "Approved by you". Everyone else still sees your name.

An access request that closes on its own, because the artifact was moved to the bin or deleted, the requester's account was deactivated or the requester got access another way, is marked handled too. If the artifact is restored from the bin while the request is still waiting, the notification comes back to Needs you as new.

## When a conversation waits on you

When an agent in one of your conversations asks for your approval or asks you a question, Needs you gets a row such as "Data analyst: Needs your approval" or "Data analyst: Needs your answer", with the conversation's title below. It appears five seconds after the card, so a card you answer straight away in the open chat never shows up here, and it counts on the bell and in the iPhone app. Opening it opens the conversation, where you answer the card.

The row goes only to the person who sent the message that led to the card; in a shared conversation, a turn whose sender is not known gets none. Conversations in a team channel get none for now. It leaves Needs you as soon as the card is answered anywhere, in the chat, on the phone or through the API. It then stays in Updates as handled, with how it ended: "Approved", "Denied", "Answered", "Dismissed", "Timed out", "Cancelled" or "Conversation ended". A card you answered within those five seconds leaves nothing behind.

A card that is never answered drops out of the Inbox when it would have timed out, or after 30 minutes if it has no time limit, and it never turns into an unread update. If the server restarts while a card waits, the card is cancelled; its row can stay in Needs you until that time runs out, and a card the agent asks again is a new row.

## If you own a metric

When metric governance is on, each metric you own has at most one notification, such as "Monthly churn: 3 things wait on you" with "2 proposed changes · 1 report of a wrong answer" (a source gap that describes a fix to make counts as "fix to make"). It opens the metric. The title follows the current count, it counts on the bell as that many, and it comes back as new only when the count grows, so working through the list never makes it new again. It is marked **Handled** ("Nothing left") once nothing waits, "You no longer own this metric" when the owner changes, and "Metric governance is off" when an admin turns governance off. How to decide and resolve is in [Metrics, definitions and the glossary](/documentation/metrics-and-definitions).

## If you are an admin

Work that waits for an admin is in Needs you too: submissions and verification requests for the store, agent shares to approve, Studio suggestions, open [issue reports](/admin/issues), proposed changes to the semantic layer, reports that an answer looked wrong, certification requests, data requests (one item per kind of missing data, showing how many people asked; one that session analysis found alone appears once a person asks too or a second conversation joins it), and, when Company Memory is on, source gaps, open knowledge questions and memory proposals waiting for review. These are the same items as the decisions on [Admin](/admin), and every admin gets the same ones.

Each waiting item is its own notification. The title is the item's own name, such as "Sales Helper 1.2.0" or "Export fails", and the line under it says what happened and who it involves, such as "Blocked by AI review · Marek Svoboda", "Wants verification · Dana Nováková", "Share with Finance? · Jana Procházková" or "Report #42 · Petr Novák" (a report that reached the support tracker is named by its tracker key instead of its number). A proposed change to the semantic layer is named by the object it changes, such as "orders.status", with "Proposed change · Petr Novák"; a report that an answer looked wrong by its question, with "Answer looked wrong · Jana Nováková"; and a certification request by its question, with "Wants a certified number · 3 votes". Each is labelled with what it is ("Store submission", "Verification request", "Agent share", "Studio suggestion", "Issue report", "Semantic finding", "Wrong-answer report" or "Certification request"), and opening it takes you to that one item (an agent share opens its request under Agents, and a wrong-answer report or a certification request opens its queue). Every item counts once on the bell. Items are checked every few minutes, so a new one can take that long to show up, and a queue only appears when its feature is on. An item you handle yourself is marked handled within seconds.

When any admin handles an item, it is marked **Handled** for every admin and stops counting, with how it ended: "Approved by …", "Approved by the automatic review" (a store submission that passed a new review without an admin), "Overridden by …", "Rejected by …", "Withdrawn by …" (an agent share its owner took back), "Closed, everyone already has it" (a group share for an agent that was then shared with everyone), "Verified by …", "Resolved by …" or "Deleted". While an item is still waiting, its title follows its current state, for example a submission that moves from failing the upload checks to being blocked by review, without becoming new again. If the item comes back, because an issue is reopened or a blocked submission is blocked again, it returns to Needs you as new.

Items that were already waiting when a queue switched to this behaviour do not get a notification each. They are summarised in one notification per queue, such as "120 store submissions from before the Inbox", which opens the queue, gets smaller as the backlog is worked through and is marked **Handled** ("Queue cleared") when none are left. An old item that comes back later, such as a blocked store submission or a reopened issue, gets its own notification. A queue is marked **Handled** when its feature is turned off ("Turned off"), and when it is turned on again whatever is waiting then is summarised in one notification rather than announced item by item.

Three queues are not split into items, because they fill up from conversations and one item each would bury everything else: each admin gets one item for the whole queue. They are **Source gaps** ("7 source gaps found in conversations", which opens [Source gaps](/admin/improvement/source-gaps)), **Open questions** ("4 open questions nobody has answered", which opens [Open knowledge questions](/admin/improvement/questions)) and **Proposals to review** ("Proposals to review", with "12 waiting" on the line below, which opens a short list of what waits). The source gaps count leaves out the fixes that went to a metric's owner. The title follows the current count. The item comes back to Needs you as new only when the count grows past what it last showed, so working through the queue never makes it new again. It is marked **Handled** ("Queue cleared") when nothing is left, and counts on the bell as the number of things waiting, not as one. A decision on any of these pages updates the item within seconds. These items and a metric owner's item are titled by name (**Proposals to review**, which replaces **Memory review** because it counts semantic-layer edits too, **Open questions**, **Source gaps**, or the metric's name) with the count on the line below ("52 waiting", "1 proposed change waits on you"). Opening **Proposals to review** shows how many proposals wait, the five newest with their check state, and **Open Review**; a proposal you pick opens in the Inbox.

A proposed change that applies to the whole organization, or a report that an answer looked wrong, about a metric that has an owner goes to that owner instead (see above); an admin item already waiting for it is marked **Handled** with "Sent to the metric owner". Anything about a metric without an owner stays with the admins.

When issue reports are sent to a support tracker and the **Leave reports sent to the support tracker out of Needs you** setting is on in [Instance settings](/admin/server-config), a report that reached the tracker is handled there, not by the admins: it gets no item, an item already waiting for it is marked **Handled** with "Sent to the support tracker", and it is left out of the count on [Admin](/admin). If its tracker link is cleared while it is still open, it returns to Needs you as new. A report the support tracker declines, when issue triage is on, is cleared the same way: it stays open, goes to the coordinators, returns to Needs you as new, and is not sent to the tracker again unless someone who answers for it reassigns it to the support tracker, when your organization has turned on sending reports to support again. It stays listed on [Issue reports](/admin/issues).

When an admin decides one of the other new items, it ends as "Approved by …", "Rejected by …", "Moved to memory by …" (a proposed change turned into a memory proposal), "Resolved by …", or for a certification request "Approved by …", "Certified by …", "Marked duplicate by …" or "Declined by …".

When SharePoint is on, every admin also gets a **SharePoint crawl** item in Needs you when a connection has gone more than 24 hours past its scheduled crawl without one completing, such as "SharePoint crawl overdue: Finance site" with "Last completed crawl 3 days ago; one was due 2 days ago". A failed crawl does not count as one. It opens [Extraction](/admin/extraction) and is marked **Handled** ("Crawled") once a crawl completes. When a connection should be crawled on a schedule but no valid crawl schedule is set, there is one item instead, "SharePoint crawls are not scheduled", which opens [Instance settings](/admin/server-config). Connections are checked every hour; a connection whose crawl schedule is off is never reported, and neither is one in the document model whose libraries are all kept current by the content sync, since it is not crawled on a schedule. Change the 24 hours with `extraction.crawl_overdue_alert_hours` in Instance settings. When the instance has an alert webhook (`notifications.alert_webhook_url`), each new overdue crawl is also posted there once.

With App jobs on, every admin also gets a **Service problem** item in Needs you for each problem a service app job reports and cannot fix itself, such as "group-sync: Run failed" or "group-sync: Group Customer Acme left out". It opens the job's service account and is marked **Handled** ("No longer reported") once the job stops reporting it. A job that keeps hitting the same problem every few minutes adds nothing new. When the instance has an alert webhook (`notifications.alert_webhook_url`), the first problem of an outage is also posted there once; {{ brand }} sends no email for it.

{{ brand }}'s own background jobs report the same way. When knowledge packaging, knowledge digests, the memory loop, the knowledge repository relabel sweep, the collection embedding backfill or the knowledge graph record reconcile fails, every admin gets one **Service problem** item, such as "Knowledge packaging: The last run finished with 1 error". It is marked **Handled** ("No longer reported") on the job's next successful run. See [Admin guide: built-in jobs](/documentation/admin-internal-job-alerts).

With service accounts for automations on, every admin also gets a **Service account token** item in Needs you 14 days before a service account's token expires, such as "Service account token expires 2026-11-09: sync-hr · github-actions", saying which token scopes it has, when it expires and when and from which address it was last used. It opens the service account's own page, where you mint the replacement; each token gets one item, and it is marked **Handled** ("Token revoked") once you revoke the old token. Tokens are checked once a day. Change the 14 days with `service_accounts.expiry_warning_days` in Instance settings; see [Admin guide: service accounts](/documentation/service-accounts).

In Needs you, the default **Sections** grouping starts with **For you**, your own work, and then shows one group per admin queue, such as Store submissions or Issue reports, the queue with the most recent item first. Each header shows the true total for the queue, the items listed plus the ones summarised from before the Inbox. Click a header, or press Enter or Space on it, to fold or unfold its group; folded groups are remembered in this browser, and the arrow keys skip their rows. Headers stay in view while you scroll. When a queue also has the summary notification described above, it appears as the last row of the group, such as "120 older store submissions" with "Waiting since before the Inbox", and opens that summary; a queue with only a summary shows its header and that one row. Updates is grouped by day, and people who are not admins see no group headers in Needs you.

The bell and the Needs you tab show "99+" when more than 99 things need you. To see the admin work in another shape, group the list by day or by type under **Display**, or filter by one queue's type. In those groupings the summary notification is an ordinary row.

## What you get, and for how long

Your Inbox keeps notifications for 90 days; an agent flag or an app message under Needs you that was still open stays until 90 days after it was closed. You see only your own; nobody else, including admins, can read your notifications. The background sync's own runs are not kept here; a folder reindex you started yourself is, when it finishes or fails.

You still get the same messages by email, Telegram or Slack where your instance sends them. The Inbox is the copy that stays in {{ brand }}, so nothing is lost when you are offline or have no chat linked.

Where your instance has set up Google Chat notifications, the messages that go to Telegram or Slack reach you in Google Chat when neither of those does, as a direct message from the {{ brand }} app. There is nothing to link: {{ brand }} finds you by the email address of your account. The app does not read replies. To stop these messages, open your [notification settings](/settings/notifications), find **Google Chat** under **Channels** and choose **Disable**; **Enable** turns them back on, and your other notifications are unchanged. The same line says whether the messages can reach you: **On**, **Off**, or that {{ brand }} cannot reach you in Google Chat yet, which your admin fixes. From a script, `PUT /api/me/preferences/google-chat-notifications` with `{"google_chat_notifications": false}` does the same.

To link Telegram, send `/start` to your instance's bot in a private chat (in a group it only asks you to message it privately) and enter the code it sends on your profile page within 10 minutes. After five wrong codes in a row, wait 10 minutes before trying again. A Telegram chat links to one account at a time: to move it to another account, unlink it on the profile page of the account it is linked to, then send `/start` again. If the bot no longer recognises you, send `/start` again and link once more.

## From the command line or your agent

- `agnes notifications list` lists your notifications, most recent first. Items that still need you are marked `!`. Add `--needs-you` for only those, `--updates` for the rest, `--unread` for the unread ones, `--limit N` to show more, `--json` for the raw data. When there are older ones it prints the `--before` value that lists the next page.
- `agnes notifications show <id>` shows one.
- `agnes notifications read <id>` marks one as read; `agnes notifications read --all` marks all of them, or add `--needs-you` or `--updates` to mark only that part. `agnes notifications unread <id>` marks one as unread again.
- `agnes notifications delete <id>` deletes one update, and `agnes notifications delete --read --updates` deletes every read update. Work that still needs you is refused until it is handled.
- `agnes notifications count` shows what the bell counts: the work that still needs you and how much of it is new, the unread updates and the unread total. `agnes notifications seen` records that you have looked at your Inbox, which only resets the "new" count: nothing is marked read and nothing is handled. Both take `--json`.

Your own assistant can read the same list through the MCP tools `notifications_list` (with `section="needs_you"` for work waiting on you) `notification_mark_read` and `notification_mark_unread`. There is no tool to delete. An agent profile's own token cannot read your notifications.

## Tips

- Start with Needs you. Updates can wait.
- If you expected a notification and do not see it, check the page where the work lives — the Inbox is a convenience copy, not the record.
