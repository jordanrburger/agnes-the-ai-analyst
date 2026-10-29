### Added
- **An agent you own can clone and push your Personal Knowledge Repository
  from its sandbox, with no credential in the sandbox.** Behind the new
  `scout_runtime` switch (off by default, Postgres only, needs
  `knowledge_repository` and `chat.provider: docker`). The sandbox reaches
  `/api/broker/knowledge-repository` through its relay
  (`$AGNES_KNOWLEDGE_REPOSITORY_URL` inside the sandbox) and Agnes serves the
  owner's repository in-process; a session on someone else's agent is refused
  `knowledge_repository_not_your_agent`, and the first use makes the
  conversation private. A push takes the Repository Writer Lease for the run
  (`agnes:<run id>`) server-side; Agnes renews it every minute while the
  sandbox is live and frees it the moment the run ends, whatever its End
  Reason (a conversation with no run holds it until its TTL lapses or it gives
  it back). A Slack DM conversation, which reads non-private notes only, cannot
  clone. A run holding the lease is not respawned after a sandbox crash: it
  ends and gives the lease back. `holder_ref` values starting with `agnes:` are
  now reserved for these leases (`422 reserved_lease_holder`).
- **An agent's execution profile can set `max_run_minutes`,** how long one
  agent API, schedule or trigger run may take (`agnes agent profile set
  --max-run-minutes`), bounded by `agents.execution.max_run_minutes_ceiling`
  (default 30, so nothing changes until an operator raises it). It applies only
  while `scout_runtime` is on.
- **A `scout` sandbox template:** `docker-sandbox/Dockerfile.scout` builds on
  the chat sandbox image and adds the Scout engine's runtime dependencies,
  `uv` and `gh`, so Scout runs under `docker_egress_mode: none` without
  rebuilding its venv from PyPI. It carries no Scout code. See
  `docs/cloud-chat.md` → *Sandbox templates*.
