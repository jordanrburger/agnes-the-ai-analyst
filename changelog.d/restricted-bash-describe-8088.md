### Fixed
- **A restricted table now shows its access card when the agent queries it in the terminal.** `agnes query` prints a `[restricted]` line on stderr, and the web chat uses it to show the card and hide the figure instead of drawing a zero.
- **The agent no longer calls a table you cannot access an empty slice.** The note for a table you have no access to says nothing about filtered rows, zero or counts.
- **`describe` no longer samples a table you have no access to.** It returns the restriction instead of an empty sample.
- **A data quality entry carries the report's first 3 recommendations** and the counts of recommendations and findings, so the agent can answer "what does the report recommend".
