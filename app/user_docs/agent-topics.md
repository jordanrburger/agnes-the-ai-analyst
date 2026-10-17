---
title: Topics with an agent
summary: Keep several topics with one agent, each with its own history, and let the agent post a result into the right one.
section: Building with Agnes
order: 13
requires: agent_topics
---

## What a topic is

Next to your main conversation with an agent you can keep **topics**: a client, a project, a recurring question. Each topic has its own title, its own history and its own unread mark, and the agent keeps the topics apart. A topic is private to you in the same way the main conversation is: the agent's owner cannot read it.

You open a topic yourself, or the agent opens one when you ask it to or when it meets a new matter while it works on its own, for example in a schedule. You can have a limited number of open topics with one agent; your administrator sets it, 20 by default. When you reach it, close a resolved topic to free a place.

## Closing and reopening

When a matter is resolved, close its topic. A closed topic leaves your list and the agent never posts into it, but its history is kept and you can find it again and reopen it. A topic cannot be closed while the agent is answering in it; try again when the answer is done. You cannot write to a closed topic until you reopen it, and reopening needs a free place under the limit.

## In the web

With topics switched on, open [Chat](/chat) and find the **Agents** section of the navigation. Each agent has an arrow; open it to see that agent's open topics under it. A topic you have not read is bold with a dot, and the agent shows a dot too when any of its topics, or the main conversation, has something new. Which agents are open is forgotten when you reload the page.

To start a topic, use the plus button next to the agent, type a title and press Enter. If you are at the limit, you are told to close one first. Selecting a topic opens it in [Chat](/chat) and marks it read.

In a topic, the title is shown as the conversation heading. Its more-actions menu offers **Rename topic** and **Close topic**; closing is refused while the agent is still answering, so try again when the answer is done. A closed topic shows **This topic is closed** with **Reopen**, and you cannot write until you reopen it. If a closed topic is the one you wrote in from another tab, the same notice appears.

Under each agent, **Closed topics** lists the closed ones; select **Reopen** beside a topic to bring it back, or its title to read it. A long list loads more on request with **Load more**.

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

`agnes chat topics` marks topics with something you have not read with a `*`.

## The agent writes to you

An agent can post a message to you without you typing to it: when a schedule it runs finishes, when a trigger fires, or when you ask it in a chat to put something into another topic. The message goes to your main conversation or to the topic it names, and a new matter can get a new topic of its own. It never goes into a closed topic, and never into the conversation the agent is answering, where its reply already is. Posting is limited per run, so one run cannot flood you.

The next time you write in that conversation or topic, the agent is shown what it posted since your last message, up to the ten most recent and with long posts shortened, so you can answer a post without repeating it. Say again anything that matters if you suspect it was cut.
