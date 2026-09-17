### Fixed

- A table in a chat answer no longer loses a row behind its own header.
  Markdown tables are tagged `.ds-table`, which pins the header at the app
  header line for page-length tables that scroll in a container of their own.
  A chat table has no such container — its wrap scrolls horizontally and sets
  no height — so scrolling the conversation detached the header from its table
  and parked it over whichever row sat at that line, hiding it. Chat tables now
  keep their header in place.
