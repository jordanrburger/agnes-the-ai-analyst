---
title: "Report actions: define your own action"
summary: Let a report open a ready-made chat with one of your agents, with your task and the reader's own numbers already written in.
section: Building with {{ brand }}
order: 35
requires: agent_profiles
audience: admin
---

## What it is

A **report action** is a button in a published report that opens a chat. The
chat is an ordinary conversation with an agent you choose, and its message box
is already filled with a task you wrote, with the reader's own numbers from
the report put in. For example: "File a task about this drop in revenue:
..." sent to an agent that has your tracker connected.

Nothing is sent on its own. The reader sees who proposed the task, reads it,
changes it if they want, and presses Send. From then on it is a normal
conversation: the agent works with the reader's own permissions, and anything
it wants to change in a connected system asks for the reader's approval the
way it does in any chat.

## Before you start

- An administrator has turned on **Report actions** in server settings. While
  it is off, declaring actions and every action page answer that the feature
  is disabled.
- The instance runs on the Postgres app-state backend.
- You can run the agent you pin, and the people who open the action can run
  it too. Share the agent with them if they cannot.

## Step 1: Create the agent

Open [Agents](/agents) and create an agent for this job. Give it narrow
instructions, for example "File one task from the details you are given, then
tell me what you filed." Under **Capabilities**, attach the connection it
needs, and share the agent with the people who will use the report's action.
Each person uses the connection with their own sign-in.

## Step 2: Declare the action in a report

When you publish a report version, declare the action: its label, the agent
from step 1, and the task, written in your words with placeholders for the
numbers from the report's queries. See [Artifacts](/documentation/artifacts),
section *Actions in a report*.

## What the reader sees

1. **Prepare.** The reader selects the action. The page shows the task as the
   author wrote it, with the reader's own numbers filled in, how many rows each
   input has, whether it was cut short and when the numbers were computed. It
   also names the agent that will receive it.
2. **Open in chat.** The chat opens with the task in the message box and a line
   saying it was proposed by the report author. The reader can edit it. Nothing
   is sent until they press Send.
3. **Send.** From here it is an ordinary chat with that agent.

A prepared task is private to the reader and valid for ten minutes. If the
report is republished, the reader loses access to the numbers, or the agent is
no longer available to them, opening the chat is refused and the reader
prepares the action again.

## Tips

- Write the task so that it reads well as a message from a colleague: say what
  to do and what to leave alone.
- The numbers arrive as plain text in the task. The reader can check and
  correct them before sending.
- Test the action yourself on a draft report before sharing it.
