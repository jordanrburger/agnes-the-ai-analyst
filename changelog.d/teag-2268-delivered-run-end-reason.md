### Fixed

- A task run that delivers its result now ends as `completed`, and one that asks a question ends as `waiting_for_input`, in the run API, MCP, CLI, run cards and session analysis. Before, the engine's stop after the yield made these runs read `end_reason: error`, and session analysis counted them as technical failures.
- Session analysis no longer marks a task run's conversation as an abrupt ending because its last message is the tool call that delivered, asked or waited.
