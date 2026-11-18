### Fixed
- The sign-in `next` parameter now refuses a path that starts with a percent-encoded slash or backslash
  (`/%2F%2F…`, `/%5C…`), so a crafted link can no longer send a signed-in browser to a path the
  application cannot route. A single encoded slash inside a path, such as `/docs%2Fguide`, is still accepted.
