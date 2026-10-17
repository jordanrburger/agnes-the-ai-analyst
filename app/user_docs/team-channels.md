---
title: Team channels with a shared agent
summary: Talk with one agent together, in lasting threads, using only data every member may read.
section: Building with Agnes
order: 14
requires: chat_channels
---

## What a channel is

A **channel** is a conversation space that belongs to a team rather than to one person. It has members, one shared agent, a fixed set of data and several lasting **threads**, one for each matter: "Q4 pricing", "Weekly numbers". Every member reads every thread and people talk to each other freely in it. The agent answers only when someone **@mentions** it, and only a member who may already run that agent privately can do that. The others still take part in the conversation, and the agent reads what they wrote.

Private conversations are never merged into a channel, and sharing an agent keeps meaning "you may run it privately".

## The data a channel uses

When you create a channel you declare its **scope**: the data packages, tables and collections the agent may use. Agnes expands them once into the concrete tables and collections they hold, and the scope never changes afterwards; a table added to a package later is not in the channel. Only data you can read yourself, and the agent can read, may be declared, and data with a row-level policy or per-document access cannot, because it looks different to each person.

A person can be added only if they can already read all of it. If a member later loses part of it, that member can no longer read the channel and the agent stops answering for everyone until an owner or manager fixes it, by removing the member or by getting the access back. If a row-level policy or per-document access is added to a table in the scope, the channel is **sealed**: its history is hidden from every member until that rule is lifted or the channel is archived. Owners and managers see who lost what; other members see only that the agent is paused.

The agent never uses memory, personal notes, standing instructions, connections or credentials of any person in a channel, and it cannot change anything in Agnes from there. When a question needs data that differs per person, ask the agent in a conversation of your own.

## Who can do what

| | |
|---|---|
| Create a channel | Anyone with chat access who can run the agent, once the agent's owner has allowed it in channels |
| Rename, add or remove members, archive | Owners and managers |
| Change a role | Owners |
| Open a thread, post, close or reopen a thread | Any member |
| @mention the agent | Members who may run the agent |
| Erase the channel | Owners and admins |

An administrator can list, archive and erase channels but is not a member and cannot read what is said in them.

The agent's owner decides whether the agent may take part at all: allowing it permits use in a shared context and on members' budgets, and withdrawing it stops the agent in every channel at once.

## How an answer arrives

The agent answers one question at a time in a thread. While it works the thread shows that it is answering and nothing else: nothing is streamed. When it finishes, Agnes checks the answer against the members as they are at that moment, and only then does the answer appear as a message. If a member was removed or lost access while it worked, the answer is dropped and the thread says so without showing any of it. Whoever @mentioned the agent pays for the answer, and a second @mention while it is answering is refused with a clear message; the message itself is kept. In a channel the agent can only read data: it can run queries, look up tables, metrics, documentation and the collections the channel covers, and nothing else. If this instance runs the agent on a chat engine that cannot keep it to those reads, @mentioning it is refused with `channel_engine_unsupported`, and with `channel_tools_unavailable` while the engine's tool broker is switched off.

## From the command line

```bash
agnes channel allow-agent revenue-analyst
agnes channel create "Q4 pricing" --agent revenue-analyst --scope data_package:<id>
agnes channel member add <channel id> ana@example.com
agnes channel thread create <channel id> "Weekly numbers"
agnes channel post <thread id> "@revenue-analyst how did we do last week?"
agnes channel messages <thread id>
agnes channel show <channel id>
```

`agnes channel show` tells you whether the channel is open, blocked, sealed or paused, and owners and managers also see why. There is no web page for channels yet.
