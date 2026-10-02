### Added
- **Download the original file you uploaded to a collection.** Every file in a
  collection now has a download control — on the collection's file list and on
  the file's own page — and `GET /api/collections/{id}/files/{file_id}/raw`
  returns the stored bytes of any format (docx, xlsx, pptx, csv, zip, eml, …)
  as an attachment instead of `415`. Images and PDFs still open inline in the
  preview; `?download=true` forces an attachment for them. From a terminal:
  `agnes collections download <collection> <file> [--out PATH]`. The access
  check is the preview's, so a file you cannot read is still a `404`.
