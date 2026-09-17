### Fixed

- A table in a chat answer no longer loses a row behind its own header.
  Markdown tables are tagged `.ds-table`, which pins the header at the app
  header line for page-length tables that scroll in a container of their own.
  A chat table has no such container — its wrap scrolls horizontally and sets
  no height — so scrolling the conversation detached the header from its table
  and parked it over whichever row sat at that line, hiding it. A table in a
  message body now keeps its header in place.
- A tool-result table's header sticks to the top of its own result box instead
  of ~56px down inside it. That table's wrap IS a 280px scroller and an
  expanded result runs to hundreds of rows, so the header belongs there — but
  `top` is measured from the scroller, not the viewport, so the app-header
  offset left a gap above the header and the first rows behind it.
