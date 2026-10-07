### Fixed

- Queries no longer stall for tens of seconds on instances with a remote BigQuery source: a lookup of a table that does not exist (as the query path does for every extract without remote attachments, and as any mistyped table name does) no longer lists every attached remote catalog to suggest a correction.
