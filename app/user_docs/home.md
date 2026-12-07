---
title: Home
summary: Your start page in {{ brand }} — what needs you, what your agents reported, the numbers you pinned, and a box to ask the next question.
section: Getting started
order: 15
requires: home_dashboard
---

[Home](/dashboard) is your own start page. Only you see it. It repeats what lives elsewhere in {{ brand }}, so nothing you do here is lost if you skip it, and everything on it links to the page where the work happens.

## What Home shows

- **A greeting and one line about your day**: how many things need you, a meeting starting soon, the number that moved most and overdue tasks. Each part links to its section, and the line is hidden when there is nothing to say.
- **An ask box.** Type a question, attach a data file or a document, and press **Enter**. {{ brand }} opens a new chat and sends it once. The suggestions under the box start from what changed for you today, then the questions people in your role usually ask. A pinned number only prompts a "why did it go up" question when its previous value was at least 5, so a move from 1 to 3 doesn't read as a 200% jump.
- **Your day**: the agents that need an action from you, each with the action first (Answer, Allow tool, Reconnect, Retry), and the things waiting in your [Inbox](/inbox), including [notifications from apps you own](/documentation/data-apps#sending-notifications-from-your-app-to-the-inbox).
- **Today**: with Google Calendar connected, the rest of today's meetings, all-day events first, with **Join** shortly before a meeting that has a call link. Meetings you declined and ones that have ended drop out. **Calendar** opens the full day.
- **Tasks**: with Linear connected, your open issues in two groups. **Your move** comes first: blocked, overdue, due today and issues on today's meeting agenda at the top, then work in progress, then what's still to do by priority. **Waiting on review** holds issues in a review, QA or verify status. Backlog issues are counted behind a link to Linear instead of listed. Each row shows its Linear status with Linear's icons, Urgent or High priority and the issue key, and **Help me** opens a chat about the issue. **All issues** opens your list in Linear. Both lists read through your own connection, so they show only what you can see there. When a read fails the card says so with **Retry**; when your sign-in has expired it asks you to sign in again.
- Each meeting or issue row carries at most one fact, such as **Starts in 10 min**, **Overdue**, **In the 15:00 meeting** (the issue comes up in one of today's meetings) or **No update in 9 days** (started work nobody has touched for a week or more).

## Home in one column

When your admin turns on the one-column Home, the page reads top to bottom in one column:

- **A greeting and the date**, over {{ brand }}'s moving colour.
- **The ask box.**
- **Your numbers**, right under the ask box on the same colour, so your numbers are the first thing you see.
- **Done for you**: what your agents finished this week as cards, newest first, each named after its agent, with its outcome, how many things wait on you and when it runs. Select one to open that run.
- **Your numbers**, with the numbers that need attention first, the rest in your order. Each number has one status under its value, in one place: **Needs attention** ({{ brand }} flagged it), **Off target**, **Close to target** (95% of target or more) or **On target**, with how far it is from target, for example Close to target · 98%. The change against the previous period is grey; only the status carries colour. Select a number {{ brand }} checks to open its panel: the number and its recent history first, with the range of the six earlier periods, the target line and the lowest and highest values, then what {{ brand }} found and **Draft a message** to the people behind it (it opens in chat and goes out on Slack only after you approve it). A number from one of your agents' reports names that agent and repeats the report's sentence. On the one-column Home, each number sits on a plain tile with its name, its value and change, and its recent trend running along the bottom. A red or amber dot before the name marks a number that needs attention or is close to target; the status words, the check's sentence and how far it is from target are in the number's panel. On a phone, numbers show two across.
- **Waiting on you**: what is stuck in {{ brand }} until you act (your agents' questions, access requests, decisions and reports), whoever has waited longest first. Each row reads in three lines: who or what is asking and how long it has waited (in amber once it is a week or more), the ask itself in bold, then why it is yours or what it holds up, such as You own this artifact or the agent's question. The one thing to do, such as **Approve**, **Answer**, **Confirm**, **Decide**, **Review** or **Reconnect**, is always on the row; a second choice such as **Decline** appears when you point at or tab to the row, and on a phone the buttons sit under the text. **Approve**, **Decline**, **Confirm** and **Answer** act in place with **Undo** in the toast; the rest open in a panel beside Home. Numbers that need attention are not listed here: they are the red cards in Your numbers. When an agent of yours needs something only an admin can do, such as allowing a tool, one line under the list says **You're waiting on an admin** with **Ask an admin**, which drafts a message for you to send. The first five show; **Show N more** opens the rest in a panel. Runs that failed, can be retried or are taking long stay in **Done for you** instead, unless you hid Done for you. Your Linear issues are not here: they are under **From your connections**. If decisions and requests didn't load, the list says so with **Try again** instead of looking complete. When nothing waits on you, the section is one line.
- **Today**, beside it: your schedule for the rest of the day from your calendar, all-day events first, then by time, with **Join** and **Prepare** (a short brief) on the next meeting and **Prepare** when you point at the others. Meetings you declined and ones that have ended are left out. Today shows five; **Show N more** opens the rest. When your workspace offers a calendar you haven't connected, Today offers to connect it; when it offers none, Today is left out. With no meetings left it is one line, and Waiting on you takes the full width. Each card is as tall as what it holds.
- **Your artifacts**, last edited first. Before you have made any, the artifacts shared with you that people open most. With nothing shared with you either, **Artifacts to start with** shows what people in your workspace open most and **Make your own**: ideas built from the numbers you follow, which put a ready prompt into the ask box.
- **From your connections**, under Waiting on you and Today: what needs you in the apps you connected, one group per connection with its logo and **Open in** the app. Today it holds Linear: your issues that are overdue or due today, overdue first, each with **Help me**. The first five show; **Show N more** opens the rest. When your workspace offers Linear and you haven't connected it, the group offers **Connect** (or **Reconnect** when your sign-in expired); with nothing due, or when {{ brand }} can't read Linear yet, the group says so in one line. Without Linear in your workspace the section is left out.
- **Needs an admin**, for admins only, right under Waiting on you: what any admin could pick up, kept apart from what is addressed to you by name. It is grouped by area (Data and connections, Agents and tools, People and access, Store and knowledge), each with **Open in Admin**, and its rows read like Waiting on you. Another person's agent that needs a tool allowed or a bigger budget is here; your own agent stays in Waiting on you. The first five show; **Show N more** opens the rest. When nothing needs an admin it is one line. Members don't see it.

A section with nothing in it shrinks to one line and keeps its place. Needs an admin, numbers, Done for you and artifacts can be reordered or hidden from **Customize**; **Cancel** puts the sections back as they were when you started.

## A meeting or issue up close

Click a meeting or an issue to open it in a panel beside Home (the whole screen on a phone). A meeting shows who is invited and where, then the agenda. An issue shows how long it has been in its status, what blocks it, today's meeting that mentions it, its priority, due date, parent and labels, then the newest comment, linked pull requests and documents, and the issue text, all read live from your own Linear connection.

- **Prepare a brief** writes two to four short points for you: what changed since the last time this meeting happened, related issues, today's meetings that mention the issue, and your pinned numbers. Each point names where it came from, and you can open the source. When there is nothing new, the brief says so.
- A brief is prepared only when you ask, reads only your own connections, and only you see it. It is kept for the rest of the day; **Refresh** prepares it again and shows when it was prepared.
- **Prepare** on a meeting row opens the panel and starts the brief. Solo and all-day meetings have no brief.
- **Ask in chat** on a meeting, or **Help me** on an issue, opens a chat about it, with the brief included. **Open in Calendar** or **Open in Linear** goes to the original, and **Join** appears shortly before a meeting with a call link.
- **From your agents**: the latest report of each of your schedules from the last seven days, as one headline sentence.
- **Your numbers**: the numbers you pinned, each with its value, change, trend and how fresh it is.
- **Recent chats** to pick up where you left off.
- **Your artifacts**: the artifacts you made, last edited first. Artifacts others shared with you are on [Artifacts](/artifacts).

## Arranging Home

Choose **Customize** to arrange the page in place. Drag a section by its handle, set it to half or full width, or hide it with its eye; hidden sections come back from **Add section**. **Layouts** offers a few starting arrangements. Every change shows a toast with **Undo**, and **Reset** puts the default back.

Home always shows your sections in the order you set. It never moves a section up on its own, even when an agent fails or a meeting is about to start; those show inside their own section instead.

Your arrangement is kept with your account, so it follows you to another browser or device.

## Pinning a number

A pinned number is one named query of an [artifact](/documentation/artifacts) that has live data. You can pin up to eight. The **Add a number** tile after your numbers offers two ways to get one:

- **Pick one** lists every such query you can read; pick one and it becomes a tile.
- **Ask {{ brand }}** opens the list with a field where you type what you want to follow, such as weekly sales by region; **Ask {{ brand }}** then opens a new chat with the full request already sent, so you see {{ brand }} start on it.

**Numbers from an app.** A hosted app can offer its own numbers, for example the group cash position. **Add numbers to Home** lists them in a group named **Apps**, one card per number, named after the app. A number already on Home shows its last value on its card, read from what Home stored and never by asking the app; a number you have not added yet shows a dash until you add it. Home keeps the last value it read and asks the app again only when that value is older than the refresh window (30 minutes unless your admin set another), or when you choose **Retry** on the tile. While the app is asleep, starting or stopped, the tile shows the last value faded, with the reason ("App asleep", "App starting", "App stopped") and when it was updated; before the first value it says why in words. Home never wakes or starts an app: open the app, then choose **Retry** on the tile. If you lose access to the data behind a number, it disappears from your Home instead of showing the last value. A number the app can't answer as one number or a series of numbers by period says "Couldn't read this number". If the app is deleted, or you can no longer open it, the tile says so and offers **Remove**. A small caption under the value names the period when the app gives one. A number whose app answers one row per period, such as one per month, shows a chart of its latest 12 periods, and its change is against the latest earlier period that has a value (the tile names it); **Add numbers to Home** says "Shows history" on such a number you have not added yet when the app declares it, and once it is on Home the card shows its chart instead. {{ brand }} checks these numbers like the others you pin, reading them with your own access and the same refresh window, so a check never asks the app more often than Home does. A number the app can't answer at the time of a check is reported as unavailable and never settles an open finding.

Without chat, the tile only opens the list. If you can't read any data yet, **Your numbers** stays under the note about asking for access, so you can still pin your own usage numbers. Before your first number, Home keeps **Your numbers** with its **Add a number** button in view, and **Start here** doesn't repeat it. **Your numbers** also leads with up to three suggestions from artifacts you can open, before your first number: each shows its current value and change, and **Pin** puts it on Home. Only numbers that already have a result for you are suggested, so opening Home never runs a query; the rest are in **Add a number**. Only queries that give one number, or one number per period, are suggested, with at most two from the same artifact.

**Add a number** is also in the bar at the bottom of the page while you **Customize** Home. A number whose query fails right now is shown greyed out with the reason and can't be pinned until its query works again. The card offers the way out that fits the failure:

- **The data source didn't answer**: **Try again** runs the number once more.
- **The query is broken** and you can edit the artifact: **Fix with {{ brand }}** puts a request to fix that query, with its error, in the box on Home; **Open artifact** takes you to it. If you can't edit the artifact, the card names its owner, who can fix it.
- **Your account isn't connected to its data source**: **Connect your account** opens the connection for the source the number reads in [Connections](/settings/connections), where you connect it (or reconnect it when the connection expired).
- **The account that fetches its data isn't connected to the source**: if you can edit the artifact, **Change its service account** opens its Data settings; otherwise the card names its owner, who can connect that account or pick another one.
- **The artifact used up today's refreshes**: it works again tomorrow.
- **Show details** shows the error exactly as the data source returned it.

When there is nothing to pick, or the number you want doesn't exist yet, choose **Ask {{ brand }} to track a number…** at the top of the list and type what you want to follow; {{ brand }} builds an artifact with live data you can then pin. An artifact you can already open shows up here once its owner, or someone who can edit it, turns its live data on in the artifact's Data panel (see [Live data](/documentation/artifacts#live-data)). A list with nothing to pick says so in plain words and points you to telling {{ brand }} what you want to follow, such as weekly sales or open support tickets. If you can't use chat, **Ask {{ brand }} to track a number…** stays in the list but can't be chosen, and says that building a new number needs chat, which your admin can give you.

- A tile shows the value the artifact last stored for you, with your own access. It never shows more than you could see by opening the artifact.
- Each number takes the shape of its data: progress to its goal with a dashed goal line when it has a target, a line against its usual range for a percentage, a line marked **Lower is better** when lower is better, bars per period for counts, a filled line for money, and the value with where it came from for a number taken from an agent's report. Pointing at a chart shows each period's date and value, and the first and last periods sit under it.
- The change next to the value is green or red by whether it is good news, with the period it compares against, such as "vs Oct". Counts under 20 show their change in units ("+1 vs Oct") instead of a percentage.
- A red dot before the name marks a number that needs attention or is off target. A number close to its target shows no dot; its goal line already shows how close it is. When {{ brand }} has an open finding about a number, its card takes two columns, with a larger chart and one sentence on what {{ brand }} found. The card keeps that size and its red dot after **Mark as seen** or **Remind me tomorrow**, until the number is back in its usual range. A card doesn't repeat its source or freshness; those are in the number's panel. The one exception is two cards with the same name, which each show their check's name at the bottom so you can tell them apart. A short line shows only when the check itself is broken: **Checks paused**, **Last check failed** or **Couldn’t read this number at the last check**.
- Select a number {{ brand }} checks to open its panel on Home (other numbers open their artifact). The number leads, with its change against the period before, its target, when it was updated, whether its definition is approved and **Open artifact** (or **Open metric**) beside it, then its recent history with the range of the six earlier periods and the target line. Below sits what {{ brand }} found: the status (**Needs attention**, **Off target**, **Close to target** or **On target**), when it was checked (with **Check again** beside the actions when the check ran before the newest numbers came in and you can run it; when the check is current but its data is older than usual, the panel says so, and **Check now** stays in the **⋯** menu), the headline and the explanation (long ones fold to four lines with **Show more**), and every action in one row: **Ask {{ brand }} why** (or **Ask {{ brand }} about it**), which opens chat with the question already asked (Back brings you to the same panel), and when the number needs attention **Tell someone**, **Mark as seen** (only for you) and **Remind me tomorrow**. **Tell someone** opens a short message in the panel, addressed to the artifact's owner when that's someone else; **Review in chat** opens it in chat, where it goes out on Slack only after you approve it. A number from an agent's report opens a panel with what the report found, the report before, **Read the full report** and **Ask {{ brand }} about it**.
- With more than six numbers, a search icon sits next to **Follow number sets**: select it, or tab to it, and type to narrow your numbers. Esc clears the search, and a second Esc closes the field.
- **Ask why it changed** and **Unpin from Home** sit in the number's **⋯** menu. For a number {{ brand }} checks it reads **Unpin and stop checking**, the same as in the number's panel; when the number is checked only because you follow its check, it stays **Unpin from Home** and the confirmation says you still follow that check. If two or more numbers fail to load at once, one line with **Retry** replaces the cards. Removing a number {{ brand }} checks asks you first, because it also stops the checks. On a phone, numbers show two across.
- If you can no longer read the artifact, or the query was removed, the tile says so in plain words instead of a number. A number waiting for an admin to approve its live data says that too.
- Numbers from a check you follow show on Home as the same cards as pinned numbers, with the check's name at the bottom of the card when another card has the same name. Their **⋯** menu has **Stop following this check** when you follow the whole check, or **Stop following this number** when you follow only that number, instead of **Unpin from Home**. When the last check of one of these numbers failed, its card offers **Check again** if you can run the check. When a number's data or access changed after its last check, the card says **Out of date**. If nothing you could see has been taken away, it keeps showing the last value, faded, with when its data was updated, until {{ brand }} checks again, and its panel says when the next check runs. Otherwise the card says when the next check runs.
- A pinned number that fails offers **Retry**. One that fails because your account, or the account that fetches its data, isn't connected to the source offers the same way out as the list above instead: **Connect your account**, **Change its service account**, or its owner's name.
- Drag tiles to reorder them, and remove one from its menu (with **Undo**).

Home sections load independently. Your meetings, tasks and updates can appear while a slower number is still being worked out. Each number keeps its own loading or retry state; it does not hold back the rest of Home.

## Metrics

When monitored indicators are enabled, your existing and new pins automatically
start personal monitoring; removing a pin stops it. Each pinned number shows one
line under its value: what the latest check found, **Needs attention** when it
found something, or **Not checked yet** before the first check. Select the line to
read what {{ brand }} found, mark it as seen or get reminded tomorrow, and see the number as it was at that check. You can follow shared sets or
personal indicators, read findings and acknowledge or snooze them for yourself.
See [Monitored indicators](/documentation/monitoring) for setup and the
difference between number verification and business judgment.

Unless your admin has turned metrics on Home off, **Add a number** also has a **Metrics** group: the metrics your organization has defined, such as revenue or active customers, limited to those whose data you can read. Pick one and it shows on Home as a live number, computed from the metric's own definition with your access, so it never shows rows you couldn't query yourself.

- A metric that gives one number per period (per month, for example) shows the latest period, the change against the period before, and a small trend line.
- A metric that can't be a number on Home, such as one broken down by plan, one that takes too long or one that reads data you can't query, moves out of the group into one line under it, "N metrics can't be numbers on Home". Open that line to see each one with a short reason. It comes back as a card once the metric works again.
- A metric's value is worked out again each time Home loads it. If the metric is deleted, metrics on Home are turned off, or you lose access to its data, the tile says so instead of a number.

## Usage numbers

**Add a number** also has a **Usage** group: counts {{ brand }} already keeps about how it is used, with no artifact behind them. Each one counts the last 30 days and shows the change against the 30 days before.

- **Your questions** and **Your finished agent runs** count only you, and the tile says *Just you*.
- People who can see the usage figures on the admin pages also get **All questions**, **All finished agent runs** and **Active people**, which count everyone and say *Everyone on this instance* on the tile. Active people shows no change, because one person active in both periods can't be split between them.
- They are counted facts only. For a figure built on assumptions, such as time saved, choose **Ask {{ brand }} to track a number…** and {{ brand }} builds an artifact whose assumptions you can see.
- A usage tile refreshes, reorders and is removed like any other. If you stop being able to see an instance-wide one, the tile says so instead of a number.

## Pinning a number from a chat answer

When a chat answer comes from a query that returned exactly one number, **Pin to Home** appears among the answer's actions. One click makes a private artifact for that query, owned by you and visible to nobody else, and pins it to your Home. The value shows at once.

The query runs with your own data access. As long as the artifact stays private to you and has no code of its own, it needs no extra approval. If you share it, publish it or add HTML or scripts to it, it follows the usual rules for live data and its value may wait for an admin's approval, for you too.

Pinning the same query again reuses the same artifact and tile. Removing the tile moves an unshared pinned artifact to the bin.
