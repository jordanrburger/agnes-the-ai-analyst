### Added
- **Another system can start a workflow with a signed web call.** A workflow that says `trigger: {webhook: true}` gets a URL and a signing secret when its owner arms it (`agnes workflow webhook-trigger arm`, from a signed-in session; the secret is shown once). The call's JSON body becomes the run's input and reaches agent steps as content, never as instructions. A repeated call starts nothing, at most 60 accepted calls an hour and 3 open runs apply by default, and a call to a paused workflow is dropped, never run later. Handing the workflow over turns the webhook off. Needs `agent_workflows`. Docs: `app/user_docs/workflows.md`.

### Changed
- **`$run.input` in an agent step's task is now content, not instruction.** What a run was started with, including what a parent workflow passes to a nested one, is handed to the agent as content to work on; only `$bindings` is written into the instruction as authored.
