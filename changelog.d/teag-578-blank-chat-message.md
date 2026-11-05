### Fixed
- **A blank chat message is refused instead of being stored and answered with an engine error.** A
  web chat message of only spaces or line breaks, from the owner or a co-driver, is refused
  before storage or delivery to the chat provider. The local-manager gate emits an `error` frame
  of kind `message_empty`; submissions carrying a client message ID also receive a
  `user_message_nack`. A forwarding producer refuses the message without a local error frame.
  A Slack DM or `@Agnes` mention with no text gets "Type a message for Agnes to
  answer.", and so does `/agnes` with only byte-order marks, before a session starts.
  Agent session messages and agent responses refuse
  it with `422`, as before, and now also when the `input` is only byte-order marks and whitespace.
  Team channels also refuse byte-order-mark-only messages before storing them.
  An agent job whose prompt renders blank fails with
  `message_empty` instead of an uncertain dispatch failure. Delegation also refuses blank or
  byte-order-mark-only requests before creating a child session.
- **Slack mentions wait for the bot's identity.** While the bot's Slack identity is not yet
  known (Slack unreachable at startup, or a bot token replacement still being looked up), an
  `@Agnes` mention gets "Agnes is still connecting to Slack — please resend in a few seconds."
  instead of starting a turn with the unstripped mention; the identity is retried automatically.
  Failed or outdated identity lookups cannot restore the previous bot's identity. Changing only
  the Slack app token, or saving the same bot token again, keeps the resolved identity.
