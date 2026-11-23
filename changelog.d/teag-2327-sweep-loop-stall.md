### Fixed
- **The hourly semantic auto-draft sweep no longer stalls other API requests
  while it selects tables.**
  `POST /api/admin/semantic-auto-draft-sweep` ran its table selection and
  per-table access checks on the server's event loop, so every other request on
  the same API process waited for several seconds once an hour on instances with
  many tables. That work now runs off the event loop, and a process without chat
  returns at once without selecting tables; its result then reports `remaining`
  and `unreadable` as 0.
