# Parameters for app jobs (workflows v2, idea E, first step) — design

Status: accepted, 21 Nov 2026. Ticket: Linear TEAG-2430 (parent TEAG-2414). First consumer: the Power BI
row-rules sync (TEAG-1344), which wants a dry run.

Zdeněk Šrotýř decided three points on 21 Nov 2026: help is the long form of the shorthand (not plain JSON
Schema, not a separate help map); a param the job does not declare is an error at save, in readiness and at
run time, never a warning; the variables are `AGNES_JOB_PARAM_<NAME>` and `AGNES_JOB_PARAMS_FILE`.

## The schema

One parameter schema: the field map the workflow language already writes for a form trigger and an
`output_schema`, compiled by `compile_shorthand` (`src/workflows/shorthand.py`) to a JSON Schema subset.
`src/workflows/param_schema.py` compiles and checks it; later workflow inputs, module inputs and outputs and
template parameters use the same module.

| Kind | Written | Compiles to |
|---|---|---|
| text | `"string"` | `{"type": "string", "maxLength": 4000}` |
| number | `"number"`, `"int"` | `{"type": "number"}`, `{"type": "integer"}` |
| yes/no | `"bool"` | `{"type": "boolean"}` |
| choice | `["full", "delta"]` | `{"type": "string", "enum": [...]}` |
| date | `"date"` (new token) | `{"type": "string", "format": "date"}`, checked as `YYYY-MM-DD` |
| list | `["string"]`, `["date"]`, … | `{"type": "array", "items": …}` |
| object | `{"rows": "int", "note?": "string"}` | `{"type": "object", "properties", "required", "additionalProperties": false}` |
| required | a name without `?`; `name?` is optional | `required: [...]` |
| help | `{"type": "bool", "help": "…"}` (long form) | `"description"` |

Limits: at most 20 params, names `[a-z][a-z0-9_]{0,31}`, objects nested at most 3 deep, help at most 300
characters, the values at most 16 KB as JSON. `any` is refused. `date` joins the shared shorthand, so an
`output_schema` may use it too; a form field still refuses it until workflow inputs move onto this module.

`agnes-config/jobs.json` gains an optional `params` per job. A job with its own schedule may not declare a
required param (`job_params_required_on_schedule`), because a scheduled run passes none.

## Where it is checked

- **Deploy.** `parse_job` compiles `params`; a bad declaration is reported in the deploy answer like any other jobs
  file error (`job_params_invalid`), and the app has no jobs until a deploy fixes it; the deploy itself goes ahead. The compiled schema is stored in `data_app_jobs.params` (`JSON`, not `JSONB`, so the declared order of the params survives for the forms; migration).
- **Save** of a workflow. The validator looks the job's schema up (a resolver in `ValidationContext`, as for agent
  profiles) and checks literal values: an unknown name or a wrong type is an error, a missing required param a
  warning (so the Run an app job wizard can save version 1 first). Only an instance workflow is checked, so a
  person's workflow never learns another app's params. A value that is a reference (`$...`) is checked at run time
  only. A job the validator cannot find is readiness's `job_not_found`.
- **Readiness** re-validates the saved definition, so a redeploy that changed the schema turns it red
  (`definition_invalid`, with the param's path), and a missing required param is red (`job_params_invalid`);
  `job_grants.start_refusal` refuses a person's live run up front.
- **Run time.** `app.run_job` checks the rendered params against the job's current schema before the start;
  a mismatch fails the step with `job_params_invalid` (lasting, so the instance workflow pauses and admins
  are told).
- **Manual run.** `POST /api/data-apps/{slug}/jobs/{name}/runs` takes an optional `{"params": {...}}`; a
  mismatch answers 422 with the problems.

## How params reach the job

The run row keeps the values (`data_app_job_runs.params`, JSONB) and shows them in the run history. The
apps runner writes them as `params.json` next to `config.json`, so the job reads `/data/params.json`
(always written, `{}` when there are none). The job also gets:

- `AGNES_JOB_PARAMS_FILE=/data/params.json`;
- `AGNES_JOB_PARAM_<NAME>` for each value given: text, choice and date as written, numbers as JSON numbers,
  yes/no as `true`/`false`, lists and objects as compact JSON. An optional param that was not given has no
  variable.

Params are not secret. They live in the definition, the run row, the run history and the job's own log.
Credentials stay in the app's secrets, which reach the job through `config.json` as today. Audit records the
param names, not the values.

## Contract fingerprint

`app.run_job` gains an optional `params` input (`schema: object`, control `job_params`). That changes only
this contract's fingerprint, and every activation pinned the old one, so live instance workflows would stop
with `contract_drift`. The contract therefore lists its previous fingerprint (`earlier_fingerprints`,
outside `definition()`), and the drift checks accept it: a definition saved under the old contract cannot
contain `params`, so it means the same. A test recomputes the old fingerprint from the contract without
`params`. Labels and help stay in `public()`, as in W101 C.

## Surfaces (sync-map)

| Surface | Change |
|---|---|
| `jobs.json`, deploy | `params` parsed, compiled, stored |
| REST | `GET /api/data-apps/{slug}/jobs` returns each job's `params`; the run route takes `params`; runs return them |
| CLI | `agnes app jobs run <slug> <job> --param NAME=VALUE … --params JSON\|@FILE` (typed by the job's schema) |
| MCP | `data_app_job_run(slug, job, params)` in both copies (server and the CLI's local MCP) |
| Web, app page | Run now opens a short form when the job declares params |
| Web, diagram editor | the `app.run_job` step panel draws one field per param of the picked job |
| Workflow language | `app.run_job` input `params`; docs, the DSL catalogue and the editor field catalogue |

Not in this step: defaults, help on nested fields, params for workflow inputs, modules and templates.
