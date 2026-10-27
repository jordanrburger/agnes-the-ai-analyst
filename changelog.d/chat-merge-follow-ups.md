### Added
- **One answer to messages sent while the agent is answering.** With
  `features.chat_merge_follow_ups_enabled` on, a web chat message that arrives during an answer
  stops that answer at the next safe point (never in the middle of a tool call), its unfinished
  text disappears from the chat, and the agent answers the earlier and the new message together
  in one reply, with the stopped answer's tokens counted in it. Messages waiting behind an answer
  are answered together too. Scheduled, topic and API turns never merge, and the stopped turn is
  recorded as stopped, not failed. Native runner only; off by default
  ([#5724](https://github.com/keboola/agnes-the-ai-analyst/pull/5724)).
