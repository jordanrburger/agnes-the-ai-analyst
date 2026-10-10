### Fixed
- SR-M05: **A per-user MCP source no longer falls back to the shared service
  credential when the caller's own credential cannot be read.** When reading a
  signed-in caller's stored credential for a `per_user` source failed (for
  example during a brief database outage), the call silently went out with the
  source's environment-variable service credential, under the service
  account's rights and audit trail. The call now fails instead. Shared sources
  and scheduled materialize jobs keep their existing fallback.
