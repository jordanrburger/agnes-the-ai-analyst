---
title: Approval cards
summary: When an agent asks for your OK, the card says in one plain sentence what will happen.
section: Getting started
order: 31
---

When an action needs your OK, the agent shows an approval card in the chat. Not every action
needs one: some, such as creating an agent you asked for, run at once. The card starts with
one plain sentence that says what will happen, for example:

- "Send a Slack message to #sales: “Q3 numbers are in…”"
- "Delete the folder /data/scratch and everything in it"
- "List the files in the reports folder" (for a command, the agent's own description of it)
- "Create the agent “Pipeline Watch”"

A tool from a service your organization connected runs without a card when your admin has marked
it read-only and turned on **Read-only connected tools run without asking**. That also holds when
nobody is watching, such as a scheduled run. A call that would share with everyone or publicly
still asks.

Every tool gets a sentence, including tools from services your organization connected. Each of
the agent's own tools has a sentence written for it, such as "Read your conversation with “Sales
bot”": an agent is named by its name when you can use it, and an internal id is never shown in
the sentence. A tool from a connected service is described by what it does and to what, for
example "Run the job “Nightly load” in Keboola", with its other main details in a note below. For a command, the
card shows the agent's description of it; without one, a plain summary of a simple command, or
"Run a shell script in your workspace" for anything more complex. Long values are cut short on
the card, and arguments named like passwords, tokens or keys are not quoted.

The exact command or call the agent wants to make is folded under **Details** on the card. A long or multi-line text in a call, such as a report body, shows under **Show details** as readable formatted text with its own label, and **Show the exact call** beside it shows the call exactly as sent. Credential headers are
hidden there; other values are shown as the agent sent them, and a very long call is shortened.
A command is shown on the card itself, without opening anything, when it deletes something, when
it holds more than one command, or when the card's title is the agent's own description of it:
read the command, not only the title, before you allow it.

Choose **Allow** to let the agent go ahead, or **Deny** to stop it. Nothing happens until you
answer. Where your admin lets people choose how much agents may do without asking, a card can also
offer **Allow and switch to Everything except critical**; see [How much agents may do without asking](/documentation/agent-approvals).

A command or call longer than 2,000 characters does not fit on the card. The card then shows only
its beginning, on the card itself, with a warning that says so. Such a command is never titled
with the agent's own description of it: the card reads "Run a shell script in your workspace", or
"Delete files?" when the part shown deletes something, and it does not offer to allow the command
for the rest of the chat. Allowing it runs all of it, including the part you cannot see. When you
cannot tell what the rest does, choose **Deny** and ask the agent to do the work in shorter
steps.

## When your chat wants to change something as an admin

If you are an admin and your conversation has admin tools on, its admin tools that only read (lists, the access picture, settings) run without a card. If your instance lets your chat make admin changes, a change that needs your OK shows a different card. It says what will happen, the category, and why it asks, and it has two buttons: **Run it** and **Don't run**. A card for an admin change expires after five minutes. Details are in [Admin guide: people, groups and access](/documentation/admin-access#what-your-chat-may-do-with-your-admin-rights).
