### Fixed
- **What's new no longer requests the news feed when news is turned off.** The
  page asked `/api/news` on every load and logged a failed request; it now
  fetches the pinned news item only when `features.news_enabled` is on.
