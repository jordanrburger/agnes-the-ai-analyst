### Fixed
- **A BigQuery query refused for using a warehouse path now says which
  catalog name to use.** While some BigQuery tables read as each person, a
  non-admin's query must name tables by their catalog names, and a query
  written with a path such as `project.dataset.table` is refused
  (`passthrough_path_unsupported`). The refusal used to say only "use the
  catalog name"; it now maps each path that points at a registered table the
  caller can read to that table's catalog name (`catalog_names`, also listed
  in the hint), so the query can be rewritten in one step. A table the caller
  cannot read is never named.
