### Fixed
- **With client navigation on (`spa_client_navigation`), a page you can't open
  now explains why, the same way a reload of it does**: "Not shared with you
  yet" with the request to copy for your admin, the view-as and admin-mode-paused
  messages, and the link from an admin data-package URL to the package's own
  page. It showed a plain "You don't have access to this page" before. The
  client asks the new `GET /api/page-data/refusal?path=`, which returns the
  error page a document load of that path renders.
