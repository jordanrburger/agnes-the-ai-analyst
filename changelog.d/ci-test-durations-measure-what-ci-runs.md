### Internal
- **CI shards no longer run at wildly different lengths.** `.test_durations`
  was regenerated with `-n auto` (one worker on a 2-vCPU runner) while the
  eight `test-shard` jobs execute with `-n logical` (two), so pytest-split
  balanced a two-worker run on single-worker timings: predicted shard cost
  agreed to within 7% while the shards themselves spanned 2.65x, 7.4 min to
  16.5 min. Regenerating the file — the obvious fix, tried twice — moved which
  shard was slowest without making any of them faster. The refresh now measures
  the way the shards execute: same worker count, the same extras `ci.yml`
  installs, and `tests/db_pg` in its own pass so a pgserver is not contending
  for the runner during tests whose shards never see one. Simulated against
  per-test timings recovered from a real run, that puts every shard at 12.6 min
  (spread 1.01x), and measuring on two workers halves the refresh job itself.
- **A broken measurement run can no longer poison shard balance.** The refresh
  keeps `|| true` so a flaky test on `main` doesn't block it, but
  `--store-durations` also wrote each failure's cost down as if it were real:
  seven `tests/test_sharepoint_crawler.py` tests that hit the 60 s timeout
  during a since-fixed SIGABRT became the largest entries in the whole file,
  ~490 s of weight for ~8 s of work, all landing in one shard.
  `scripts/ci/merge_test_durations.py` now folds the measurement in, holding a
  non-passing test at its last honest number and pruning entries for tests that
  no longer exist (the file had grown to 36 896 entries with nothing ever
  removed). `tests/test_test_durations_measure_what_ci_runs.py` fails loudly if
  the refresh and the shards drift apart again.
