### Fixed
- **A conversation from before a chat runtime switch now says why it can't
  continue.** When an instance moved from the Kai engine to native chat and a
  conversation's files have not been imported yet, sending a message used to
  show "could not finish that answer… ask an admin to check the chat engine"
  with a Resend that could never work. It now says the conversation predates
  the upgrade, keeps its history readable, and asks the person to start a new
  conversation; the error code is `session_awaiting_import` and the app log
  names the exact reason.
