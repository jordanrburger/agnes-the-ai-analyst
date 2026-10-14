### Changed
- **A file support attaches to a reply can now reach the reporter's thread up
  to 50 MB.** The instance fetches it from the support tracker in pieces, one
  tracker response each, writes them to a temporary file and publishes it only
  once every piece checked out and the total matches the declared size; a bad
  piece discards the file and retries it from the start. Files over 3.5 MB
  arrive once the tracker hands files over in pieces; until then nothing
  changes. The instance's own per-file ceiling for these files rose from
  16 MiB to 50 MB. See `docs/issue-reporting.md`, "Files support attaches".
