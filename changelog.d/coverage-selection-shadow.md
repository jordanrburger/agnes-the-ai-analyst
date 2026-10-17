### Internal
- **Coverage-based test selection runs in shadow on every PR and merge-queue
  run.** A weekly `coverage-map.yml` job records which tests execute which
  functions; the new non-blocking `coverage-selection-shadow` job in `ci.yml`
  reports what that map would have selected for the diff next to the real
  run's failures. Nothing CI gates on changes.
