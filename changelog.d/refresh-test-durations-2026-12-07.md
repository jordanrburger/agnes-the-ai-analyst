### Internal
- `.test_durations` is refreshed from the merge queue's own measurements (median of three green
  full runs of 7 Dec), for the first time since 26 Sep outside `tests/db_pg`.
- The recorded-time budget of the fast lane (400 s) is removed. The lane has not been a gate
  since the impacted lane became the local one: it runs only behind `--broad-local`, and its
  recorded total moves with runner load and leaves out setup that a test shares with a slower
  test of its file, so the number did not describe the lane's run time. The guards lane keeps
  its budget.
