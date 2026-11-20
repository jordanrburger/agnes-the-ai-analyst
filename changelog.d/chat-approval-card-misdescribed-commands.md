### Fixed
- **A chat approval card no longer says "Nothing is changed" about a command that does more than
  look up data.** The card made that promise for anything starting with `agnes query`, so a second
  command on a new line, after `&`, or inside `<(…)` or `${…}` ran under "Look up data?". It now
  makes the promise only for one `agnes query` call with nothing else in it, and never for a
  command the server cut at 2,000 characters. A delete on a later line, in a subshell or through
  `xargs` or `find -exec` is a red **Delete files?** card. A `curl` or `wget` upload is no longer
  "Read from a website?". When the card's title is the agent's own description, or the command
  holds more than one command, the card shows the command itself instead of folding it under
  **Show command**.
