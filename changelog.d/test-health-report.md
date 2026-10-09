### Internal
- A weekly `test-health` workflow reports how many test functions and test files merged PRs added, the suite's recorded CPU minutes from `.test_durations` at both ends of the week, and the merge queue's failure share, in its job summary and a JSON artifact. `scripts/dev/test_health_report.py` produces the same report locally.
