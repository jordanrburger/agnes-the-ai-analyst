### Internal

- CI keeps the JUnit report of every test shard for 30 days and, for merge-queue, `main` push and nightly runs, stores one row per test result and the run's changed files in Keboola Storage so test history survives the 7-day artifact expiry. The upload is skipped when its secret is absent and never fails the gate.
