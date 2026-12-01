### Fixed
- **Server errors include the request ID.** Find it in the response body and the `X-Request-ID` header, including for errors from MCP and request middleware. SCIM and upstream responses carry the Agnes ID in the header.
