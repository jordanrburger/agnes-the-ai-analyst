### Changed
- **`/admin/mcp-sources` is now a React page** (the second decision-gate #4
  measurement: a page built entirely from existing archetypes, adding no new
  one). Behavior is unchanged — filtering, enable/disable, delete with
  confirmation, and the empty/no-match states all work exactly as before; the
  legacy Jinja page stays reachable at `/_legacy/admin/mcp-sources`.

### Fixed
- **The Tools column on `/admin/mcp-sources` now shows the real tool count**
  instead of always reading 0.
