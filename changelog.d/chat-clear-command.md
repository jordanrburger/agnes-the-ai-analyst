### Added
- **`/clear` clears an agent's context without leaving the conversation.** With
  the `chat_clear_command` switch on (off by default), a message that is exactly
  `/clear` is no longer sent to the agent, which used to leave an empty answer
  behind. The conversation's sandbox restarts, a "Context cleared" divider
  appears in the transcript, and from then on the agent is given only the
  messages after it, also after a later sandbox restart. Web chat hides the
  messages above the divider behind **Show earlier messages**; nothing is
  deleted. It works in a main conversation with an agent, in `agnes chat` and in
  `POST /api/v1/sessions/{id}/messages` (a `CONTEXT_CLEARED` event, then
  `RUN_FINISHED`), the composer's slash menu offers it, and it is refused while
  an answer is being written. See [Clearing the context](app/user_docs/clear-context.md).
