### Changed
- **Notifications is now the Inbox, and you act on an item without leaving
  it.** The page moves to `/inbox` (old `/notifications` links redirect, query
  kept) and the sidebar entry beside your account is named Inbox, with the same
  count and colours. On a desktop the Inbox is always two columns: the list
  keeps its width, and the selected item opens beside it, while with nothing
  selected the right side says how many things need you. The Inbox
  is a fixed, full-bleed screen with one header row: the title, Needs you and
  Updates as pill tabs with counts (capped at 99+, a dot on Updates while
  something is unread), and icon buttons. **Mark all as read** appears only on
  Updates while something is unread; **Filter** (funnel icon) narrows a tab to
  one type; **Display** (sliders icon) sets the order, groups the list and can
  put unread items first, remembered per browser. Rows are inset and rounded
  with a coloured icon per kind, a dot in a fixed slot when new, a detail line
  and a short time ("5m", "2d"); a status mark appears only for handled,
  blocked or expiring work. The default grouping is **Sections**: for admins,
  Needs you lists For you first and then one group per admin queue, with a
  "from before the Inbox" link to the queue's summary. In Updates, only rows
  you have not read are new. The empty panel says how many things need you,
  and tab counts follow the list. A newer page, such as Schedules, My reports, Agent
  Wallet or the store, Studio suggestion and issue report queues, opens right
  in the panel, and any other item shows a summary with **Open page**. ↑/↓
  move through the list, Enter opens, Esc closes the panel; the open item, tab
  and filter stay in the address. On a phone the list fills the screen and an
  item opens full screen with Back.
- The filter pattern gains an icon-only trigger for compact toolbars.
