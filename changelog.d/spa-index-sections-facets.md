### Fixed

- A list's Filter button no longer shows a "0" badge while no filter is applied.

### Internal

- The React `IndexPage` pattern can stack several titled lists (`IndexSection`), each with its own search, faceted filter, chips and count, under one page header, plus a page-level notice. Single-list pages are unchanged. A section can show its no-results message under the table, and a table can carry the page's own column classes.
