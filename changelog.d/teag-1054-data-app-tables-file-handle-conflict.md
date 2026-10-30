### Fixed
- **Declaring, evolving or deleting a data app table no longer fails with
  "Unique file handle conflict" while queries or a view rebuild are running.**
  Every write to the app's `extract.duckdb` now goes to a private copy that is
  renamed over the original, so it never collides with a reader that has the
  file attached, and a failed write no longer leaves a view without its
  `_meta` row. A deploy whose `agnes-config/tables.json` fails unexpectedly
  now reports the error class in its `tables` result (`error_class`) and logs
  the traceback; `agnes app deploy` prints it.
