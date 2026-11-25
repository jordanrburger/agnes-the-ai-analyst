### Fixed
- **The sign-in page's animated background costs much less.** The backdrop redraws about 15 times a second at a capped
  resolution instead of 30 times at a larger one, and waits on a timer instead of waking on every screen refresh. The
  sign-in showcase's agent avatars are capped at 30 frames a second, and its cards no longer blur what is behind them.
  A hidden tab draws nothing and picks up again when shown; reduced motion shows a still frame, as before.
