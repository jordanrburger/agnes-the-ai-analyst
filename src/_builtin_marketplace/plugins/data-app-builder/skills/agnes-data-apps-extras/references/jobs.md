# Scheduled jobs — `agnes-config/jobs.json`

A hosted app can run commands on a schedule, without anyone having the app
open: a nightly import from another system, rows appended to one of the
app's tables, a cleanup. Each run is a one-off container started from the
app's deployed code. Jobs need the **App jobs** switch on the instance
(`data_app_jobs`); while it is off a deploy still reads and stores the file,
but no new run starts (runs already running still finish and are recorded).

## The file

`agnes-config/jobs.json` in the app's repository is a JSON array:

```json
[
  {"name": "sync", "command": "python sync.py", "schedule": "every 1h", "timeout_s": 900},
  {"name": "rebuild", "command": "npm run rebuild", "schedule": "manual"}
]
```

- `name`: `[a-z][a-z0-9_-]{0,40}`, unique in the file.
- `command`: one string, run with `sh -c` in `/app` (the cloned repository)
  after the app's `keboola-config/setup.sh`; at most 4096 characters.
- `schedule`: `every Nm` (N at least 5) or `every Nh`, `daily HH:MM[,HH:MM]`
  (UTC), `cron <minute> <hour> <day> <month> <weekday>` (UTC, no two runs
  less than 5 minutes apart), or `manual` (only started by hand).
- `timeout_s`: 30 to 21600, default 3600. The run is stopped when it is
  reached and recorded as `timed_out` (exit code 124).
- At most 20 jobs; any other key, or any invalid entry, refuses the whole
  file.

Every prod deploy reads the file at the version it deploys and replaces the
app's jobs with it; a rollback restores the jobs of the version it rolls back
to. A refused file is reported in the deploy answer (`jobs.status: "error"`,
`jobs.error` names the check, for example `job_schedule_too_frequent`), and
the app then has no jobs; the deploy itself goes ahead. A draft has no jobs.
The app still needs its web entrypoint (`keboola-config/nginx` and
`supervisord`): a jobs-only app is not supported.

## What a run gets

- The app's environment: its plain variables, its secrets, `AGNES_URL`, and a
  token of its own as `AGNES_TOKEN`, with the app's data identity (the owner,
  or the service account an admin bound the app to), valid for the run's time
  limit plus ten minutes and deleted when the run ends. Use it exactly as the
  web container does (`server/agnesQuery.ts`, the append route of the app's
  own tables).
- `AGNES_JOB_NAME` and `AGNES_JOB_RUN_ID`, and `PYTHONUNBUFFERED=1` unless
  the app sets its own value.
- The same network as the app: Agnes directly, everything else only through
  the egress proxy (any public host, never private addresses).
- No ports, no ingress, no restart: when the command exits, the run is over.

## Writing a job

- Print a short last line that says what happened (`pushed 1,204 rows`): it
  is the run's summary on the app's page and in `agnes app jobs runs`. The
  log keeps output in the order it arrives, so a program that buffers its
  output has to flush it before exiting; Python runs unbuffered here.
- Exit non-zero on failure; the run is then `failed` with that exit code.
- Make it safe to run twice. Only one run of a job runs at a time, but a
  manual run right after a scheduled one is normal.
- Keep it within `timeout_s`; a long first import can be a `manual` job.

## Running and reading

- `data_app_job_run(slug, job)` / `agnes app jobs run <slug> <job> --wait`
  starts one now (`409 data_app_job_running` while one runs, `409
  data_app_not_running` while the app is stopped or failed).
- `data_app_jobs_list(slug)` lists the jobs with their last run;
  `data_app_job_runs(slug, job)` lists the last runs, and with `run_id` it
  returns one run with `log_tail` (the last 64 KiB it printed).
- A finished run is recorded within about a minute of its container exiting.
