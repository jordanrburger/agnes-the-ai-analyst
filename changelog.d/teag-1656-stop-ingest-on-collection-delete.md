### Fixed
- **Deleting a collection now stops the ingest of its files.** A large file
  kept being chunked and embedded inside the API process for hours after its
  collection was deleted, holding about two CPU cores and slowing every other
  request on the instance. The ingest now checks that the file and its
  collection still exist before each embedding batch and before storing
  chunks, and stops as soon as either is gone. The RC regression's near-limit
  upload test deletes its collection right after its checks.
