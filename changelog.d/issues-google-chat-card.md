### Added
- **Issue reports mirrored to a Google Chat webhook arrive as a card.** The card
  shows the number, title, reporter, excerpt, page and version, with an
  **Open in Agnes (admin)** button and, when the report has a screenshot, a
  **Screenshot** button. The Screenshot button opens a signed link that needs
  no login and expires after 30 days, so everyone in the channel can see the
  picture, not only the reporter and admins. Other webhooks keep the plain-text
  summary. See `docs/issue-reporting.md`.
