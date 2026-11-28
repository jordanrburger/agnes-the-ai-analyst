### Changed
- **Five hosted-app switches are gone; their features follow `data_apps`.** `data_app_discuss_chat`, `data_app_labels`,
  `data_app_trash`, `data_app_owner_alerts` and `data_app_query_cost` no longer exist, so on every instance with
  `data_apps` on the features they gated are available: apps get My labels, Move to trash and Discuss in Agnes, the
  owner of an app is told about deploys and app errors on the bell, Telegram, Slack channels and signed webhooks,
  and queries sent by an app carry the app's slug in the audit log and a `data_app` job label on BigQuery, with a
  Query cost section on the app's page. Labels, trash and owner alerts still need a Postgres-backed instance. A
  `features.data_app_*` key left in an instance's `instance.yaml` is ignored and can be deleted.
  See `docs/feature-flags.md`.
