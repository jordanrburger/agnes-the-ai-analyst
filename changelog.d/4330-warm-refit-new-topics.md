### Changed
- **Routine refits can now add Conversation Topics that last.** With the `session_topic_name_fit_check` switch on, each
  added cluster starts where it helps most instead of on the conversation farthest from the others, which usually stayed
  too small to become a Topic. Each new Topic costs one naming call.
