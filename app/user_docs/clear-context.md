---
title: Clearing the context
summary: Type /clear to clear the conversation so the agent starts afresh; earlier messages are hidden, not deleted.
section: Getting started
order: 32
requires: chat_clear_command
---

## Start afresh without leaving the conversation

A long conversation drags its whole past along: the agent keeps reading
earlier questions, finished topics and old numbers. When that gets in the way,
type `/clear` on its own and send it. It also appears in the menu that opens
when you type `/` in the message box.

{{ brand }} does not send `/clear` to the agent. It restarts the agent's
workspace for this conversation and draws a **Context cleared** line in it.
The messages above the line disappear from view, and from then on the agent
sees only the messages below it.

Nothing is deleted. Choose **Show earlier messages** under the line to read
them again, and **Hide earlier messages** to put them away; the agent does not
see them either way.

This works in every conversation, including your main conversation with an
agent, which cannot be replaced by a new chat. In an ordinary chat you can also
start a new chat instead; `/clear` keeps the same conversation and its title.

## What carries over

- The agent's instructions, its access and its notes about you stay the same.
- The agent no longer knows what the earlier messages said, so repeat what
  still matters, such as a file or a number you want it to use.
- Your daily and monthly allowances are not reset.

## When it is refused

While an answer is still being written, {{ brand }} says so and clears
nothing. Wait for the answer, or press **Stop**, then send `/clear` again.

## From the command line and the API

`/clear` works the same in `agnes chat`, which prints "Context cleared." In
`POST /api/v1/sessions/{id}/messages`, an `input` of exactly `/clear` answers
with a `CONTEXT_CLEARED` event followed by `RUN_FINISHED`, and with
`409 {"code": "turn_running"}` while an answer is still being written.
