---
title: Changing a workflow with the designer
summary: Ask the designer chat to change a workflow, read what it will save before you allow it, and find out what blocks activation.
section: Building with {{ brand }}
order: 41
requires: agent_workflows
---

## What the designer is

The designer is a chat that belongs to one [workflow](/documentation/workflows). On
every tab of the workflow's page (Design, Runs and Settings, and in Version
history) you open it with **Ask the designer**, or with **Ask the
designer** in the page's ⋯ menu. It keeps the same conversation when you switch
tabs. It is docked at the bottom of the page, under the tab, and stays there
while you work: opening a step's panel never moves or hides it.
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
when you open another step. On the other tabs the header shows what you have
open instead: **About: run …** with the run's state when a run is open on the
Runs tab, **About: runs** on the list of all runs, **About: version N** in Version history, and so on. A question that names nothing, such as "what
happened?", is about that; clear the chip to ask about the whole workflow.
Opening a step or a run only tells the designer where you are; it never makes
the designer change anything by itself. It starts with four suggestions:

- **Explain what this workflow does** sends the question at once.
- **Is it ready to activate?** asks the designer to check the latest saved
  version and say what blocks it.
- **What happened in a run?** asks about the run you have open, or the latest
  one: which step stopped it, why, and what you can do.
- **Add a step after ...** puts an unfinished sentence in the message box and
  selects the part to replace. It is not sent until you finish it and send it.

You have one conversation with the designer for each workflow. **Start over**
in the window's header makes the designer forget it: a **Context cleared** line
is drawn, the designer no longer sees the messages above it, and the messages
stay in the window to read (**Show earlier messages** under the line shows
them again). While it clears, the window says "Clearing the context…"
and nothing else is added to it. It is offered once you have said something since the last start,
and not while the designer is still answering. A long conversation is compacted
by itself as it grows. When it reaches its length limit, the designer starts
over by itself, and the line says so; tell it again what still matters. When
the conversation can no longer continue at all, for example after an update, a
new one is started for you. If the designer cannot open because you already
have as many chats running as you can at once, it says so; choose **Try again**
once one of them has finished.

You need edit access to the workflow to open the designer. Only the owner can
activate a version.

The designer does not save. It changes your unsaved copy of the workflow, the
same one you change by hand in the diagram: each change appears in the diagram
at once, the cards it changed are marked for a moment, and **Undo** takes the
whole change back. When it proposes a change while you are on another tab, the
page opens the Design tab and puts the change there. You save it with **Save
as a new version** when you are happy with it. A link that names a step opens
the designer with a message about that step in the message box; it is not sent
until you finish it and send it.

## While it works

While the designer answers, the window says in words what it is doing:
**Reading the workflow**, **Reading the workflow language**, **Drafting the
change**, **Checking the change**, **Checking what blocks activation**, with how
long the current step has taken and how many steps it has taken so far. A small
change, such as renaming steps or pointing a step at another table, usually takes
well under a minute; building a whole workflow from a description takes longer.

## When the page reloads

A reload, in the same browser tab, keeps your work:

- Your unsaved changes come back, with a note that they are back. The designer's
  changes stay among them, so **Undo** still takes back the designer's last change.
- When the designer was open, it opens again. An answer it was still writing goes
  on where it was, and the change it proposes still reaches the diagram, once.
- When the answer could not go on, for example because {{ brand }} was updated while it
  was working, the window shows what the designer wrote before it stopped and
  says so, with **Ask again** to send your message once more. A change it had
  already put in the diagram stays there.

Saving, **Discard** and leaving the workflow's page clear the unsaved changes as
before; closing the tab clears them too.

## Asking what happened in a run

Ask the designer about a run from any tab, for example "what happened with this
run?" with the run open on the Runs tab, or "what's going on with this job?".
It reads the workflow's runs with your rights: their steps, what each action
sent and each approval, with its decision and the reason it gives. When an
approving agent could not answer, for example, it says so and what you can do
about it. It only reads: it never stops, reruns or settles a run. For a service
workflow it cannot read the runs itself, so it answers from what the page shows
you about the run you have open.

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

## Roles and approvals

The designer binds a role only in one of the forms the editor accepts:
`lead:<unit>`, `manager:<email>` or `responsible:<topic>`. When you name a job
title such as CFO, it binds the person if it knows who it is, or asks you.

A step that changes something outside {{ brand }} needs an approval. When a
person must OK what gets published or sent, the designer puts that person's
approval on the step that does it, so they approve the exact content in one
click. It does not add a separate person step that approves something not yet
produced. A person step stays for a real decision that changes the path, such as
"approve the price fix: yes or no" before drafting; a step after it still
carries its own approval when its content is new to that person. When you ask
it to "ask me to approve it" and nothing is written outside, the person step it
adds answers with a yes or no and an optional note, so the person gets
**Approve** and **Reject** instead of a text field.

When you name the workflow ("call it Weekly report"), the designer renames it
and the name at the top of the page follows as soon as the rename is saved. A
rename asks for your confirmation like any other change of an artifact's
settings; asking for the name it already has changes nothing.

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
