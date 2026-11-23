### Fixed
- **A failed Agnes tool call names the next step.** When a tool answers that
  something was not found (`artifact_not_found`, `design_system_not_found` and
  every other not-found error whose kind has a list tool), the error now says
  which tool lists what exists, for example `Call design_system_list to see
  which ones exist`. A `query` that names a column the table does not have
  lists the table's real columns, only those the caller can see under the
  table's access policy, instead of only pointing at `schema`.
