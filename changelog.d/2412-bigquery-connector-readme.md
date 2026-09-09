### Internal
- Added `connectors/bigquery/README.md` documenting the remote-attach contract
  (the `_meta` + `_remote_attach` rows, empty `token_env` GCE metadata auth),
  the two query paths (Storage Read API pushdown vs. jobs API for views), the
  scan/materialize cost guardrails, and the config keys the connector reads.
