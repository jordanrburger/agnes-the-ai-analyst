# Workflow pages: one clean pass (TEAG-2414 UX review)

## Problem

On 24 Nov 2026 the product owner looked at the Workflows pages on zs-test. His words: "the workflows / service workflows page feels cluttered; there is information I don't know why it's there, and it is generally hard to work with on it."

A read-only review of `dev-2026.11.10032` found eight problems; he chose to fix all of them.

1. **Facts are repeated.** A workflow page says its state and version three or four times and its steps three times. Its canvas starts halfway down the first screen.
2. **Problems are out of sight.** A readiness problem is row 10 of 12 among OK checks. The step it concerns has no mark, and the page carries no note about it. A workflow failing 3 runs in a row still reads only "Active".
3. **The list hides how things run.** `/workflows` has no last run, next run or failure. State is blank for active rows and "Draft" for most rows, and Owner says "You" on every row.
4. **Settings sit in three places.** One is the "Workflow settings" line over the diagram, one the Settings tab, one Definition. "Waiting for you" and Readiness are nearly always empty tabs.
5. **A failed run does not explain itself.** It says "failed" five times but not who refused, why, or what to do next. It shows a raw step id, and "so far" and "None yet" on a finished run.
6. **Built-in jobs show raw errors.** Their Last failure column shows raw errors under jobs whose last run passed. What a service workflow starts sits in Settings only.
7. **The header and the designer carry too many controls.** The page header holds more controls than D22 allows, and the designer dock has two header bars.
8. **The step panel is cramped and wordy.** It is about 300 × 380 px, with a help sentence under every field and raw `$bindings` in text.

## What changes

### Page shell (`useWorkflowPage`, `DiagramTab`)

- **Header.**
  - The title and the status mark stay.
  - The subtitle is the description, else the goal. It is left out when it only repeats the title.
  - The facts strip goes. In its place is one meta line (`FactLine` style). It carries:
    - the owner, only when it is not the viewer; a service workflow says "Runs as Agnes";
    - how it starts and the next run, for example "Runs weekdays at 8:00 UTC, next Mon 8:00";
    - the version, only when it says something the status does not, for example "version 6 saved, not active";
    - for a service workflow, the granted job, for example "runs broken-sync of Workflow demo sync", linking to the grant.
- **Header actions follow D22:** at most one secondary action, the primary, then ⋯.
  - An active workflow shows Run now. Its help is the button's tooltip, with no separate ⓘ.
  - A draft shows Activate version N. When blocked, its reason shows on hover and focus.
  - The "N checks need attention" link and Check again leave the header. Check readiness again moves into ⋯, and the problem moves into the page note.
- **One page note** (the `notes` slot, `Note items` ordered by urgency, D62). It holds:
  - every red readiness check, its title naming the step by its label from `steps[]`, with "Fix this" (the designer) or the check's own fix link;
  - "The last N live runs failed" when the newest live run failed, with "Open the run";
  - "N approvals or tasks wait for you", with "Open";
  - the existing items: paused, job grant, authority changed, activation not opened.
- **Diagram tab.** The canvas comes right under the tabs.
  - Removed: the Goal/Starts/Made of facts, the loose description paragraph, and the "Workflow diagram" heading with its sentence.
  - Kept: the one line saying why the diagram cannot be changed, when it cannot.
  - The "Run shown" select goes from the default view. A run is shown only from Runs › Show on diagram (the `run` URL param). While shown, a neutral note item says "Showing the run of <time> · Back to the diagram".
  - "What happens, in order" folds into a closed "Steps as a list" section (Preview recipients stays inside it).
  - The settings line over the diagram goes (see Settings).

### Tabs

