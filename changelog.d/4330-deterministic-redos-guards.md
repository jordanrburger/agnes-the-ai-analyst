### Internal
- Two linear-time guards no longer fail CI on a slow shard. The query
  fallback's ReDoS tests (`tests/test_query_from_string_literal_guard.py`) run
  on 500,000-character hostile input, which the old backtracking pattern takes
  minutes on, under a 30 s `pytest-timeout` ceiling instead of a 2 s
  wall-clock assertion. The artifact diff's bounded-work test
  (`tests/artifacts/test_diff.py`) records every region handed to
  `difflib.SequenceMatcher` and asserts the per-region and total work stay
  under fixed ceilings, instead of timing the diff.
