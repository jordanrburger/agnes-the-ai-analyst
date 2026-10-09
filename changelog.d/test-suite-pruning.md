### Internal
- Removed tests that could not fail or duplicated a kept test, each one proven by a production mutation that a surviving test catches. Near-identical tests are merged into parametrized tables, and weak assertions are replaced by behaviour assertions.
- A ratchet (`tests/test_test_value_ratchet.py`) stops new tests that assert nothing, copy another test's body, or grep one source file for a string. Existing cases are frozen per file in `tests/test_value_ratchet_frozen.json` and the counts only shrink.
