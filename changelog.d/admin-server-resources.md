### Added
- **Server resources on the admin dashboard.** With the `admin_server_resources`
  switch on, the `/admin` dashboard shows a **Server resources** card: the data
  disk (used, free and a bar), the size of the synced copies per source, memory
  with the container limit, and CPU with its load. The disk is graded by
  the disk guard's free-space floor: the card turns amber under twice the floor
  and red under it, with what to do about it, and both appear under Needs fixing
  as **Data disk almost full**. `agnes admin resources` prints the same numbers
  and `GET /api/admin/dashboard/resources` serves them. Off by default; off keeps
  everything as it was.
