### Fixed
- **The Inbox reloads less while you work in its panel.** A conversation
  open in the panel no longer reports its own housekeeping requests (turn
  tickets, preparing the session, telemetry) as Inbox changes, each of which
  reloaded both lists and the unread count. The Inbox no longer restarts its
  unread-count request every time a list finishes loading, and the navigation
  bell stops polling its own count while the Inbox is open and keeping it up
  to date.
