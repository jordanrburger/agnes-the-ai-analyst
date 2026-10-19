### Added
- **Team channels in the macOS app.** A Channels section in the rail, below
  Agents, lists your channels as `# name` with "with <agent>" under it, a dot
  for unread messages, an @ when someone mentioned you and "paused" or
  "hidden" when the agent is paused or the history is hidden. New channel
  opens the web. A channel opens in the app: its Team topics (start a topic,
  the open ones, Done team topics with Reopen), the selected topic's messages
  with the agent's answers formatted, Load earlier messages, Mark done, and a
  message box with Send (Cmd+Return) and an "Ask <agent>" choice. Only a
  message that names the agent with its @name, or one sent with that choice
  ticked, asks the agent. While the agent works the topic says who asked and
  offers Stop to the person who asked and to owners and managers; if the
  answer fails, is cancelled or is not published, the topic says so instead
  of waiting forever. New messages appear every 5 seconds while an answer is
  on its way and every 20 seconds otherwise, only while the channel is on
  screen, and a message counts as read only once it has been shown. Channel
  settings open on the web. With an Agnes CLI that predates `agnes channel`,
  the section is not shown.
- **`agnes channel post --file PATH`** reads the message from a UTF-8 file
  instead of the command line, so the text stays out of the process list and
  shell history; it cannot be combined with the text argument. Under
  `--json`, a post the server refused after storing the message (the agent
  is busy, paused, or you may not ask it) now always prints the stored
  message as `message`, so a client can tell "posted, but the agent did not
  answer" from "not posted".
