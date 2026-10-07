### Added

- Durable agent runs behind the new `agent_job_durable_runs` switch (`features.agent_job_durable_runs`, **default off**). With it on, the agent API (sync and background), schedules, webhook triggers and artifact watches create an `agent_run` job together with its run and binding; a gateway-colocated worker starts the turn, hands the job to the gateway hosting the session and frees its slot at once, and the job finishes when the turn ends — with the same answer, schema validation, run status, webhooks and watch relay as before. A sync call that outlasts its `timeout_s` returns `202` for the same job instead of starting a second waiter. Each gateway starts at most 8 such turns at a time; the rest wait in the queue. Off, every producer keeps the existing path unchanged.

### Internal

- New worker job kinds `agent_run` (agent lane, gateway processes only) and `agent-job-sweep` (light lane, every minute: resolves expired bindings, finishes turns whose outcome was recorded but not processed, repairs bindings of jobs finished outside the protocol). `POST /api/jobs` refuses kind `agent_run`. A background run refused by its Spending Mandate now records its run as `cancelled` with `mandate_refused`, as the synchronous path does.
