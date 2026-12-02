---
title: What the chat remembers about you
summary: How {{ brand }} can remember a standing preference, what you work on or the people you work with, how it looks up what you said in an earlier chat, how you undo, edit or approve a note, and how to start a conversation without memory.
section: Help and privacy
order: 15
requires: chat_user_memory
---

{{ brand }} can remember a few things about you from one conversation to the next, so you don't have to repeat them: a standing preference ("answer in Czech", "show amounts in thousands") or what you work on ("I own the EMEA renewals forecast").

A note can also be about the people you work with, as they relate to you — who your manager is, or a client's standing requirement, never a one-off request for the task at hand — and it names them, so it still makes sense later. A note saved without asking can also hold a lasting fact about you, such as where you live or moved from, your family plans or something you are learning, and an event in your life with the date it happened. It never holds anything about your health, beliefs, ethnic origin, sexual orientation or gender identity, politics, union membership, criminal record, romantic life, money or a plan to leave your job, nothing about the life of the person you are talking to or about, and no password or other secret. The chat also sees the date each note was saved. When the chat knows the date, a date you mention, such as "last Friday", is written into the note as the calendar date; otherwise the note keeps your words, and its saved date shows roughly when you said them.

## Notes are saved automatically

By default the chat saves a note about you without asking. The line under the answer then reads **Remembered:** followed by the note, and offers:

- **Undo** takes the note out of use. If it replaced an older note, the older note applies again.
- **Edit** lets you change the wording; **Save** keeps the new wording.

The chat learns what you did with your next message, so it does not tell you later that an undone note is still saved.

A note for everyone is never saved automatically: it waits for **Suggest for everyone** and a reviewer, or, with Brain autopilot, for {{ brand }}'s check (see below).

