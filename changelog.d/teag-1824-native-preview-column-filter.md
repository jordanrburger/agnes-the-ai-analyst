### Fixed
- **Admin policy preview of a remote BigQuery table works for row filters on the table's own columns.** While
  some BigQuery tables read as each person, the policy preview (the web editor, `agnes admin table-policy
  preview` and `--matrix`) refused every policy that filters on a column with `passthrough_path_unsupported`
  ("BigQuery did not report which tables this statement reads"), because the sample statement reads its rows
  from a query parameter and names no table. It is now checked as the same statement over the table it
  samples, so a mapping table the policy reads is still checked.
