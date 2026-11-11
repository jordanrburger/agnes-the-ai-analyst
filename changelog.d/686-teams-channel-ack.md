### Fixed
- **A Teams channel mention is acknowledged at once and no longer dropped on a slow start.**
  The "working on it" note now appears as soon as Agnes accepts the mention, before the
  conversation starts, the way the Slack bot adds its :eyes: reaction. A first message that
  waits for a slow start now waits up to two minutes instead of 30 seconds before Agnes asks
  for a resend.
