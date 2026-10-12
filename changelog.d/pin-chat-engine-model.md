### Added
- **Server config shows the chat model.** The overview's Chat line names the
  model the most recent chat turn ran on and warns when it is not a current
  Claude model; `GET /api/admin/server-config/overview` carries it as
  `chat_model` (Postgres app-state only).

### Changed
- **The deployment module pins the chat engine's model.** The customer-instance
  Terraform module writes `LLM_MODEL_NAME` (`kai_agent_model`, default
  `claude-opus-5-5`) and the Haiku tier for `TITLE_MODEL_NAME` /
  `SUGGESTIONS_MODEL_NAME` (`kai_agent_utility_model`) into the engine's env,
  so an instance no longer falls back to the engine's own older default;
  `kai_agent_env` still overrides it per deployment. Compose and on-prem
  deployments set the same variables by hand — `docs/on-prem-deployment.md`
  → *Pin the chat model*.
