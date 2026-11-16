### Added

- The SharePoint content delta now logs what it does: job start, full listing or resumed feed, progress every ten pages, the reason a job was deferred behind a running crawl and how old that crawl's last checkpoint is, a reset cursor, a timeout and the finish. Lines carry the connection, the drive and counts, never file or folder names.

### Fixed

- A failed database statement no longer carries its parameters in the error text, so a failed ingest does not write chunk text or embedding vectors to the logs or into a file's rejection detail.
- The embedding progress bar and the `pydub` and `openpyxl` converter warnings no longer reach the logs as errors.
