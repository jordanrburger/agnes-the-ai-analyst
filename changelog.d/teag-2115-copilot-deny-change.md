### Fixed
- **On the Copilot harness, what you write when you deny a request reaches the agent.** A denial that carries a
  change ("use the 2025 table instead") used to tell a Copilot agent only that the request was denied; the
  agent now gets the change and tries again the way you asked, as on the Claude Agent SDK harness. A denied
  tool call with a change now passes that change to the agent on both harnesses, not only a denied plan.
  Inside the `copilot_conversations` rollout.
