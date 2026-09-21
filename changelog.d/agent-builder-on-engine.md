### Changed
- The `/agents` builder conversation now runs as a real chat session on the turn engine: replies stream, the assistant can ask a question (`AskUserQuestion` cards), and it can look at your catalog and knowledge bases before proposing what to ground the agent in. The configuration patch still arrives through the server-side sanitizer and stays an unsaved draft until Save. The session runs as the owner on the owner's default agent, never as the agent being edited. When chat is disabled on the instance or you have no chat grant, the builder answers as before, without streaming. (#2698)

### Added
- `POST /api/chat/sessions` accepts `profile_context` for profiles that take one (today: `agent-builder`), and `POST /api/agents/{id}/builder/engine-reply` parses one engine reply (a `patch`, or a `builder_patch` trailer in `text`) into the builder's turn envelope without writing.
- MCP foundation tool `agent_builder_propose(agent_id, patch)` — the builder conversation's output channel; read-only, same owner check and sanitizer as the REST route, nothing saved until the owner clicks Save.
- Development stub engine: `askuser` (an `AskUserQuestion` round-trip) and `builder` (a reply carrying the `builder_patch` trailer) scenarios.

### Fixed
- An explicitly requested chat profile now wins over the persona of the caller's default agent; a default agent with its own instructions no longer hijacks Studio and builder sessions.
