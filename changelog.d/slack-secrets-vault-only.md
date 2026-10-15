### Changed
- **BREAKING** **The Slack bot reads its tokens from the vault only.**
  `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN` and `SLACK_SIGNING_SECRET` are no longer
  read from the server environment, so a token rotated in
  `/admin/server-config` → Slack bot can no longer be shadowed by a stale
  environment value. An instance that sets them in `.env` or through Terraform
  `runtime_secret_env` stores each value in the vault before upgrading with
  `PUT /api/admin/slack-secrets/{name}` (admin token, requires
  `AGNES_VAULT_KEY`) or the classic settings page; the previous release's
  React settings page locks a field the environment sets, and both pages keep
  showing it as `env` until the upgrade. Without a
  vault row the Slack bot treats the token as unset. The admin status, the
  server-config overview and the support bundle now report a token present
  only when its vault row can be read. `SLACK_TRANSPORT` is unchanged.

### Fixed
- **Saving or rotating a Slack token now reaches Socket Mode without a
  restart.** When `SLACK_APP_TOKEN` or `SLACK_BOT_TOKEN` changes in
  `/admin/server-config`, the gateway reconnects Socket Mode with the new
  pair within seconds: a first save turns it on, a rotation replaces the old
  connection and removing either token turns it off. Previously the gateway
  kept the tokens it read at start until it was restarted.
