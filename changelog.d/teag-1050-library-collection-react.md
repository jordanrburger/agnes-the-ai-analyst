### Changed

- **The collection page (`/library/{slug}`) is now a React page.** Its files (search by name or folder, status filter, preview, download, re-ingest, delete), the search inside documents, the Facts section, uploads, the folder reindex, Edit details, Delete and sharing work as before, in both looks; the previous page stays at `/_legacy/library/{slug}` for comparison. New `GET /api/library/collections/{slug}` and `GET /api/library/collections/{slug}/facts` return what the page shows.
