### Internal
- `CLAUDE.md`, `REVIEW.md` and the test-writing and test-pruning skills now describe the test-value ratchet (`tests/test_test_value_ratchet.py`): CI refuses new tests that assert nothing, copy another test, grep one source file, sleep, start a process or build their own app, and the frozen counts in `tests/test_value_ratchet_frozen.json` only go down.
