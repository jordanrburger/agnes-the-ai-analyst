### Fixed
- **Workflow readiness is red when the instance cannot run agent steps.** An agent
  step runs only on the `docker` chat provider; on the embedded kai-agent engine
  every run was blocked within seconds although readiness was green and activation
  succeeded. Readiness now reports `provider_cannot_confine` for such a workflow,
  so it cannot be activated (behind `agent_workflows`).
