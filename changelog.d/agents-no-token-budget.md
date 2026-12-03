### Fixed
- An agent's conversation is no longer refused with "This conversation has reached its token budget". An agent conversation never ends, so the per-conversation token budget (`chat.max_session_tokens`) no longer applies to it; the daily spend cap and the agent's monthly token budget still do.
