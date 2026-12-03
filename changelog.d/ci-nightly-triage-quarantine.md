### Internal
- A red nightly `ci.yml` run now hands itself to the post-merge safety net, which re-runs the failures
  in the environment of the job that failed (exactly `rich-extras`'s install when that job failed),
  bisects to the culprit and opens a revert PR.
- `quarantine-update.yml` runs every weekday: it opens a Linear ticket and a pull request quarantining
  each pytest or vitest test that failed and then passed on the same commit in at least two CI runs
  within 14 days (a pass on the queue's rerun, or a pull request run re-run to success), and comments
  on the ticket when an entry expires. An expired entry no longer fails `tests/test_quarantine.py`
  for everyone.
- `tests/quarantine.json` now covers vitest: a quarantined vitest test is skipped in pull request and
  merge-queue runs.
