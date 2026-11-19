### Fixed
- **Chat says when a message or a conversation is too long, instead of "Failed
  to send" or a Try again that cannot work.** The message box stops a message
  over `chat.max_message_chars`, says how long it is and that long text belongs
  in a file; a message the server still refuses shows the server's reason and
  goes back into the box. A message refused at send time for the daily spend
  cap, the conversation's token budget or the message rate limit says which
  limit it hit the same way, instead of "Failed to send" with Retry. When a turn ends because the conversation no longer
  fits the model's context window, the chat says so and suggests a new chat or
  attaching less, on the Copilot and the Claude harness alike. Copilot now
  recognises a full context from its own signals (static context over budget,
  prompt over budget, provider's "prompt is too long") and records
  `context_exhausted` for the turn, and a Copilot session uses the model's
  known context window instead of 128,000 tokens for every Claude model.
