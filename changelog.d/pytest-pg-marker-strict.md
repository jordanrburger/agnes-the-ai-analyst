### Internal
- Register the `pg` pytest marker in `pytest.ini`. `tests/db_pg/
  test_session_facets_end_to_end.py` sets `pytestmark = pytest.mark.pg`, and
  under `--strict-markers` pytest 9.1 rejects an unregistered marker on a
  module-level `pytestmark` that 9.0 tolerated — collection of that file
  errored, failing every `test-pg` shard on the dependency bump that pulls
  pytest 9.1 in. Nothing selects `-m pg` (the suite picks `tests/db_pg/` by
  path), so the marker is documentary and registering it is the whole fix.
