---
title: Topics with an agent
summary: Keep several topics with one agent, each with its own history, and let the agent post a result into the right one.
section: Building with Agnes
order: 13
requires: agent_topics
---

## What a topic is

Next to your main conversation with an agent you can keep **topics**: a client, a project, a recurring question. Each topic has its own title, its own history and its own unread mark, and the agent keeps the topics apart. A title is plain text of up to 120 characters: line breaks, control characters and invisible formatting marks such as right-to-left overrides are refused, emoji are fine. A topic is private to you in the same way the main conversation is: the agent's owner cannot read it.

You open a topic yourself, or the agent opens one when you ask it to or when it meets a new matter while it works on its own, for example in a schedule. You can have a limited number of open topics with one agent; your administrator sets it, 20 by default. When you reach it, mark a resolved topic done to free a place.

If your administrator enables lightweight conversations, a new private web
topic with an agent you own can use the smaller model for its conversation.
An explicitly chosen agent model takes precedence. The topic keeps its history
across reconnects and runtime changes; see [Automatic model choice](/documentation/chats#automatic-model-choice)
for how this mode differs from switching tiers during an answer.

Where enabled, a topic can keep
[background work](/documentation/background-runs) running while you continue
talking. The result returns to the originating topic, and its run details
keep the delivery state of task changes.

## Marking done and reopening

When a matter is resolved, mark its topic done. A done topic leaves your list and the agent never posts into it, but its history is kept and you can find it again and reopen it. A topic cannot be marked done while the agent is answering in it; try again when the answer is done. You cannot write to a done topic until you reopen it, and reopening needs a free place under the limit.

## In the web

With topics switched on, the **Agents** section of the navigation lists each agent you talk to. The agent's row is your main conversation with it; your topics with that agent sit indented under it. While an agent's topics are folded away, its row shows how many open topics it has. Use the arrow on the row to show or hide them. A topic you have not read is bold with a dot, and the agent shows a dot too when any of its topics, or the main conversation, has something new. Which agents are open is forgotten when you reload the page.

To start a topic, use the **New topic** button on the agent's row, type a title and press Enter. You can also start one from the conversation itself: on [Agents](/agents), the menu under the agent's name lists your main conversation and each open topic, with **New topic…** at the end. If you are at the limit, you are told to mark one done first. Selecting a topic opens it on [Agents](/agents), next to the agent's panel, and marks it read.

In a topic, the same menu under the agent's name shows the topic's title and offers **Rename topic…** and **Mark topic done**; marking done is refused while the agent is still answering, so try again when the answer is done. A done topic shows **This topic is done** with **Reopen**, and you cannot write until you reopen it. If a done topic is the one you wrote in from another tab, the same notice appears.

At the end of the list, the **Done topics** link shows the done ones; select **Reopen** on a topic to bring it back, or its title to read it. A long list loads more on request with **Load more**.

## From the command line

```bash
agnes chat topic new revenue-analyst "Q3 close"
agnes chat topics revenue-analyst
agnes chat revenue-analyst --topic <topic id>
agnes chat topic rename <topic id> "Q3 close, final"
agnes chat topic close <topic id>
agnes chat topics revenue-analyst --closed
agnes chat topic reopen <topic id>
```

Where an agent was shared with you, use the slug `agnes chat conversations` shows for it. If you own an agent with the same slug, the slug means yours; pass the shared agent's id to use that one instead. A slug that two shared agents have asks you to pass the id.

`agnes chat topics` marks topics with something you have not read with a `*`.
`agnes chat topic read <topic id> --seq N` marks one topic read up to the
agent's post number `N`, and leaves your main conversation and other topics as
they are. `agnes chat conversations` shows every agent with its open topics in
one list.

## The agent writes to you

An agent can post a message to you without you typing to it: when a schedule it runs finishes, when a trigger fires, or when you ask it in a chat to put something into another topic. The message goes to your main conversation or to the topic it names, and a new matter can get a new topic of its own. It never goes into a done topic. A run answering directly in a conversation does not also post a second copy of that answer; separately accepted background work can return its result while you continue another answer. Posting is limited per run, so one run cannot flood you.

The next time you write in that conversation or topic, the agent is shown what it posted since your last message, up to the ten most recent and with long posts shortened, so you can answer a post without repeating it. Say again anything that matters if you suspect it was cut.

### Sources

When an agent reports something it found in your data, it can list where the facts came from. The message then ends with a **Sources** list, one reference or link per line, so you can check the result without asking the agent how it got there.

### A Slack message when the agent writes on its own

If your administrator has turned on autonomous agents, a message that an agent posts without you typing to it also reaches you in Slack, as a direct message from the Agnes bot. It shows only the title of the conversation and a link to open it; the message itself is never copied into Slack. You get one such message per run and conversation, however many posts the run makes there.

This needs Slack to be set up on your instance and your Slack account linked to Agnes (send `/agnes link` in Slack). If it is not, or Slack refuses the message, the conversation gets a short note from Agnes saying so, and the message stays here in Agnes either way. Agnes tries a failed send once more before it adds the note. In the rare case that Slack's answer is lost on the way, you may get the direct message twice, or a note that it may not have arrived.
