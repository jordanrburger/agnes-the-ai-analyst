---
title: Notifications
summary: Where {{ brand }} keeps what needs you and what happened while you were away — access requests, schedules, expiring artifacts, mentions and shares — and how to act on it.
section: Getting started
order: 40
requires: notifications
---

[Notifications](/notifications) has two parts:

- **Needs you** is work waiting on you: someone asked for access to an artifact you own, a scheduled agent failed or is asking you something, an artifact you own is about to expire, live data on your artifact is held for review, and, if you are an admin, the admin queues. An item stays here until the work is done, even after you have read it.
- **Updates** is everything that asks nothing of you: mentions, shares, support replies to problems you reported, a SharePoint folder reindex you started that finished or failed, store verdicts, Agent Wallet notices and work that has already been handled. They are grouped by day and week, and a handled item sits at the time it was handled.

## What the bell tells you

The **Notifications** bell beside your account shows how many things need you, up to "99+".

- A **highlighted** number means something in Needs you is new since you last opened Notifications.
- A **grey** number means the same work is still waiting, but you have seen all of it.
- A small **dot** means there are unread updates.

The bell stays current while the page is open. On a phone or tablet, a dot on the menu button tells you there is something new. Opening Notifications counts as having looked: the number turns grey, and what was new stays marked **New** until you leave the page.

## What each notification tells you

Each row has two lines:

- **The name of the thing**, such as the artifact, schedule, agent, store entry or issue, for example "Q3 plan". It is never a sentence.
- **What happened**, in a few words, followed by the person involved by name where there is one, for example "Wants access · Jana Nováková", "Expires in 3 days · Oct 14", "Mentioned you · Marek Svoboda" or "Shared with you · Jana Nováková · Editor". Other examples are "Run failed", "Live data on hold · security check", "Blocked by AI review", "Support replied · #42" and, for the Agent Wallet, "Agent Wallet" with "Topped up · 5 USD".

Each row also has an icon for what kind of thing it is, why you got it (for example "You own this artifact") and when it happened. A person is always shown by name, never by email address.

A notification describes the event only. It never repeats the text of a comment, a request message or an agent's answer, so open the item to read those.

## Acting on a notification

- Each item in Needs you has a button named for what you do there, such as **Review request**, **See run**, **Extend** or **Review data**. It takes you to the page where you act. You can also click anywhere on the row.
- Updates have a **View** button.
- **Mark updates as read** marks every update you have so far as read. It never touches Needs you.
- **Load more** shows older updates.

Reading a notification does not approve, decline or resolve anything. Pending work, such as an access request, is still decided on its own page.

## When the work is handled

Once the work behind an item is done, by you or by someone else, it moves to Updates and is marked **Handled**, with how it ended:

- an access request: "Approved by Petr Novák", "Declined by …", "They already had access" or "No longer needed";
- a scheduled agent: "A later run succeeded", "Dismissed" or "Schedule deleted";
- an expiring artifact: "Expiry date changed", "Expiry removed", "Moved to the bin" or "Replaced by a newer reminder";
- live data held for review: "Approved by …" or "Approved by the automatic review".

An access request that closes on its own, because the artifact was moved to the bin, the requester's account was deactivated or the requester got access another way, is not marked handled yet. It drops out of the artifact's access requests, so mark its notification as read yourself.

## If you are an admin

Work that waits for an admin is grouped under **Admin queues** at the top of Needs you: submissions and verification requests for the store, agent shares to approve, Corporate Memory items to review, Studio suggestions and open issue reports. These are the same items as the decisions on [Admin](/admin), and every admin gets the same ones.

Each waiting item is its own notification. The title is the item's own name, such as "Sales Helper 1.2.0" or "Export fails", and the line under it says what happened and who it involves, such as "Blocked by AI review · Marek Svoboda", "Wants verification · Dana Nováková", "Share with Finance? · Jana Procházková" or "Bug #42 · Petr Novák". Each is labelled with what it is ("Store submission", "Verification request", "Agent share", "Corporate Memory", "Studio suggestion" or "Issue report"), and opening it takes you to that one item (an agent share opens its request under Agents). Every item counts once on the bell. Items are checked every few minutes, so a new one can take that long to show up, and a queue only appears when its feature is on.

When any admin handles an item, it is marked **Handled** for every admin and stops counting, with how it ended: "Approved by …", "Approved by the automatic review" (a store submission that passed a new review without an admin), "Overridden by …", "Rejected by …", "Withdrawn by …" (an agent share its owner took back), "Verified by …", "Resolved by …" or "Deleted". While an item is still waiting, its title follows its current state, for example a submission that moves from failing the upload checks to being blocked by review, without becoming new again. If the item comes back, because an issue is reopened or a blocked submission is blocked again, it returns to Needs you as new.

Items that were already waiting when a queue switched to this behaviour do not get a notification each. They are summarised in one notification per queue, such as "120 Corporate Memory items from before the Inbox", which opens the queue, gets smaller as the backlog is worked through and is marked **Handled** ("Queue cleared") when none are left. An old item that comes back later, such as a rejected Corporate Memory item or a reopened issue, gets its own notification. A queue is marked **Handled** when its feature is turned off ("Turned off"), and when it is turned on again whatever is waiting then is summarised in one notification rather than announced item by item.

The bell and the Needs you heading show "99+" when more than 99 things need you.

To stop the Corporate Memory notification, turn off `notify_on_new_items` in the `corporate_memory` section of [server configuration](/admin/server-config).

## What you get, and for how long

Notifications are kept for 90 days. You see only your own; nobody else, including admins, can read your notifications. The background sync's own runs are not kept here; a folder reindex you started yourself is, when it finishes or fails.

You still get the same messages by email, Telegram or Slack where your instance sends them. Notifications are the copy that stays in {{ brand }}, so nothing is lost when you are offline or have no chat linked.

## From the command line or your agent

- `agnes notifications list` lists your notifications, most recent first. Items that still need you are marked `!`. Add `--needs-you` for only those, `--updates` for the rest, `--unread` for the unread ones, `--limit N` to show more, `--json` for the raw data. When there are older ones it prints the `--before` value that lists the next page.
- `agnes notifications read <id>` marks one as read; `agnes notifications read --all` marks all of them, or add `--needs-you` or `--updates` to mark only that part.

Your own assistant can read the same list through the MCP tools `notifications_list` (with `section="needs_you"` for work waiting on you) and `notification_mark_read`. An agent profile's own token cannot read your notifications.

## Tips

- Start with Needs you. Updates can wait.
- If you expected a notification and do not see it, check the page where the work lives — the inbox is a convenience copy, not the record.
