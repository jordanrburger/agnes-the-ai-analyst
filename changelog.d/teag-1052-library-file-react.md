### Changed

- **The file page (`/library/{slug}/f/{file_id}`) is now a React page.** Preview, Download, Open in source, Publish, Ask Agnes, Delete, the file's own sharing, its indexing state and the Knowledge graph card work as before, in both looks; the back arrow still follows where you came from (`?from=library`). The previous page stays at `/_legacy/library/{slug}/f/{file_id}` for comparison. New `GET /api/library/collections/{slug}/files/{file_id}` and `.../graph` return what the page shows.
