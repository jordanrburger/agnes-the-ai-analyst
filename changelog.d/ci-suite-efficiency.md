### Internal
- CI runs a light lane on a draft pull request: the smoke set on the smallest shards, with no image build and no CLI wheel install. Marking the PR ready (`ready_for_review` now triggers CI) runs the full pull-request lane, and the `full-ci` label still opts a draft into the full suite. The merge queue is unchanged.
- The full suite runs on 10 `test-shard` and 18 `test-pg` jobs instead of 12 and 22, sized from refreshed `.test_durations` (62 000 entries, stale ones pruned) so the slowest job stays near 12 minutes while the suite spends fewer runner-minutes.
- A new `suite-cost` check, part of the required `test` check, fails a pull request that adds more than 5 s of recorded test CPU unless the test file is named with a `CLAUDE.md` exception in `tests/suite_cpu_exceptions.json`.
- The weekly `.test_durations` refresh closes the older refresh pull requests it supersedes instead of leaving them open.
