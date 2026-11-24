### Fixed
- **A conversation waiting on your answer to a question no longer blocks a message in another chat.** Creating a
  conversation already left such a conversation out of your conversation limit, but the check made when the message
  was handed to Agnes still counted it, so the new chat opened and its first message was refused. That check now
  leaves it out too, unless another message already waits behind the question. A conversation that is running or
  waiting on an approval still counts.
