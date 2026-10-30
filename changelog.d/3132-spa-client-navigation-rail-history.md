### Changed
- **With `spa_client_navigation` on, the React rail now shows your conversations.**
  Pinned and recent chats with their status marks, the row menu (Pin, Rename,
  Archive), the Chats collapse, the agents with their topics and the channels,
  and the Chats flyout of the collapsed rail are drawn in React with the same
  markup as the classic rail, so they stay put across client-side navigation.
  Pinning, renaming or archiving on `/chats` now updates the rail at once.
