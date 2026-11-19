---
title: Approval cards
summary: When an agent asks for your OK, the card says in one plain sentence what will happen.
section: Getting started
order: 31
requires: plain_approval_cards
---

When an action needs your OK, the agent shows an approval card in the chat. Not every action
needs one: some, such as creating an agent you asked for, run at once. The card starts with
one plain sentence that says what will happen, for example:

- "Send a Slack message to #sales: “Q3 numbers are in…”"
- "Delete the folder /data/scratch and everything in it"
- "List the files in the reports folder" (for a command, the agent's own description of it)
- "Create the agent “Pipeline Watch”"

Every tool gets a sentence, including tools from services your organization connected. A tool
without its own wording is described by what it does and to what, for example "Run the job
“Nightly load” in Keboola", with its other main details in a note below. For a command, the
card shows the agent's description of it; without one, a plain summary of a simple command, or
"Run a shell script in your workspace" for anything more complex. Long values are cut short on
the card, and arguments named like passwords, tokens or keys are not quoted.

The exact command or call the agent wants to make is folded under **Details** on the card. Credential headers are
hidden there; other values are shown as the agent sent them, and a very long call is shortened.

Choose **Allow** to let the agent go ahead, or **Deny** to stop it. Nothing happens until you
answer.

## When your chat wants to change something as an admin

If you are an admin and your instance lets your chat make admin changes, a change that needs your OK shows a different card. It says what will happen, the category, and why it asks, and it has two buttons: **Run it** and **Don't run**. A card for an admin change expires after five minutes. Details are in [Admin guide: people, groups and access](/documentation/admin-access#what-your-chat-may-do-with-your-admin-rights).
