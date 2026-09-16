### Internal
- `tests/test_data_app_tables_service_unit.py` waits for the debounce state
  it asserts on instead of sleeping 50 ms after the rebuild spy fires; the
  fixed sleep lost a race on loaded runners and dropped unrelated PRs out of
  the merge queue.
