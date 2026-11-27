### Added
- **Admins can add page numbers to documents indexed before search had them.**
  A new background job, `corpus-chunks-pages` (start it with
  `POST /api/jobs` `{"kind": "corpus-chunks-pages"}`), re-reads each PDF or
  deck's stored copy and fills in the page or slide on its existing search
  chunks. It never deletes, re-chunks or re-embeds anything, so search keeps
  working unchanged while it runs; a file whose stored text no longer matches
  its chunks is skipped and keeps no page. It is not scheduled and runs in
  one-minute slices until it has visited every file. PDFs synced from
  SharePoint are only included when the admin adds
  `"scan_ocr_never_used": true` to the job's payload, confirming scan OCR was
  never switched on for the instance; without it they are held back and
  counted.
