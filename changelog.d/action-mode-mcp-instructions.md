### Fixed

- Agent steps in workflows no longer fail with "the step's agent tried a tool this workflow does not allow" right after the agent answers: the sandbox's start-up read of approved MCP Source instructions is allowed in a workflow step, and the sandbox no longer sends tool-usage telemetry from a step, which the step's restricted mode would also have refused.
