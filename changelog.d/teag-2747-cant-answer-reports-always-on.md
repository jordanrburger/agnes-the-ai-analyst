### Changed
- **Can't-Answer Reports are on for every Postgres-backed instance.** An agent that cannot answer
  because data or a definition is missing now always has `report_cant_answer` and is told to file
  it; admins always see Data Requests in their Inbox and on the Data requests tab of
  `/admin/improvement`. The `features.cant_answer_reports` switch is gone; a value left in
  `instance.yaml` is ignored. `data_request_source_hints` stays its own switch.
