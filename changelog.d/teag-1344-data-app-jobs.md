### Added
- **A hosted app can run jobs on a schedule.** With the new `data_app_jobs` switch on (Instance settings → App
  jobs, off by default), an app declares commands in `agnes-config/jobs.json`
  (`[{"name", "command", "schedule", "timeout_s"}]`, at most 20): `schedule` is an interval of at least 5 minutes
  (`every 15m`, `every 2h`), daily UTC times (`daily 05:00`), a `cron` expression or `manual`, and `timeout_s` runs
  from 30 seconds to 6 hours (one hour by default). Every prod deploy reads the file at the version it deploys and
  replaces the app's jobs with the ones it lists, and a rollback brings back those of the version it rolls back
  to; a file that does not validate is reported in the deploy answer (`jobs`) and leaves the app with no jobs,
  without failing the deploy. Every minute the `data-app-jobs-due` worker job starts the jobs that are due, each in
  a one-off container started from the app's deployed code with its secrets, the app's network isolation and
  memory admission, no ports and no restart, and a token minted for that run only: it belongs to the service
  account the app is bound to, or to the app's owner, lives for the run's time limit plus ten minutes and is
  deleted once the run is recorded. It records each run's state (`running`, `succeeded`, `failed`, `timed_out`,
  `lost`), exit code, last line and the last 64 KiB of its output, and stops a run past its `timeout_s`. A job
  runs while its app is running or asleep, not while it is stopped or failed (`409 data_app_not_running`), and one
  run of a job runs at a time (`409 data_app_job_running`). The owner, Collaborators and admins list an app's jobs
  with their last run (`GET /api/data-apps/{slug}/jobs`, `agnes app jobs list`, MCP `data_app_jobs_list`), start
  one by hand (`POST /api/data-apps/{slug}/jobs/{name}/runs`, `agnes app jobs run [--wait]`, MCP
  `data_app_job_run`, audited as `data_app.job_run` with the deployment and its commit; a scheduled start is
  audited the same way with `triggered_by: schedule`) and read the last 50 runs of a job and what one printed
  (`GET .../runs`, `GET .../runs/{run_id}`, `agnes app jobs runs`, `agnes app jobs show`, MCP
  `data_app_job_runs`). The app's page shows its jobs with a **Run now** button, and a service account's page
  gains an Apps section with the last run of each bound app's jobs. When a job of an app bound to a service
  account fails, times out or is lost, every admin gets it in the inbox as a service problem, closed by the job's
  next good run. Off: no new run starts and starting one answers `409 data_app_jobs_disabled`, but runs already
  running are still recorded and their containers and tokens removed. Postgres-backed instances only. See
  `/documentation/data-apps`.
- **A service account can give its apps' jobs job rights.** With App jobs on, an admin ticks **Job rights** when
  creating or editing a service account (`job_scopes` on `POST` and `PATCH /api/admin/service-accounts`,
  `agnes admin service-account create|update --job-right <right>`, `--no-job-rights` to clear): **Manage its own
  groups** (`write:sync-groups`) and **Report service problems** (`write:service-problems`). None is given by default,
  and the change is audited. Each job run's token now carries the token scopes `data-app:<slug>` (data and the app's
  own tables and files, never another app's) plus the job rights of the service account the app is bound to, and
  stops working as soon as its run ends. Two apps bound to the same account get the same job rights. Audit rows of
  group sync writes and service problem reports made by a job name the app and the run. See
  `/documentation/service-accounts`.
- The data-app-builder plugin (1.1.0) explains `agnes-config/jobs.json` to the agent that builds an app
  (`references/jobs.md`).

### Internal
- The apps-runner's `GET /apps` names each container's `kind` (`web`, or `job` with the app's slug and the run id).
