### Added
- **SharePoint files can be kept out by Purview sensitivity label.** Under `sharepoint.label_filter` on the
  Server config page an admin lists label ids; the crawl reads the label of each new or changed file before
  downloading it, never stores a file with an excluded label, removes a copy it already holds and holds back a file
  whose label could not be read until it is read. `mode: audit`
  only records what would be skipped, `max_reads_per_run` bounds the Graph calls of a pilot and `on_unreadable`
  decides what happens to encrypted files. Off by default; needs the Postgres app-state backend.
- **Overview of what the label reads found.** `agnes admin sharepoint labels summary|items|probe <connection-id>`
  (and `GET`/`POST /api/admin/sharepoint/connections/{id}/labels/...`) show counts by outcome, label, library and
  extension, the files whose label changed and whether their change tag moved, and read one file's labels live.
  Only item ids and label ids are stored, never names or paths.
