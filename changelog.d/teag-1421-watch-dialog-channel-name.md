### Fixed
- **The Watch dialog's channel picker shows the channel name, not its full webhook URL.** "Where changes go" used to
  put the whole target, a long URL and the digest included, into the closed picker, where it ran out of the dialog.
  The picker now reads the channel name (and "(default)"), and the picked channel's target and digest sit on a line
  under it that wraps inside the dialog.
