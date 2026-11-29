### Internal
- A red nightly `ci.yml` run now hands itself to the post-merge safety net, which re-runs the failures
  (with the `rich-extras` extras when that job failed), bisects to the culprit and opens a revert PR.
- `quarantine-update.yml` runs every weekday: it opens an issue and a pull request quarantining each
  test that failed and passed on the same commit in at least two runs, and comments to the owner on the
  issue when an entry expires. An expired entry no longer fails `tests/test_quarantine.py` for everyone.
