### Removed
- Nine orphaned web files (`_connect/*.html` setup snippets, `filter-state.js`, `metric_modal.js`, `metric_modal.css`) that nothing referenced. A new guard (`tests/test_web_asset_reachability.py`) fails CI on the next unreferenced template / JS / CSS file.

### Changed
- The five `/api/admin/knowledge-digests` routes now publish named OpenAPI schemas (`KnowledgeDigestDetail`, `KnowledgeDigestPreview`, `KnowledgeDigestList`, `KnowledgeDigestRef`) instead of an untyped response body, so a generated API client can name the shape it receives. The JSON on the wire is unchanged.
