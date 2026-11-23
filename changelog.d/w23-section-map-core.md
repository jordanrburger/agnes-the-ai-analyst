### Changed
- **Sections of HTML pages, HTML homes with a Markdown companion and composed artifacts can now be listed
  and read.** The page outline and section read answer for these revisions too and say where the text comes
  from in `source_kind` (`markdown`, `html_companion` or `composed_reading`); replacing a section stays
  Markdown-only, and other kinds answer `409 section_replace_unsupported` with a hint for their kind. Stored
  outlines are rebuilt on first use, a section read or replace is refused with `storage_failed` when the
  stored source no longer matches its outline, and a section replace keeps the parser settings of the
  revision it edits. Behind `artifact_knowledge_spaces`. See [Edit one section of a page](/documentation/artifact-page-sections).
