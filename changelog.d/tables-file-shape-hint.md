### Fixed
- **A malformed `agnes-config/tables.json` now says what shape the server expects.** The
  `tables_file_invalid_shape` error at deploy carries the expected
  `{"tables": {"<table>": {...}}}` layout, so an agent or a person fixes the file in one
  redeploy instead of guessing.
