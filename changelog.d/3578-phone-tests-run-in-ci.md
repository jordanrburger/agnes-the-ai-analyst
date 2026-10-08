### Internal
- **The phone-layout tests now run in CI instead of skipping.** CI never
  installed a browser, so `tests/test_phone_width_layout.py`,
  `tests/test_phone_width_pages.py` and `tests/test_rc_ui_offenders.py` skipped
  on every run and passed whatever they found. The shard that holds them now
  installs Chromium and sets `AGNES_REQUIRE_BROWSER`, which turns a missing
  browser into a failure; the test-durations refresh installs it too. The
  Documentation search check moved off the pytest suite (the page is React now
  and the pytest harness cannot render it) to a new frontend gate,
  `web/gates/phone-inputs.spec.ts`, which holds every React page's text fields
  to 16px at phone width. A Library folder's file search gets its own pytest
  check in its place.
