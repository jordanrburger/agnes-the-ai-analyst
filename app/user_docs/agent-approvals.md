---
title: How much agents may do without asking
summary: Choose whether your agents ask before every action, only for critical ones, or never.
section: Building with Agnes
order: 12
requires: approval_levels
---

Before an agent changes something, sends a message or runs a command, it normally asks for
your OK with an approval card. You choose how often that happens.

Open **Settings → Notifications** and find **Agent approvals**. There are three choices:

- **Never: always ask me first.** Every action shows an approval card. This is the default.
- **What I ask for in a chat, except critical actions.** When you ask for something in a chat,
  the agent does it without a card. What an agent does on its own, in a scheduled run, from a
  trigger or for another agent still asks or waits for you.
- **Everything, also on their own and in scheduled runs.** No cards, including for runs nobody is
  watching.

Some actions always ask, whatever you choose:

- deleting an agent,
- sharing something with everyone, or making it public,
- plans the agent wants you to approve before it starts.

Spending more than an agent's wallet budget is refused by the wallet itself. Raise the budget
first if you want the purchase to go through.

## A different choice for one agent

Open the agent, go to its **Unattended approvals** section, and pick **Your approvals for this
agent**. **Use my default** goes back to your choice in Settings.

Your choice applies only to you. On an agent someone shared with you, your own choice counts, not
the owner's.

## Pre-approved tools

The owner of an agent can pre-approve single tools in the same section. Those tools then run
without a card in the agent's unattended runs and in the owner's own chats with the agent. They
never apply to other people who use a shared agent.

## Only you can change it

Your choice can be changed only by you, signed in to Agnes. An agent, a token or the command line
cannot raise it.
