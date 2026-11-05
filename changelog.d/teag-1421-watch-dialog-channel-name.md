### Fixed
- **The Watch dialog's channel picker shows the channel name, not its full webhook URL.** "Where changes go" used to
  put the whole target, a long URL and the digest included, into both the closed picker and its open list, where it
  ran out of the dialog. The picker and its list now read the channel name (and "(default)"), a long name is cut short
  inside the dialog with the full name on hover, and the picked channel's target and digest sit on a line under the
  picker that wraps inside the dialog.
