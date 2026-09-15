### Fixed
- **A non-admin agent-profile caller can now poll their own background job over MCP.**
  `POST /api/v1/agents/{slug}/responses` degrades a long-running run to a
  background job (`202 {"job_id": ...}`), and the owner-scoped
  `GET /api/v1/jobs/{job_id}` REST route to read it back already existed —
  but the only MCP tool that read a job's status/result was `admin_job_get`,
  which requires an admin PAT and reads the separate admin-only worker
  queue. A non-admin caller who kicked off their own agent run had no MCP
  way to check on it. The new `agent_job_get` MCP tool is the non-admin
  counterpart: a single, non-blocking status/result read scoped to jobs the
  caller owns (404, not 403, for anyone else's job — existence is never
  leaked), mirroring the REST route it proxies.
- **Reading a background agent-response job's result is now a real audit
  event.** `GET /api/v1/jobs/{job_id}` (and `agent_job_get` above, which
  proxies it) hands back the agent's actual answer once a job completes —
  the owner's own content, not an ops status blip — so it is now audited
  under `agent.job_read` instead of `exempt:noise`.
