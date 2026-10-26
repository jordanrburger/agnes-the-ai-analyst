### Added
- **`agnes version`** shows the installed CLI version, the newest version on
  the server (asked right away, not from a cache) and the outcome of the last
  automatic update; `--json` gives the same as a JSON object.

### Changed
- **A new CLI version reaches you within about an hour.** The check that runs
  with every `agnes` command now asks the server at most once an hour instead
  of once a day, so a release no longer waits up to a day, and a second release
  on the same day is no longer skipped.

### Fixed
- An editable (source checkout) install no longer starts a background
  `agnes update` when the server has a newer CLI. That update always failed and
  recorded a failed upgrade in the shared CLI settings.
