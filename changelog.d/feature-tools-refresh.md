### Fixed
- Turning a feature switch on or off (standing instructions, agent topics and the other switch-gated tools) now reaches an agent's running main conversation at its next turn: the conversation starts a fresh segment so the engine lists the new tool set, instead of keeping the tools it saw when the session started. A session whose tool set did not change is left alone.
