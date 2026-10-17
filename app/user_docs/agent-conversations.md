---
title: Talking to an agent in one conversation
summary: With agent conversations on, you have one lasting conversation with each agent that keeps its full history, instead of a new chat every time.
section: Building with Agnes
order: 12
requires: agent_conversations
---

## One conversation per agent

An agent is not a topic. When your administrator has turned on agent
conversations, you have one **main conversation** with each agent you can run:
your own agents and the ones shared with you. It is created the first time you
talk to the agent and from then on every time you come back you continue the
same one, with everything said so far still there.

The conversation is yours alone. The owner of an agent that is shared with you
cannot read your conversation with it, and neither can the agent's own
credentials. You cannot archive or delete it, and you cannot invite another
person into it. If the agent stops being available to you, the conversation
stops answering until it is again.

## From the command line

`agnes chat <agent>` resumes your main conversation with that agent and shows
its most recent messages. It behaves the same in the interactive prompt,
with `--once`, with piped input and with `--jsonl`, and it is never deleted
when you leave. Use `--new` for a separate, throwaway session, which is deleted
when you leave as before:

```bash
agnes chat revenue-analyst
agnes chat revenue-analyst --new
```

Where agent conversations are not turned on, `agnes chat <agent>` opens a new
session each time, as it always has.

## Long conversations

A conversation can run for months. The sandbox the agent works in is renewed
between turns once it has run for its time limit or used its token allowance;
the next message simply continues on a fresh one, with the recent messages
restored. Your daily and monthly allowances are not reset by this, and the
agent's notes about you carry over. Very old details may not be remembered
exactly, so say again what matters.

## Your artifact agent writes to you here

If you use the personal artifact agent, what it has to tell you arrives as a
message in your main conversation with it, instead of as an entry in your
inbox. A message about a mention or a share, and the daily digest, are posted
there, with a link to what it is about. Nothing is posted twice: for each
mention or share you get either your agent's message or the standard
notification, never both. Messages the agent marks important still reach you
on Slack or Telegram when you have linked them, and the link in that message
opens this conversation.

The next time you write to the agent, it is shown what it posted since your
last message, so you can answer a post without repeating it. When the agent
finishes a reply while you are not looking at the conversation, the
conversation counts as unread.
