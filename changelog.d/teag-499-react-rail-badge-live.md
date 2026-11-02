### Fixed
- **The Inbox badge on the React rail updates without a reload.** With
  `spa_client_navigation` on, reading or resolving Inbox items, or new ones
  arriving, now refreshes the rail's needs-you count, its new/unread markers
  and the menu dot live, as the server-rendered rail already did.
