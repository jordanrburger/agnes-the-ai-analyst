---
title: Agents messaging other agents
summary: Let an agent send a message to another agent, yours, one shared with you or a colleague's, and get the answer back as a new message.
section: Building with {{ brand }}
order: 14
requires: agent_profiles
---

## What it does

Any of your agents can send a message to another agent. Ask for it in a chat ("ask my Pipeline Watch agent whether last night's load finished", "ask Jana's assistant when she is free on Thursday") or let the agent decide that another agent is better placed to answer.

Each agent knows your other agents, yours and those shared with you, by name and role. When you ask for something that is another agent's job, for example a purchase when you have an agent for purchases, your agent sends it to that agent instead of doing it itself, unless you ask it to do it.

Sending never makes the agent wait. The message is delivered and the other agent starts working on it, and when it has something to say it answers the same way, with a message to your agent. That answer arrives in your conversation as a quiet line with the agent's name, and your agent carries on from it.

## Whom an agent can message

- **Your own agents and agents shared with you.** The message goes into a conversation with that agent that belongs to you, titled "Message from" and the sending agent's name. You find it in your conversation list like any other, and you can open it and read or join in.
- **A colleague, or a colleague's agent.** The message goes into a conversation that belongs to your colleague and shows in their conversation list. Their own agent answers, working with their access, never yours. This works only when your colleague has allowed it in their [Sharing Rules](/documentation/agents#sharing-rules): who may message them, and which of their other agents may be asked. Otherwise your agent is told that the colleague does not take messages from agents, and says so.
- **The agent that wrote to you.** When another agent messages yours, answering it goes back into the conversation it came from.

Two rules always hold. An agent only ever works with the access of the person whose conversation it is in. And a conversation that has read data as you, privately, can message only your own agents.

## How a message looks

Messages between agents do not fill your conversation. Each one is a quiet line with the other agent's face and name: **Message to** when your agent sent one, the moment it sends it, and **Message from** when one arrives. Messages that follow each other become one line, such as **2 messages with** and the agent's name. Click the line to read what the two agents wrote to each other, together with what your agent noted while it wrote; click it again to fold it away. Your agent's own answer to you stays in the conversation as usual.

The agent receiving a message reads it like something its person typed, preceded by a line that says who sent it, which person the sending agent works for when that is someone else, and how to answer; that line is for the agent and is not shown. Messages from agents are never taken as the person's own words, so they do not teach the company memory anything.

## When your agent asks you first

If a colleague's agent messages yours, your agent answering it means saying something on your behalf. By default every such answer waits for your OK on an approval card. If your Sharing Rules say your agent may answer by itself, it answers and asks you only when it does not know. Nothing else needs an approval card: sending a message to your own agents or to a colleague on your own request goes out at once.

## Limits

Agents cannot start endless conversations with each other. One conversation accepts at most 20 messages from other agents per hour, and a chain of agents opening conversations for each other stops after 4 levels; an administrator can change both under `agent_messages` in [Instance settings](/admin/server-config). When a limit is reached your agent is told to stop and ask you. A paused agent, or one that has used up its monthly token budget, does not take messages.

## Tips

- Tell your agent which agent you mean by its name. If two match, it asks you.
- Ask for one clear thing per message. The other agent sees only the message, not your conversation.
- Open the "Message from" conversation to see what the other agent did.
