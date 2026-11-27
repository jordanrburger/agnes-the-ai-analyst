### Added
- **Scan OCR has a daily spend cap.** `extraction.scan_ocr.daily_spend_cap_usd` limits what
  OCR of scanned PDFs may spend in one UTC day (25 US dollars when empty, 0 stops it). At the
  cap the crawl pauses OCR for the rest of the run: documents stay in the empty backlog and
  `extraction/retry-empty` replays them after 00:00 UTC. The pause shows in the run's `scan_ocr` report.
