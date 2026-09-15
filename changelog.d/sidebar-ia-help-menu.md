### Changed

- **Sidebar navigation is grouped instead of flat.** The rail now reads as three
  zones: identity and actions at the top (brand, collapse, search, New chat),
  your conversations in the middle, and a pinned bottom zone that never scrolls
  away — Library · Agents · Take Agnes to your tools, then Admin, then help and
  your account. "Take Agnes to your tools" moved out of the foot and in with the
  other destinations it belongs to.
- **Support has one home: a `?` button in the bottom-left corner.** It opens a
  menu upward with "Report a problem" and "My reports", then — behind a divider
  — "How Agnes works", "What's new", "Start over onboarding" and "Show setup
  checklist". Press `?` from anywhere to open it (suppressed while you are
  typing).
- **"Report a problem" appears once.** It used to be both a rail row and an
  account-menu item, two doors onto the same dialog.
- **The account menu is account and identity only** — Profile, Change password,
  My connections, My activity, Logout and Theme. Product help and support moved
  to the `?`.

### Fixed

- **The collapsed rail can reach your conversations again.** The Chats icon in
  the 56px strip now opens the recent-chats list as a flyout beside the rail —
  New chat, your pinned and recent conversations, and "View all chats" — instead
  of only navigating away. On an Admin page, where the rail auto-collapses and
  the hover peek is deliberately off, that navigation was the only route there
  was. Cmd/Ctrl/Shift-click and middle-click still open /chats in a new tab.
- **"Take Agnes to your tools" highlights when you are on its page.** It has
  always carried an active class the rail does not style, so it never lit up.
- **Both sidebar menus are properly keyboard operable.** Arrow keys walk the
  items, Home/End jump, Tab stays inside, Escape closes and returns focus to the
  button. The account menu claimed `role="menu"` but had none of this.
- **Every icon in the collapsed rail has an accessible name.** Collapsing hides
  the labels with `visibility`, which took them out of the accessibility tree
  too, so a screen reader heard an unlabelled column of links.