- The tabs become **Diagram · Runs · Versions · Settings**.
  - **Versions** keeps the URL id `definition`, so old links still open it.
    - Top: the readiness of the shown version (the Readiness tab's content).
    - Then the versions table.
    - Then the YAML of the shown version.
    - `?tab=readiness` (and `&version=N`) opens Versions on that version.
  - **Waiting for you** shows only while something waits for the viewer, with its count in the tab title. The page note links to it.
- **Settings** opens with summaries of what is saved, then the existing sections (principle `settings-overview-outcomes`):
  - **About:** name, goal, description.
  - **Limits:** budget, time, tokens, pause after failed runs.
  - **Used values:** the bindings.
  - "Change…" opens the Diagram tab with the Workflow settings panel open (`?tab=diagram&panel=settings`). The panel stays where the working copy is edited.
  - The "Owner and state" section goes; the header says it.
- **Readiness content** (`ReadinessTab`):
  - Problems come first.
  - Passing checks fold into one line, "11 checks pass · Show".
  - The How column goes. A live probe is said in the row's words ("asked the connection").

### List (`/workflows` and the Admin service workflows table)

- **API.** `WorkflowListItem` gets `last_run`:
  - `last_run`: `{id, status, started_at, finished_at, test}`, the newest live run, or null.
  - `next_run_at`: the next scheduled start of the active version, or null.
  - Both are read in one batch for the listed ids.
- **Columns:** Workflow, Last run, Next run, and Owner (only when some row is not the viewer's).
  - Last run follows D32: the mark appears only for Failed, Needs you or Running; a settled run shows its time.
  - Next run is in the reader's clock, or "When someone runs it" or "When an event arrives".
  - Drafts carry no "Draft" word; their names are in secondary ink. Paused rows show the Paused mark.
  - The default ordering is active first, then last changed.
- **Admin › Service workflows:**
  - The page title loses its count; each section keeps its own.
  - Built-in jobs lose the Last failure column. The last failure's time and text go to Last run's tooltip.
  - A failed last run keeps its Failed mark and alert link (D91).

### Runs (`RunsTab`, `RunDetail`, run API)

- **Runs tab:**
  - The explanation paragraph becomes one short sentence plus an InfoTip by Start test run.
  - The KPI tiles show only when the range holds more than 5 runs.
  - A failed row shows its reason, not "Open the run to see why."
  - Consecutive live failures with the same reason fold ("Failed 3× since 20 Nov", D36).
- **Run detail** reads like an agent run (D38):
  - First, one status line: result · when · how long · cost (cost only when not zero).
  - Then one note: the cause in words and its fixes (Run again, Replay as test run, Run from this step).
  - Then the steps. Activity sits under a closed "Details".
  - Removed: "What is happening" on a finished run, "so far" on a finished run, the duplicate Progress card, and "None yet" on a finished run.
  - A step is named by its title, never its id.
  - Every date uses one format (the shared `Timestamp`).
- **API.** A step stopped by an approval gets `approval: {decided_via, decided_by_name, agent_slug, reason, decided_at}` from `workflow_approvals`. The note can then say "Sender person (zdenek…) refused: <reason>" or "Agent chief-of-staff refused: <reason>".

### Editor (`DiagramEditor`, `StepPanel`, fields)

- **Step panel:**
  - It takes the canvas's full height, and the canvas grows while the panel is open.
  - Field help shows on focus or under an InfoTip, not always.
  - The subtitle "Action, named <id>" becomes the action's kind ("Email action"), with the name on hover.
  - The "To use another action, choose Replace step…" sentence goes.
- **Recipient fields** list only the addresses included. "Add an address…" offers the rest; there are no off switches.
- **Text with values.** A text field holding `$bindings.x` or step outputs shows a plain line under it naming the values used ("Uses: Recipient, Sender person"). No chips inside the textarea.
- **Readiness marks.** A red readiness check marks the steps in its `steps[]` on their cards, the same way an editor problem does. Their panel shows the problem first.

### Designer (`DesignerBubble`)

- One header row: the title, the About chip, New conversation, Show earlier conversation, dock toggle, minimize and close.
- The embedded chat's own title bar (title, ⋯, export icons) is hidden in the dock.

## Out of scope

- Moving the versioned Workflow settings panel out of the editor: it edits the working copy.
- A rich text field with chips.
- Removing Ask the designer from ⋯ (D93 keeps it).

## Decisions recorded

**D95** in `.claude/rules/frontend-decisions.md`: the workflow page's header meta line, the one note, the four tabs, and the run reading.
