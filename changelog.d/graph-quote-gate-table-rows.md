### Fixed
- **Knowledge extraction keeps facts quoted from table rows and headings.** A
  verbatim quote that started with a table pipe (`|`), a heading mark (`#`) or
  a blockquote mark (`>`) was dropped as not meaningful, although the
  extraction prompt asks for table rows quoted as they appear. These leading
  marks are now trimmed before the quote check, and the trimmed quote, still an
  exact substring of the document, is what reaches the graph. When a quote is
  still rejected because it is a fragment such as `.pdf`, the corrective retry
  now tells the model that reason instead of saying the quote was not verbatim.
