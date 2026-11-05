### Fixed
- **The semantic auto-draft sweep no longer drafts tables its drafter identity cannot read.**
  The sweep drafts as the non-admin `semantic-drafter` user, so for a table outside that user's stack
  every `schema` and `query` call of the session was refused, and the table came back for another
  try a week later. Such tables are now skipped and counted in the sweep result as `unreadable`.
