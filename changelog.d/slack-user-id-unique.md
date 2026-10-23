### Fixed
- **A Slack account can now be linked to only one Agnes account.** Before, the same
  Slack identity could end up on two accounts and the bot then picked one of them
  at random, so a message could run with the wrong person's access. Linking again
  moves the Slack identity to the account that confirms it, and a database
  constraint refuses a second holder. On upgrade, any Slack identity that was
  found on more than one account is cleared from all of them: those people link
  Slack again once. A lookup that still finds two accounts (an instance on the
  frozen DuckDB state) now matches nobody instead of one of them.
