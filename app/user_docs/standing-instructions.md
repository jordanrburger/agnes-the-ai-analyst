---
title: Standing instructions
summary: Tell an agent once how you want it to work with you, and it remembers, in every chat and every run.
section: Building with Agnes
order: 14
requires: standing_instructions
---

## What a standing instruction is

A standing instruction is something you tell an agent to do every time: "from now on answer in Czech", "always name the table you used", "tell me right away about budget changes in the Q4 plan". The agent keeps it, and follows it in every chat with you, in the runs you start or schedule, and, for your personal artifact agent, whenever it decides what to tell you.

They are yours. Each person has their own standing instructions for each agent, kept apart from everyone else's: another person who uses the same agent does not see yours, and the agent's owner cannot read them either. An agent that works for you in the background, for example from a schedule you set, follows yours; an agent another agent hands a request to on your behalf follows yours, but only reads them and never records new ones.

## Telling an agent

Say it in a chat you type yourself, in {{ brand }} or in a direct message: "From now on answer in Czech." The agent records it at once, without asking, and the web chat shows **Remembered** under your message with **Undo** and **Edit**; in Slack the agent says what it kept in its reply, and you manage the list from the web or the command line. What is stored is your own sentence, word for word, in the language you wrote it. If you change your mind, say so ("stop doing that", "answer in English from now on") or use **Undo**.

To be sure, with no model involved, start a message with `/remember` and the instruction:

```text
/remember Always name the table you used
```

`/forget 2` removes the second instruction in your list. The agent still sees your message and may reply to it.

Two things to know. An agent only records what you write yourself in a chat with it: never something it read in a document or a tool result, and never in a Slack thread, a shared chat, a schedule or a run another program started. And a model reads your message to find the instruction, so a sentence that merely mentions an instruction ("explain why someone would write 'always publish results'") can occasionally be misread: check the **Remembered** line, and use **Undo** when it is wrong.

## Seeing and changing them

In the web, open an agent on [Agents](/agents) and find **Your standing instructions** in its settings: it lists yours, with **Edit** and **Remove** for each, and a box to **Add an instruction**. **Remove** leaves an **Undo** line in the same place for as long as you stay on the agent. The same list is also the **Instructions** tab of the agent panel, which opens from the agent's name in a conversation. For your personal artifact agent the same list is **Standing instructions** on [Your artifact agent](/me/personal-agent). Both show how many instructions and characters you have used out of the limit.

When something changes in a chat, a line right under your message says so: **Remembered**, **Updated** or **Removed**, with the words as stored. **Undo** reverts that change and **Edit** lets you reword it on the spot. They stay available until the instruction changes again some other way; after that the line only reports what happened.

The same from the command line:

```bash
agnes agent instructions list <agent>
agnes agent instructions add <agent> "Always name the table you used"
agnes agent instructions edit <agent> <id> "Always name the table and the date"
agnes agent instructions remove <agent> <id>
agnes agent instructions undo <agent> <revision id>
```

**Undo** (or `undo`) reverts exactly that change; `remove` prints the revision id to use, and the API reports one for every change. If you changed the instruction again since, undo is refused rather than overwriting your later change. Each change keeps the earlier wording in its history.

There is a limit on how many instructions and how many characters you can keep for one agent; your administrator sets it. Above it you can still shorten and remove, not add.

## What agents do with them

An instruction ranks below the rules of the platform and of the agent, and below what you ask for in the chat in front of you: tell the agent "this time in English" and it answers in English. It never gives an agent a tool or an access it did not have.

A change reaches a chat in progress at your next message. In a Slack thread or a chat shared with other people the agent follows only the instructions its owner shared, never yours, so what you told it in private cannot show up in an answer other people read.

## Sharing, for an agent's owner

If you own an agent, you can share one of your own instructions with everyone who uses it: **Share** beside it in **Your standing instructions** on [Agents](/agents), or `agnes agent instructions share <agent> <id>`. Sharing fixes the wording as it is at that moment: if you edit it later, the instruction is marked as shared in an earlier wording, and people keep that wording until you **Share again**. A person's own instructions win when they disagree with a shared one. **Unshare** (or `unshare`) takes it back.

Everyone else who uses the agent sees the instructions the owner shared under **Shared by the owner**, read only, next to their own list.

## Your personal artifact agent

Where standing instructions are on, the rules you gave your personal artifact agent became standing instructions: they were copied once, unchanged, and nothing is left to confirm. You tell it what matters to you the same way as any other agent, and see and change them at [Your artifact agent](/me/personal-agent), where the old **Rules** list is now **Standing instructions**, or with `agnes agent instructions list`.
