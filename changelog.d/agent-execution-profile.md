### Added
- **Per-agent execution profiles** (#2766). An agent's owner can now narrow how
  that agent's runs execute: a sandbox template, extra egress hosts (kai
  engine, E2B backend only), a turn cap, a per-tool timeout and a per-run USD
  budget. `GET|PUT /api/v1/agents/{agent_id}/execution-profile` and
  `agnes agent profile show|set <slug>`. The owner writes (interactive session
  only), an admin may read. The operator bounds every value in `instance.yaml`
  `agents.execution` (`allowed_templates`, `allowed_egress_hosts`,
  `max_turns_ceiling` 200, `tool_timeout_s_ceiling` 3600,
  `run_budget_usd_ceiling` 50). A value above a ceiling is refused `422` with
  a named code, and lowering a ceiling clamps profiles that are already saved.
  Postgres app-state only; on the DuckDB backend the routes answer `501` and
  every run keeps the instance defaults. Saves are audited as
  `agent.execution_profile.update` with the before and after values.
- **A run budget is enforced at the LLM broker.** Once a chat session's priced
  spend reaches its agent's `run_budget_usd`, including rows any API replica
  has priced but not yet flushed to the ledger (a shared per-session counter in
  the coordination backend), the next completion is refused with
  `429 run_budget_exhausted`. There is no `Retry-After`. The check applies to
  both the native runner and the kai engine.
- **The profile reaches every sandbox.** The native runner reads the new
  `AGNES_MAX_TURNS` and a per-agent `AGNES_PER_TOOL_CALL_SECONDS`; its SDK
  cannot time one tool call, so there the tool timeout is a per-turn wall-clock
  allowance (timeout × the turn's tool-call budget). The docker
  provider picks the template's image from the new `chat.docker_images`
  mapping. The kai engine's session JWT carries a `sandbox_profile` claim
  `{template, allow_out, max_turns, tool_timeout_ms, turn_budget_usd}`, and
  only when the agent has a profile. The apps-runner kai sandbox gateway maps
  `templateID` through the new `KAI_SANDBOX_IMAGES` (a JSON name-to-image
  map). Once that map is set, an unmapped template is refused `400` instead of
  being served the default image. `KAI_SANDBOX_DEFAULT_TEMPLATE` (default
  `kai`) names the label that selects `KAI_SANDBOX_IMAGE`, and warm-pool
  spares serve default-image creates only.
