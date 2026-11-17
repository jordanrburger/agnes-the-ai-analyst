### Added

- Settings changes and chat connections from the CLI: `agnes agent settings-change list|show|confirm|decline|undo`, `agnes agent connection list|attach|detach|request-access` and `agnes admin connection-access decide`, plus `GET /api/v1/agent-settings-changes` to list them. Behind `agent_surface_parity`. Confirming or undoing a change needs a full-surface personal token. A Claude connector can read and decline but not attach or confirm. Agent runs can do none of it.
