### Added
- **The MCP registry listing now publishes itself on every tagged release.**
  `server.json` (`io.github.keboola/agnes`) had been publish-ready since
  August but no one had ever run `mcp-publisher publish` — the listing was
  never live. `tag-release.yml` now runs it automatically, authenticated via
  GitHub Actions OIDC (no stored secret), as the last step of tagging a
  release. Best-effort: a failure only warns and never fails the release,
  since the registry listing is a discoverability nicety, not a release
  gate. See `docs/mcp-registry-listing.md` for the manual fallback.
