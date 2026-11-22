# New workflow starts in the diagram with the designer — design

Status: approved to build, 22 Nov 2026 (Zdeněk: "Ano, postavit"). Ticket: Linear
TEAG-2455, parent TEAG-2414.

## The problem

New workflow → describe → **Start** only put "Make this a workflow: …" into the
general chat's composer. The general chat then wandered (loaded the designer skill,
read the whole language dump, asked to run code in the Computer browser, or tried
`--instance` with its stack token) and built nothing. The diagram editor (#7897)
and its designer bubble work, but only on a workflow that already has a version.

## The choice: Start creates an empty draft at once (option b)

Option a (a working copy with no workflow, the first Save creates it) does not
work without a second designer: the designer chat is a session whose subject is
a saved workflow (`require_designer_access` needs a `workflows` row and Editor
level), its context names the head version, the edit preview route and the
working-copy bridge key everything on the artifact id and a base version of at
least 1. So **Start creates the workflow right away**, and everything after it is
the editor and the bubble that already exist.

What Start saves is an empty draft, version 1:

```yaml
workflow: every-monday-tell-finance
goal: "Every Monday, tell finance which cloud services cost more than last week"
trigger: manual
do: []
```

The title comes from the description (its first line, at most 80 characters) or
the template's title; the goal is the description when it fits 500 characters,
otherwise a short goal with the description under `description`.

**The one language change.** The top-level `do` may be empty: a workflow with no
steps is valid to save. Readiness adds a red check `no_steps` ("the workflow has
no steps yet: add one"), so an empty draft cannot be activated or test-run.
Nested lists (a decision's case, a loop, a group) still need a step.

## The flow

1. The dialog creates the draft and goes to `/workflows/<id>`, handing the first
   message to that page in memory (never the URL, never storage).
2. The page opens the designer bubble and hands the message to the frame over the
   same-origin bridge (`agnes:workflow-first-ask` in answer to the frame's
   ready message), never in the frame's address, which would put a private
   description in access logs. The chat sends it once the conversation has
   loaded, only when it has no messages yet; a frame takes one per mount, and
   choosing New conversation drops it for good. The message carries the working copy as every
   bubble message does, so the designer proposes steps with
   `workflow_edit_preview` and the diagram applies them; the person sees the steps
   appear, adds steps with "+", and saves version 2 with Save.
3. An example chip sends "Start from the "X" template (workflow template <id>)
   and adapt it to my case." as the first message; the designer reads it with
   `workflow_template_get`. The working copy itself always starts empty, so a
   template whose actions are off here never fails at Start.

## Also in this change

* The dialog loses "Write YAML instead" (YAML stays in the editor: Show as YAML,
  Edit as YAML) and "Run an app job". The YAML dialog has no other caller and is
  deleted; the app-job wizard stays for the Service workflows tab.
* "Restore version K" shows only after the designer itself saved a version in
  this visit, and only while that version is the head. Before, it showed whenever
  the bubble was open on a workflow with two versions.
* The designer's instructions: build a personal workflow by default, never use
  instance mode with a stack token, say a refusal in one plain sentence, never use
  the Computer browser to design, and read action contracts by name
  (`workflow_dsl` gains `contract` and `brief`).
* **New service workflow** (after #7987): the same dialog with `instance`, for an
  admin.
