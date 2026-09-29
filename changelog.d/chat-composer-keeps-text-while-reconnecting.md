### Fixed
- **Sending into a chat that is reconnecting no longer empties the message
  box.** The composer used to clear the moment you pressed Enter, then wait up
  to six seconds for the conversation's connection to come back; when it did
  not, the text reappeared and a "send your message again" line followed, which
  read as the message having been thrown away. The text now stays in the box,
  dimmed and locked, until the connection is really back (a second Enter in
  that window is ignored), and stays there for the retry if it is not. Opening
  another conversation in that window sends nothing and unlocks the box with
  the text still in it. A new conversation's first message still clears at
  once.
- **What you are typing in the chat survives a page reload.** The message box
  is kept per browser tab and restored when the chat page loads, until the
  message has actually gone out. A link that opens the chat with a question
  puts that question in the box instead.
- **A draft recovered after signing in again no longer stops the chat page
  from loading.** Resizing the restored message box ran before the page had
  finished starting and threw.
