### Fixed
- **A chat open in a second tab shows the question as well as the answer.**
  With the `chat_user_message_echo` switch on, the server sends each saved
  user message to every tab attached to the conversation, and the tab that
  sent it recognises it and shows it once. The switch is off by default and
  an admin turns it on in `/admin/server-config`.
