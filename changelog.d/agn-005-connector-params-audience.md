### Changed

- **Security:** connector params (`GET /api/connectors/params`), including the Google Workspace OAuth client, are now served only to a signed-in person or their own CLI token (`agnes init` / `agnes update`, or a token from the setup page). Chat sandbox and broker tokens, agent PATs, data-app tokens, MCP connector tokens, Cowork PATs, the scheduler token, the `X-StorageApi-Token` header and service-account PATs now get 403. Analyst setup is unchanged.
