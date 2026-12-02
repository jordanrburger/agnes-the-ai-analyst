# Workflow diagram editor (W101) — build plan

Ticket: [TEAG-2297](https://linear.app/keboola/issue/TEAG-2297). Spec:
`docs/superpowers/specs/2026-11-20-workflow-diagram-editor-design.md` (read it
whole before a workstream). One delivery PR; A to H are workstreams integrated
on the task branch `zs/teag-2297-diagram-editor` in waves.

| Wave | Workstreams | Starts after |
|---|---|---|
| 1 | A step titles, D `FlowDiagram` edit affordances | – |
| 2 | B edit operations and preview, C field catalogue | A integrated |
| 3 | E edit mode: fields | B, C, D integrated |
| 4 | F structure, G references and bindings, H YAML and the designer chat | E integrated |

## Rules for every workstream

- Work only in the worktree you were given, on its branch. Commit and push after
  each meaningful step (a usage-limit stop loses anything unpushed). Run each
  `git` command on its own; no `source`, `export` or heredocs in the shell.
- Python: `.venv/bin/python`, `.venv/bin/pytest` (the `.venv` link points at a
  lock-current venv; never create another). Web: from `web/`,
  `corepack pnpm install --frozen-lockfile` once, then `corepack pnpm exec vitest run <files>`,
  `corepack pnpm exec tsc --noEmit -p .`, `corepack pnpm exec oxfmt --check <files>`,
  `corepack pnpm exec eslint <files>`.
- Run only the test files your task touches or adds, plus ruff on changed Python
  files. No lane runs; the integration branch runs one local gate.
- Tests are the exception (`CONTRIBUTING.md`): basic coverage of the new feature
  in the owning test file, a handful of cases, `shared_app` / `seeded_app` style
  fixtures for API tests.
- No comments in code (rule 2). No new environment variable. No new pattern file
  in `web/src/patterns/` (extending an existing one is allowed, D47).
- Words from `GLOSSARY.md`: "step", "unsaved changes" (never "draft" for a
  version), "Save as a new version", "activate".
- Do not touch `web/src/features/workflows/NewWorkflowDialog.tsx`,
  `web/src/features/workflows/templateGallery.ts`, their tests, or
  `web/src/routes/workflows/index.tsx` (another session is changing them).
- Do not write a `changelog.d/` fragment or edit `docs/workflows.md`,
  `app/user_docs/**` or `docs/api-reference.md` unless your workstream lists
  it; report doc notes instead (target file and the change). The integration
  writes the one fragment.
- Generated files (`web/src/api/schema.d.ts`, `tests/snapshots/openapi.json`)
  are regenerated, never hand-merged (D4).

## A — step titles (TEAG-2328)

An optional `title` (string, 1 to 80 characters after trimming) on every step
body, any kind.

- `src/workflows/dsl.py`: `title` in `_STEP_BODY_KEYS` and the schema
  (`type: string`, `minLength: 1`, `maxLength: 80`).
- `src/workflows/validator.py`: `title` allowed for every kind in
  `_ALLOWED_KEYS`; checked (non-blank, at most 80 characters; issue codes
  `step_title_invalid`); copied into each kind's normalized `out` only when
  present, so a definition without titles keeps its digest.
- `src/workflows/changes.py`: a title change marks the step changed (it does
  through `_project` once the key is in the normalized body; confirm).
- Web: `types.ts` step body gets `title?: string`. Wherever a step's display name
  is `humanize(name)` outside `diagram.ts` (`present.ts`, `plain.ts`, the run
  pages: `RunDetail.tsx`, `RunConsole.tsx`, `RunOverlay.tsx`, approval pages),
  use the title when present. `diagram.ts` belongs to D.
- Tests: extend `tests/test_workflows_validator.py` (titles accepted, too long
  and blank refused, digest unchanged without titles) and
  `tests/test_workflows_changes.py` (title change counts); web unit tests where
  a helper changed.
- Doc note for the integration: the language table row for `title` in
  `docs/workflows.md`.

## D — `FlowDiagram` edit affordances (TEAG-2329)

Extend `web/src/patterns/FlowDiagram.tsx` / `flowLayout.ts` with an optional,
off-by-default edit layer; the read-only use (Diagram tab, run overlay) must look
and behave exactly as before.

- New optional props: `slots` (insertion points: id, label for the "+" button
  such as "Add a step after “Draft summary”", placement relative to a node or
  inside a group/list), `onInsert(slotId)`, `cardMenu(id) -> items` (Move up,
  Move down, Move to…, Delete; disabled items say why), `problems`
  (`Record<id, {count, label}>` drawn as a mark on the card), selectable groups
  (fork, loop, rework) through the existing `selectedId` / `onOpen`.
- Layout: slots are laid out by elkjs as small nodes on the edges between steps
  (or as anchors), never positioned by hand; no stored positions.
- Keyboard: "+" buttons and card menus are in the tab order in reading order;
  menus from `@keboola/design`.
- `web/src/features/workflows/diagram.ts`: `diagramModel` also emits `slots`
  (between two steps, first in every list, after the last; every list kind: root
  `do`, decision case `do` and default, fork branches, `for`/`rework`/`do`
  groups) as `{id, list: {path to the list}, after: stepName | null, label}`, and
  each step's structural validator path (`do[2].route.switch[1].do[0]`) in
  `info`, plus a helper that maps a validator issue path to the node id. Card
  titles use the step's `title` when present, else `humanize(name)`.
- Story: a new `Editable` story in `FlowDiagram.stories.tsx`; the catalogue row
  in `web/src/patterns/README.md` mentions the edit layer. Run overlay
  (`RunOverlay.tsx`) unchanged visually.
- Tests: extend `diagram.test.ts` (slots for every list kind, issue path to
  node) and `FlowDiagram.test.tsx` (the "+" and menu render only with the edit
  props; keyboard order).

## B — edit operations and preview (TEAG-2330)

- `src/workflows/edits.py` (pure): `apply_edits(definition, ops) -> (result,
  per_op_results)` with the operations of the spec table (`set`, `set_binding`,
  `remove_binding`, `insert`, `move`, `delete`, `add_case`, `remove_case`,
  `add_branch`, `remove_branch`). There is no rename operation: a step or a
  fork branch (a branch key is a step name) is renamed by `set` of its `title`.
  Slots are `{list: {owner, part}, after}`, shared with D: `owner: null,
  part: "do"` is the root list; with an owner step, `part: "do"` is its own list
  (`do`, `for.do` or `rework.do` by kind), `case:N` is `switch[N].do`,
  `default` the switch default; `after: null` is first in the list. `insert` makes a unique name from the title
  (`Draft summary` → `draft_summary`, `_2`… on clash, pattern
  `^[a-z][a-z0-9_]{0,31}$`) and starts the body with the kind's required keys
  empty. An op that cannot apply (step gone, slot gone, bad field) is reported,
  not raised; the rest still apply.
- `scope_at(definition, step_name)`: bindings with kinds, run variables, and the
  steps that run before it with their output fields, from the validator's walk.
- `POST /api/workflows/{artifact_id}/edits/preview` in `app/api/workflows.py`:
  body `{base_version?, definition?, yaml?, ops: [...], scope_for: [names]}`;
  gate `_require_manage` + `_require_instance_admin_for`; validates through
  `src/workflows/service.py` in the workflow's own context (owner, artifact id,
  caller as actor, instance flag), exactly like `add_version`; answers
  `{definition, valid, errors, warnings, yaml, changes, ops: [{index, applied,
  reason?}], scope: {name: ...}, base_version}`. Limits: 256 KB, 500 ops, 5 scope
  names, names checked against `NAME_PATTERN`, YAML through
  `parse_definition_text`. Audit posture `exempt:ui_support` in
  `src/audit_posture.py`. Under the feature switch like the other routes.
