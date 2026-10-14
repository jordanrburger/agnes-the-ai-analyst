### Changed
- **BREAKING** **The Slack bot reads its tokens from the vault only.**
  `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN` and `SLACK_SIGNING_SECRET` are no longer
  read from the server environment, so a token rotated in
  `/admin/server-config` → Slack bot can no longer be shadowed by a stale
  environment value. Before upgrading an instance that sets them in `.env` or
  through Terraform `runtime_secret_env`, save each value in
  `/admin/server-config` → Slack bot (requires `AGNES_VAULT_KEY`); until then
  the Slack bot treats them as unset. The admin status, the server-config
  overview and the support bundle now report vault presence only.
