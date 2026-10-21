### Internal
- **The offline coverage selector no longer selects the whole suite for a
  harness file in `tests/`.** A non-Python file directly in the `tests/` root
  (`quarantine.json`, `test_value_ratchet_frozen.json`, the host scripts) now
  selects only the tests that name it instead of every test under `tests/`; a
  change to `tests/quarantine.json` also selects the test file of every entry
  added, removed or changed, so an un-quarantined test runs on the PR. Data
  files in test subdirectories still select their directory. The roots and the
  quarantine path live in `scripts/ci/selection_rules.json`.
