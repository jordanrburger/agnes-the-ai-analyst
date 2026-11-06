---
title: Approval cards
summary: When an agent asks for your OK, the card says in one plain sentence what will happen.
section: Getting started
order: 31
requires: plain_approval_cards
---

Before an agent does something that changes data, sends a message or runs a command, it asks
for your OK with an approval card in the chat. The card starts with one plain sentence that
says what will happen, for example:

- "Send a Slack message to #sales: “Q3 numbers are in…”"
- "Run a command in your workspace: “List the files in the reports folder”"
- "Create an agent named “Pipeline Watch”"

Every tool gets a sentence, including tools from services your organization connected. A tool
without its own wording is described by its name and its main details. Long values are cut
short on the card, and passwords, tokens and other secrets are never quoted.

The exact call the agent wants to make is folded under **Details** on the card. Open it when
you want to see every value before you allow it.

Choose **Allow** to let the agent go ahead, or **Deny** to stop it. Nothing happens until you
answer.
