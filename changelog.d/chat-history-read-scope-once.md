### Fixed
- **Long conversations with document citations open faster.** Loading a conversation's messages
  worked out the reader's document access once per cited message, each time with its own
  database reads, so a long conversation slowed every other request on the instance while it
  loaded. It is now worked out once per page of messages.
