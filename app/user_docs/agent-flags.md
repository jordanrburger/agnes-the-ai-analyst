---
title: Findings and actions an agent flags for you
summary: An agent can put a finding or an action in front of you, in your Inbox and under Needs you on Home, with the company, document and report it concerns. It closes when the problem is gone, or when you dismiss it with a reason.
section: Building with {{ brand }}
order: 16
requires: agent_flags
---

## What a flag is

An agent that checks your data can **flag** what it finds for the person who has to act on it. A flag is one of two kinds:

- a **finding**: something wrong the agent found, for example "A payment of 1.2M CZK to supplier X looks like a duplicate of invoice Y. I propose to hold it.";
- an **action**: something a person should do.

A flag names what it is about when the agent knows it: the company, the accounting documents, their amounts (incoming and outgoing kept apart, never added up), the check that found it (such as Bank), the report and line, and the month. It can say it **blocks the close**: the month can't be closed while it is open. It names the one thing to do, such as **Open entries** or **Review the correction**, and links to the run of the agent that raised it, so you can see how it got there.

## Where you see it

An open flag is an item in your [Inbox](/documentation/notifications) under **Needs you**, so it also counts in Needs you on Home. On Home the row says which agent found it and when, marks a flag that blocks the close, shows the first document (with "+1" for each more), the check and the amounts, and its button takes you where the flag's action says (the row itself opens the details). When agents flag companies for the same report and month in the same app, each without a statement line, as a close agent does with one flag per company, Home shows them as one card, even when only one company is flagged, with the report and month, how many companies block the close and how many are left to decide, and a link to the report. A company two agents flagged counts once. A flag that blocks the close is tagged in red, and one that waits on your decision (an action about a whole report for one company, such as findings to accept with a reason) in amber; you make that decision where its button takes you, so it can't be dismissed here. Each flag shows the avatar of the agent that raised it. When the app reports who owns a company's part of the report, a blocked row names the owner and offers Chase, a message to them about the flag that you review in chat before it goes out. When a flag's button opens an app page, a slim bar above the app repeats the flag, the agent's reason and Ask about this, until you close it. Open it to see what the agent thinks, every document and amount, the report and line, the action and a link to the agent's run. In your Inbox, open flags sit together under **From your agents**; a flag that blocks the close goes to the very top, there and on Home. A flag stays until the agent sees the problem is gone and resolves it; the item then says what changed and leaves Needs you. If the same problem comes back, the agent reopens the same flag instead of making a new one.

Inside an app, a page that agents flagged something on shows **N flags on this page** in its header. Open it to see each flag with its company and line, blockers first; **Show** switches the app to that company, and **Ask about this** starts the question right there.

When a flag points into an app, **Ask about this** opens that page of the app with a question about the flag waiting in the app's Ask chat, so you can ask while the numbers are in front of you. Press Enter to send it, or change it first. From there you can continue in the agent's own conversation if you want.

## Dismissing a flag

When a flag can be set aside, open it and choose **Dismiss…**, then pick why: fixed at the source, not a problem, expected and already explained, or your own words. It leaves Needs you for everyone it reached, and the agent sees your reason. It stays dismissed while the agent keeps finding exactly the same thing; if what the agent reports changes, for example the amount, it comes back marked **Back again** with your earlier reason. Changed your mind? **Undo** right after, or `agnes agent flag undo-dismiss <flag-id>`.

A flag that **blocks the close** can't be dismissed: what blocks has to be fixed, and the flag clears when it is.

You can also list your flags, for example all open ones about one report:

```
agnes agent flag list --report balance_sheet
agnes agent flag show <flag-id>
agnes agent flag dismiss <flag-id> --reason "Not a problem"
```

## Who an agent can flag

An agent flags its owner unless it names someone else. It can name only a person in a group the agent is shared with, or such a group, in which case every person in the group gets the item. It cannot flag anyone else, so sharing an agent with a group is what lets it reach that group.

## For people building agents

In its instructions, tell the agent to flag each problem it finds with `flag_raise`, with its own stable key for it (for example the bank item or document id), the documents and their signed amounts, the report's name as people read it, the check, the month and the company (`entity`, `entity_label`), `blocks_close` when the month can't close with it open, and the action a person should take, a verb first (for a finding about one figure, a link with the statement `line` and `month=YYYY-MM` lets an app that supports it scroll to that figure), and on its next run to list its open flags with `flags_list` and resolve with `flag_resolve` those whose problem is gone. Raising the same key again on every run is safe: it changes nothing when nothing changed, and a flag a person dismissed stays dismissed (`kept_dismissed`, with their reason) until what you report changes.

Flags exist only where your administrator turned on **Agent flags**.
