### Fixed
- **With follow-up merging on, the web chat lets you send while the agent is answering.** With
  `features.chat_merge_follow_ups_enabled` on, text in the box goes out on Enter during an
  answer, so the server can answer both messages together; with the box empty the button still
  stops the answer. Off (the default), the composer keeps Stop as its only action while an
  answer is being written. See [Chats](/documentation/chats).
