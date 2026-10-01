### Internal
- Built the React twin of `/admin/mcp-tools/{tool_id}/grants`, composed from
  the shared index-page patterns. It reads the tool's real grant rows, so a
  granted group shows as granted, and on a mutating tool it adds a per-group
  "Can run mutating calls" opt-in (`allow_mutating`). Registered `spa: false`
  in `web/spa-routes.json`: the Jinja page keeps serving the route until the
  flip, and stays reachable at `/_legacy/admin/mcp-tools/{tool_id}/grants`
  for parity checks afterwards.
