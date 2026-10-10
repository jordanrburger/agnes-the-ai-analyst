### Fixed
- SR-M05 follow-up: **when a caller's own sign-in for a per-user MCP source
  cannot be read** (for example during a brief database outage), the call is
  now refused with a 403 "Could not check how <source> signs in for you right
  now. Try again in a moment." on the REST passthrough, the MCP tool path and
  the personal "Test connection", instead of a 502 that blamed the external
  service or an unhandled 500. An agent's tool check marks that one tool as
  sign-in unavailable rather than failing the whole check. An admin's
  introspect and classify of such a source answer the same 403, and its
  connection test reports `blocked_reason: credential_unreadable`, instead of
  quietly probing under the shared service credential; enabling member access
  still saves and reports why the tool list was not refreshed.
