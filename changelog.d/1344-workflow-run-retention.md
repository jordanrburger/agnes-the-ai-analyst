### Added
- **Finished workflow runs can be pruned, and every run leaves an audit record.** The daily retention sweep
  deletes the detail of finished workflow runs older than `retention.workflow_runs_days`. Unset, it keeps runs
  of instance workflows 30 days and people's workflows forever; `0` keeps everything. Open runs, the newest 50
  runs of each workflow and runs something unresolved still points at always stay. Every run that ends writes
  `workflow.run.finish` to the audit log with its version, the identity it ran as, who activated it, the result
  and what it sent, kept for the audit log's own retention. See [Workflows](/documentation/workflows).
