### Added
- **Links between pages now work inside HTML pages.** With the
  `artifact_html_page_links` switch on, a link written in the page-link marker
  form (`agnes-page:` plus a `<meta name="agnes-page-links">` code in the head)
  opens the target page's current reader link, so it keeps working after the
  share link changes; an HTML page without the marker is served as before.
  How to write one: [Page links and backlinks](/documentation/artifact-page-links).
- **Admins can raise the daily version limit of an artifact.** **Versions per
  artifact per day** (`artifacts.limits.max_versions_per_day`, default 200) is
  now editable in Instance settings without a restart. Homepage and page
  versions count together, so an artifact of many interlinked pages can need
  more than the default on its first day.
