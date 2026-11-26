### Fixed
- **The CLI no longer says a token that expires within minutes has a day left.**
  With less than a day remaining, the renewal warning, `agnes auth whoami`,
  `agnes update` and the Claude Code status line now state the time in hours
  or minutes ("token expires in 2 hours"); a token that expired less than a
  day ago is reported the same way. Wording for a day or more is unchanged.
