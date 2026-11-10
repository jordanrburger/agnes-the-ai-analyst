### Fixed
- **Instance settings pages load quickly again.** Building the settings list
  no longer re-reads the whole field registry for every value it masks, so the
  settings request costs less than it did before 2026.46.0 added more settings.
