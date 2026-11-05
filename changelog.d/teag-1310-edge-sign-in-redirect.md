### Fixed
- **The CLI no longer tells you to point it at a sign-in page when an access gateway turns a request away.**
  When a gateway such as Cloudflare Access in front of the server answered with a redirect to its own
  sign-in page, the CLI reported "server moved" and advised setting the server address to that page.
  It now says the gateway wants credentials the CLI does not send, and leaves the configured address alone.
