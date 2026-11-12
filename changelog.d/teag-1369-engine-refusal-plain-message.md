### Fixed
- **A chat turn the engine refuses shows a plain sentence, not the engine's raw error body.** When the
  chat engine rejected a message with a status other than a conflict or a named rate or budget limit,
  the `engine_error` frame carried the engine's internal validation text, for example
  `engine refused the turn (400): [{"code":"too_small",...}]`. The reader now sees "The chat engine
  could not accept this message (HTTP 400). If it happens again, start a new chat session.", and the
  engine's response body goes to the server log only. Agent run cards now classify such a failure by
  its status (refused access, turned down, did not answer) instead of falling back to a generic line.
