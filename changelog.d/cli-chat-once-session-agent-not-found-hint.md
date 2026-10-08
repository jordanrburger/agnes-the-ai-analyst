### Added

- `agnes chat --session <id> --once "<prompt>"` sends one message to an existing conversation and exits with the answer (or `--json` for the raw event list). The conversation is never closed by it, and a turn still running on that conversation is reported instead of retried.

### Fixed

- `agnes chat <slug>` and `agnes agent ask <slug>` now suggest asking an admin to check access to the agent and to chat when the server answers `agent_not_found`, instead of only pointing at `agnes agent list`. The original error and exit code are unchanged.
