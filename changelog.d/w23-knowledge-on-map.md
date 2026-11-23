### Changed
- **The knowledge bundle's outline now comes from the same section map as the page outline.** Each heading
  is plain text with its character offset into the revision's Markdown source; the outline also says which
  `revision` it belongs to and a `status` (`ok`, `no_source`, `too_many` or `unavailable`). Callers who may
  read the source (Editors and agents with a content grant) also get each heading's section `id` and
  `parent_id`; Readers, guests and agents without a grant do not. A version without Markdown, such as an
  HTML page without a companion, lists no headings. Behind `artifact_knowledge_spaces`. See
  [Everything about an artifact in one read](/documentation/artifacts#everything-about-an-artifact-in-one-read).
