### Fixed
- An admin downloading a Flea Market submission's bundle (`GET
  /api/admin/store/submissions/{id}/bundle.zip`) got a 500 when the
  submission's name carried a character outside Latin-1 (Czech diacritics,
  CJK, …). The route now builds its `Content-Disposition` header through the
  shared `_attachment_headers` helper, the same one already used for session
  file downloads.
- A curated marketplace doc or mirrored doc asset (`GET
  /api/marketplace/curated/{id}/{plugin}/doc/...`) served the same 500 when
  the doc's filename carried a non-Latin-1 character. `_doc_disposition` now
  falls back to the RFC 5987 `filename*=utf-8''...` form, same as every other
  attachment header in the app.
