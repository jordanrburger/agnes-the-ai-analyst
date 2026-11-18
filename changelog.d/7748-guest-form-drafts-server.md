### Fixed
- **A guest's unsent form answers follow them to another device.** On the guest
  reader of an artifact with form responses on, what a guest Commenter types is
  also kept for their account every 15 seconds while it changes, and is back in
  the form when they sign in on another device or browser; the bar says
  "Answers kept on this device and for your account". When they have unsent
  answers on another version, the bar offers to open that version or discard
  them, and opening the artifact's link returns them to the older version that
  holds their only unsent answers. Nobody else sees the answers. They are
  removed when the guest is revoked or the account deactivated, and after
  `artifacts.limits.draft_retention_days` (default 30) without a change. See
  /documentation/artifact-guests.

### Added
- **Server config: `artifacts.limits.draft_retention_days`.** How many days a
  reader's unsent form answers stay on the server after their last change
  (1 to 365, default 30), read on every daily cleanup.
