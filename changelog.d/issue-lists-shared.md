### Fixed
- **My reports and Admin › Issue reports no longer stop at 200 reports.** The
  title shows how many reports match, and the rest load as you scroll; the
  list keeps what it has loaded when it refreshes. On My reports the title
  follows the open tab (My reports, Assigned to my teams, Shared with me), so
  the count sits beside the list it counts.
- **The Open / Resolved / All choice on both pages is part of the page
  address**, so a reload, Back or a copied link opens the same list. Switching
  between My reports, Assigned to my teams and Shared with me keeps it.
- `agnes issue list`, `agnes issue assigned` and `agnes admin issue list` no
  longer suggest raising `--limit` past the 500-report cap; the line under a
  cut list says to narrow it with `--search` or `--status`.

### Added
- `GET /api/issues/mine`, `/api/issues/shared`, `/api/issues/assigned` and
  `/api/admin/issues` take `offset`, to read past the 500-report cap page by
  page. `GET /api/issues/shared` now also answers `responder_queue`.

### Internal
- My reports and Admin › Issue reports render one shared list
  (`useIssuesList`), registered as a user and admin twin.
