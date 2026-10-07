---
title: Inbox
summary: Where {{ brand }} keeps what needs you and what happened while you were away — access requests, schedules, expiring artifacts, mentions and shares — and how to act on it without leaving the list.
section: Getting started
order: 40
requires: notifications
---

Your [Inbox](/inbox) holds your notifications in two tabs:

- **Needs you** is work waiting on you: someone asked for access to an artifact you own, a scheduled agent failed or is asking you something, an artifact you own is about to expire, live data on your artifact is held for review, and, if you are an admin, the admin queues. An item stays here until the work is done, even after you have read it.
- **Updates** is everything that asks nothing of you: mentions, shares, support replies to problems you reported, store verdicts, Agent Wallet notices and work that has already been handled. They are grouped by day and week, and a handled item sits at the time it was handled.

Each tab shows its count: how many things need you, and how many updates you have not read. To narrow a tab to one kind of notification, such as access requests or mentions, use **Filter** and pick a type. The filter stays in the page address, so a reload or a shared link keeps it.

## What the Inbox entry tells you

The **Inbox** entry with the bell, beside your account, shows how many things need you.

- A **highlighted** number means something in Needs you is new since you last opened the Inbox.
- A **grey** number means the same work is still waiting, but you have seen all of it.
- A small **dot** means there are unread updates.

The number stays current while the page is open. On a phone or tablet, a dot on the menu button tells you there is something new. Opening the Inbox counts as having looked: the number turns grey, and what was new stays marked **New** until you leave the page.

## What each row tells you

- **What happened**, for example "Jana requests access to “Q3 plan”". A dot and bold text mean it is new.
- **What kind of thing it is**, for example "Access request", "Scheduled agent", "Expiry" or "Mention", with an icon, and why you got it, for example "You own this artifact". A handled item shows how it ended instead.
- **When** it happened, and whether it is **New** or **Handled**.

A notification describes the event only. It never repeats the text of a comment, a request message or an agent's answer, so open the item to read those.

## Acting on a notification

Select a row and it opens on the right, beside the list, so you can act without leaving the Inbox. Opening an item marks it as read.

- When the page where you act is one of the newer {{ brand }} pages, such as Schedules, My reports, Agent Wallet, or the store, agent sharing, Studio suggestion and issue report queues, that page opens right there in the panel and you work in it as usual.
- Any other item shows a summary: what happened, why you got it, when, and whether it has been handled, with **Open page** to go to the page where you act.
- **Open full page**, above a page shown in the panel, opens that page on its own. The close button (or Esc) closes the panel.
- After you act on a page in the panel, the list catches up within a moment. An admin queue's count is checked every few minutes.
- On a phone or a narrow window the list fills the screen. Opening an item shows it full screen, and **Back** returns to the list.
- **Mark updates as read**, on the Updates tab, marks every update you have so far as read. It never touches Needs you.
- **Load more** shows older updates.

### Keyboard

- **↓** and **↑** move through the list. While an item is open, the panel follows.
- **Enter** opens the highlighted item.
- **→** moves into the open item, so you can work in it with the keyboard.
- **Esc** closes the panel.

These keys do nothing while you are typing in a field or have a dialog open.

Reading a notification does not approve, decline or resolve anything. Pending work, such as an access request, is still decided on its own page.

## When the work is handled

Once the work behind an item is done, by you or by someone else, it moves to Updates and is marked **Handled**, with how it ended:

- an access request: "Approved by Petr Novák", "Declined by …", "They already had access" or "No longer needed";
- a scheduled agent: "A later run succeeded", "Dismissed" or "Schedule deleted";
- an expiring artifact: "Expiry date changed", "Expiry removed", "Moved to the bin" or "Replaced by a newer reminder";
- live data held for review: "Approved by …" or "Approved by the automatic review".

An access request that closes on its own, because the artifact was moved to the bin, the requester's account was deactivated or the requester got access another way, is not marked handled yet. It drops out of the artifact's access requests, so mark its notification as read yourself.

## If you are an admin

Work that waits for an admin is grouped under **Admin queues** at the top of Needs you: submissions and verification requests for the store, agent shares to approve, Corporate Memory items to review, Studio suggestions and open issue reports. These are the same counts as the decisions on [Admin](/admin), and every admin gets the same items. Each queue counts once on the bell, however many items it holds.

You get one notification per queue, such as "3 submissions need review before publishing", never one per item. It keeps its count up to date, comes back as new when more work arrives, and is marked **Handled** for every admin once the queue is empty ("Queue cleared"), whoever cleared it, or when that feature or its notification is turned off ("Turned off"). A smaller count does not make it new again. Counts are checked every few minutes, so a new item can take that long to show up, and a queue only appears when its feature is on.

To stop the Corporate Memory notification, turn off `notify_on_new_items` in the `corporate_memory` section of [server configuration](/admin/server-config).

## What you get, and for how long

Your Inbox keeps notifications for 90 days. You see only your own; nobody else, including admins, can read your notifications. Sync completions are not kept here.

You still get the same messages by email, Telegram or Slack where your instance sends them. The Inbox is the copy that stays in {{ brand }}, so nothing is lost when you are offline or have no chat linked.

## From the command line or your agent

- `agnes notifications list` lists your notifications, most recent first. Items that still need you are marked `!`. Add `--needs-you` for only those, `--updates` for the rest, `--unread` for the unread ones, `--limit N` to show more, `--json` for the raw data. When there are older ones it prints the `--before` value that lists the next page.
- `agnes notifications read <id>` marks one as read; `agnes notifications read --all` marks all of them, or add `--needs-you` or `--updates` to mark only that part.

Your own assistant can read the same list through the MCP tools `notifications_list` (with `section="needs_you"` for work waiting on you) and `notification_mark_read`. An agent profile's own token cannot read your notifications.

## Tips

- Start with Needs you. Updates can wait.
- If you expected a notification and do not see it, check the page where the work lives — the Inbox is a convenience copy, not the record.
