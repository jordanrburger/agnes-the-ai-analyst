### Added
- **Document search knows which page a passage is on.** Newly indexed PDFs and
  PowerPoint decks (uploaded, or synced from SharePoint) store the page or
  slide each search chunk starts on in `corpus_chunks.page`, so results can
  quote "…passage…" p. 4 (slide 4 for decks). Pages come from boundaries the
  converter already marks, so chunk text and ranking are unchanged. Word,
  spreadsheets, HTML and Docling-converted uploads keep no page. Uploads and
  decks indexed before this change get pages when re-indexed; a SharePoint PDF
  gets them when the sync next converts it, because a re-index reads the
  stored copy, and an older stored scan transcript can hold a rule that reads
  exactly like a page break, so its pages stay empty rather than wrong.

### Changed
- **Re-indexing a SharePoint PDF or deck reads its stored text as the sync did.**
  On images with Docling, a re-index used to run Docling over the stored
  markdown again, which re-rendered it and could change its search text; it
  now reads it as-is, matching what the sync indexed. A blank-line-wrapped
  `---` inside one page of an OCR transcript or a degraded PDF page is now
  escaped so it cannot read as a page break.
