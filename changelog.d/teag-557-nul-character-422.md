### Fixed
- **A NUL character (U+0000) in a request answers 422 instead of 500.** A `%00` in a URL path or
  query string (`/api/v1/agents/%00`, `/api/knowledge/search?q=a%00b`) is refused before routing, and a
  NUL in a JSON field that would be written to Postgres (a token name, a display name, a collection or
  agent name, a working copy's title or Markdown) is refused when Postgres rejects it. Both answer
  `422 {"detail": "Text cannot contain the NUL character (U+0000).", "error": "nul_character"}`.
  Text stored outside Postgres that already accepted a NUL, such as an artifact's Markdown on
  `POST /api/artifacts`, is unchanged.
