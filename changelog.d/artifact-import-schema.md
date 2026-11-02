### Added
- Artifacts can now carry where an imported comment, reply, decision or version
  originally came from. The comments panel, the editor's comments and the
  decisions card show "Originally Alice, 3 Oct 2026 · imported" in place of the
  local author when the archive claimed one. The claims are never matched to
  local accounts. Behind the `artifact_knowledge_spaces` switch.
- An artifact that is still being imported, or whose import failed, is hidden
  everywhere (detail, list, search, feed, knowledge bundle, reader host,
  collections, notifications) until the import completes.
