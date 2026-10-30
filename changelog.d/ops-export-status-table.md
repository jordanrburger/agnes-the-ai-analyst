### Added

- The ops export sends an `export_status` table as the last table of every run: one row per exported table with its status (`ok`, `failed` or `missing`), the number of rows it sent in its last run and the time of its last success. A table with no rows in the export window is now `ok` with 0 rows instead of looking left out of the push, so the fleet hub can tell an empty window from a failed export. The destination table has to exist in the Storage bucket; until it does, the run reports `export_status` as missing and the other tables are unaffected.
