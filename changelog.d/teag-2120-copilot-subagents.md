### Added
- **Chat on the Copilot engine can hand work to a subagent, including the
  agents marketplace plugins ship.** A plugin agent keeps the name it has on
  the default engine (`<plugin>:<agent>`), its instructions apply, and its
  `tools` list can only narrow what the conversation may use. The subagent's
  steps show in the chat, ask for approval like the main agent's, count toward
  the turn's usage, and stop with **Stop**. It always runs on the
  conversation's model. Behind the `copilot_conversations` rollout switch; see
  [Chats](/documentation/chats).
