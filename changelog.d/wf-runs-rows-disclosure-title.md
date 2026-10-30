### Fixed
- **Workflow runs list says what each run is.** Rows read "Live run" or "Test run" instead of a bare "Run" with a Test tag, and a run that waits, is blocked, is of unknown outcome, was rejected or failed says so on its row. A failed row never shows the raw error; open the run for the reason.
- **Workflow activation names the artifact it would share into.** When the destination is an artifact you can open, the acknowledgement text and readiness check show its title next to the id; without access you still see only the id.
