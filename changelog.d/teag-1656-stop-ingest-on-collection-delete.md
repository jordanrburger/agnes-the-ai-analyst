### Fixed
- **Deleting a collection now stops the text indexing of its documents.** A
  large document kept being chunked and embedded inside the API process for
  hours after its collection was deleted, holding about two CPU cores and
  slowing every other request on the instance. Document ingest now checks that
  the file and its collection still exist before each embedding batch and
  before storing chunks, and stops as soon as either is gone; a file whose
  ingest stopped is marked for review with a hint to reingest it. Tabular
  loading and ZIP unpacking still run to the end of their current step. The RC
  regression's near-limit upload test deletes its collection right after its
  checks.