- CLI `agnes workflow edit-preview <id> --ops FILE [--version N]` in
  `cli/commands/workflow.py`; MCP `workflow_edit_preview` in
  `app/api/mcp/foundation_tools.py` (both read-only); the triple-surface row in
  `tests/test_documentation_api_triple_surface.py`; `docs/api-reference.md`
  bullet; OpenAPI snapshot regenerated.
- Tests: a new `tests/test_workflows_edits.py` (each operation, the four everyday
  changes, a replay on a changed head reports what no longer applies) and the
  route in `tests/db_pg/test_workflows_api_pg.py` (manage gate, deputy-only
  refused, owner context, limits, feature off → 404).

## C — field catalogue (TEAG-2331)

- `src/workflows/dsl.py`: `editor_catalogue()` returning `{workflow: {fields,
  yaml_only}, kinds: {agent|call|human|workflow|by|switch|fork|for|rework|do:
  {label, fields, yaml_only}}, insertable: [{kind, label}]}`. A field: `{key,
  label, help, control, required, limits, binding_kinds}`; controls: `text`,
  `multiline`, `number`, `select`, `toggle`, `binding`, `text_with_refs`,
  `condition`, `output_fields`, `approval`, `code`. Panel contents per the
  spec's "What can be edited in v1" table; YAML-only per its list.
