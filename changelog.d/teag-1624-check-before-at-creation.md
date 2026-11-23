### Fixed
- **An agent made in chat keeps the check you asked for.** When you tell
  Agnes what a new agent should check with you before acting, it now sets
  that check when it creates the agent, so the agent opens with its greeting
  instead of asking again. `POST /api/v1/conversational-agents` and the
  `create_agent_from_conversation` tool accept `check_before` (`writes`,
  `outside`, `deletes`, `every_step`); any other value answers
  `422 invalid_check_before`.
