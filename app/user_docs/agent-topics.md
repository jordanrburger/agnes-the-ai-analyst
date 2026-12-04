---
title: Topics with an agent
summary: Keep several topics with one agent, each with its own history, and let the agent post a result into the right one.
section: Building with {{ brand }}
order: 13
requires: agent_topics
---

## What a topic is

Next to your main conversation with an agent you can keep **topics**: a client, a project, a recurring question. Each topic has its own title, its own history and its own unread mark, and the agent keeps the topics apart. A title is plain text of up to 120 characters: line breaks, control characters and invisible formatting marks such as right-to-left overrides are refused, emoji are fine. A topic is private to you in the same way the main conversation is: the agent's owner cannot read it.

You open a topic yourself, or the agent opens one when you ask it to or when it meets a new matter while it works on its own, for example in a schedule. You can have a limited number of open topics with one agent; your administrator sets it, 20 by default. When you reach it, mark a resolved topic done to free a place.

A topic uses [automatic model choice](/documentation/chats#automatic-model-choice)
unless its agent has an explicitly chosen model, which takes precedence, or
your administrator set one model for all conversations to a model from a named
provider, in which case the topic uses that model. The topic keeps its history across reconnects and runtime changes.

Where enabled, a topic can keep
[background work](/documentation/background-runs) running while you continue
talking. The result returns to the originating topic, and its run details
keep the delivery state of task changes.

## Marking done and reopening

When a matter is resolved, mark its topic done. A done topic leaves your list and the agent never posts into it, but its history is kept and you can find it again and reopen it. A topic cannot be marked done while the agent is answering in it; try again when the answer is done. You cannot write to a done topic until you reopen it, and reopening needs a free place under the limit.

## In the web

Topics stay out of the way until you start one. On [Agents](/agents), the conversation's **⋯** menu, and the same **⋯** on the agent's row in the list, start with **New topic**. It opens the topic at once: there is no title to type. The topic is called *New topic* until its first answer, then it is named from what you asked, the same way chats are named. **Rename topic…** in the topic's **⋯** changes the name, and a name you give is never replaced. If you are at the limit, you are told to mark one done first.

Your open topics with an agent show indented under it in the Agents list while that agent is open (an agent with open topics has an arrow beside its row that shows or hides them, for any agent in the list, and the list remembers your choice), and in the conversation history menu (the clock button in the conversation's header), with your done topics after them. The **Display** button (the sliders beside **+** above the list) chooses what the list shows: **Topics** under the agent (on by default), **Done topics** (off by default), each agent's **Last message**, and whether agents are ordered by **Recent activity** or by **Name**; **Reset to default** brings back the usual view. Selecting a topic opens it next to the agent's panel and marks it read. A topic you have not read is bold with a dot. Inside a topic, the conversation's **⋯** menu has **Back to main conversation**, and the conversation history menu lists the main conversation under that name.

In a topic, the **⋯** menu offers **New topic**, **Rename topic…**, **Mark done** and **Delete topic…**; marking done is refused while the agent is still answering, so try again when the answer is done. A done topic shows **This topic is done** with **Reopen**, and you cannot write until you reopen it. If a done topic is the one you wrote in from another tab, the same notice appears.

Where the navigation has an **Agents** section, your topics with each agent also sit indented under its row there. Use the arrow on the row to show or hide them, and the **Done topics** link at the end to reopen or read the done ones.

## Continuing from an answer

To follow a side question without derailing the conversation, choose **Continue from here (new topic)** under a finished answer (among the answer's buttons, or in its **⋯** menu in the new look). A new topic opens with the conversation up to and including that answer, followed by a line **Continued from …** with **View** to go back. The agent knows that context from its first reply. The original conversation does not change. It works from your main conversation and from any topic, also a done one, as long as the answer has finished. A conversation held back as sensitive cannot be continued this way.

The copied messages cost nothing: they carry no tokens or spend, and they are not read again by the analysis that learns from your corrections.

## Deleting a topic

**Delete topic…** in a topic's **⋯** asks first, then deletes the topic and its messages for good. To keep the history, mark the topic done instead. A topic that an agent task delivers its results into cannot be deleted; mark it done.

## From the command line

```bash
agnes chat topic new revenue-analyst
agnes chat topic new revenue-analyst "Q3 close"
agnes chat transcript <session id> --turns
agnes chat topic continue <session id> --through-turn <turn id>
agnes chat topic delete <topic id>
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

This needs Slack to be set up on your instance and your Slack account linked to {{ brand }} (send `/agnes link` in Slack). If it is not, or Slack refuses the message, the conversation gets a short note from {{ brand }} saying so, and the message stays here in {{ brand }} either way. {{ brand }} tries a failed send once more before it adds the note. In the rare case that Slack's answer is lost on the way, you may get the direct message twice, or a note that it may not have arrived.
