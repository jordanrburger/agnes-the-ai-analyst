### Fixed
- **A blank chat message is refused instead of being stored and answered with an engine error.** A
  web chat message of only spaces or line breaks, from the owner or a co-driver, now gets an
  `error` frame of kind `message_empty` and a `user_message_nack`; nothing is stored or sent to the
  chat provider. A Slack DM, `@Agnes` mention or `/agnes` command with no text gets "Type a message
  for Agnes to answer." Agent session messages refuse it with `422`, as before.
