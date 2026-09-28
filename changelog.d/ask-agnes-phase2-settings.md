### Added
- **Artifacts: an admin switch for "Ask Agnes"** — `artifacts.chat.enabled` in
  `/admin/server-config` (and `instance.yaml`), default off, read on every call
  so a save applies without a restart. It has no visible effect yet: it is the
  instance gate for the companion chat that phase 2 of the Ask-Agnes-in-
  Artifacts design adds to the reader menu in a following release
  (`docs/feature-flags.md`, `docs/artifacts.md` → *Companion chat (in progress)*).

### Internal
- Migration `0170_artifact_chat` (Postgres-only): `artifacts.chat_enabled` and
  `artifacts.chat_agent_id`, stored through `ArtifactsService.update_settings`
  (Editor level, refused while the instance switch is off, the agent must be
  one the setting user owns) and cleared from every artifact when the agent is
  deleted. Neither column reaches an API response, PATCH body, MCP argument or
  CLI flag yet.
