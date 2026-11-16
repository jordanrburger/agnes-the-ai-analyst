### Added
- **A Page version can be framed by the main Agnes origin.** The new reader
  route `/p/{share}/pages/{page_id}/v/{n}/embed` is the Page sibling of the
  version embed: read-only, no menu, no live-data token, not counted as a
  read. `POST /api/artifacts/{id}/embed-codes` takes an optional `page_id` to
  mint one-time codes bound to that Page; they open no other Page and no
  plain version (`422 page_embed_plain_only` for an `ask` purpose).
- **The space overview can list documents you can't open.**
  `GET /api/artifacts/{id}/space-index?include_locked=true` returns locked
  members by title only (`locked: true`, no link, summary or cover), so the
  overview and the space map count the same documents; the Markdown form
  marks them "(locked)". Honoured only while the space map is on; without the
  flag the overview is unchanged.

### Fixed
- **Locked documents in the main app's space map offer "Request access".**
  `GET /api/artifacts/{id}/space-map` and `/space-index` now fill
  `request_access_url` for a person who may ask, the same rule the reader
  host already used. The Page embed keeps marked videos and Google documents playable in the frame, and `?vs=<n>` adds the changed blocks against another live version of the same Page.
