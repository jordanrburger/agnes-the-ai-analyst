### Added
- **Artifacts: an admin switch for "Ask Agnes"** — `artifacts.chat.enabled` in
  `/admin/server-config` (and `instance.yaml`), default off, read on every call
  so a save applies without a restart. It is the instance-wide gate for the
  per-artifact companion chat: while it is off no artifact can enable chat,
  no ask-mode embed code is minted and no companion session is created
  (`docs/feature-flags.md`, `docs/artifacts.md` → *Companion chat ("Ask
  Agnes")*).

### Internal
- Migration `0170_artifact_chat` (Postgres-only): `artifacts.chat_enabled` and
  `artifacts.chat_agent_id`, stored through `ArtifactsService.update_settings`
  (Editor level, refused while the instance switch is off, the agent must be
  one the setting user owns) and cleared from every artifact when the agent is
  deleted.
