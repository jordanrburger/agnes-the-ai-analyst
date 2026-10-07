### Fixed

- Connecting an MCP source over OAuth no longer fails at the token exchange on authorization servers that reject a request carrying the client ID in both the HTTP Basic header and the body ("Client must not use multiple authentication methods"). A confidential client authenticating with HTTP Basic now sends its client ID only in the header; token refresh follows the same rule.
