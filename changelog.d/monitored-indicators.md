### Added
- Shared and personal indicator monitoring with contextual agent assessments in Your numbers, continuing findings in the existing Inbox, and management through the API, CLI and MCP. Existing and new Home pins start personal monitoring; unpinning stops it. Available behind the `monitored_indicators` rollout switch on Postgres-backed instances.

### Fixed
- Metrics on Home correctly handle decimal values returned by a query.

### Internal
- Postgres migration `0566_monitored_indicators` adds indicator sets, evaluations, durable evaluation request keys, observations, findings and personal monitoring state.