- `dsl_description()` (`src/workflows/service.py`) adds `editor`; `DslOut` in
  `app/api/workflows.py` gets the field; OpenAPI snapshot regenerated.
- Contract input labels and help: added to `ActionContract.public()` only
  (`inputs` with `label`, `help`); `definition()` and fingerprints unchanged.
- Tests: a new `tests/test_workflows_editor_catalogue.py` that classifies every
  `_STEP_BODY_KEYS` key and every top-level workflow key into fields or
  YAML-only for each kind, and asserts every contract's fingerprint is unchanged
  by the labels.

## E — edit mode: fields (TEAG-2332)

The web editor shell. New files under `web/src/features/workflows/editor/`
(`useWorkflowEditor.ts` working copy + preview + undo/redo + replay;
`EditBar.tsx`; `StepPanel.tsx`; `fields.ts` catalogue → `useFormSections` field
specs; `SaveVersionDialog.tsx`), wired into `DiagramTab.tsx`.

- Edit on the diagram card (beside Edit with designer) for `can_manage` (and
  admin for an instance workflow); disabled below 640px with the reason; Edit
  starts from the head and asks when the tab shows an older version (spec,
  "What the person sees").
- Working copy = base + ops; `client.previewEdits` after a 600 ms pause, newest
  answer wins; the diagram draws the preview's definition through
  `diagramModel` with D's edit props.
- `SidePanel docked` for the selected step or the workflow (trigger card), fields
  from `client.dsl().editor`; YAML-only keys read-only with Edit as YAML.
- Problem marks on cards and messages at the field; the bar's problem list;
  Save disabled with the reason while there are errors.
- Undo, Redo; Cancel and leaving ask first with unsaved changes.
- Save as a new version: confirmation with the step changes in plain words, an
  optional note, the "nothing runs until the owner activates it" reminder;
  `client.saveVersion` with `base_version`; replay on a newer head or a `409`.
  After saving, the existing saved-version note.
- `api.ts`: `dsl()`, `previewEdits()`; `types.ts` for the answers.
- Tests: `useWorkflowEditor` unit tests (debounce, newest answer wins, undo/redo,
  replay) with a stubbed client.

## F — structure (TEAG-2333)

"+" kind menu (from `editor.insertable` and the contracts; an instance workflow
offers only what it may contain); Delete with Undo in its toast; Move up, Move
down, Move to… (`DialogShell` with the slots as a `ChoiceList`); decision cases
and default; fork branches (2 to 8, rename); `for` (`in`/`while`,
`max_iterations`, `as`) and `rework` (`max_repeats`).

## G — references and bindings (TEAG-2334)

"Insert a value" in text-with-references fields from the preview's `scope`;
the bindings section in the workflow panel (kind, value, "Used by N steps"; Add,
Change, Remove; `WorkflowPersonPicker`, the owner's agents, `ResourcePicker`);
output and answer fields as `EditableRows` (flat fields only).

## H — YAML and the designer chat (TEAG-2335)

Show as YAML (read-only, `CodeBlock compareTo`); Edit as YAML ↔ Edit in the
diagram hand-over with `DefinitionEditor` (one working copy per page); the
designer mode diagram pane uses the editor and replays on `agnes:workflow-saved`;
Ask the designer prefills the chat composer (or opens designer mode with it).

## A2 — titles on run and approval pages

A put titles in the plain-language step list; the diagram gets them through D.
The run pages (`runs.ts` `stepName`, `RunDetail.tsx`), the approval pages
(`approvalModel.ts`, `routes/approvals/$approval_id.tsx`) and the references in
`plain.ts` / `present.ts` (`reference`, `originText`, `inStep`) still show the
humanized name, because they hold a step name without its definition. Done in
the integration, after E, by passing the version's titles to those helpers.

## Integration and delivery

- After each wave: merge the workstream branches into the task branch, regenerate
  generated files, run the touched test files, push.
- Before the first push of code: guards + smoke lane + the PG files of
  `tests/db_pg/test_workflows*` + `corepack pnpm --dir web check` (or its parts).
- Docs in the delivery PR: `docs/workflows.md` (language table, "The web pages",
  "Designer mode"), `app/user_docs/workflows.md` ("In the web app"),
  `app/user_docs/workflow-designer.md`, `docs/api-reference.md`; one
  `changelog.d/` fragment.
- Logic review only: the preview route's gate, owner context and audit posture;
  who sees Edit. `agnes-reviewer-ui` over the web changes.
- E2E on a local instance through the Diagram tab: edit a field, add, move and
  delete a step, save a new version, the YAML round trip; screenshots in the PR.
