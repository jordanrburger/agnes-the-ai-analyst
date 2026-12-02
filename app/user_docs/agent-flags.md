---
title: Findings and actions an agent flags for you
summary: An agent can put a finding or an action in front of you, in your Inbox and under Needs you on Home, with the document and the report it concerns, and close it when the problem is gone.
section: Building with Agnes
order: 16
requires: agent_flags
---

## What a flag is

An agent that checks your data can **flag** what it finds for the person who has to act on it. A flag is one of two kinds:

- a **finding**: something wrong the agent found, for example "A payment of 1.2M CZK to supplier X looks like a duplicate of invoice Y. I propose to hold it.";
- an **action**: something a person should do.

A flag names what it is about when the agent knows it: the accounting documents, their amounts (incoming and outgoing kept apart, never added up), the check that found it (such as Bank), the report and line, and the month. It can say it **blocks the close**: the month can't be closed while it is open. It names the one thing to do, such as **Open entries** or **Review the correction**, and links to the run of the agent that raised it, so you can see how it got there.

## Where you see it

An open flag is an item in your [Inbox](/documentation/notifications) under **Needs you**, so it also counts in Needs you on Home. On Home the row says which agent found it and when, marks a flag that blocks the close, shows the first document (with "+1" for each more), the check and the amounts, and its button is the flag's own action. Open it to see what the agent thinks, every document and amount, the report and line, the action and a link to the agent's run. It stays there until the agent sees the problem is gone and resolves it; the item then says what changed and leaves Needs you. If the same problem comes back, the agent reopens the same flag instead of making a new one.

You can also list your flags, for example all open ones about one report:

```
agnes agent flag list --report balance_sheet
agnes agent flag show <flag-id>
```

## Who an agent can flag

An agent flags its owner unless it names someone else. It can name only a person in a group the agent is shared with, or such a group, in which case every person in the group gets the item. It cannot flag anyone else, so sharing an agent with a group is what lets it reach that group.

## For people building agents

In its instructions, tell the agent to flag each problem it finds with `flag_raise`, with its own stable key for it (for example the bank item or document id), the documents and their signed amounts, the report's name as people read it, the check and the month, `blocks_close` when the month can't close with it open, and the action a person should take, a verb first, and on its next run to list its open flags with `flags_list` and resolve with `flag_resolve` those whose problem is gone. Raising the same key again on every run is safe: it changes nothing when nothing changed.

Flags exist only where your administrator turned on **Agent flags**.
