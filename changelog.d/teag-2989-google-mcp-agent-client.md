### Fixed
- **Google MCP sources (Gmail, Google Calendar, Google Drive and others) no
  longer borrow the instance's Google sign-in app**, which Google's MCP servers
  refuse with 401, so connecting one always ended in "Sign-in expired". Adding
  one now asks for a separate Google OAuth client marked "Use this client for
  an AI-powered agent", with the endpoints, scopes and redirect URL filled in.
  A source that still uses the sign-in app says so on its page. See
  [Admin guide](/documentation/admin-guide).
