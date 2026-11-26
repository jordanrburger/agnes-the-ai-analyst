### Fixed
- **Search finds words with diacritics and Cyrillic letters.** Document search, the
  unified search and the personal knowledge repository cut a query word at the first
  non-ASCII letter ("smlouvě" became "smlouv", "квас" gave no word at all). They now
  split words the way Postgres full-text search does, so Czech, other accented and
  Cyrillic queries match.
