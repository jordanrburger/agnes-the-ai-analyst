### Added
- **A scanned PDF uploaded to a collection can now be read by scan OCR.** With the new rollout switch
  `library_upload_scan_ocr` and `extraction.scan_ocr.enabled` both on, a PDF with page images only is
  transcribed by the vision model, the same way a SharePoint crawl reads it, and indexed. A failed
  transcription leaves the file in Needs review with the reason. With either switch off, such a PDF is
  rejected as a scan, as before. See `docs/feature-flags.md`.
