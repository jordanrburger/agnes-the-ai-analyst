### Changed

- **BREAKING** The fact graph's entity side is now called **nodes**, not facts —
  the `facts` table held entities while the assertions about them lived in
  `claims`, which inverts what RDF, Wikidata and property graphs all mean by
  those words. `nodes`/`edges` also closes the pair the ingest wire contract
  (`{"nodes": [...], "edges": [...]}`) has used since day one. Every retired
  name keeps working for one release, so nothing breaks on upgrade:
  - **MCP tools** `fact_search`, `fact_type_map`, `fact_facets`,
    `fact_neighbors`, `fact_claims`, `fact_edges` are now `graph_search`,
    `graph_type_map`, `graph_facets`, `graph_neighbors`, `graph_claims`,
    `graph_edges`. The old names stay callable but are no longer listed in
    `tools/list`.
  - **REST** `/api/facts/*` is now `/api/graph/*` (and `/api/admin/facts/*` →
    `/api/admin/graph/*`). The old paths stay mounted on the same handlers,
    omitted from the OpenAPI schema.
  - **CLI** `agnes facts …` is now `agnes graph …` (and `agnes admin facts …`
    → `agnes admin graph …`). The old verb still resolves; it is hidden from
    `--help`.
  - **Config** `facts.enabled` / `facts.visibility_mode` are now
    `graph.enabled` / `graph.visibility_mode`, and `AGNES_FACTS_ENABLED` /
    `AGNES_FACTS_VISIBILITY_MODE` are now `AGNES_GRAPH_ENABLED` /
    `AGNES_GRAPH_VISIBILITY_MODE`. The retired spellings are still read, with
    a one-time startup warning naming the key to rename. **Rename them before
    the next release, when the fallback is removed.**
  - **Audit actions** `facts.*` are now `graph.*`. Historical `audit_log` rows
    keep the old action names and stay classifiable via `LEGACY_ALIASES`.
- Schema: `facts` → `nodes`, plus `fact_aliases`, `fact_alias_sources`,
  `fact_collection_membership`, `fact_collection_type_counts`,
  `fact_collection_stats` and `facts_ingest_runs` (migration
  `0148_graph_vocabulary_rename`). Every renamed table keeps an
  auto-updatable compatibility view under its old name so a rolling recreate
  never serves against a schema the outgoing image cannot read; the views are
  dropped a release later.
- `claims`, `edges`, `corrections`, `claim.attrs`, `claim.quote`,
  `claim.corpus_id` and `audience` are unchanged — each already maps to a
  standard concept. The extraction stage keeps its own `facts` vocabulary
  (`extraction.facts.*`, `facts_llm_cache`, the `sharepoint-facts-extraction`
  job kind): it names the pipeline that fills the graph, not the graph.

### Internal

- The `subject` → `element` rename and the `fact_id` column renames are
  deliberately deferred. `corrections.subject_kind` stores the literal
  `'fact'` and the visibility predicate matches that literal, so changing the
  stored value mid-rollout would stop `restricted` corrections matching — a
  vocabulary change must never be able to widen access, even briefly. They
  need a release that accepts both values before flipping.
