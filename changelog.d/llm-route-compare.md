### Added
- **Compare a cheaper model with your stored answers before routing to it.** With **Route AI calls by task**
  (`llm_model_routing`) on, a super admin runs `agnes admin telemetry route-compare --purpose session_facets
  --model <model> --sample 50` on the instance itself. `--dry-run` prices the run and calls no model; `--yes`
  starts the run, waits and prints how often the other model gave the stored answer for each compared field,
  the conversations that disagreed (their ids and the fields that differed, never their text), and the cost on
  the other model next to what the task cost in the last 30 days; `--job <id>` shows a run's result later. The
  run replays up to 500 stored session analyses pinned to the model you name, leaves them untouched, never
  retries, and records every call in the LLM ledger under `session_analysis` / `shadow_compare`, which ignores
  routes, so it stays out of `session_facets`' own numbers and out of a route preview. It is
  `POST /api/admin/telemetry/route-compare` (an estimate without `confirm`, a queued run with `confirm: true`)
  and `GET /api/admin/telemetry/route-compare/{job_id}`. Only `session_facets` can be compared for
  now. See `docs/llm-routing.md`.
