### Fixed
- **A conversation waiting on your answer to a question no longer blocks a message in another chat.** Creating a
  conversation already left such a conversation out of your conversation limit, but the moment the message was
  handed to Agnes it was counted again, so the new chat opened and its first message was refused. Both checks now
  count the same conversations: one waiting on a question does not count, one that is running or waiting on an
  approval still does, and so does one with a message queued behind the question.
