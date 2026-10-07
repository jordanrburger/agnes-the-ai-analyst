### Fixed
- An admin downloading a Flea Market submission's bundle (`GET
  /api/admin/store/submissions/{id}/bundle.zip`) got a 500 when the
  submission's name carried a character outside Latin-1 (Czech diacritics,
  CJK, …). The route now builds its `Content-Disposition` header through the
  shared `_attachment_headers` helper, the same one already used for session
  file downloads.
