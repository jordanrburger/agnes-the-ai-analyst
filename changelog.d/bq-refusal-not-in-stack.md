### Fixed
- **A BigQuery table outside your stack is refused as not in your stack, before Agnes asks
  BigQuery anything.** While some BigQuery tables read as each person, a server-side query
  naming a registered remote BigQuery table the analyst had no grant on reached the service
  account's dry run first; when that account could not read the table, the analyst got a
  misleading `passthrough_path_unsupported` ("BigQuery could not check this statement"). The
  stack check now covers every registered remote BigQuery table named by its catalog name,
  whether or not the server holds a local view for it, including BigQuery-only syntax such as
  `SELECT * EXCEPT (…)`; a statement Agnes cannot read at all is refused for a non-admin. No
  dry run runs.
- **A dry run BigQuery forbids now says why.** When Agnes's service account may not read a
  table a statement references, the refusal says so and tells an admin to grant the account
  access or switch the table to read as each person. When it may not run the check in its
  billing project, the refusal names that permission instead; any other refusal says BigQuery
  refused the service account and that an admin finds the reason in the server log. BigQuery's
  own message is logged on the server and not returned to the caller.
