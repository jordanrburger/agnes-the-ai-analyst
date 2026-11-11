---
title: Team channels with a shared agent
summary: Talk with one agent together, in lasting team topics, using only data every member may read.
section: Building with Agnes
order: 14
requires: chat_channels
---

## What a channel is

A **channel** is a conversation space that belongs to a team rather than to one person. It has members, one shared agent, a fixed set of data and several lasting **team topics**, one for each matter: "Q4 pricing", "Weekly numbers". Every member reads every team topic and people talk to each other freely in it. The agent answers only when someone **@mentions** it, and only a member who may already run that agent privately can do that. The others still take part in the conversation, and the agent reads what they wrote.

Private conversations are never merged into a channel, and sharing an agent keeps meaning "you may run it privately".

## Finding and reading your channels

Your channels have a section of their own in the navigation, **Channels**, separate from **Agents** and from your chats. Each row reads `# name`, with the agent's name as secondary text ("with Cost agent"), and has a dot while it holds messages you have not read. Agent Channels, where your agent and a colleague's agent ask each other things, are listed last below an *Agent channels* label, in grey and without the unread dot. **New channel** in the section's header starts a channel; the **New channel with this agent** button that appears on an agent's row when you point at it starts one with that agent, if the agent may be used in channels. Being in a channel never lets you run its agent yourself, and gives you no private conversation or topics with it: an agent you only meet through a channel does not appear under **Agents** at all, unless you may run it. The channel's header shows who is in it: small avatars with the names and a count, for example "You, Ana · 2 people", or "Only you so far" when nobody else has joined yet, with an **Add people** link for owners and managers. Choosing it lists every member with their role, and it works for every member, not only owners. In "Channel with <agent>", where the agent panel is turned on, clicking the agent's name opens it only for people who may open that agent: its owner, the people it is shared with and administrators. A member who only meets the agent through the channel sees the name as plain text. Open a channel to see its **Team topics** list, the open ones first and the done ones behind **Done team topics**, together with the conversation of the selected team topic. A code block in an answer, such as the list of sources it used, wraps inside the message instead of running past the edge of the screen. Any member can start a team topic, rename it, mark it done when its matter is finished and reopen it. Marking done asks you to confirm because it applies to everyone in the channel, not only to you.

A message counts as read only once it is on your screen while the tab is in front of you, and the dot only counts team topics you can currently open: if you lose access to part of the channel's data, or the channel is sealed, its dot and its history disappear for you. When you join a channel, everything said before is already counted as read. When you open a topic that held unread messages from other people, a **New since** divider with the time of the first of them marks it, also when you arrive from a notification's **Open page**, and those messages are briefly tinted, fading out after about three seconds, even though they are marked read as you see them.

New messages appear by themselves, but not instantly: Agnes checks for them every few seconds while the tab is in front of you and every fifteen seconds while it is in the background, and straight away when you come back to it. So a message from a colleague, or the moment someone else asks the agent a question, can show up about three seconds late, or up to fifteen when you were away from the tab.

## Asking the agent

Write a message and send it with the round arrow button in the message box or with Enter; Shift with Enter starts a new line. To ask the agent, type **@** in the message box: a menu opens with the agent first and then the channel's members. Each row shows an avatar, the display name, the @handle and, on the right, whether it is an **Agent** (a square avatar) or a **Person** (their initials), so an agent and a colleague with the same name cannot be mixed up. Keep typing to narrow it, move with the arrow keys and choose with Enter or Tab, or click or tap a row; Escape closes it. In a posted message the agent's @name and a colleague's @name are shown as differently coloured chips. Choosing the agent writes its @name into the message, and a message that contains the agent's @name always asks the agent. The agent's row is greyed out, with the reason, when you cannot run the agent, when it is answering, when the channel is paused or sealed, or when the agent's owner no longer allows it in channels. Choosing a member writes their @name into the message, which mentions that person: they get a notification in their inbox that opens the team topic, and the channel shows an **@** on its row in the navigation until they have read the message. A mention of a colleague never asks the agent, mentioning yourself does nothing, and an @name of someone who is not in the channel stays plain text and notifies nobody. The name is the part of their email before the @, or the whole email when two members would share it. It works the same from the command line: `agnes channel post <thread id> "@ana please look"`.

Blank messages are refused before they are posted, including messages made
only of spaces, line breaks or invisible byte-order marks.

While the agent works, the team topic says who asked and that an answer is on its way; the person who asked, and the channel's owners and managers, can stop it. If something refuses the question, for example because the agent is busy, your message is still posted and the page tells you what was refused. It never sends your message a second time by itself.

## The data a channel uses

When you create a channel you declare its **scope**: the data packages, tables and collections the agent may use. Agnes expands them once into the concrete tables and collections they hold, and the scope never changes afterwards; a table added to a package later is not in the channel. Only data you can read yourself, and the agent can read, may be declared, and data with a row-level policy or per-document access cannot, because it looks different to each person. A channel may also have no data at all: its agent then uses no table or collection there and works from its instructions and the documentation, which suits an agent whose job is not analysing tables.

