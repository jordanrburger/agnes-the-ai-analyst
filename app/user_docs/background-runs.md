---
title: Keep talking while work continues
summary: Start background work, change its task and receive its result in the same conversation.
section: Getting started
order: 35
requires: copilot_conversation_background_runs
---

Ask {{ brand }} to continue a substantial read-only task in the background,
such as a long analysis. It uses the same agent and access while you keep
talking in your private conversation. This is available with agents you own,
whether the conversation chooses its model automatically, uses the model you
chose or the agent's own Claude model. It is not available in conversations
shared with others, in conversations one agent started with another, or while
the agent is planning a change for your approval. One background run can be
active in a conversation at a time.

A background run cannot ask you to approve anything. Work with a step that
needs your approval, such as building or deploying an app, creating or
changing something, sharing it or running a command, stays in the
conversation, where {{ brand }} shows the approval card. If a background run
reports that it had to skip such a step, write to {{ brand }} again and it
does that step in the conversation.

## Starting and following work

{{ brand }} confirms when the task has been accepted. Its run card shows
whether it is queued, running or finished. You can ask ordinary questions
while it works; those questions do not change the background task.

Closing the page does not stop accepted work. Return to the conversation
to see its progress and result. The result arrives once in the conversation
that started it. A topic marked done receives no new result posts.
When the conversation is open, the result can appear while another answer
is still arriving; you can continue reading that answer without reloading.

Open **Run details** on a result to inspect that run and its task updates.
Recorded costs can arrive later; missing accounting is shown as incomplete.
Work has spending and time limits, and reaching one can end it before the
whole task is finished. Your administrator sets the model a background run
uses and how long it may take; an agent with its own model uses that model.
An active background run keeps its model when you switch providers in chat.
You can still change its task from that conversation.

## Changing the task

Say explicitly what you want to change, such as narrowing the period or
adding a condition. {{ brand }} sends that instruction to the current
background run and reports whether it was received.

- **Update waiting for delivery** means the change was recorded and awaits confirmation.
- **Update delivered to the run** means the run received it; this does not prove that every
  part of its answer has already incorporated the change.
- **Update was not delivered** means the run refused the change, for example because it
  had already finished.
- **Update delivery is unconfirmed** means receipt is unknown. Check the result and run
  details before sending the same change again.

An update does not undo work already started. Its delivery state remains
available in run details after reloading the conversation.

## Stopping work

Use the background run's own **Stop** control to stop that run. It keeps
its identity when you begin a newer answer, so stopping the older work does
not stop your new answer.

The chat's **Stop** controls the answer you are currently receiving. While
the answer that started background work is still active, stopping it also
requests that its background work stop. A result that finished first keeps
its completed state.

## Tips

Give the task a clear outcome and name the data or materials it should use.
When changing it, state the new condition directly. Ask separate questions
normally when you want an explanation without changing the task.
