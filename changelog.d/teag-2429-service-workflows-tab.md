### Added
- **Admins see all automation on the Workflows page.** A **Service workflows**
  tab lists the service workflows and, read-only, Agnes's built-in jobs: each
  scheduler row with its schedule, last run, last result and last failure,
  grouped by area (maintenance collapsed), in a section that starts
  collapsed and says how many failed, with a link to the open Inbox
  alert of a failing job. Admins see the built-in jobs on every server: with
  workflows off, `/workflows` shows only them. The
  scheduler now writes its rows and the outcome of each call to
  `scheduler_status.json` beside its last-run file. Also on
  `GET /api/admin/scheduler/jobs`, `agnes admin jobs scheduled` and the MCP
  tool `admin_scheduled_jobs`. See
  [Admin guide: service workflows](/documentation/admin-instance-workflows#the-service-workflows-tab).

### Changed
- **Instance workflows are now called service workflows** in the web, the
  docs and messages, and carry a new service icon on their page and on their
  run cards. A service workflow's page drops the **Waiting for you** tab and
  the Consents section, which could never hold anything for it, and admins
  get **Run from this step** in its runs. CLI commands, flags, MCP tool names and API fields
  keep `instance`.
