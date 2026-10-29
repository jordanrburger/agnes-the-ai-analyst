### Fixed
- `agnes admin sharepoint scope bulk-add --path /` (and `POST …/scopes/bulk` with the path `/`) now adds the whole library as a drive scope. It used to store the drive's root item as a folder scope, which the crawl could not read, so it ended with 0 files and a failed run.
