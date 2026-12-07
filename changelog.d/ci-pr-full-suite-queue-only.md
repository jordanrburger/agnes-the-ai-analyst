### Internal
- CI: the repository variable `PR_FULL_SUITE=queue-only` leaves the full suite to the merge queue. A pull request
  that would run all 20 test shards (a full-suite trigger of the coverage selector, a selection too long for the
  test jobs, an unplannable ejection retest, an unclassifiable diff) runs the smoke set, the test files it changed
  and what the selector chose for the rest of the diff, and a selection above 75% of the recorded runtime is cut
  to a seeded 30% sample. The `full-ci` label and an ejection retest whose files do not fit under the cap still
  run the full suite, and the `decide` step summary names the rule that applied. Unset, the default, nothing
  changes, except that `scripts/ci/shard_files.py` now packs an unreadable durations file with equal weights
  instead of stopping the shard job before pytest.
