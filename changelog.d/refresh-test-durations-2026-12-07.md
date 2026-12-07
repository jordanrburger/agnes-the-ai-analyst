### Internal
- `.test_durations` is refreshed from the merge queue's own measurements (median of three green
  full runs of 7 Dec), for the first time since 26 Sep outside `tests/db_pg`. The fast lane's
  recorded-duration ceiling goes from 70 to 65 ms, because the queue's weekday scale puts the
  70 ms selection at 420 s of recorded time against the 400 s budget; at 65 ms it is 399 s.
