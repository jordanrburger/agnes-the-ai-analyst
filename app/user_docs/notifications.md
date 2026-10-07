---
title: Notifications
summary: Where {{ brand }} keeps what happened while you were away — access requests, mentions, shares and schedules that need you — and how to act on it.
section: Getting started
order: 40
requires: notifications
---

{{ brand }} keeps a short list of things that concern you: someone asked for access to an artifact you own, someone mentioned you in a comment, an artifact was shared with you, one of your scheduled agents needs you, support replied to a problem you reported, and similar. Open [Notifications](/notifications) to see them. The **Notifications** bell beside your account shows how many you have not read yet, and keeps that number current while the page is open; on a phone or tablet, a dot on the menu button tells you there is something unread.

## What each notification tells you

- **What happened**, for example "Jana requests access to “Q3 plan”".
- **Why you got it**, for example "You own this artifact" or "You were mentioned".
- **When** it happened.

A notification describes the event only. It never repeats the text of a comment, a request message or an agent's answer, so open the item to read those.

## Acting on a notification

- **Open** takes you to the place where you act — the artifact's access requests, the comment, the conversation with your agent's answer — and marks the notification as read.
- **Mark as read** is shown for a notification that has nowhere to go.
- **Mark all as read** marks everything you have so far. Anything that arrives while you do it stays unread.
- **Load more** shows older notifications.

Reading a notification does not approve, decline or resolve anything. Pending work, such as an access request, is still decided on its own page.

## When the work is already handled

Some notifications ask you to do something, such as deciding an access request. Once that work is done, by you or by someone else (an admin can also decide an access request), the notification is marked **Handled**. A handled notification stays in the list so you can see it was taken care of, but it no longer counts as unread and has nothing left for you to do. Open it to see the outcome on the page where the work lives.

An access request that closes on its own, because the artifact was moved to the bin, the requester's account was deactivated or the requester got access another way, is not marked handled yet. It drops out of the artifact's access requests, so mark its notification as read yourself.

## If you are an admin

Work that waits for an admin also reaches you here: submissions and verification requests for the store, agent shares to approve, Corporate Memory items to review, Studio suggestions and open issue reports. These are the same counts as the decisions on [Admin](/admin), and every admin gets the same items.

You get one notification per queue, such as "3 submissions need review before publishing", never one per item. It keeps its count up to date, comes back as unread when more work arrives, and is marked **Handled** for every admin once the queue is empty, whoever cleared it, or when that feature or its notification is turned off. A smaller count does not make it unread again. Counts are checked every few minutes, so a new item can take that long to show up, and a queue only appears when its feature is on.

To stop the Corporate Memory notification, turn off `notify_on_new_items` in the `corporate_memory` section of [server configuration](/admin/server-config).

## What you get, and for how long

Notifications are kept for 90 days. You see only your own; nobody else, including admins, can read your notifications. Sync completions are not kept here.

You still get the same messages by email, Telegram or Slack where your instance sends them. Notifications are the copy that stays in {{ brand }}, so nothing is lost when you are offline or have no chat linked.

## From the command line or your agent

- `agnes notifications list` lists your notifications, newest first. Add `--unread` for the unread ones, `--limit N` to show more, `--json` for the raw data. When there are older ones it prints the `--before` value that lists the next page.
- `agnes notifications read <id>` marks one as read; `agnes notifications read --all` marks all of them.

Your own assistant can read the same list through the MCP tools `notifications_list` and `notification_mark_read`. An agent profile's own token cannot read your notifications.

## Tips

- Clear what you have dealt with, so the number on the bell means something new.
- If you expected a notification and do not see it, check the page where the work lives — the inbox is a convenience copy, not the record.
