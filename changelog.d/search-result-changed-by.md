### Added
- **Document search results say when a file last changed and who changed it.** Each result row in chat and in Library's "Found inside files" shows the quoted passage, then a line such as `p. 2 · Changed yesterday by Anna Fields · 00_Customers › Acme › Sales`. The date is the one the source system (SharePoint) reports ("today", "yesterday", otherwise the date). The page shows only when the quoted sentence is on the chunk's own page, and a deck says "slide". Uploaded files show only their folder: an upload time is never shown as a change date. `GET /api/collections/search`, the `collections_search` MCP tool and `agnes collections search` carry the same values per hit as `modified_at`, `modified_by` and `page` (each `null` when unknown).
- **The SharePoint sync records who last changed each file** (Graph's `lastModifiedBy`), next to the change time it already stored. A change made by an app or a system account ("SharePoint App", "System Account") stores no person. Anonymized scopes never store it. Files already synced get the name when they next change or when their scope is fully resynced.

### Changed
- **Search results name a SharePoint file by its source name and type**, `Offer.pdf` with a PDF badge, instead of the indexed copy's `Offer.md` or `Offer.pdf.md`. Copied links and "Ask about these" use the same name.

### Internal
- Alembic `0679_source_modified_by` adds `corpus_file_sources.source_modified_by` (Postgres-only table, no DuckDB step).
