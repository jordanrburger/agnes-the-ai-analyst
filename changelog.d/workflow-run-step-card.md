### Changed
- **A workflow run shows each step in a card next to it, with what the step produced and what its agent did.** On
  the Diagram tab, a click on a step of the shown run opens a card under the step instead of a side panel: In this
  run (the step's output, Markdown drawn as text with the exact text one click away, where it came from and where it
  went, attempt and duration), Activity for an agent step (the task, each tool call and the answer, with Open full
  transcript) and Step settings, which shows the step's fields and lets you change them right there: Save as a new
  version and Cancel appear once something changed, and the run on screen keeps the version it ran with. A Design / Run switch above the diagram says whether you see the steps or a run, and
  replaces the "Showing the run of" note.
- **The owner of a workflow can read what an agent did in their workflow's runs.** An agent run that a workflow step
  started without a person starting it (a scheduled run, for example) was readable only by an admin with the right to
  read transcripts. It is now also readable by the person the agent worked for in that run, normally the workflow's
  owner. Nothing else about who may read a transcript changed.
