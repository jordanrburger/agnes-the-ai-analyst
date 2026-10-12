### Changed
- **Google Calendar, Drive, Docs and Sheets connect without creating an OAuth
  app by hand.** Google does not let apps register themselves, so connecting
  one of Google's MCP servers used to stop at "enter OAuth client details".
  When Google sign-in is configured, Agnes now signs people in with the
  instance's Google sign-in app, requests the scopes the server publishes,
  and shows the one redirect URL to add to that app. Only servers on Google's
  own API hosts use it. Without Google sign-in, the manual form has the scopes
  filled in.

### Fixed
- **Connections to Google's MCP servers no longer expire after an hour.**
  Agnes now asks Google for offline access, so it receives a refresh token,
  and uses the instance's current Google sign-in secret for token calls.
