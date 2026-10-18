### Added
- **Issue reports mirrored to a Google Chat webhook arrive as a card.** The card
  shows the number, title, reporter, excerpt, page and version, with an
  **Open in Agnes (admin)** button and, when the report has a screenshot, a
  **Screenshot** button. The Screenshot button opens a signed link that needs
  no login and expires after 30 days, so everyone in the channel can see the
  picture, not only the reporter and admins. Other webhooks keep the plain-text
  summary. See `docs/issue-reporting.md`.

### Fixed
- **Signed links no longer appear in full in the access log.** The bundled
  Caddy access log, and the app's own logs, now mask the signature of the
  signed issue file and screenshot links and the token of shared agent file
  links. Before this, anyone able to read the logs could rebuild such a link
  and open the file without signing in.
