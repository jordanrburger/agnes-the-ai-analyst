### Fixed
- **The CLI no longer says a token that expires within minutes has a day left.**
  With less than a day remaining, the renewal warning, `agnes auth whoami`,
  `agnes update` and the Claude Code status line now state the time in hours
  or minutes ("token expires in 2 hours"), and the status line keeps that
  time current between updates. `agnes auth whoami` and `agnes update` also
  say how long ago a token expired in hours or minutes when it was less than
  a day ago. Wording for a day or more is unchanged.
