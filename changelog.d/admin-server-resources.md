### Added
- **Server resources on the admin dashboard.** With the `admin_server_resources`
  switch on, the `/admin` dashboard shows a **Server resources** card: the data
  disk (used, free and a bar), the size of the synced copies per source, memory
  with the container limit, and CPU with its load. The card turns amber below
  10% free disk and red below 5%, with what to do about it, and the red case also
  appears under Needs fixing as **Data disk almost full**. `agnes admin resources`
  prints the same numbers, `agnes diagnose` reports the free disk space, and
  `GET /api/admin/dashboard/resources` serves them. Off by default; off keeps
  everything as it was.
