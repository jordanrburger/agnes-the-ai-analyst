### Changed

- **The sidebar is denser and drawn on a grid.** Rows are 34px on one type
  ladder; nav labels sit on one edge and conversation titles on the icon edge a
  step left, so titles get the full column width instead of ~28px of padding.
  The brand block at the top and the account block at the foot now share an
  anatomy — mark, name, a muted second line, and an affordance on the right. The
  account block shows your email rather than repeating your role, with the role
  as a chip beside your name.
- **Help is a visible row** above the account block, with an icon, a label and a
  `›` chevron. It opens on click, like the account menu beside it, and its menu
  opens beside the row at both rail widths.
- **Your setup progress is an ordinary row.** It was a two-line tinted card
  whose checklist floated above the column, covering your conversations; it is
  now a single-line row on the same ladder as Library and Agents — the same
  checklist icon, name and steps-left count the admin's "Finish setup" row
  has, so the two read as one kind of thing — and its checklist opens beside
  the sidebar, the same way the Help menu does.
- **Your setup progress sits directly above the account block**, with the other
  thing in the column that is about you, instead of against Admin.
- **Sidebar navigation is grouped instead of flat.** The rail now reads as three
  zones: identity and actions at the top (brand, collapse, search, New chat),
  your conversations in the middle, and a pinned bottom zone that never scrolls
  away — Library · Agents · Take Agnes to your tools, then Admin, then help and
  your account. "Take Agnes to your tools" moved out of the foot and in with the
  other destinations it belongs to.
- **Support has one home: the Help row.** Its menu holds "Report a problem" and
  "My reports", then — behind a divider — "How Agnes works", "Documentation",
  "What's new", "News" and "Start over onboarding". Press `?` anywhere to open
  it (not while typing, and not under an open dialog).
- **The Help menu's onboarding entry follows what onboarding is for you.**
  While your instance still has setup left it reads "Show setup steps" and
  opens the Finish setup panel; otherwise it is "Start over onboarding" and
  reopens the Getting started checklist from the beginning. It used to vanish
  for an admin mid-setup, and then to reset a checklist you could not yet see.
- **The account menu opens beside the sidebar**, like Help and Getting started,
  instead of upward over your conversations.
- **Conversation titles get the whole row.** The row's "⋮" menu no longer
  reserves its width while invisible; it appears over the row's end on hover.
- **"Report a problem" appears once.** It used to be both a rail row and an
  account-menu item, two doors onto the same dialog.
- **The account menu is account and identity only** — Profile, Change password,
  My connections, My activity, Logout and Theme. Product help and support moved
  to the `?`.

### Fixed

- **An open sidebar menu no longer has cards opening underneath it.** The Help
  menu is painted over the onboarding card, and that card revealed itself on
  hover regardless of what was on top — so moving the pointer into the menu
  opened the card's popover across it. Nothing behind an open menu opens itself
  now, and every rail popover shares one stacking scale instead of five ad-hoc
  values.

- **Restarting onboarding no longer stacks two cards.** "Start over onboarding"
  closed the account menu by name — the menu it no longer lives in — so the
  checklist opened on top of the still-open Help menu instead of replacing it.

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
