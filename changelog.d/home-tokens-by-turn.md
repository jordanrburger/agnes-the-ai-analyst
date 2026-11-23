### Fixed
- **Home's last 24 hours and last 7 days count what you did in that window.** A Claude Code
  session you keep resuming used to show on Home only in its first window, with all its tokens and
  prompts on the day it started. Home now counts the sessions, prompts and tokens of the turns
  inside the window, as the Activity Center does, so the two agree. Sessions not linked to an
  account no longer count on Home. On a DuckDB-backed instance, tokens and prompts still count on
  the day their session started, but a resumed session now counts in the window.
- **The Adoption trends count tokens on the day they were used**, not on their session's start day,
  as their prompts already did.
