# Editing a workflow in its diagram (W101) — design

Status: proposed for review, 20 Nov 2026. Ticket: Linear TEAG-2297, epic TEAG-889
(agentic workflows). Nothing here is built yet. The build is split into eight
workstreams, W101 A to H (listed at the end), and they are integrated into one
delivery PR.

## Why this exists

A workflow is a definition in the Agnes workflow language (YAML or JSON, schema
`urn:agnes:workflow:v1`, see `docs/workflows.md`). Today a person changes it in
one of two ways: by writing YAML in the Definition tab (W96) or by asking the
designer agent in chat. The Diagram tab only draws the definition.

On 27 Oct 2026 Petr Šimeček decided not to build a drag-and-drop editor: the
process is code, and Agnes draws it so a business user understands it. The PRD
carries that as a non-goal under "Goals and non-goals", in "Run operations" ("we
still do not build a drag-and-drop editor") and under "Deliberately not taken"
("building by hand on a canvas by dragging nodes"). On 19 Nov 2026 Zdeněk Šrotýř
asked for "a nice visual editor, not just YAML", which reverses it. The PRD's
handover table cites decisions register row D6 for the old decision, but D6 is
about BPMN, Jazz and branches; the non-goal has no register row of its own. The
replacement is therefore a new register row (D45), not an edit of D6.

The ticket's proposal is kept: edit directly in the existing diagram. A
definition is a tree (a sequence, branches, parallel branches, loops), not a free
graph, so the diagram can be the editor without a second model of the process.

## The two questions, answered by assumption

TEAG-2297 was blocked on two questions to Zdeněk. On 20 Nov he asked for all
remaining work to start at once, so the design uses these answers. He confirms
them at the end; a different answer changes the workstreams named after each item.

1. **Who edits in the diagram.** The people who own a process and are not
   developers: a workflow's owner and the people the owner made Editors of it (an
   operations or business owner of the process, or a colleague standing in for
   them), plus admins for instance workflows. What each of them may do is exactly
   what they may do today (see [Authorization](#authorization)); the editor adds
   no right. A deputy grant alone does not let a person edit, as today (register
   D8: "a deputy grant, not the Editor role"). If deputies should edit without
   being Editors, that is a change to D8 and to who may save a version, outside
   this design.
2. **What they get stuck on today.**
   - YAML syntax and indentation.
   - References: `$bindings.x`, `$step.output.field`, which ones exist at a given
     step and which kind a field needs.
   - Not knowing which step kinds, actions and fields exist.
   - Asking the designer chat for every small change: rename a step, change a
     recipient, add an approval, change a budget.

## Goals

1. Click a step in the diagram to edit its fields in a side panel. The panel is
   built from a field catalogue served with the language, not hand-written per
   page.
2. A "+" between steps (and at the start and end of every list) inserts a step of
   a chosen kind: agent step, person step, action, decision, steps at the same
   time, repeat, rework block.
3. Move a step (up, down, or to another place) and delete it.
4. Branching (`switch`), parallel branches (`fork`) and loops (`for`, `rework`)
   are edited as structure in the tree: add or remove a case or a branch, change
   a loop's limit.
5. The four everyday changes need no YAML and no chat: rename a step, change a
   recipient, add an approval, change a budget.
6. Every edit is checked by the same validator that checks a saved YAML, in the
   same context as saving, and the diagram always draws what the server returned.
7. Saving makes a new version. It never activates; only the owner does, as today.
8. The designer chat, the YAML view and the diagram never hold two different
   unsaved copies of one workflow.

## Non-goals

- A free canvas: no nodes placed by hand, no stored positions, no edges drawn by
  hand. The layout always comes from elkjs, as today.
- A second model of the process (a graph format, a client-side copy of the
  validator's rules).
- Readiness of unsaved changes. Readiness keeps checking saved versions; see
  [Known gaps](#known-gaps).
- Creating a new workflow in the diagram. New workflows still start from a
  template, the designer chat, YAML or BPMN; the diagram edits a workflow that
  has a saved version.
- Editing on a phone (below 640px). There the Edit action is disabled and says
  why; the designer chat and the YAML editor remain.
- Everything listed under [What stays YAML-only in v1](#what-stays-yaml-only-in-v1).

## What the person sees

Revised on 20 Nov 2026 after the owner tried the first build on a test
instance: there is no Edit mode, and the designer chat is a bubble.

The Diagram tab is the editor. A click on any card, the start card included,
opens a docked `SidePanel` (D37) with that step's fields, or the workflow's own
(About, Starts, Limits, Bindings) for the start card; where the tab is narrower
than 900 pixels the panel opens under the diagram. A selected approval gate
opens the action it guards, at its approval field.

- For a person who may save a version, on the head version, with no run shown
  and a screen at least 640 pixels wide, the fields are live, there is a "+" on
  every insertion point and a ⋯ menu on every step card (Move up, Move down,
  Move to…, Delete).
- Everyone else gets the same panels read-only, each field as text, with the
  reason once in the diagram card's description: a reader, a deputy who is not
  an Editor, the trash, an instance workflow for a non-admin, an older version
  shown ("Edit the newest version" switches to the head), a run shown, a narrow
  screen. An editor on the head starts with no run shown.
- Once the working copy has changes, a bar appears: the version it starts from
  ("Changes to version 7"), the number of problems, Undo and Redo, **Show as
  YAML**, **Edit as YAML**, Cancel, and **Save as a new version**. In a narrow
  pane the YAML actions (on the narrowest, also Undo and Redo) fold into ⋯.
  While there are changes the version and run pickers are held.
- A card or field with a problem carries the problem's mark and its message at
  the field (`field-errors-at-the-field`); a problem that belongs to no step is
  listed in the bar's problem list.
- "+" opens a menu in four groups (an agent does a task; a person answers or
  approves; do something in a connected system, the actions grouped by service;
  control the flow), each kind with an icon and one line on what it does,
  writes marked as needing an approval, and actions this workflow cannot add
  (such as `app.run_job` outside an instance workflow) shown with the reason.

The working copy always starts from the head, so the start-version question of
the first build is gone. The words follow `GLOSSARY.md`: a "step", never a node
or a task; "unsaved changes", never a draft; "Save as a new version";
"activate".

## What can be edited in v1

Fields come from the field catalogue (see [Field catalogue](#field-catalogue)).
Controls are the `FormPage` field kinds through `useFormSections().body`, with
`kind: 'custom'` only for composed pattern editors (a binding picker, output
fields as `EditableRows`).

| Card | Editable in the panel |
|---|---|
| Starts (trigger) and the workflow | Goal, description; trigger: manual, `schedule` (every N minutes or hours, cron, after N minutes), webhook on or off; `budget` (usd, tokens, minutes); `watch.max_failures` |
| Agent step | Title; agent (a binding of kind agent); task (text with references); read-only tools from the contracts; output fields (flat fields: text, number, yes/no, list of text, one of a few words); `budget.usd` |
| Person step | Title; person (a binding of kind person or role); task; answer fields (flat, as above) |
| Action (`call`) | Title; the action (from the contracts this instance offers); each input from the contract: a destination field as a binding of the kinds the contract names (or a fixed value where the contract allows one), a content field as text with references, `sql` as a code field; approval |
| Approval (on an action) | `none`, an agent, a person, or one agent plus one person, each with its binding; a write cannot pick `none` where the contract needs a person (`requires_person_approval`) |
| Decision (`switch`) | Title; each case's condition (text with references, with the plain sentence from `describeCondition` under it); add or remove a case; the default: end, or steps |
| At the same time (`fork`) | Title; add or remove a branch (2 to 8), rename a branch |
| Repeat (`for`) | Title; what it repeats over (`in`, a reference) or `while`; `max_iterations` (1 to 20); `as` |
| Rework block | Title; `max_repeats` (1 to 5) |
| Nested workflow, dedupe (`by`) | Title only; the rest stays YAML-only |

Bindings get their own section in the workflow panel: each binding with its kind
and value, the steps that use it ("Used by 3 steps"), and Add, Change and Remove.
The value is picked with the pattern for its kind where one exists (people
through the workflow person picker, agents from the owner's agents, artifacts and
collections through `ResourcePicker`) and typed and checked for the other kinds.

The four everyday changes:

- **Rename a step**: the step's title (a new language key, see
  [Step titles](#step-titles)). The step's name, which references use, does not
  change.
- **Change a recipient**: the destination field of the action. It shows the
  binding it uses with its resolved value; the person picks another binding of a
  kind the contract allows, or changes the binding's value (the panel says which
  other steps use it).
- **Add an approval**: the action's approval field, or "Add an approval" on an
  action card without one.
- **Change a budget**: the workflow's budget on the Starts card, a step's
  `budget.usd` on the step.

### What stays YAML-only in v1

The panel shows these read-only, as plain sentences where `present.ts` has one,
with **Edit as YAML** and **Ask the designer** beside them.

- A step's `profile`, `sandbox`, `retry` and `checks`; `dedupe_by` and the `by`
  dedupe step; `scope` and `source`.
- Nested workflow steps beyond their title (which workflow, its digest).
- Connected tool steps (`tool.read`, `tool.write`) were YAML-only in W101 for want of a tool
  listing. They are editable now (TEAG-2812): `GET /api/workflows/connection-tools` lists a
  connection's tools, the Action select and the insert menu offer them, the tool is a select
  and `arguments` is drawn from the tool's input schema. What the schema form cannot draw, and
  an argument given as one reference, stays YAML-only.
- The trigger's `form` fields and the Jira `event`; arming a webhook stays in
  Settings.
- The `consents` block.
- The workflow's own `workflow` name.
- Approval stages written as `agent(x) or person(y)` or as a list.
- Output schemas that are not a flat object (nested objects, lists of objects).
- A contract input whose type is not text, a number, yes/no or a list of text.

An edit never drops what the panel does not show: an operation changes only the
field it names, so every other key of the definition stays as it was.

## How an edit is applied: one model, on the server

The editor works on the definition itself, the same JSON object the validator,
the diagram and the engine read. There is no graph format and no client copy of
the language's rules.

**Edit operations.** Each change the person makes is one operation that names
what it changes by step name (step names are unique in a definition and already
the address of a step: `stepKey` in `diagram.ts`, the validator's
`duplicate_step_name`). The working copy is the base version plus the list of
operations. Operations, v1:

| Operation | Effect |
|---|---|
| `set` | Set or clear one field of one step, or of the workflow (`goal`, `trigger`, `budget`, `watch`) |
| `set_binding`, `remove_binding` | Add, change or remove one binding |
| `insert` | Insert a new step of a kind at a slot, with an optional title; the server picks a unique name from the title |
| `move` | Move a step to a slot |
| `delete` | Remove a step (with its own children) |
| `add_case`, `remove_case` | A case of a decision |
| `add_branch`, `remove_branch`, `rename_branch` | A branch of a `fork` |

A slot is a place in one list: the root `do`, a case's `do` or the default of a
decision, a branch of a `fork`, the `do` of a `for`, a `rework` or a `do` group;
and a position in it, after a named step or first.

**Applied on the server.** `POST /api/workflows/{id}/edits/preview` takes the
starting point (a version number, default the head; or a definition or YAML text
for the YAML hand-over), the operations, and optionally the steps whose
reference scope the panel needs. It saves nothing. It answers with:

- the resulting definition (normalized when it is valid, as written when not, so
  the diagram can still draw it);
- every error and warning from `validate_definition`;
- the YAML of the result, rendered by `to_yaml` as `GET /api/workflows/{id}`
  renders a saved version, so the YAML view and the version comparison use one
  renderer;
- the step changes against the base, from `src/workflows/changes.py` (the same
  function readiness uses for "changes against the active version");
- for each operation, whether it applied, and if not, why (a named step no
  longer exists, a slot is gone);
- for each requested step, the references in scope there: bindings with their
  kinds, run variables, and the steps that run before it with their output
  fields. The validator already walks the definition with this scope
  (`_Walk.body`); the preview returns it instead of the browser working it out.

The operations live in a pure module, `src/workflows/edits.py`, next to the
validator. Applying them on the server keeps the rules in one place: a new step's
name, which slots exist, what is in scope, and the body a new step of each kind
starts with. The browser sends the operations after a 600 ms pause, as the YAML
editor already checks as you type, and drops an answer that is older than the
latest request. While a field is being typed, the panel shows the typed value at
once; the diagram follows when the preview answers.

A new step starts with the fields its kind requires left empty, so the validator
names what is missing at its field ("Pick an agent", "Say what the agent does in
this step"). Nothing is filled in silently: a new action that writes has no
approval until the person picks one, because the language requires an explicit
approval on every write.

*Considered and not chosen:* applying operations in the browser and only
validating on the server. It is faster per keystroke, but the browser would need
its own copy of the name rules, the slot rules and the reference scope, which is
the second model this design avoids. The round trip is the one the YAML editor
already makes.

**The diagram knows the addresses.** `diagramModel` (`web/src/features/workflows/diagram.ts`)
already records each card's step name (`stepKey`). W101 D makes it also emit the
slots (between two steps, first in every list, after the last one), so the
diagram can draw a "+" for each, and each step's structural path, so a validator
issue (a path such as `do[2].route.switch[1]…`) lands on the right card and
field.

## Step titles

Renaming a step's name is not safe for a non-developer: the name is what
references use (`$draft.output.text`), and it is also the namespace of a call
step's sent business events (per-step dedupe keys, source `agnes:step:<name>`).
A renamed step with `dedupe_by` would forget what it already sent, and the next
run could send it again.

So the language gets an optional `title` on every step (text, at most 80
characters). The diagram, the plain-language list and the run pages show the
title when there is one and `humanize(name)` otherwise, as today. Renaming in the
editor changes the title only. A new step's name is made once from its first
title (`Draft summary` → `draft_summary`, made unique) and never changes after.
Changing a name stays YAML-only. Definitions without titles are unchanged and
keep their digests.

## Validation

- **The same validator, the same context as saving.** The preview validates in
  the workflow's own context: the workflow's owner (`owner_user_id`), its
  artifact id, the caller as actor, and the instance flag of an instance
  workflow, exactly what `add_version` passes. `POST /api/workflows/validate`
  validates as if the caller were the owner, which differs for an Editor who is
  not the owner (agent profiles are resolved for the owner), so the editor does
  not use it.
- **Saving is blocked while there are errors**, with the reason on the button
  (`disabled-says-why`). Warnings are shown and do not block, as in the YAML
  editor.
- **Saving validates again**: the save sends the resulting definition to the
  existing `POST /api/workflows/{id}/versions`, which runs the validator once
  more. The preview is a convenience, never the gate.
- **Readiness after saving.** After a save the editor shows the note the
  Definition tab already shows ("Version 9 is saved and not active", with Check
  readiness and, for the owner, Activate version 9). Readiness checks with steps
  (`fix.steps`) can mark the cards they name when the editor opens on that
  version, so a missing person or an unready agent is fixed where it is drawn.

## Saving and versions

- **Save as a new version** opens a short confirmation: what changed against the
  base (steps added, removed and changed, from the preview's step changes, in
  plain words), an optional note (the version note, at most 500 characters), and
  the reminder that nothing runs until the owner activates the new version. When
  a destination value changed, it also says that the owner confirms where the
  data goes again when activating (disclosure acknowledgements hash the resolved
  destination values).
- The save uses the existing route with `base_version` set to the head the
  working copy is based on. Saving never activates; the editor has no Activate
  action of its own and links to the owner's existing one.
- **Another save in between.** When the head moved (the designer chat saved,
  another Editor saved, the 10-second refresh found a newer version), the editor
  replays the same operations on the new head through the preview. Operations
  name steps, not positions, so most of them still apply. The editor then says
  "Version 9 was saved while you edited. Your changes are applied to it; 1 no
  longer applies: the step “Notify finance” was removed." and shows the
  conflicting operations, which the person drops or redoes. Nothing is saved
  until the person saves again. A `409` from the save route takes the same path.
- **Undo and Redo** drop and restore the last operation. Delete is undone this
  way, so it offers Undo in its toast instead of a confirm dialog
  (`destructive-confirms`). Cancel with unsaved changes asks first, and leaving
  the page asks first (`unsaved-changes`).

## The designer chat

Revised on 20 Nov 2026: the side-pane designer mode is replaced by a bubble,
and in the bubble the designer proposes changes to the working copy instead of
saving.

- **Ask the designer**, a floating button at the bottom right of the Diagram
  tab, opens the designer chat in a popover (a full-width sheet on a phone)
  with Minimize, which keeps the chat loaded, and Close. `?designer=1` (the
  address readiness fix links use) opens the tab with the bubble open.
- A turn sent from the bubble carries the page's working copy. In that turn the
  designer changes the workflow only with `workflow_edit_preview` (the working
  copy plus edit operations) and never saves; the page applies the proposed
  operations to the working copy as one undoable change, marks the changed
  cards for a few seconds and offers Undo. The person saves as after a hand
  edit. A later proposal in the same turn replaces the earlier one.
- This is a per-turn mode, not a change to the designer profile: a designer
  turn without a working copy (a new workflow from New workflow, "Shall I make
  this a workflow?", a plain chat) still saves with `workflow_update` on the
  head's `base_version`.
- **Ask the designer** in a step's panel opens the bubble with a prepared
  message naming the step by title and name ("Change the step “Notify finance”
  (`notify_finance`): …"); the person edits and sends it.

## The YAML view

- The Definition tab keeps showing saved versions only.
- **Show as YAML** in the edit bar shows the working copy's YAML from the preview,
  read-only, with "Show changes since version N" (`CodeBlock` `compareTo`, the
  same line comparison the Definition tab uses between versions).
- **Edit as YAML** hands the working copy to the existing YAML editor
  (`DefinitionEditor`) with the same base version; the operations end there and
  the YAML text becomes the working copy. **Edit in the diagram** in the YAML
  editor hands it back: the preview reads the YAML text as its starting point,
  and the operation list starts empty from it. A text that does not parse cannot
  be handed back until it does; the editor says which line to fix.
- There is only ever one working copy per page. Stored definitions are normalized
  and their YAML is generated, so comments and formatting are not kept today;
  handing over loses nothing that a save would keep.

## Authorization

- **Who may edit is who may save a version today**: manage level on the workflow
  Artifact (the owner or an Editor), and for an instance workflow an admin
  (`_require_instance_admin_for`). The Edit action shows only to them, as the
  Definition tab's Edit does (`can_manage`, and `isAdmin` for an instance
  workflow); a deputy, a reader and a trashed workflow do not get it.
- The preview route uses the same gate as the save route (`_require_manage` plus
  the instance-admin check). It saves nothing, so its audit posture is
  `exempt:ui_support`, as `POST /api/workflows/validate` is. Saving keeps
  `workflow.version.create`.
- Activation stays owner-only, unchanged.
- The whole editor is under `agent_workflows`, the feature's one switch (register
  D34). While it is off, the preview route answers `404 feature_disabled` and the
  page has no edit mode. No switch of its own.
- An instance workflow is edited with the same editor and `instance` set, so the
  action list holds only what an instance workflow may contain (today one
  `app.run_job` step without approvals); the W99 form stays where it is.

## Field catalogue

The language's JSON Schema has one flat step body: it does not say which keys
belong to which kind, and it has almost no labels. The validator knows the kinds.
So the panel cannot be generated from the schema alone, and writing the fields in
the page would be a second model.

`GET /api/workflows/dsl` therefore also returns an `editor` block, built in
`src/workflows/dsl.py` next to the schema:

- for the workflow and for each step kind, the fields in panel order, each with
  its key, label, one-line help, control (text, multiline, number, select,
  toggle, binding, text with references, condition, output fields, approval,
  code), required, limits and allowed binding kinds;
- the list of keys that stay YAML-only for that kind;
- the kinds a "+" may insert, with their labels as the diagram uses them
  ("Agent", "Person step", "Action", "Decision", …).

A test classifies every step body key (`_STEP_BODY_KEYS`) and every workflow key:
each is in a kind's fields or in its YAML-only list. A new language key then
fails the test until it is placed, so the editor and the language cannot drift
apart silently.

Action inputs come from the action contracts the same route already returns
(inputs with their types, destinations with their binding kinds and whether a
fixed value is allowed, the effect, `requires_person_approval`). Labels and help
for contract inputs are added to the contract's public view only, never to the
fingerprinted definition: a change to `ActionContract.definition()` would change
every contract's fingerprint and turn every saved version's contracts into
drift.

## Untrusted input

The preview body is untrusted (rule 6). It is limited like a definition: at most
256 KB of definition or YAML, at most 500 operations, at most 5 scope requests,
every name checked against the language's name pattern before it is used, and
the YAML parsed by the same strict loader (`parse_definition_text`: no aliases,
no duplicate keys). Text the person types goes into the definition as data and is
checked by the validator like any other definition; the preview never evaluates
an expression.

## Patterns

| Need | Pattern |
|---|---|
| The diagram with insertion points, card menus and problem marks | `FlowDiagram`, extended: slots with a "+" button each ("Add a step after “Draft summary”"), a ⋯ menu per card, a selectable group (fork, loop, rework) and a problem mark per card. An extension of an approved shared pattern (D47 "extend"), with its story, its catalogue row and the run overlay re-checked, as the second consumer; the extension needs the frontend owner's approval (`scripts/dev/ui_review_gate.py`) |
| The step's fields beside the diagram | `SidePanel` `docked` (D37), fields through `useFormSections().body` |
| Output fields, cases, branches, bindings | `EditableRows`, as a `kind: 'custom'` field where it builds one value |
| People, agents, artifacts, collections | `WorkflowPersonPicker`, `ResourcePicker` |
| Problems and conflicts | `Note` with `items` (D62); field errors at the field |
| Delete with Undo; saved | toast (`mutation-feedback`, `destructive-confirms`) |
| Move to… | `DialogShell` with the slots as a `ChoiceList` |
| Leave with unsaved changes | the form guard (`forms.guard`) |

No new pattern file. The kind menu behind "+" is the design system's menu.
Keyboard: the "+" buttons and the card menus are in the tab order in reading
order; Move up and Move down make moving possible without dragging. Dragging a
card onto a "+" is a possible later improvement, never the only way.

## Surfaces and documents

Rule 8 (coupled surfaces): the preview route gets `agnes workflow edit-preview
<id> --ops FILE` and the MCP tool `workflow_edit_preview`, both saving nothing,
plus `docs/api-reference.md`, the endpoint smoke test and the OpenAPI snapshot.
The `editor` block rides on the existing `dsl` route, CLI command and MCP tool.
The delivery PR updates `app/user_docs/workflows.md`,
`app/user_docs/workflow-web.md` and `app/user_docs/workflow-designer.md`, and
`docs/workflows.md` ("The web pages", "The language", "Designer mode"). It adds
one `changelog.d/` fragment for the whole editor. Step titles add to the
language table in `docs/workflows.md`. No new glossary term is planned; if the
edit mode gets a name of its own in the interface, the same PR adds it to
`GLOSSARY.md`.

No migration: versions, activation and the save route are unchanged.

## Known gaps

- **Readiness only after saving.** Budget fit (`budget_redo_unfundable`, a step's
  bound against `budget.usd`), bindings that resolve, agents that are ready and
  consents are readiness checks, not validator checks, so the editor shows them
  only once the version is saved. Later work could run the local readiness
  checks on an unsaved definition; it is not part of W101.
- **No live collaboration.** Two people editing at once each replay on the
  other's save; there is no shared cursor.
- **Phones** get no edit mode in v1.

## Workstreams and delivery

W101 is one task, so it ships in one PR (`CONTRIBUTING.md` → *Dev workflow*).
A to H are workstreams. Each one is built on its own branch or worktree and
integrated on the task branch in this order: A and D can start at once; B and C
follow A; E needs B, C and D; F, G and H need E and can run side by side.

"Needs" is a dependency in the code, not a deployment. Every workstream is
verified on a local instance through `verify-agnes-app`, so none of them waits
for an earlier one to be deployed, and the delivery is not split. The delivery
PR becomes ready for review once all eight are integrated and every "Done when"
below passes on the integrated candidate.

| Workstream | What | Needs | Done when |
|---|---|---|---|
| **W101 A** step titles | `title` on every step in the language (schema, validator, normalized form); the diagram, the plain-language list and the run pages show it; `changes.py` counts a title change as a change of that step; docs | – | A definition with titles validates, draws with them and keeps the old digest when it has none |
| **W101 B** edit operations and preview | `src/workflows/edits.py` (the operations above), `POST /api/workflows/{id}/edits/preview` with result, issues, YAML, step changes, per-operation results and scope; CLI and MCP; API reference, smoke, OpenAPI; limits for untrusted input | A | The operations reproduce the four everyday changes and a replay on a newer head reports conflicts; tests cover each operation and the route |
| **W101 C** field catalogue | The `editor` block on `GET /api/workflows/dsl`; labels and help for contract inputs in the public view only; the classification test for every key | A | Every language key is in a kind's fields or YAML-only list, and contract fingerprints are unchanged |
| **W101 D** diagram edit affordances | `FlowDiagram` extension (slots with "+", card menu, selectable groups, problem marks) and `diagramModel` slots and paths; story, catalogue row, run overlay re-checked | – | The story shows an editable workflow by mouse and keyboard; the run overlay looks as before |
| **W101 E** edit mode: fields | Edit on the Diagram tab; the working copy through the preview; the side panel from the catalogue for the workflow and every step kind (titles, task, agent and person, budget, trigger, approval, action inputs with destinations as bindings); problem marks; Undo and Redo; Save as a new version with the change summary and note; replay on a newer head; the saved note; leave guard; user docs | B, C, D | Rename a step, change a recipient, add an approval and change a budget, each saved as a new version on a local instance without YAML |
| **W101 F** edit mode: structure | Insert with the kind menu (actions from the contracts), Delete with Undo, Move up, Move down, Move to…; decision cases, fork branches, loop and rework settings | E | A step of every insertable kind is added, moved into a branch and deleted, and each result saves |
| **W101 G** references and bindings | "Insert a value" in text fields from the preview's scope; the bindings section (add, change, remove, used by); output and answer fields as rows | E | A task that uses an earlier step's output is written without typing a `$` reference; a binding is added and used in one save |
| **W101 H** YAML and the designer chat | Show as YAML with the comparison; Edit as YAML and Edit in the diagram; the editor in designer mode's diagram pane with replay on the chat's saves; Ask the designer | E | A change made in the diagram, then in the chat, then in YAML ends in versions that each show the other changes, and no unsaved change is lost |

There is one Linear issue per workstream, all in the "Agentic workflows" project
and related to TEAG-2297: A TEAG-2328, B TEAG-2330, C TEAG-2331, D TEAG-2329,
E TEAG-2332, F TEAG-2333, G TEAG-2334, H TEAG-2335. The delivery PR names all
eight.

The delivery PR ships under `agent_workflows` with no switch of its own. It runs
the tests of the files it touches and is checked by running every "Done when"
scenario on the integrated candidate. The approval that the `FlowDiagram`
extension (W101 D) needs from the frontend owner (`scripts/dev/ui_review_gate.py`)
is given in the same PR.

## For the owner to confirm

1. The two assumed answers above (who edits; what they get stuck on).
2. That a deputy edits only when also an Editor (D8 unchanged).
3. Step titles as a language addition (W101 A), instead of renaming a step's
   name with a warning.
4. The YAML-only list for v1.
