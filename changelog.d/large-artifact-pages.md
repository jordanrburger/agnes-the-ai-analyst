### Fixed
- **Links between pages now work inside HTML pages.** A link written in the
  page-link marker form (`agnes-page:` plus a `<meta name="agnes-page-links">`
  code in the head) opens the target page's current reader link, so it keeps
  working after the share link changes; an HTML page without the marker is
  served exactly as before. How to write one:
  [Page links and backlinks](/documentation/artifact-page-links).
