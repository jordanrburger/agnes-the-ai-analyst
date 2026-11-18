### Fixed
- **A question asked from Home or the Ask palette no longer waits for the Copilot sandbox to start.**
  With the Copilot engine, starting to type on Home, or opening the Ask palette, now prepares the
  conversation in the background and the question is sent into it, so the first answer starts in
  about a second instead of three to thirteen. Preparing a conversation now also starts conversations
  that use model routing or a pinned model, not only the lightweight ones. An unused preparation is
  released when you leave, and its sandbox is paused after a minute. Behind the
  `copilot_conversations` rollout.
