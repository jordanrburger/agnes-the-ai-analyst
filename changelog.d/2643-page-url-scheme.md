### Fixed

- The issue drawer's "Page" link now goes through the same URL allowlist as
  every link in a comment body, and `POST /api/issues` refuses a `page_url`
  that is not http, https, mailto or a path relative to this instance
  (`400 invalid_page_url`). `page_url` is client-supplied on every write path
  that reaches it, so the anchor an admin clicked in their own session
  carried whatever scheme the reporter chose.
