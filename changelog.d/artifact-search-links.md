### Added
- **Artifact search now reads the documents.** The search box on Artifacts (and `q` on
  `GET /api/artifacts`, `agnes artifact list`, MCP `artifact_list`) also matches the text
  of the current version, ranks the best match first and shows a short highlighted excerpt
  (`search_snippet`). Only artifacts you can open are ever searched. Existing artifacts are
  indexed in the background after the upgrade (new `artifacts-index` worker job).
- **Links between artifacts.** Every artifact page has a Links card: *Related* (added by an
  Editor), *References* (found automatically in the document's own links) and *Referenced
  by*. Artifacts you cannot read are left out entirely. New `GET /api/artifacts/{id}/links`,
  `GET /api/artifacts/{id}/context`, `POST /api/artifacts/{id}/related`,
  `DELETE /api/artifacts/{id}/related/{target_id}`, MCP `artifact_links` /
  `artifact_link_add` / `artifact_link_remove` and CLI `agnes artifact connections` /
  `agnes artifact link add|remove`.

### Changed
- `GET /api/artifacts` accepts `sort=relevance`, which is the default when `q` is given.

### Internal
- Migration `0182_artifact_search_links` adds `artifact_search_index` and `artifact_links`
  (Postgres-only).