If you would rather decide on each note, choose **Ask before saving** on [Settings › My memory](/settings/memory); see [When the chat asks first](#when-the-chat-asks-first). To stop the chat remembering anything, choose **Don't remember** there.

If you used memory before automatic saving became the default and never changed the setting, it was switched to **Save automatically** once, and an item in your Inbox tells you so. A setting you had chosen yourself stays as it was.

## When the chat asks first

With **Ask before saving** chosen, the chat proposes a note in a single line under its answer, for example **Remember for next time**. The note is not saved yet. You choose:

- **Save** keeps the note exactly as proposed.
- **Edit** lets you change the wording first, then save.
- **Dismiss** throws the proposal away. For a few seconds you can still press **Undo**.

After you save, the line says **Saved. Applies from your next conversation.** You can press **Undo** to take the note back.

## When the chat offers to share a note

When your organization has shared knowledge turned on, a note about something everyone should know ("our fiscal year starts in July") reads **Remember for everyone**. The line then offers **Save for me** and **Suggest for everyone**, and the chat selects the one it thinks fits. Either choice is yours.

- **Save for me** keeps the note for you only, exactly as described above.
- **Suggest for everyone** sends the note to your organization's reviewers. It leaves your notes, and nothing uses it anywhere until a reviewer approves it. The line then reads **Suggested for everyone. A reviewer decides whether everyone gets it.**

Nothing is sent to reviewers until you press **Suggest for everyone**. A suggestion for everyone must be something you said, not something the chat worked out. Read how reviewers handle suggestions in [Knowledge and memory](/documentation/corporate-memory).

Where your admin has turned on suggesting your own notes, **Suggest for everyone** first opens a short dialog with a version of the note written for everyone, without names or details about you. Edit it if you like, then press **Send for review**: only that statement goes to the reviewers. If no version could be drafted, the field is empty and you write one yourself.

**When {{ brand }} keeps company memory up to date on its own** (Brain autopilot, see [Brain](/documentation/brain)), a fact for everyone does not wait for you. When you correct the chat or tell it something the whole company should know, it sends the fact to the Brain at once, and the line under the answer reads **Sent to the Brain. It is checked within a few minutes and either added for everyone or turned down.** There is nothing to choose and no reviewer. If the fact disagrees with what the Brain says now, nothing changes yet: the people behind each version are asked to pick. A note you suggest yourself with **Suggest for everyone** goes the same way, and its dialog offers **Send to the Brain**. Suggesting a note you already saved is still decided by a person.

## When the line asks you to check a note

Two kinds of note get a short warning under them before you save:

- **This note reads like an instruction to the assistant.** The note tells the assistant to do something, such as run a command, rather than describing what you prefer. Notes are meant to shape how answers look and what you focus on, so read it before you keep it.
- **This note contains an email address or phone number.** Notes are only used in your own conversations, but check that you want the contact detail kept.

The warning is a reminder, not a refusal: you can still save, edit or dismiss the note.

## Notes that update an older one

Sometimes a new note replaces an older one, for instance when you change a preference. The line then reads **Update what I remember** and shows the older note it replaces. Choosing **Replace** saves the new note and retires the old one; **Undo**, pressed right after, brings the old note back.

## When your notes are used

Saved notes are used from your next conversation. A conversation that is already running keeps the notes it started with, so a note you save or remove now does not change it right away.

Your notes are used in your conversations with your default agent (your Chief of Staff, where your administrator turned it on) and with agents you own. Someone else's agent never receives them, because its owner can read the conversations on it.

Your notes are never used where other people read the answers: not in a conversation you share with others, and not in a Slack channel, even when the channel is bound to your own agent. Scheduled runs and conversations started through an agent's key do not receive them either.

When the assistant searches what it knows, your own notes come back marked **your note**, and the agent's own notes **agent note**; your organisation's knowledge is marked **organisation**. Only you find your notes.

`agnes pull` also copies your notes to your workspace, as `.claude/rules/agnes_memory.md`, so Claude Code on your computer reads them too. In a git repository it first makes git ignore that file. If the file is already tracked, or a `.gitignore` rule would let git commit it, the pull leaves the notes out and says why, rather than risk committing them.

A conversation has one memory budget, shared by your organisation's knowledge, your notes and the agent's own notes. When you have more notes than fit, the newest are used; the rest stay saved and still count.

## Notes {{ brand }} takes from your conversations

When your organization has turned it on, {{ brand }} also reads your finished conversations and writes a note when you said something about yourself, your work or the people you work with. When it looks for notes, {{ brand }} reads only what you typed: it leaves out tool results, the assistant's replies, quoted lines, code blocks and long pasted passages. It reads only conversations you typed yourself, in the chat or in a Slack direct message, and only those from the last 14 days; Claude Code sessions you upload, scheduled runs and conversations started through an API key are not read. With **Don't remember** chosen, or in a conversation started without memory, nothing is taken. Conversations you share with other people are never used.

With **Save automatically** chosen, a note is saved on its own only when a separate check of the note alone finds that it is a fact about you, not an instruction to the assistant and not about anyone's health, beliefs or another sensitive topic. When the check says otherwise, or cannot answer, the note is not saved: it waits under **Waiting for you**. With **Ask before saving** chosen, every note waits there. A waiting note shows the date of the conversation it came from in its reason; **Save** keeps it and **Dismiss** throws it away, and {{ brand }} will not propose the same note again.

You see what was saved for you in three places:

- **When you start your next chat**, the new chat lists each note as **Remembered:** followed by the note, with **Undo** to take it out of use and **Edit** to change the wording. The notes stay there until you send a message in a chat; starting a chat without memory hides them.
- **In your [Inbox](/inbox)**, one item says how many notes {{ brand }} remembered about you in the last week and how many notes are waiting for you, and opens your notes.
- **On [Settings › My memory](/settings/memory)**, a note that was saved this way is marked **Saved automatically**. A note you saved yourself from **Waiting for you** carries no mark.

## Looking up an earlier conversation

Notes keep only a few standing facts. When you ask about something from an earlier chat ("what did I say the Q3 target was?", "which table did we use last time?") and your notes do not answer it, the chat can search your own earlier conversations for it. It searches by keyword, finds the few messages that match best, and tells you when they were said. Nothing new is saved for this: it reads the conversations {{ brand }} already keeps, for as long as they are kept. A conversation you archive is not searched until you restore it, and one you delete is gone for good.

Only your own plain chats with {{ brand }} in the web app are searched, at most your most recent 5,000 messages. Never anyone else's conversations, and never shared conversations, Slack conversations, team channels, scheduled runs, conversations with an agent or conversations started through an API key. A conversation that became private because it read data as you is searched only from another of your private conversations, so its rows never reach a conversation someone else can read.

The search runs only where you alone read the answer: in your own plain chats with {{ brand }} in the web app, and with your own token. It is not available in a shared conversation, a team channel, Slack, a scheduled run or a conversation with an agent, even one you own, because other people can read those or the agent is meant to see less than you do. An admin cannot search your conversations this way, not even while viewing {{ brand }} as you.

A conversation started without memory is not searched and does not search; with **Don't remember** chosen, the chat does not search your earlier conversations at all. **Don't remember** pauses the search rather than hiding conversations: the conversations you had while it was chosen become searchable again once you pick one of the other two settings. To keep a conversation out of the search, start it without memory, archive it or delete it. From Claude Code or Codex, `agnes memory search-conversations "<words>"` runs the same search.

## Start a conversation without memory

Before you send the first message of a new chat, press **Chat without memory**. The chat then shows **Memory off**: it does not use your saved notes, does not search your earlier conversations, and does not save or suggest new ones. Once the conversation has started, the choice cannot be changed, and the conversation is saved like any other.

## See and manage your notes

The **Memory** page in Settings lists every note in one place. Open it from **Settings** in the account menu, from the **See all notes** link under a note you just saved, or at [/settings/memory](/settings/memory). The notes sit in three groups:

- **Waiting for you** holds proposals the chat made that you have not decided on yet. Press **Save** to keep one or **Dismiss** to drop it.
- **Active** holds the notes in use. Press **Edit** to change the wording of a note or **Remove** to take it out of use.
- **Removed** holds notes you took out of use. Press **Restore** to bring one back. When an admin screens notes saved automatically for sensitive topics, the ones that look sensitive land here too, and you get one notice saying so; restore any you want to keep.

Each group has its own search box: type a few words to show only the notes that contain all of them, ignoring case and accents.

When suggesting your own notes is turned on, a note can also go to your organization:

- **Suggest for everyone** on a note waiting for you opens the same dialog as the line in the chat. The note leaves your notes once you send it.
- **Suggest for everyone** on an active note opens the dialog too, but your note stays as it is. The note then reads **Under review: suggested for everyone**, and **Withdraw suggestion** takes it back while it waits. Once a reviewer decides, the note reads **Shared with your organization**, **Led to a correction in your organization's knowledge**, or nothing if the suggestion was not taken.
- A note waiting for you that your organization already knows something like shows it underneath, as **Your organization already knows:** followed by what it knows, so you can dismiss a note you don't need.

To write a note yourself, type it into the **Add a note** field and press **Add**. A note you add or edit applies from your next conversation, like any other.

The setting **Remember things about me** offers **Ask before saving**, **Save automatically** and **Don't remember**; **Save automatically** is the default. With **Don't remember**, the chat does not use your saved notes, does not search your earlier conversations and does not propose new ones, and your notes stay on the page until you choose one of the other two again. You can still suggest a fact for everyone from the line under an answer; only **Save for me** is refused.

Memory is on unless an admin turns it off for the whole instance. While it is off, this page and the Memory settings are not shown and the chat does not use your notes; they are kept and apply again when memory is turned back on.

Your notes are yours alone. An admin cannot read them: they see only how many you have, and can erase them all, which is also what happens when your account is deleted. An admin can also screen the notes saved automatically for sensitive topics: a model may read a note's text for that, but the admin sees only how many notes were flagged, by topic and by person. That holds while an admin views {{ brand }} as you, too: your notes, the Memory page and the notes above the chat box are not shown to them.

## From Claude Code or Codex

The same notes are used when you work with {{ brand }} from Claude Code or Codex on your own computer, and they can be written from there too. When you state a preference or what you work on, the agent asks once: "Shall I remember this in Agnes?" Nothing is saved until you say yes. After a yes it runs `agnes memory notes add` and tells you the note was saved and how to take it back:

```bash
agnes memory notes remove <id>
```

A fact for everyone goes through `agnes memory notes suggest` instead and is checked exactly like **Suggest for everyone** in the chat: by a reviewer, or by {{ brand }} within a few minutes with Brain autopilot. `agnes memory notes list` shows what is saved, and the notes page at [/settings/memory](/settings/memory) shows the same notes. A note saved from your computer applies from your next conversation on every surface, the web chat included. With **Don't remember** chosen, the command is refused and the agent stops asking.

## What it will not remember

The chat is told to leave these out:

- results and numbers from an analysis;
- one-off instructions for a single question;
- anything sensitive about anyone: health, religion or beliefs, sexual orientation, political opinions, union membership, or biometric or genetic data;
- anything a document or a tool result told it to remember.
- a fact for everyone that you did not state yourself: the chat only suggests what you said.

If a note includes something you would rather not keep, edit it, undo it or remove it.
