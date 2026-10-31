### Fixed
- **Conversation titles are plain text.** Renaming a conversation, or starting one through the API
  with a title, now refuses line breaks, control characters and invisible formatting characters such
  as right-to-left overrides and zero-width spaces (`400 invalid_title`), the same rule agent and
  schedule names follow, so a title can no longer display differently from what it contains.
