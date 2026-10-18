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

`agnes chat conversations` lists your main conversation with each agent, with
its open topics under it, and marks with a `*` what has something you have not
read. `agnes chat conversation read <agent> --seq N` marks the conversation read
up to the agent's post number `N`; it never marks a topic. A program that shows
your conversation takes `N` from `agent_post_seq` in what it displayed, for
example in `agnes chat transcript <id> --json`, so nothing you have not seen is
marked read. Add `--json` to either command for the raw data.

Where your administrator has also turned on topics, you can keep several topics with an agent next to the main conversation, see [Topics with an agent](/documentation/agent-topics).

## Long conversations

A conversation can run for months. The sandbox the agent works in is renewed
between turns once it has run for its time limit or used its token allowance;
the next message simply continues on a fresh one, with the recent messages
restored. Your daily and monthly allowances are not reset by this, and the
agent's notes about you carry over. Very old details may not be remembered
exactly, so say again what matters.

## In the web

Your agents with a main conversation appear in the **Agents** section of the navigation, separate from your chats. Each agent has one row with its initials, and the section lists only agents: team channels have their own **Channels** section below it. A bold name with a dot means the agent has written something you have not read yet; opening the row marks it read. On a narrow screen the same rows are at the top of the expanded navigation, and a dot on the menu control tells you something is unread while the navigation is closed. Main conversations are not listed among your chats.

You can reach a conversation from:

- the Agents section in the navigation;
- the **Chat** button on an agent in [Agents](/agents), which opens your main conversation with that agent;
- a link of the form `/chat?agent=<agent>`;
- your artifact agent entry in the account menu, when you have one, which opens its conversation. Its settings stay at [Your artifact agent](/me/personal-agent), which also has an **Open conversation** button; the conversation's menu item **Agent settings** opens the agent panel, which links on to that page.

Open the conversation's menu in the header and choose **Open as a separate chat** to start a fresh chat with the same agent that is listed among your chats. When you open a long conversation you see its latest messages first; scroll up to load earlier ones.

## The agent panel

Choose the **Agent panel** icon next to the agent's name in the conversation header (the name itself works too), or the conversation menu item **Agent panel**, to open the agent panel beside the conversation. You can also open it without a conversation, from the menu of an agent's card in [Agents](/agents). Its **About** tab shows what the agent does, who owns it and what it can reach. What you see depends on your relation to the agent:

- If it is your agent, the panel header has a **Settings** button that opens the agent builder, and the **About** tab names the team channels you belong to with it; any other channels are only counted. For your artifact agent the button reads **Agent settings** and opens its settings page. Nobody an agent is shared with sees the button.
- If it is your agent, a **Schedules** tab lists the agent's schedules with their cadence and next run. Each schedule shows its last run with its outcome and a **View result** link to the conversation the run produced. Switch a schedule on or off and choose **Run now** there: the row then shows the run as queued, running and finished, and its result is in the run's own conversation, not in your main chat; adding or editing a schedule stays in the agent builder and `agnes agent schedule`. Nobody an agent is shared with sees its schedules.
- Where standing instructions are turned on, an **Instructions** tab holds your own instructions for this agent: add, edit and remove them, undo a change, and, for the agent's owner, share one with everyone who uses the agent or stop sharing it. A shared instruction shows when its shared wording is older than yours. They are not used in team channels.
- If the agent was shared with you, you see its details and what it can reach, and nothing of the owner's schedules, notes or other people's activity.
- If you only know the agent from a team channel, there is no panel: being in the channel does not give you the agent itself.
- An admin sees what admins can already inspect, and nothing more.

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
