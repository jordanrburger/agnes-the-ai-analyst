### Internal
- `tests/test_worker_runtime.py` no longer crashes, errors out or hangs its
  pytest-xdist worker. Its fake job repositories shared one DuckDB cursor
  across the worker runtime's threads, and the stale-lease test ran a
  statement on it outside the jobs lock, which surfaced in CI as a segfault or
  `_duckdb.Error: Invalid argument` and locally also as a deadlock no test
  timeout can interrupt. Each fake now builds its own repository per call, as
  `app/worker/runtime.py::_jobs_repo` does. Tests that assert what the worker
  did with a job also wait for that outcome before cancelling the worker,
  instead of failing whenever a slow runner has not reached it within the
  fixed 0.3-0.5 s window. The tests asserting that a webhook did NOT fire now
  wait for, and assert, positive evidence that the job reached the finalize
  call at all, so a cancel landing before it can no longer make them pass
  without exercising anything.
