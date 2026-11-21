### Added
- **An admin can set up and run an instance workflow from an MCP client, as from the CLI.** `workflow_dsl`,
  `workflow_validate` and `workflow_create` take `instance`, and the new `workflow_grant_job` and
  `workflow_revoke_job` grant and revoke its app job. They need an admin with a full-surface credential (a
  personal access token); a connector signed in through the browser, a chat or an agent is refused, as before.
