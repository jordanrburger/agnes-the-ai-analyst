### Changed
- **A small change through the workflow designer takes seconds, not most of a minute.** In a turn from the
  diagram editor the designer now sends only its edit operations and the server checks them against the unsaved
  working copy that came with your message (`working_copy: true` on `workflow_edit_preview` and on
  `POST /api/workflows/{id}/edits/preview`), instead of the model retyping the whole workflow for every check.
  On a client workflow this was 20 of the 35 seconds of a one-line change. The designer's workflow tools are also
  loaded from the start, so it no longer looks them up first.
- **The designer says what it is doing.** While it works, its window reads **Reading the workflow**,
  **Drafting the change**, **Checking the change** and the like instead of only "Thinking…". On the `docker`
  chat provider the chat now also says which tool the agent is starting to write, as the engine provider does.

### Fixed
- **A reload no longer loses work in the workflow designer.** Unsaved changes in the diagram come back after a
  reload in the same tab, the designer opens again and an answer still being written goes on, and its proposed
  change reaches the diagram once. An answer cut off by an update offers **Ask again**, in every chat. See
  [Changing a workflow with the designer](/documentation/workflow-designer).
