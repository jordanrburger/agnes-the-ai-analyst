### Changed
- **Scanned PDFs uploaded to a collection are read with scan OCR whenever scan OCR is on.** The
  second switch `features.library_upload_scan_ocr` is gone; a value left in `instance.yaml` is
  ignored. An instance with `extraction.scan_ocr.enabled: true` and the old switch off, such as one
  that turned OCR on for a SharePoint crawl only, now transcribes uploaded scans too, with the same
  triage, page cap and cost per page as the crawl. With `extraction.scan_ocr.enabled` off, an
  uploaded scan is still rejected as before.
