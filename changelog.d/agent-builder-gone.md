### Changed
- Agents are made with **+** and set up in the agent panel and in the agent's chat on every instance. **+** creates a New agent at once that asks for its job and names itself after it. The panel edits its name, what it is for, instructions, data, connections, schedules and channels, and you change everything else by asking the agent in its chat.
- Agent chat setup, agent conversations and the simple agents list are on by default. An admin can still turn each one off. With agent chat setup on, a person creates, edits and duplicates agents from Claude and the CLI with their own credential, an agent created without a name gets a generated one, and a new agent never reaches more than its creator does. Agent conversations stay off on an instance without the Postgres app-state backend.
- A failed run's **Fix** link opens the agent's chat with the request already written.
- A trigger in the agent panel shows its address, with **Copy**.

### Removed
- The agent builder page, its Advanced settings, Preview and **Save draft** flow, the template gallery, **Save as template** and **Manage templates** on the Agents page, and the `agent_builder_retired` setting. Old `/agents/build` and `/agents/settings` links open the agent's chat. Agent templates stay in the Library and in `agnes agent create --template`.
