### Added
- **Edit a workflow directly in its diagram.** On a workflow's Diagram tab,
  **Edit** (for whoever may save a version) lets a person select a step and
  change its fields in a side panel, add a step of a chosen kind with **+**,
  move or delete steps, change decisions, parallel branches and repeats, pick
  values and bindings instead of typing references, and save the result as a
  new version that runs only after the owner activates it. Every change is
  checked by the same validator as saving, problems show on the card and at
  the field, Undo and Redo step through changes, **Show as YAML** and
  **Edit as YAML** hand the same working copy to the YAML editor, and a save
  by the designer chat or another Editor in between replays the changes on the
  newer version. The designer mode's diagram is the same editor, with
  **Ask the designer** for a step; where the diagram has less room the panel
  opens under it and the rarer buttons move into **⋯**. An Editor who is not
  the owner is told the owner activates the new version. See *Editing in the
  diagram* in `docs/workflows.md`.
- **Workflow steps take an optional `title`** (1 to 80 characters), shown in
  the diagram and the step list instead of the step's name; renaming a step
  in the editor changes only its title, so references and per-step dedupe keys
  keep working.
- **`POST /api/workflows/{id}/edits/preview`**, `agnes workflow edit-preview`
  and the MCP tool `workflow_edit_preview` apply edit operations to a workflow
  and check the result in the workflow's own context, as saving would, without
  saving anything. `GET /api/workflows/dsl` (`agnes workflow dsl --json`,
  `workflow_dsl`) also returns the editor's field catalogue, and each action
  contract input carries a label, help and its control.

### Fixed
- **Tabs on a page open only when you pick one.** A tab switches on a click,
  Enter or Space, no longer when focus lands on it. Cancelling "Leave with
  unsaved changes?" gave focus back to the refused tab, which brought the
  warning straight back (Cancel and Escape seemed to do nothing) or, once the
  changes were saved, opened that tab on its own.
- **Screen readers no longer hear that diagram steps can be moved or deleted.**
  Workflow and Space diagrams drop the "use the arrow keys to move the node,
  press delete to remove it" description; a step's own buttons stay in reading
  order.
