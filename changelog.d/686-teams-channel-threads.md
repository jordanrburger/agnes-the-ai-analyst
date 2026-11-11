### Added
- **Mention Agnes in a Teams channel or group chat.** With the `teams_bot` switch on and the
  Teams app package listing the `team` and `groupChat` scopes, people can @mention the bot in
  a channel post or a group chat an admin has enabled (an Everyone grant on the new
  **Teams channels** resource in Access). A channel post becomes a thread that belongs to the
  person who asked; in a group chat each person has their own conversation. Answers are read
  by everyone there, so reads under a person's own source identity are refused, as in a Slack
  channel thread. Link codes and other notices meant for one person go to a 1:1 chat, never
  to the channel. These conversations show a Teams badge on the web.
