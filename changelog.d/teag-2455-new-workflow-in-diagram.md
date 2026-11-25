### Changed
- **New workflow opens an empty workflow in the diagram with the designer
  building it.** Describe the process (or pick an example) and choose
  **Start**: the workflow is created as an empty draft, its diagram opens with
  the designer beside it, and your description is the designer's first
  message, so you watch the steps appear and can add your own with **+**. You
  save the first version yourself. Before, Start only put "Make this a
  workflow: …" into the general chat, which often built nothing. The dialog no
  longer offers **Write YAML instead** or **Run an app job**; YAML stays in the
  editor (**Show as YAML**, **Edit as YAML**). A workflow may now have no steps
  yet: it saves, and its readiness check blocks activating or test-running it
  until it has one. See [Workflows](/documentation/workflows).
- **The workflow designer reads less and stays on your workflow.** It reads the
  language as a short index and then only the actions it uses
  (`agnes workflow dsl --brief`, `--contract <name>`, MCP `workflow_dsl`
  `brief` and `contracts`), builds a workflow of your own, never tries a
  service workflow's instance mode from a chat, never uses the Computer browser
  to design one, and says a refusal in one plain sentence.
- **The designer is one dock you can place and resize, and it knows where you
  are.** It sits at the bottom of the workflow page or, from its header, on the
  right, where the page gets narrower instead of being covered; drag its edge
  to resize it, and your browser remembers both. Opening a step's panel never
  moves or hides it. Minimized, it is **Ask the designer** in the bottom-right
  corner, which steps aside while the diagram's zoom buttons pass under it.
  **Ask the designer** is no longer repeated in each step's panel: the dock shows **About:** and the open step instead, and a message
  that names no step is about that one (clear the chip to ask about the whole
  workflow). Each message carries your unsaved changes too; opening a step
  never makes the designer change anything by itself.
- **A service workflow's diagram has no People or Agents band.** Every step
  runs an app job, so the diagram is drawn without bands and **Made of** says
  "1 step: it runs an app job" instead of counting agent and person steps.
- **Open app settings from a step that runs an app job.** In a service
  workflow, the step's panel links to the app's variables and secrets, in a new
  tab, for an app you may see.
- **An admin can build a service workflow with the designer.** The designer
  in the diagram proposes changes to a service workflow, and the page checks
  and applies them with the admin's own sign-in, as for a hand edit. The chat
  itself still gets no admin rights.

### Fixed
- **No stray "Restore version N" above the diagram.** With the designer open
  on a workflow with several versions, the button showed even though the
  designer had saved nothing. It now shows only right after the designer itself
  saved a version, to take you back to the one before.
- **Step cards in a workflow diagram no longer spill out of their box.** A
  long kind line such as "Agnes data · Actions" wrapped onto two lines and
  pushed the title and its detail past the card's bottom edge. The kind line
  now stays on one line and ends in "…" with the full text on hover, the title
  keeps at most two lines, and each card is as tall as what it shows, in the
  editor and in a run's diagram alike.
