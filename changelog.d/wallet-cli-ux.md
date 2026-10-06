### Added
- `agnes agent ask --background` starts a run and prints its job and run ids without waiting, `agnes agent job <job-id> [--wait]` fetches a background run's answer, and every `agent ask` now sends and prints an idempotency key (`--idempotency-key` to reuse it) so a lost response can be retried without starting another run.

### Changed
- A refused credential now says why and what to do: the 403 on spending routes and other human-only routes carries a code (`stack_surface_credential`, `agent_pat_not_allowed`, `sandbox_credential_not_allowed`, `interactive_session_required`, ...) and a message, and the CLI prints the remedy with a link to your instance. The token `agnes auth login` stores is unchanged.
- `agnes agent ask`, `runs` and `run show` resolve a slug through the list of agents you can use, so an agent shared with you works by its slug; an ambiguous slug lists owner, name and id. `agnes agent list` no longer points at `agnes agent create`, which needs a browser session.
- Agent Wallet documentation names `wallet_paid_fetch` (`paid_fetch` on the native runner), says sandbox `curl` to merchants is blocked, that a quote reserves nothing, and which token `agnes wallet mandate create` needs.

### Fixed
- Pressing Ctrl-C while `agnes agent ask` or `agnes agent job --wait` polls now prints the job id and says the run keeps going, instead of a traceback; an agent reference with surrounding whitespace is trimmed before it is resolved.
- `agnes agent ask` and the other agent runtime commands now prefer your own agent when a shared one has the same slug, match shared agents by the slug shown in the web UI (`GET /api/v1/agents` adds `owner_slug` on shared rows), bound each job poll by `--timeout`, print the failed job as JSON with `--json`, print an exact retry command, and refuse references that are not a single name or id.
