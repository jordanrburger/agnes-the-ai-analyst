### Internal
- A red nightly `ci.yml` run now hands itself to the post-merge safety net, which re-runs the failures
  in the environment of the job that failed (exactly `rich-extras`'s install when that job failed),
  bisects to the culprit and opens a revert PR.
- `quarantine-update.yml` runs every weekday: it opens a Linear ticket and a pull request quarantining
  each test that passed on its rerun in at least two runs, and comments on the ticket when an entry
  expires. An expired entry no longer fails `tests/test_quarantine.py` for everyone.
