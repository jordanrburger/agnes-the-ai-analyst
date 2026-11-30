### Changed
- **Pages that load many pieces at once answer faster: repeated reads in one request hit the database once.** Every
  GET and HEAD request now remembers the artifact, version, person, group and sign-in settings rows it has already
  read, until the response starts; a write to one of those tables in the same request makes the next read go to the
  database again. Nothing is remembered between requests, and which access checks run is unchanged. An operator turns it off
  live with the `request_read_memo` switch on `/admin/server-config`.
