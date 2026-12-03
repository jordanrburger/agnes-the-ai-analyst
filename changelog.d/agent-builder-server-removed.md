### Changed
- Conversations you had with the agent builder now show in your chat list, because no page reopens them any more. They open as ordinary chats: your notes, your standing instructions and steering apply to them, and deleting the agent a conversation was about leaves it in your list with its pin.

### Removed

- **BREAKING** The agent builder's conversation API (`POST /api/agents/{id}/builder/turn` and `POST /api/agents/{id}/builder/engine-reply`) and the `agent_builder_propose` tool are removed. Change an agent with `agent_settings_update` or `agnes agent update`.
