### Fixed
- SR-M05 follow-up: **when a caller's own sign-in for a per-user MCP source
  cannot be read** (for example during a brief database outage), the call is
  now refused with a 403 "Could not check how <source> signs in for you right
  now. Try again in a moment." on both the REST passthrough and the MCP tool
  path, instead of a 502 that blamed the external service or an unhandled 500.
  An admin's connection test, introspect or classify of such a source now
  fails with "could not be read" instead of quietly probing under the shared
  service credential.