A person can be added only if they can already read all of it. If a member later loses part of it, that member can no longer read the channel and the agent stops answering for everyone until an owner or manager fixes it, by removing the member or by getting the access back. If a row-level policy or per-document access is added to a table in the scope, the channel is **sealed**: its history is hidden from every member until that rule is lifted or the channel is archived. Owners and managers see who lost what; other members see only that the agent is paused.

The agent never uses memory, personal notes, standing instructions, connections or credentials of any person in a channel, and it cannot change anything in Agnes from there. When a question needs data that differs per person, ask the agent in a conversation of your own.

## Who can do what

| | |
|---|---|
| Create a channel at [New channel](/channels/new) | Anyone with chat access who can run the agent, once the agent's owner has allowed it in channels |
| Rename, add or remove members, archive | Owners and managers |
| Change a role | Owners |
| Open a team topic, post, mark a team topic done or reopen it | Any member |
| @mention the agent | Members who may run the agent |
| @mention a colleague | Any member, for another member of the channel |
| Erase the channel | Owners and admins |

An administrator can list, archive and erase channels but is not a member and cannot read what is said in them.

The agent's owner decides whether the agent may take part at all: allowing it permits use in a shared context and on members' budgets, and withdrawing it stops the agent in every channel at once.

## How an answer arrives

The agent answers one question at a time in a team topic. While it works the team topic shows that it is answering and nothing else: nothing is streamed. When it finishes, Agnes checks the answer against the members as they are at that moment, and only then does the answer appear as a message. If a member was removed or lost access while it worked, the answer is dropped and the thread says so without showing any of it. Whoever @mentioned the agent pays for the answer, and a second @mention while it is answering is refused with a clear message; the message itself is kept. In a channel the agent can only read data: it can run queries, look up tables, metrics, documentation and the collections the channel covers, and nothing else. If this instance runs the agent on a chat engine that cannot keep it to those reads, @mentioning it is refused with `channel_engine_unsupported`, and with `channel_tools_unavailable` while the engine's tool broker is switched off.

## Creating and managing a channel

Open [New channel](/channels/new), choose the agent, name the channel and tick the data it may use. Only agents you may run and whose owner allows channels are offered, and only data both you and the agent can read, without row-level or per-document restrictions. Tick nothing to create a channel without data. The data cannot be changed afterwards: for different data, create a new channel.

In a private conversation with one of your own agents, where the agent panel is turned on, choose the agent's name in the header to open it; its **Schedules** tab lists that agent's schedules.

A channel's **Settings** page, opened from the channel, lists its members and the fixed data. Owners and managers add people by email, remove them, rename the channel and archive it; only owners change a role or erase the channel. Anyone can leave a channel from there; the last owner has to name another owner first.

To let your own agent take part in channels, open the agent on [Agents](/agents) and switch on **Allow this agent in team channels** in its **Team channels** section. It also lists the channels you belong to that have this agent. Switching it off stops the agent in every channel at once.

## In the macOS app

The {{ brand }} app for macOS shows your channels in their own **Channels** section and opens a channel in the app, with its team topics, its messages and a message box. A few things work differently there:

- Typing @ opens a menu with the channel's agent and the other members, narrowed as you type a name or handle (capitals and accents do not matter). Pick one with the arrow keys and Return or Tab, or click it; Esc closes the menu. Picking the agent asks it, picking a person mentions them. You can also tick **Ask** followed by the agent's name, next to the message box. A message without either is for the team only.
- The people under the channel's name show who is in it; click them to see every member with their role, and **Manage members** to open the channel's settings on the web.
- Renaming a team topic, creating a channel and the channel's **Settings** open the web page.
- As on the web, Return sends and Shift with Return starts a new line; while you are still composing a character with an input method, Return finishes the character instead of sending. Each team topic keeps its own unsent text while you switch between topics.
- New messages appear only while the channel is open in front of you: every five seconds while the agent is answering or just after you posted, every twenty seconds otherwise. Nothing is checked while the app is in the background; switching to another app keeps the channel on screen, and it catches up when you come back.
- If the app cannot tell whether a message reached the channel, for example because the connection dropped, it keeps your text and says it may have been posted, or that a message with the same text has appeared, with **Discard draft**. Look at the team topic before you send it again; the app never sends it twice by itself and never throws your text away without asking.

## From the command line

```bash
agnes channel allow-agent revenue-analyst
agnes channel create "Q4 pricing" --agent revenue-analyst --scope data_package:<id>
agnes channel member add <channel id> ana@example.com
agnes channel thread create <channel id> "Weekly numbers"
agnes channel post <thread id> "@revenue-analyst how did we do last week?"
agnes channel post <thread id> --file message.txt
agnes channel messages <thread id>
agnes channel show <channel id>
agnes channel rail
agnes channel read <thread id>
```

`agnes channel post --file` reads the message from a file, so its text never appears in your shell history or process list. `agnes channel show` tells you whether the channel is open, blocked, sealed or paused, and owners and managers also see why. `agnes channel rail` lists your channels with their unread counts, and `agnes channel read` marks a thread read.
