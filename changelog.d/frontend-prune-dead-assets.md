### Removed
- Five orphaned web files that nothing referenced: `filter-state.js`, `metric_modal.js`, `metric_modal.css`, and — surfaced by the guard below once comments stopped counting — `marketplace.css` (no page has linked it since the standalone browse shell was retired) and `catalog_card.js` (nothing loads it and no template calls the `catalog_card()` macro whose buttons it bound). The `.cc-*` styles stay: four pages still dress buttons with them.
- A new guard (`tests/test_web_asset_reachability.py`) fails CI on the next unreferenced template / JS / CSS file. A basename mentioned only in a **comment** does not count as a reference — prose about a file is not a load of it, and outlives what it describes; corpus files are matched with their comments stripped (`tokenize` for Python, the unambiguous block/line forms elsewhere).

### Changed
- The five `/api/admin/knowledge-digests` routes now publish named OpenAPI schemas (`KnowledgeDigestDetail`, `KnowledgeDigestPreview`, `KnowledgeDigestList`, `KnowledgeDigestRef`) instead of an untyped response body, so a generated API client can name the shape it receives. The JSON on the wire is unchanged.
