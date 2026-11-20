---
title: Changing a workflow with the designer
summary: Ask the designer chat to change a workflow, read what it will save before you allow it, and find out what blocks activation.
section: Building with Agnes
order: 41
requires: agent_workflows
---

## What the designer is

The designer is a chat that belongs to one [workflow](/documentation/workflows). You open it
with **Edit with designer** on the workflow, and the diagram redraws whenever
the designer saves a version. It starts with three suggestions:

- **Explain what this workflow does** sends the question at once.
- **Is it ready to activate?** asks the designer to check the latest saved
  version and say what blocks it.
- **Add a step after ...** puts an unfinished sentence in the message box and
  selects the part to replace. It is not sent until you finish it and send it.

You need edit access to the workflow to open the designer. Only the owner can
activate a version.

The diagram next to the chat can be edited too, the same way as **Edit** on
the workflow's Diagram tab. If the designer saves while you have changes in the
diagram that you have not saved, your changes are applied to the designer's new
version and anything that no longer fits is listed. In a step's panel,
**Ask the designer** puts a message about that step in the chat's message box;
it is not sent until you finish it and send it.

## What you approve

Before the designer saves, the chat asks for your approval. The card says
**Save a new version of** the workflow, **based on version N**, and always says
that it saves a new version and does not activate or run anything.

Under it, {{ brand }} lists what changes between that version and the new one,
worked out from the two definitions and not from the designer's own account:

- steps added, removed or changed, with the action each one performs in words
- a changed order of steps, and changed branches or loops
- approval changes, and changed text or values a step sends out
- trigger, budget, bindings and the agent or person a step runs as
- who could newly see what, from the workflow's disclosure check

What the designer says about its change is shown separately as **Agent's
explanation**. The raw arguments stay available under Technical details.

Two cases look different:

- If the card says **Could not compare**, {{ brand }} could not read the earlier
  version. It then lists the whole proposed definition instead, so read it as a
  new workflow.
- If the card says that version N is no longer the latest, someone saved in the
  meantime and the save will be refused. Deny it and ask the designer to start
  again from the newest version.

## After it saves

The designer checks the saved version and tells you in plain words what blocks
activation, who fixes each blocker and where. The check is local: it does not
call your connections, so the designer says that connections were not checked
live. If you are an editor but not the owner, the designer cannot run the check and
names the owner and tells you to let them know that the version is ready for review.

The next step is the owner's: open the workflow and choose **Activate version
N** (next to the designer the same step is the **Review and activate** button). See [Workflows](/documentation/workflows) for readiness
and activation.

## Writing text that uses results

A step can send a sentence that contains results of earlier steps, for example
`Customer count: $count.output.rows.0.0` (the first cell of the first row of a
query) becomes "Customer count: 42". A field that is not text, such as a list,
takes a result only as its whole value. Inside a sentence a missing result
becomes empty text, so the message still goes out as "Customer count: ", and
an empty list is written as []. The place a message goes to is never taken from a
result: it is a fixed value or a binding.
