### Fixed
- **Artifacts: per-reader live data for an older version is held until the
  current version clears the same checks.** The data routes always run the
  current version's queries, so an approved older page could receive rows
  from queries an unapproved Editor had just published, unreviewed. Both the
  shown version and the current one must now have an approved author and a
  passed security check.
- **Artifacts: oversized publish requests are refused before they are read
  into memory.** Writes to `/api/artifacts` over `6 × max_html_bytes + 1 MiB` (room for
  html and a source, each JSON-escaped)
  get `413 too_large`, whether or not the client declares a length, and a
  stored Markdown source is held to `max_html_bytes` like the built HTML.
- **Artifacts: storage cleanup no longer deletes an object whose age it
  cannot read.** A transient object-store error during reconcile used to
  delete a just-published, not-yet-referenced version's content; such an
  object is now kept and retried on the next pass.
- **Artifacts: reader-host cookies carry the `__Host-` prefix over HTTPS,** so
  a hosted data app on a sibling subdomain can no longer plant a session or
  sign-in cookie on the reader host. Readers sign in to the reader host
  again, and re-enter an artifact password, once after upgrading.
