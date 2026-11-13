### Fixed
- **The edge identity assertion no longer appears in Caddy's default logger.** Proxy errors such as an aborted
  streaming response logged the full request headers, including `Cf-Access-Jwt-Assertion`, outside the redacted access logs.
  The Caddyfile wiring step on provisioned VMs now prepends a global options block that redacts the header from the default
  logger as well, and the multi-tier `Caddyfile.mtier` carries the same block.
