### Fixed

- A SharePoint document that failed to index because a database statement timed out or was cancelled is no longer treated as a bad document. It was recorded as `ingest_error` (a property of the document), so after two failed attempts the crawl and a "Retry failed" run skipped it without downloading it. It is now recorded as a temporary failure that is retried every run, and entries already recorded as `ingest_error` whose last error names a cancelled statement are read as temporary too, so a "Retry failed" after the release picks them up.
