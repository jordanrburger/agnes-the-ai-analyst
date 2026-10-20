### Internal

- CI: the repository variable `PR_SELECTION=coverage` switches a pull request's test selection from the impacted lane to the coverage-based selector (`scripts/ci/coverage_select.py`); unset it keeps today's behaviour. The shards can now run individual test ids, sized by their recorded durations, and the `decide` step summary reports the selector, the selection size and its share of the recorded runtime.
