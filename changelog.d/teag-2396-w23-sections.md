### Added
- **A search result names the exact section it matched, so you and your assistant can open it directly.**
  Where Pages are on, `best_section` in `GET /api/artifacts?q=…`, `artifact_list` and
  `agnes artifact list` carries a section address (`section_id`, `revision`, `section_sha256`) that
  `agnes artifact page section … --version N` and `artifact_page_section_read` open (page `home` for the
  home document). It is given only to callers who may read that section's source; otherwise
  `address_unavailable` says why (`no_source_access`, `stale`, `not_a_section`, `no_markdown`,
  `too_many_sections`, `unavailable`), and a stale index is queued for reindexing. For the first five
  results the re-ranking model now picks the best section among up to eight matching passages; the order
  of the results does not change. Behind `better_search`.
- **Text spans and composed blocks name the section they belong to.** `agnes artifact outline`, the
  `artifact_outline` tool and `GET /api/artifacts/{id}/versions/{n}/outline` add `section_id` to each span and
  block, the home section it falls in, to read on its own with the page section tools. It is filled only for
  callers who may read the source (Editors and agents with a content grant; Readers always get null) and only
  when the page's headings line up exactly with its section map; a composed block spanning two sections, and the
  generated title and Datasets sections, get none. Behind `artifact_content_and_design_separation` and
  `artifact_knowledge_spaces`.
### Changed
- **Search by meaning now indexes each section of a document on its own.** Search windows are built from
  the same section map that section outline and read use: every heading level gets its own window with the
  section's own text, a heading with no text of its own is skipped, and a Page's summary and keywords are a
  window of their own. Pages are mapped from their whole text. Documents without a usable map are indexed
  as before. When the embedding model fails, the previous search windows stay searchable until the
  re-index succeeds. Every artifact is re-indexed once after the upgrade. Behind `better_search`.
- **The knowledge bundle's outline now comes from the same section map as the page outline.** Each heading
  is plain text with its character offset into the revision's Markdown source; the outline also says which
  `revision` it belongs to and a `status` (`ok`, `no_source`, `too_many` or `unavailable`). Callers who may
  read the source (Editors and agents with a content grant) also get each heading's section `id` and
  `parent_id`; Readers, guests and agents without a grant do not. A version without Markdown, such as an
  HTML page without a companion, lists no headings. Behind `artifact_knowledge_spaces`. See
  [Everything about an artifact in one read](/documentation/artifacts#everything-about-an-artifact-in-one-read).
- **Sections of HTML pages, HTML homes with a Markdown companion and composed artifacts can now be listed
  and read.** The page outline and section read answer for these revisions too and say where the text comes
  from in `source_kind` (`markdown`, `html_companion` or `composed_reading`); replacing a section stays
  Markdown-only, and other kinds answer `409 section_replace_unsupported` with a hint for their kind. Stored
  outlines are rebuilt on first use, a section read or replace is refused with `storage_failed` when the
  stored source no longer matches its outline, and a section replace keeps the parser settings of the
  revision it edits. Behind `artifact_knowledge_spaces`. See [Edit one section of a page](/documentation/artifact-page-sections).
### Fixed
- **Text that starts with `#` stays text in Markdown exports.** Converting HTML to Markdown (artifact
  Markdown export, `artifact_read` of an HTML version without a companion, the reading text of composed artifacts)
  turned a paragraph or list item such as `# of users` into a heading; a leading `#` in text (not in code) is now
  escaped as `\#`.
