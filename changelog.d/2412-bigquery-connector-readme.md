### Internal
- Added `connectors/bigquery/README.md` documenting the remote-attach contract
  (the `_meta` + `_remote_attach` rows, empty `token_env` GCE metadata auth),
  the two view bodies and why `--remote` rewrites both into `bigquery_query()`
  rather than reading either through the catalog, the
  scan/materialize cost guardrails, and the config keys the connector reads.
