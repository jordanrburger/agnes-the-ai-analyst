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
- **Inbox row actions, per-tab grouping and a clearer backlog.** A **···**
  button (or right-click) on a row opens a menu: Mark as read or unread (U),
  Open full page (O), Copy link, and on Updates Delete. Delete hides the row at
  once with an Undo toast and removes it after about five seconds; work that
  still needs you cannot be deleted. Updates gets a **Delete all read** button
  that confirms with the count. On a phone, a long press opens the same actions
  in a bottom sheet and one swipe to the left does the tab's main action (Delete
  in Updates, read or unread in Needs you), each with Undo. Needs you and
  Updates now keep their own Display settings: Sections for Needs you, by day
  for Updates; an earlier single setting moves to Needs you. A queue's group
  header shows its true total, and its summary of items from before the Inbox is
  a quiet row at the end of the group instead of a link in the header. Status
  marks have tooltips ("Blocked", "Run failed", "Expires soon", "Handled"), and
  a filter with a single category opens its options directly.
- **Inbox polish.** Group headers are foldable, sticky rows with the queue's
  icon and the true total, and the summary of items from before the Inbox is a
  real row ("120 older Corporate Memory items"). The list loads as skeleton rows
  and an item's page loads as a skeleton in the pane, with the toolbar staying
  put. The type filter no longer offers the summary kind, and an empty Updates
  says "Nothing new in Updates" with a link to Needs you when something needs
  you there. A page opened in the pane drops its page header, keeps its
  callouts, and a list page with a card layout opens in it; an issue report's
  detail panel now opens inside the pane instead of dimming the whole screen.
- New `POST /api/notifications/{id}/unread`, `DELETE /api/notifications/{id}`
  and `DELETE /api/notifications?section=updates&read=true`, with
  `agnes notifications unread` and `agnes notifications delete`, and the MCP
  tool `notification_mark_unread`. Toasts can carry an action button.
- **Inbox rows read like Linear.** The unread dot is gone: an unread row has a
  bold name and a darker detail line and time, a read row is grey, in both
  tabs. Group headers are inset like rows, 28px tall, with the chevron, queue
  icon and the rows' icons sharing one left edge.
- **Inbox icons match the rest of the platform.** A row's tile shows what the
  thing is, with the same glyph and colour as the Library and the catalog:
  artifacts, store entries, Corporate Memory items and agents keep their kind
  colours, and issue reports, Studio suggestions and Agent Wallet notices use a
  neutral tile. What happened stays in the second line and the status mark.
- A drawer opened by a page inside the Inbox panel now slides in from the right
  of the panel with a light scrim over the panel only, and closes with its X, a
  click on the scrim or Esc, instead of covering the whole panel. The Inbox
  header fits narrow lists: icon buttons are tighter and the title text gives
  way before the tabs do. Group headers no longer repeat the queue icon.
- The Inbox header is two rows, like the phone's: the title with an actions menu
  (**···**: Mark all as read, Delete all read, only where they apply) and the
  Filter and Display buttons, then the Needs you and Updates tabs underneath.
  The title is always visible, and this supersedes the earlier header notes in
  this entry (one row, standalone bulk buttons, the title hiding on narrow lists).
- **Reading and catching up.** Opening the Inbox no longer marks Needs you
  items read: a row is bold until you open it or mark it read, in both tabs,
  and the bell's colour follows a separate "seen" time. After you act on a
  page, the list catches up immediately, and an item you handled stays in its
  place as handled until you move on (toast "Handled · moved to Updates"). A
  page you can no longer open shows a plain explanation instead of an error,
  live data on hold gets a blocked mark ("On hold"), empty tabs show one
  centred message with a blank panel, and the Inbox makes far fewer duplicate
  requests on load.
- A page opened in the Inbox panel shows the "can't open this page any more"
  message only when the page itself fails to load with a 403 or 404, not when an
  ordinary request inside a working page returns one. The list refresh after a
  change is now one trailing refresh instead of one per change, and new work is
  marked seen only while Needs you is the open tab.
- A page opened in the Inbox panel is checked with the server first, so a page
  you have no access to (a wallet notice without wallet access, say) says so
  plainly instead of loading forever.
