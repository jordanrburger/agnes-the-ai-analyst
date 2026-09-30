### Internal
- Added a React composition of `/me/issues` (a reporter's own "Report a
  problem" filings) behind `web/spa-routes.json`'s `"spa": false` flag, not
  yet served — the Jinja page is unchanged and still answers the route. A
  `/_legacy/me/issues` mirror lets the parity gates compare the two once the
  page flips.
