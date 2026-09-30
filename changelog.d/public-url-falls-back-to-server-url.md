### Fixed
- **A published artifact opens on an instance that never set `server.public_url`.**
  The reader host answered `artifacts_handoff_unconfigured` on every
  `instance`-visibility link unless an admin had set `server.public_url` or
  `PUBLIC_URL`, although the instance already knew its own origin: the boot
  script writes `SERVER_URL`. `get_public_url()` now falls back to
  `AGNES_BASE_URL`, then `SERVER_URL`, after `PUBLIC_URL` and
  `server.public_url`, so every surface that builds an absolute link to the
  main origin (artifact handoff, Slack links, MCP remedies) resolves it on a
  stock deployment. An explicit `PUBLIC_URL` or `server.public_url` still wins.
