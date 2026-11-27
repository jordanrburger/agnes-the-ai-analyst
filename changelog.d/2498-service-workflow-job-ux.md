### Added
- **Change a service workflow's job and activate the version that starts it in one step.** The
  **Change job** dialog says when the active version starts another job than the one you pick, and,
  when the newest saved version starts that job, offers **Grant and activate version N**, so the
  active version never runs without its job. From a terminal: `agnes workflow activate --grant-job
  APP/JOB`; over MCP: `workflow_activate` with `grant_app` and `grant_job`. See
  [service workflows](/documentation/admin-instance-workflows).

### Changed
- **A run that cannot start its app job says why in plain words.** The run, the step and the admin
  alert name the app and the job and what an admin does, instead of a code such as
  `job_not_granted`; the code stays under **Code for support**.
- **The step of an app job says what the job did in one line** ("Job sync of Data sync succeeded:
  synced 42 records") with a link to that job run on the app's page; the raw output is behind
  **Show the step output**.
- **On the app's page, Started by names the workflow** that started a job run, linked to its run, for
  readers who may open it, and "A workflow" otherwise; `agnes app jobs runs` and MCP
  `data_app_job_runs` say the same. The next scheduled run of a job says it is in your own time.

### Fixed
- **The workflow page shows a pause without a reload** when a run ends failed or blocked and pauses
  the workflow.
