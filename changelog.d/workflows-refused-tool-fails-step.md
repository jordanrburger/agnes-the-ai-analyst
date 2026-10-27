### Fixed
- **A workflow agent step no longer shows green when it tried a tool the
  workflow does not allow.** The attempt now fails with a plain reason naming the
  tool, and the step's `retry` setting applies, even when the agent still
  returned a valid answer. A tool error the agent recovers from does not fail the
  attempt. Behind the `agent_workflows` switch.
