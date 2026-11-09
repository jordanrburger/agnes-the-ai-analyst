### Fixed
- **With `agent_workflows` on, a workflow in the bin no longer stays in `GET /api/workflows` and on `/workflows`.**
  The list now leaves out every trashed workflow, for its owner as well as for a deputy.
- **With `agent_workflows` on, the failed-run notice counts workflows, not runs, and says nothing about a workflow in the bin.**
  One workflow that failed twice reads "A workflow needs a look", and failed runs of a trashed workflow raise no notice.
- **With `cant_answer_reports` off, the Improvement section no longer shows a Data requests tab.**
  The tab, which led to the home page, appears only while the switch is on.
