### Changed
- **Can't-Answer Reports are on for every Postgres-backed instance.** An agent that cannot answer
  because data or a definition is missing now always has `report_cant_answer` and is told to file
  it; admins always see Data Requests in their Inbox and on the Data requests tab of
  `/admin/improvement`. On DuckDB app-state the tools and the instruction stay hidden. The
  `features.cant_answer_reports` switch is gone: a value left in `instance.yaml` or an older config
  export is ignored, and a saved workspace prompt that still tests `cant_answer_reports.enabled`
  keeps rendering. `data_request_source_hints` stays its own switch.

### Fixed
- **A question asked in a private conversation stays with the admins who may read conversations.**
  On a Data Request, a report filed from a private conversation shows its question and where the
  agent looked only to admins with transcript access; other admins see "Asked in a private
  conversation."
