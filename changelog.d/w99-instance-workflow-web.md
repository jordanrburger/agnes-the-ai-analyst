### Added
- **Admins create an instance workflow and grant its job in the web.** **New
  workflow** gains **Run a service app job**: pick an app bound to a service
  account and one of its jobs, choose a schedule or a start by an admin and a
  time limit, and **Create workflow** saves version 1 and grants it that job,
  with no designer chat and no CLI. A job that still runs on its own schedule
  is shown but cannot be picked until its schedule is manual. With only
  `agent_workflows_engine` on, the
  Workflows page offers **New instance workflow** for the same form. An
  instance workflow's **Settings** tab gains **Job grant**: the app and job it
  may start, the service account the job runs as and who granted it, with
  **Change job** and **Revoke**. The page warns when no job is granted or the
  granted job is not the one its definition starts. See
  [Admin guide: instance workflows](/documentation/admin-instance-workflows).
  An admin who tries to create one while `agent_workflows_engine` is off is
  told to turn it on, and a workflow paused by the watcher says it can also
  be one failure that will not go away on its own.
