### Internal
- Test suite review: about 560 tests no longer wait on fixed sleeps, build their own app, or pass
  without asserting anything; they wait on the real condition, use the shared app, and assert the
  outcome. Several tests that could never fail now run their assertions. The value-ratchet counts
  drop accordingly (fixed sleeps 369 to 7, no assertion 217 to 12, own app 39 to 26, duplicate
  bodies 3 to 0).
