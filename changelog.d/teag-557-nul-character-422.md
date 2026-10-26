### Fixed
- **A NUL character (U+0000) in a request answers 422 instead of 500.** A `%00` in an Agnes URL path or
  query string is refused before routing, and a NUL in a JSON field that Postgres cannot store (a
  token name, a display name, a working copy's title or Markdown) is refused when Postgres rejects
  it. Both answer `422 nul_character`. A data app's own paths and query strings and the artifacts
  reader host's URLs are not checked; artifact Markdown on `POST /api/artifacts` still accepts a NUL.
