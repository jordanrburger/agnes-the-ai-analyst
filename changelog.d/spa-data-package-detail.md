### Changed
- The admin data-package page (`/admin/data-packages/{id}`) is now rendered by
  the web app's React layer; it shows the same information and links. The
  server-rendered page remains at `/_legacy/admin/data-packages/{id}`.

### Fixed
- The data-package page's delivery counts no longer treat an ordinary grant to
  the Everyone group as reaching every active account; only a grant shared
  with everyone does. An ordinary grant counts the group's actual members.

### Internal
- Added `GET /api/admin/data-packages/{id}/overview`, a typed read-out of one
  package (tables with mode and freshness, sharing and delivery counts) that
  both the React page and the server-rendered twin render from.
- Added the `DetailPage` archetype (`web/src/patterns/DetailPage.tsx`, with
  `Note`) for a single-record page of titled sections.
