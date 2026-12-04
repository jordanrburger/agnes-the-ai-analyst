### Changed
- **Chat runs on the Copilot engine by default on every Postgres instance.** An
  unset `chat.harness` now means `copilot` on Postgres app-state (`claude-code`
  stays the default on DuckDB), and the `copilot_conversations`,
  `agent_job_durable_runs` and `agent_run_cancel` switches are on by default.
  An explicit `chat.harness: claude-code` keeps the Claude engine. Every
  conversation runs on Claude Opus 5.5 unless an administrator sets other
  models in Instance settings → Chat models; tiered routing starts only when the
  three tiers name different models. An agent pinned to an older Claude model
  or Fable runs on the Claude 5.5 model of its family instead of stopping chat
  at startup.
