### Added
- **Issue Connectors: register a program that carries issue reports to and from a chat or ticketing tool.** With the
  `issue_connectors` switch on, an admin runs `agnes admin issue connector create --name ...` (or
  `POST /api/admin/issue-connectors`), which creates the connector's own service account and prints a token once
  for whoever runs the connector. The token carries the new `write:issue-connector` scope and works only on
  `/api/issue-connector/v1/`; this release adds `GET /api/issue-connector/v1/me`. Admins list, show, update,
  rotate the token of and resync a connector from the CLI, and list and read connectors through the
  `issue_connector_list` and `issue_connector_get` MCP tools. Off by default (#7448).
