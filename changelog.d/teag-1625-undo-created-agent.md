### Added
- **Take back an agent you just made in chat.** Behind `agent_chat_setup`, the
  card for an agent made in chat offers **Undo**, and asking the agent to take
  it back does the same through the new `agent_creation_undo` tool. It deletes
  the agent for 24 hours after the creation, while nobody has written to it, it is in no channel and has no computer, and
  it has not run (`409 agent_in_use` after that). Routes:
  `POST /api/v1/conversational-agents/{agent_id}/undo` and `/undo-in-chat`.

### Fixed
- **Deleting an agent no longer races a message landing on it.** On Postgres
  instances, `DELETE /api/v1/agents/{agent_id}` and the new Undo wait for a
  message or run that is being written to the agent; a message arriving while
  the delete runs is refused at once as `agent_deleting`, and one arriving
  after it as `agent_deleted` (`409` from `/responses`), instead of being
  stored on a deleted agent.
