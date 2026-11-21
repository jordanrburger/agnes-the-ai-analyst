### Fixed
- **Admin token pages list every token, not only the newest 1000.** Admin →
  People → Tokens and the Access tokens section of a person's admin page now
  load the instance's tokens page by page, so the count is the true total and an
  older active token can be found and revoked there; before, an instance with
  more than 1000 tokens hid the oldest ones, and a person page could say an
  account had never issued a token while one was still valid.
