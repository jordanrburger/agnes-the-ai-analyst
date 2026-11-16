### Changed
- **Messages sent while the agent works show as Waiting, then get answered together, in agents' conversations too.**
  With `features.chat_merge_follow_ups_enabled` on, a message sent mid-answer shows as **Waiting** until the
  agent takes it at its next safe point; the agent then answers it together with what it was doing, unrelated
  tasks in separate parts of one reply. This now works in agents' main conversations and topics and on the
  Copilot harness, not only in the plain chat on the native runner. Stop is unchanged. See
  [Chats](/documentation/chats).

### Fixed
- **An answer you sent a message during keeps all its steps after a reload.** Sending a message while the agent
  was still answering dropped the steps and text it had shown so far from the saved answer, so a reload showed
  it starting mid-sentence.
