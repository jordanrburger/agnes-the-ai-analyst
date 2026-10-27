### Fixed
- **A blank chat message is refused instead of being stored and answered with an engine error.** A
  web chat message of only spaces or line breaks, from the owner or a co-driver, now gets an
  `error` frame of kind `message_empty` and a `user_message_nack`; nothing is stored or sent to the
  chat provider. A Slack DM or `@Agnes` mention with no text gets "Type a message for Agnes to
  answer." If the bot's Slack identity is not yet known, mentions ask the sender to retry instead
  of starting a turn with the unstripped mention, including after a bot token replacement.
  Failed or outdated identity lookups cannot restore the previous bot's identity.
  Agent session messages and agent responses refuse
  it with `422`, as before, and now also when the `input` is only byte-order marks and whitespace.
  Team channels also refuse byte-order-mark-only messages before storing them.
  An agent job whose prompt renders blank fails with
  `message_empty` instead of an uncertain dispatch failure. Delegation also refuses blank or
  byte-order-mark-only requests before creating a child session.
