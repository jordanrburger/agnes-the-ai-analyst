### Added
- Per-reader live data in artifacts now keeps each result as an inspectable record with a `result_id`, the evidence of a metric or certified entry, and an execution scope saying whether an access policy or an internal-table row filter narrowed the run. Another reader's result id is refused exactly like an unknown one, and a record is withheld when access, policy or release changes. Verification outcomes and the reader pages are unchanged.

### Changed
- Queries over internal tables now return the `row_scope` disclosure for non-admin callers, the same envelope policied tables already use.
