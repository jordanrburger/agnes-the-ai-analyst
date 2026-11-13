### Fixed
- **A report that shows each reader their own numbers now loads them in the
  artifact viewer.** The viewer opened such a report with a read-only data
  token meant for viewing Agnes as another person, so every panel stayed on
  "No data yet." and no refresh started. A reader who opens the report as
  themselves now gets their own data; viewing as another person stays
  read-only. Behind `artifact_viewer`.
