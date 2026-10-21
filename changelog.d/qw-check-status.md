### Changed
- **A memory proposal's check state has one name everywhere.** Review, the
  proposal page, Conflicts and the Checks section use the same words (Queued,
  Checking, Verified, No clear gain, Failed, Couldn't check), shown as its own mark
  next to the decision state (Waiting, Applied, Rejected) instead of inside it.
  A gain smaller than the required improvement reads "No clear gain: not enough
  gain to pass (needs a gain of 50 percentage points)" rather than "Failed: no better with it", and
  the Checks section counts right answers ("2 of 3 without it → 3 of 3 with
  it") instead of percentages. When a check got worse, the result names it (and
  links the neighbouring item it belongs to) and the check opens expanded,
  marked "Got worse"; each check's verdict says "Worse" for any drop. The
  Corporate memory Verification filter always offers Failing. The proposal API's
  `verification` adds the right-answer counts and `worse_checks`.
