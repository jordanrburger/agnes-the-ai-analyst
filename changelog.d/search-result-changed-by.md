### Added
- **Document search results say when a file last changed and who changed it.** Each result row in chat and in Library's "Found inside files" shows the date the source system (SharePoint) last changed the file ("Yesterday", "3 days ago", then the date), the person who made that change, and the folder. The quoted passage ends with its page number when the index knows it. Uploaded files show only their folder: an upload time is not shown as a change date. `GET /api/collections/search`, the `collections_search` MCP tool and `agnes collections search` carry the same values per hit as `modified_at`, `modified_by` and `page` (each `null` when unknown).
- **The SharePoint sync records who last changed each file** (Graph's `lastModifiedBy`), next to the change time it already stored. Files synced before this release get the name on their next sync. Anonymized scopes never store it.

### Changed
- **Search results name a SharePoint file by its source name and type**, `Offer.pdf` with a PDF badge, instead of the indexed copy's `Offer.pdf.md`.

### Internal
- Alembic `0678_source_modified_by` adds `corpus_file_sources.source_modified_by` (Postgres-only table, no DuckDB step).
