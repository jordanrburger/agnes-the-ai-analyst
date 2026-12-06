### Internal
- **CI shards are balanced on times the merge queue measured.** A daily
  `shard-weights.yml` run builds per-test weights from the JUnit reports of the
  three newest green full-suite merge-queue runs
  (`scripts/ci/queue_durations.py`), and `ci.yml` packs the `test-shard` and
  `test-pg` jobs with that artifact; without one, or with the repository
  variable `SHARD_WEIGHTS=committed`, they pack with the committed
  `.test_durations` as before. The weekly `update-test-durations.yml` run and
  its pull request are removed.
