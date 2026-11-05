### Fixed
- **Keboola metrics whose SQL dialect is unknown now appear everywhere metrics are read.**
  The semantic layer pages, `get_semantic_context` and the `agnes pull`
  semantic cache all list them now, and semantic annotations can be attached
  to them. Their SQL is labelled "warehouse (unknown dialect)" and is marked
  as not runnable locally, so it has to run server-side.
