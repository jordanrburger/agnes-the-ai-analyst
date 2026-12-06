---
title: Talking to an agent in one conversation
summary: With agent conversations on, you have one lasting conversation with each agent that keeps its full history, instead of a new chat every time.
section: Building with {{ brand }}
order: 12
requires: agent_conversations
---

## One conversation per agent

An agent is not a topic. Unless your administrator turned agent
conversations off, you have one **main conversation** with each agent you can run:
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

`agnes chat conversations` lists your main conversation with each agent, with
its open topics under it, and marks with a `*` what has something you have not
read. `agnes chat conversations <agent>` lists your conversation
with that one agent, marked `*`, with the id `agnes chat conversation-runs
--session` takes. `agnes chat conversation read <agent> --seq N` marks the conversation read
up to the agent's post number `N`; it never marks a topic. A program that shows
your conversation takes `N` from `agent_post_seq` in what it displayed, for
example in `agnes chat transcript <id> --json`, so nothing you have not seen is
marked read. Unless the simple agents list is turned off, `agnes chat conversation unread <agent>`
marks it unread again, as **Mark as unread** on the Agents page does. Add `--json` to any of these commands for the raw data.

Where your administrator has also turned on topics, you can keep several topics with an agent next to the main conversation, see [Topics with an agent](/documentation/agent-topics).

## Long conversations

A conversation can run for months. The sandbox the agent works in is renewed
between turns once it has run for its time limit or used its token allowance;
the next message simply continues on a fresh one, with the recent messages
restored. Your daily and monthly allowances are not reset by this, and the
agent's notes about you carry over. Very old details may not be remembered
exactly, so say again what matters.

The sandbox is also renewed when what the agent works with changes while its
conversation is open: a connection, a plugin or a memory domain attached or
removed in **Works with**, by `agnes agent update`, or from the chat. Your next
message in that conversation in the web starts on a fresh sandbox that has the
new set, for example the tools of a connection you just attached, with the
recent messages restored the same way.

## In the web

Your agents with a main conversation appear in the **Agents** section of the navigation, separate from your chats. Each agent has one row with its avatar, and the section lists only agents: team channels have their own **Channels** section below it. A bold name with a dot means the agent has written something you have not read yet; opening the row marks it read. On a narrow screen the same rows are at the top of the expanded navigation, and a dot on the menu control tells you something is unread while the navigation is closed. Main conversations are not listed among your chats. **View all** at the top of the section opens [Agents](/agents), which lists every agent you can use, including those you have not talked to yet; while you are on that page, it says how many there are.

You can reach a conversation from:

- the Agents section in the navigation;
- the **Chat** button on an agent in [Agents](/agents), which opens your main conversation with that agent;
- a link of the form `/chat?agent=<agent>`;
- **Artifact updates** on Settings › Notifications, or the command palette, when Artifact updates are on for you; both open its conversation. Its settings stay at [Artifact updates](/me/artifact-updates), which also has an **Open conversation** button; the conversation's menu item **Agent settings** opens the agent panel, where it is turned on, which links on to that page. When the agent panel is off, **Agent settings** opens that settings page directly.

When you open a long conversation you see its latest messages first; scroll up to load earlier ones.

## Artifact updates reach you here

If you use Artifact updates, what your agent has to tell you arrives as a
message in your main conversation with it, instead of as an entry in your
inbox. A message about a mention or a share, and the daily digest, are posted
there and read as they stand: the digest lists the artifacts it is about as
links, a share names who shared what with you, and a mention shows the start of
the comment with a link straight to it. These messages are checked against what
you can read when they are posted and stay in the conversation afterwards. Nothing is posted twice: for each
mention or share you get either your agent's message or the standard
notification, never both. Messages the agent marks important still reach you
on Slack or Telegram when you have linked them, and the link in that message
opens this conversation.

The next time you write to the agent, it is shown what it posted since your
last message, so you can answer a post without repeating it. When the agent
finishes a reply while you are not looking at the conversation, the
conversation counts as unread.

## Questions asked from an app

When you ask an app's agent a question in the app's Ask panel, that chat is
listed among the agent's earlier conversations, labelled "asked in" followed by
the app's name. You can open it to read it. The agent's menu (Share, Edit
agent, Duplicate, Delete) works from the moment the agent exists, before
anyone has chatted with it.
