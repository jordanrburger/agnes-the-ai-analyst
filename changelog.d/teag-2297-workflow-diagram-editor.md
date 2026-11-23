### Added
- **Edit a workflow directly in its diagram.** A workflow's Diagram tab is
  now its editor: a click on any step slides its details in over the diagram,
  which keeps its size, with the step moved into view beside the panel. Another
  step switches the panel; ✕, Escape or a click on an empty part of the diagram
  closes it. Whoever may save a version changes the fields there, adds a step
  with **+** (grouped by what it does, with one line each; Action lists the
  systems, such as Jira or Email, each opening its actions with the ones needing
  an approval marked, and **Find an action** finds one across all of them),
  moves or deletes steps (a new action step is titled with its action, and
  each action card shows its system's icon), picks an instance workflow's app
  and job from lists with whether the job is granted,
  changes decisions, parallel branches and repeats, and picks values and
  bindings instead of typing references. A bar with Undo, Redo, Show as YAML,
  Edit as YAML, Cancel and **Save as a new version** appears once something
  changed; the new version runs only after the owner activates it. Every
  change is checked by the same validator as saving, problems show on the
  card and at the field, and someone else's save in between replays the
  changes on the newer version. Readers and older versions get the same
  panels read-only, with the reason. Adding a binding from a field fills
  that field in the same change, so one Undo takes both back, and a new step
  or binding never gets a name the other already uses. See *Editing in the
  diagram* in `docs/workflows.md`.
- **The workflow designer is a bubble that changes your unsaved copy.**
  **Ask the designer** at the bottom right of the Diagram tab opens the
  designer chat in a small window you can minimize or close. Its changes go
  into the same unsaved copy as hand edits: they appear in the diagram at
  once, the changed steps are marked, Undo takes a change back, and nothing is
  saved until you save. The bubble shows the designer's answer, not its notes
  along the way. The designer in other chats, such as a new workflow,
  still saves versions itself. The side-pane designer mode is gone;
  `?designer=1` links open the bubble.
- **A designer conversation that can no longer continue no longer locks you
  out of the designer:** after an update that changed its plugins, the bubble
  quietly starts a new conversation (also **New conversation** in its header)
  and keeps the old one to read under **Show earlier conversation**, and
  `GET /api/chat/sessions?profile=workflow-designer&subject=` now returns the
  newest conversation followed by the latest earlier one with messages.
- **Workflow steps take an optional `title`** (1 to 80 characters), shown in
  the diagram and the step list instead of the step's name; renaming a step
  in the editor changes only its title, so references and per-step dedupe keys
  keep working.
- **`POST /api/workflows/{id}/edits/preview`**, `agnes workflow edit-preview`
  and the MCP tool `workflow_edit_preview` apply edit operations to a workflow
  and check the result in the workflow's own context, as saving would, without
  saving anything. `GET /api/workflows/dsl` (`agnes workflow dsl --json`,
  `workflow_dsl`) also returns the editor's field catalogue, and each action
  contract carries its service, a one-line description and, per input, a
  label, help and control. Action titles are plain verbs, such as "Read Linear
  issues".

### Fixed
- **A start that has the wrong shape is named in plain words.** Choosing "On
  a schedule" with no schedule yet, or a webhook, Jira event or start form
  written wrongly, used to show the validator's raw text such as
  `{'schedule': ''} is not valid under any of the given schemas`; it now says
  what to write, at the schedule field when that is what is missing, in the
  diagram and when a version is saved.
- **A run that a new Jira issue started says Jira.** Its "Started by" read
  "Webhook", and the dialogs that turn the Jira start on and off asked about
  "another system". Run responses carry `started_from: "jira"` for such a
  run.
- **Tabs on a page open only when you pick one.** A tab switches on a click,
  Enter or Space, no longer when focus lands on it. Cancelling "Leave with
  unsaved changes?" gave focus back to the refused tab, which brought the
  warning straight back (Cancel and Escape seemed to do nothing) or, once the
  changes were saved, opened that tab on its own.
- **Screen readers no longer hear that diagram steps can be moved or deleted.**
  Workflow and Space diagrams drop the "use the arrow keys to move the node,
  press delete to remove it" description; a step's own buttons stay in reading
  order.
