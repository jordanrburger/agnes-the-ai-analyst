### Internal

- CI tooling groups merge-queue failures into incidents (`scripts/ci/mq_incidents.py`): a failure the entry ahead already had is a cascade of that entry, the first entry is the culprit, and each incident is marked flaky or real and whether the full suite alone caught it. `scripts/ci/mq_log_history.py` rebuilds the input from job logs for the days before the Keboola tables. Offline analysis only; nothing changes what runs or gates.
