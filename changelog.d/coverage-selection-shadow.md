### Internal
- **Coverage-based test selection runs in shadow on every PR and merge-queue
  run.** A weekly `coverage-map.yml` job records which tests execute which
  functions; the new non-blocking `coverage-selection-shadow` job in `ci.yml`
  reports what that map would have selected for the diff next to the real
  run's failures. Nothing CI gates on changes.
  `scripts/ci/coverage_select.py --print-pytest-args` prints what to hand
  pytest (whole files only where a rule selects the file, test ids
  otherwise), and `*_test.py` files outside the test tree are never selected.
