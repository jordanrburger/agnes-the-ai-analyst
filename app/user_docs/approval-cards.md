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
- "Run a command in your workspace: “List the files in the reports folder”"
- "Create an agent named “Pipeline Watch”"

Every tool gets a sentence, including tools from services your organization connected. A tool
without its own wording is described by its name and its main details. Long values are cut
short on the card, line breaks in a command show as ↵, and arguments named like passwords,
tokens or keys are not quoted in the sentence.

The call the agent wants to make is folded under **Details** on the card. Credential headers are
hidden there; other values are shown as the agent sent them, and a very long call is shortened.

Choose **Allow** to let the agent go ahead, or **Deny** to stop it. Nothing happens until you
answer.
