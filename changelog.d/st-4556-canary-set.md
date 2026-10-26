### Internal

- CI tooling builds a canary set of test files (`scripts/ci/canary_set.py`, rules in `scripts/ci/canary_rules.json`): the whole-surface sweeps plus the files that catch the most real merge-queue incidents per CPU-second within a budget (default 5% of the suite), with a leave-one-week-out validation. Nothing runs it yet.
