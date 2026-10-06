### Fixed
- **Security: a BigQuery query can no longer read a table the caller has no
  access to by naming its physical path.** A statement that also named one
  granted BigQuery table was sent to BigQuery whole, so a second table written
  as `dataset.table`, `` `dataset.table` ``, `` `project`.`dataset`.`table` ``
  or a table function ran under the service identity with no registration or
  grant check. Every table such a statement names must now be a registered
  table the caller can read (and one without an access policy, which applies
  only under its registered name); anything else is refused with `403`
  `bq_path_not_registered`, `bq_path_access_denied` or `bq_path_policied`.
  Admins are unaffected.
