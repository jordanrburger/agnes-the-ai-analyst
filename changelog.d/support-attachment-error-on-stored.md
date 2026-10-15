### Fixed
- **A file support attached is no longer marked "not fetched" after it was
  stored.** On an instance running more than one process (a role split, or
  `UVICORN_WORKERS` above 1), two of them can fetch the same file at once.
  When one stored it while the other's attempt reached the give-up count or
  got a refusal from the tracker, the stored row was stamped `fetch_error` too,
  and a give-up was also logged as an error. The thread still showed the file,
  but the row said it was lost. A stamp now lands only on a row that is not
  stored yet. Rows stamped this way before the upgrade keep the stamp, which
  changes nothing a reporter sees. See `docs/issue-reporting.md`, "A file that
  keeps failing is given up on".
