### Fixed
- **A new chat opens in about a second instead of 5 to 25 seconds.** Starting a chat checked
  every connection tool the agent can use one at a time and repeated the same lookups for each,
  so the first message waited for all of it. The lookups are now shared within one check.
