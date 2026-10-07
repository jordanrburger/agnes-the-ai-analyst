### Changed
- **A chat sandbox's `agnes` CLI and MCP calls no longer run with admin
  authority.** The broker's replay for `agnes-api`, `agnes-mcp` and the
  data-apps routes now mints the same token the sandbox's foundation MCP route
  already gets. For an admin's chat agent, `/api/me` reports no admin, and
  the admin checks inside ordinary routes refuse, for example acting on
  another user's issue or data app. The sandbox's git route to a hosted app's
  repository now admits only the app's owner, so an admin's chat can no
  longer clone or push another user's app. Admin lists stay readable from
  chat (read-only admin routes behind `chat.broker_admin_reads`, unchanged),
  and admin changes were already refused there. Admin work belongs in the web
  UI or in a terminal outside the sandbox.
