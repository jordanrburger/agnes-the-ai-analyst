### Fixed
- **A workflow page no longer asks for a form the workflow does not have.** The
  workflow page and its Runs tab request `GET /api/workflows/{id}/form` only when
  the active version declares `trigger.form`, so a manual, scheduled or webhook
  workflow no longer logs a 404 in the browser console on every tab (TEAG-1119).
