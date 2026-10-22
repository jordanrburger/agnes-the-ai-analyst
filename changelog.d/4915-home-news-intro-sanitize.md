### Fixed
- **`GET /api/home` sanitizes the news intro on read**, the same way it already
  sanitized the overview, so a row saved before the save-time sanitizer existed
  or written by another path cannot reach the React `/home` page as raw HTML
  (#4915).
