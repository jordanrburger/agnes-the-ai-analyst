---
title: Changing a workflow with the designer
summary: Ask the designer chat to change a workflow, read what it will save before you allow it, and find out what blocks activation.
section: Building with Agnes
order: 41
requires: agent_workflows
---

## What the designer is

The designer is a chat that belongs to one [workflow](/documentation/workflows). On the
workflow's Diagram tab you open it with **Ask the designer** in the bottom-right
corner, or from any tab with **Ask the designer** in the ⋯ menu at the top. It is docked at the bottom of the page, under the diagram, and
stays there while you work: opening a step's panel never moves or hides it.
**Dock the designer on the right** in its header moves it beside the page, which
gets narrower instead of being covered, and the step's panel then opens left of
it; **Dock the designer at the bottom** moves it back. Drag its edge to make it
taller or wider (or focus the edge and use the arrow keys). Your browser
remembers where you put it and how big it was, and fits it to a smaller window;
in a window too narrow for both, it docks at the bottom. You can minimize it back to
**Ask the designer** and close it. On a phone it opens over the whole screen.

The designer sees what you are working on: your unsaved changes and the step
you have open. While you edit a step (its panel open on the newest version, not
on a run or an older version), its header shows **About:** and the step's
title. A message that names no step, or says "this step", is about that one.
Clear the chip with its × to ask about the whole workflow instead; it comes back
when you open another step. Opening a step only tells the designer where you
are; it never makes the designer change anything by itself. It starts with
three suggestions:

- **Explain what this workflow does** sends the question at once.
- **Is it ready to activate?** asks the designer to check the latest saved
  version and say what blocks it.
- **Add a step after ...** puts an unfinished sentence in the message box and
  selects the part to replace. It is not sent until you finish it and send it.

**New conversation** in the window's header starts a fresh conversation with
the designer. When the designer's conversation can no longer continue, for
example after an update, a new one is started for you.
**Show earlier conversation** in the header shows the previous conversation to
read; it cannot continue, and **Back to the current conversation** returns to
the one you work in. Only the most recent earlier conversation is kept to
read.

You need edit access to the workflow to open the designer. Only the owner can
activate a version.

Opened from the Diagram tab, the designer does not save. It changes your
unsaved copy of the workflow, the same one you change by hand in the diagram:
each change appears in the diagram at once, the cards it changed are marked for
a moment, and **Undo** takes the whole change back. You save it with **Save as
a new version** when you are happy with it. In a step's panel, **Ask the
designer** opens the designer with a message about that step in the message
box; it is not sent until you finish it and send it.

A new workflow from **Workflows → New workflow** opens empty in the diagram
with the designer, and what you typed is its first message. The designer builds
the steps in your unsaved copy, so you see them appear, and asks at most a couple
of questions about what it could not work out. You save the first version
yourself.

The designer builds a workflow that is your own. It does not use the Computer
browser and does not run code to design a workflow. When something is refused,
it says in one sentence what that means for you and what you can do.

On a service workflow, which only admins change, the designer works the same
way with one difference: a chat never gets admin rights, so the designer cannot
read or check the workflow itself. It works from your unsaved copy and proposes
changes, and the page checks and applies them with your own sign-in. Any problem
shows in the diagram, and you save as usual. The designer needs Workflows turned
on for everyone: where only service workflows are on, it is not offered, and you
change a service workflow in the diagram or as YAML.

In other chats, the designer saves versions itself, after you approve it as
described below.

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
