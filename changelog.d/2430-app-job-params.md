### Added
- **An app job can take params, and a workflow, Run now and the CLI pass them.** A job declares `params` in
  `agnes-config/jobs.json` in the same shorthand as a workflow's form fields (`"dry_run?": "bool"`,
  `"mode": ["full", "delta"]`, a new `date` type, lists, objects, and `{"type": ..., "help": ...}` for one line of
  help). The job reads them from `/data/params.json` and from `AGNES_JOB_PARAM_<NAME>` variables. An instance
  workflow passes them in its `app.run_job` step, where they are checked at save, in readiness and before each
  start, and the step panel of the diagram editor shows one field per param. **Run now** on the app page opens a
  short form, `agnes app jobs run --param NAME=VALUE` and the `data_app_job_run` MCP tool take them too, and a run
  shows the params it got. An undeclared name, a missing required param or a wrong type is refused. Params are not
  secret. See [Data apps](/documentation/data-apps#params).
