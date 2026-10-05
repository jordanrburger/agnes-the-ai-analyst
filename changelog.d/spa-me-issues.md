### Internal
- Added a React composition of `/me/issues` (a reporter's own "Report a
  problem" filings) behind `web/spa-routes.json`'s `"spa": false` flag, not
  yet served — the Jinja page is unchanged and still answers the route. A
  `/_legacy/me/issues` mirror lets the parity gates compare the two once the
  page flips.
- The React `/me/issues` opens a report in a side panel when its row is
  clicked, as the Jinja page does: the report body, the context captured with
  it, the screenshot and the comment thread, with a box to post a plain
  comment. `GET /api/issues/{id}` and `POST /api/issues/{id}/comments` now
  declare typed responses.
