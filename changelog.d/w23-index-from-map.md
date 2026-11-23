### Changed
- **Search by meaning now indexes each section of a document on its own.** Search windows are built from
  the same section map that section outline and read use: every heading level gets its own window with the
  section's own text, a heading with no text of its own is skipped, and a Page's summary and keywords are a
  window of their own. Pages are mapped from their whole text. Documents without a usable map are indexed
  as before. When the embedding model fails, the previous search windows stay searchable until the
  re-index succeeds. Every artifact is re-indexed once after the upgrade. Behind `better_search`.
