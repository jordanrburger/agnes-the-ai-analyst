### Fixed
- **A person who can only read a workflow no longer triggers a failed deputy-list
  request on every visit to its page.** `GET /api/workflows/{id}` (and
  `agnes workflow show --json`, MCP `workflow_show`) now answer `viewer_is_deputy`,
  and the page asks for the deputy list only when the viewer is the owner or an
  active deputy.
