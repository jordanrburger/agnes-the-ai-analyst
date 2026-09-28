### Fixed
- **A content-filter refusal on one scanned page no longer pauses scan OCR
  for the rest of the crawl.** The OCR step treated any HTTP 400 from the
  model provider as a permanent account-level refusal. One page whose output
  the provider's content filter blocked ("Output blocked by content filtering
  policy") therefore stopped OCR for every document after it, and those scans
  were indexed with no text. That page is now recorded as failed, and the
  rest of the document and the run are transcribed normally. Documents a
  paused run left empty can be replayed with `retry-empty`.
