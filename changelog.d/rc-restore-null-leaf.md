### Internal
- **The release-regression config sweep no longer reports a restored flag as a
  regression.** `preserved()` in `tests/remote/_admin.py` counts a legacy null
  overlay leaf that the restore unsets as restored, because a null write unsets
  the key since #3233 and both resolve the same; it still fails when the null
  leaf was masking a static `instance.yaml` value and the merged value changes.
  The failure message now says whether the value or only the presence differs
  and shows the merged values. Night 2026-10-07 went red on 19 false
  `test_flag_sweep` regressions from leftover null leaves on the release candidate.
