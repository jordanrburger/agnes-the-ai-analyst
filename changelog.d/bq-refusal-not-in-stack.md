### Fixed
- **A BigQuery table outside your stack is refused as not in your stack, before Agnes asks
  BigQuery anything.** While some BigQuery tables read as each person, a server-side query
  naming a registered remote BigQuery table the analyst had no grant on reached the service
  account's dry run first; when that account could not read the table, the analyst got a
  misleading `passthrough_path_unsupported` ("BigQuery could not check this statement"). The
  stack check now covers every registered remote BigQuery table named by its catalog name,
  whether or not the server holds a local view for it, so the standard stack refusal answers
  and no dry run runs.
- **A dry run BigQuery forbids now says why.** When Agnes's service account may not read a
  table a statement references, the refusal says so, tells an admin to grant the account
  access or switch the table to read as each person, and carries BigQuery's own message in
  `bigquery_error`, instead of "BigQuery could not check this statement".
