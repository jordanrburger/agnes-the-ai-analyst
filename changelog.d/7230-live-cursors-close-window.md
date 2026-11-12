### Fixed
- **The `artifact_live_cursors` switch now states the real shutdown time.** Its
  description and the feature-flag reference said open cursor connections close
  within 30 seconds of turning the switch off; they close at the next re-check,
  at most 75 seconds later.
