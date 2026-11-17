### Added
- **Deny an action and say what you want instead.** With quick choices on, an approval card in chat has a
  **Something else** box: write "use the 2025 table instead", press **Enter**, and the action is denied and
  the agent tries again your way. The number after the deny key puts you in the box. Until now only a plan
  could be sent back with a change. See [Answering cards with keys](/documentation/answering-cards-with-keys).

### Fixed
- **On the Copilot harness, what you write when you deny a request reaches the agent.** The change used to
  be dropped, so a Copilot agent learned only that it was denied. Both harnesses now also tell the agent that
  such a change comes from you, not from the tool; without that the model took it for an injected
  instruction and did not retry. Copilot behaviour is inside the `copilot_conversations` rollout.
