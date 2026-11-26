### Fixed
- **Agent token, service account, source connection and display names are now
  bounded plain text.** An agent token name (`POST /api/v1/agents/{id}/tokens`)
  and a source connection name (create and rename) follow the token name rule:
  at most 200 characters, no line break, control character or invisible
  formatting character such as a bidi override (`422`), and not blank (`400`).
  A service account name and a display name (`PATCH /api/me/display-name`,
  `PATCH /api/users/{id}`) are held to 120 characters of plain text. The token
  name a browser sign-in of `agnes auth login` sends is made plain and clipped
  to 80 characters instead of being stored as sent, so an odd hostname never
  fails the sign-in. Names stored before this change keep their names.
