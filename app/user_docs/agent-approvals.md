---
title: How much agents may do without asking
summary: Choose whether your agents ask before every action, only for critical ones, or never.
section: Building with {{ brand }}
order: 12
requires: approval_levels
---

Before an agent changes something, sends a message or runs a command, it normally asks for
your OK with an approval card. You choose how often that happens.

Open **Settings → Access** and find **Agent approvals**. There are three choices:

- **Always ask.** Every action shows an approval card. This is the default. Where your admin
  turned it on, a card that waits only because you never chose a level says that **Always ask**
  is the default.
- **Everything except critical.** When you ask for something in a chat,
  the agent does it without a card. What an agent does on its own, in a scheduled run, from a
  trigger or for another agent still asks or waits for you.
- **Everything.** No cards, including for runs nobody is
  watching. Saving a schedule that needs tools approved for its unattended runs, or a data app
  write permission the agent does not hold yet, still waits for the button on its card.

Your admin sets the highest of these that people may choose on your instance. By default it is
**Everything except critical**, so **Everything** is offered only where the admin allows it. Settings
shows only the choices your admin allows. If you chose a level that is now above the limit, the limit
applies instead, and your choice comes back if the admin raises the limit again.

Some actions always ask, whatever you choose:

- deleting an agent,
- sharing something with everyone, or making it public,
- removing the password from a public link,
- sending or scheduling a Slack message through a Slack connection,
- sending, forwarding or replying to an email, or creating a filter (a filter can forward mail on
  its own), through a Gmail connection,
- plans the agent wants you to approve before it starts.

Only a person answers a card. An agent, or a script it runs, cannot answer its own cards: the card
waits for you.

{{ brand }} checks the first two on the server too. If an agent tries to share with everyone or make
something public from a script, without your OK on a card for that step, {{ brand }} refuses it and the
agent has to ask you. Your own sharing in the web app is not affected.

The server also checks Slack sends and scheduled messages. Each one needs your approval
in the active chat for the exact text and destination. A saved tool approval cannot
replace that decision. {{ brand }} sends using your own Slack connection. If the full text
and destination do not fit on the card, shorten the message and try again.

Spending more than an agent's wallet budget is refused by the wallet itself. Raise the budget
first if you want the purchase to go through.

## Change it from a chat

The chat box shows your current choice next to the model, for example **Always ask**. Pick another
level there. In a chat with {{ brand }} it changes your default; in a chat with one of your agents it
changes your choice for that agent only, and **Use my default** goes back to your default.

While you are on **Always ask**, an approval card in a chat also offers **Allow and switch to Everything
except critical**. It allows that action and switches you to **Everything except critical** in one click (for
that agent only, in a chat with an agent). Cards for the actions that always ask do not offer it.

The work you started continues as yours after you answer a card: once you are on **Everything except
critical**, the rest of that answer runs without further cards, except for the actions that always ask.

## A different choice for one agent

Open the agent, go to its **Unattended approvals** section, and pick **Your approvals for this
agent**. **Use my default** goes back to your choice in Settings.

Your choice applies only to you. On an agent someone shared with you, your own choice counts, not
the owner's.

## Pre-approved tools

The owner of an agent can pre-approve single tools in the same section. Those tools then run
without a card in the agent's unattended runs and in the owner's own chats with the agent. They
never apply to other people who use a shared agent.

A schedule you set up with the agent in chat pre-approves the tools its runs need when it is
saved, and its card lists them (see
[Creating agents from chat](/documentation/creating-agents-from-chat)).

## Only you can change it

Your choice can be changed only by you: signed in to {{ brand }}, or, where your admin allows it, with
your own full-surface personal token (below). An agent cannot raise it, and neither can Claude or
the token `agnes auth login` stores.

Where your admin turned it on, you can also see your choice from a terminal with
`agnes agent approval-level show` (`--agent <name>` for one agent), and change it with
`agnes agent approval-level set <level>`. From the terminal you can only lower it, with your own
full-surface personal token; raising it needs you signed in to {{ brand }}. The token `agnes auth login`
stores can only read it. Claude can tell you your choice, but not change it.
