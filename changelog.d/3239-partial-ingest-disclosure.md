### Fixed
- **A scanned PDF is no longer rejected with "neither is available".** A PDF with
  no text layer now says it has no extractable text and looks like a scan (OCR is
  off unless `extraction.scan_ocr.enabled` is on), and a PDF pypdf cannot parse
  says it is damaged, instead of blaming a missing extractor.
- **RTF uploads no longer index control words.** Without Docling, `.rtf` files are
  stripped of `\par`, `{\rtf`, font tables and other markup before chunking.
- **Every sheet of an XLSX workbook is loaded.** A workbook with several sheets
  becomes one table per sheet (named after the sheet); a sheet that could not be
  loaded is named in the file's `processing_detail` note.
- **Uploads that are only partly processed say what was skipped.** Tabular files
  (CSV, TSV, JSON, JSONL, Parquet, XLSX) record that they were loaded as tables and
  are found by file name only in collection search; an `.eml` names the
  attachments it skipped. The note shows under the file in the Library.
- **A failed vision call is no longer shown as "no model/key".** An image whose
  vision call failed (for example one above the API size limit) records the error
  in `processing_detail` (`vision_error`); "awaiting vision (no model/key)" is kept
  for an instance where vision really is not configured.
