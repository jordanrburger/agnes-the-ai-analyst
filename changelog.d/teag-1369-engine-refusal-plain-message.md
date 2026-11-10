### Fixed
- **A chat turn the engine refuses shows a plain sentence, not the engine's raw error body.** When the
  chat engine rejected a message with a status other than a conflict or a named rate or budget limit,
  the `engine_error` frame carried the engine's internal validation text, for example
  `engine refused the turn (400): [{"code":"too_small",...}]`. The reader now sees "The engine could
  not accept this message. Send it again, or start a new chat session." and the status and body go to
  the server log only.
