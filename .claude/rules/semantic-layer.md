---
paths: ["src/semantic/**", "src/semantic_validation.py", "app/api/semantic*.py", "connectors/*/semantic*.py", "src/repositories/semantic_models*.py", "src/repositories/semantic_sources*.py", "services/scheduler/__main__.py", "app/api/keboola_semantic_layer_refresh.py", "src/repositories/semantic_health*.py", "src/repositories/semantic_feedback*.py"]
---

# Semantic layer (Apache Ossie documents)

A semantic model — datasets, per-column fields, relationships, metrics and
`ai_context` — is stored whole as an [Apache Ossie](https://ossie.apache.org/)
document in `semantic_models`, validated against a vendored, pinned JSON
Schema. `metric_definitions`, `glossary_terms` and `column_metadata` are
**projections** of that document and regenerable from it; the document is the
owner. Sources (`semantic_sources`) feed it over three transports — git clone,
upload, or an existing connection — each through an adapter whose entire
contract is `extract(config) -> list[str]` returning documents as text. Adapters
never write to the database, which is what makes a new source format additive.
Provenance is `(source, source_ref)` and a sync prunes only within its own; a
model owned by a source is read-only through the API (`409 source_owned`) so a
scheduled sync cannot silently revert a downstream edit. Reference:
[`docs/semantic-layer.md`](../../docs/semantic-layer.md). Design:
[`docs/superpowers/specs/2026-08-13-open-semantic-layer-contract-design.md`](../../docs/superpowers/specs/2026-08-13-open-semantic-layer-contract-design.md).

Note the neighbour: `src/semantic_validation.py` is a **query** validator (does
a SQL statement obey a document's constraints and dialects);
`src/semantic/document_validation.py` is a **document** validator (does a
document conform to the schema). Different concerns, adjacent names.

Completeness and trust are a separate, cross-source concern layered on top:
`src/semantic/coverage.py` scores every connected data source across six
domains (semantic model, metrics, glossary, skill, agent, knowledge base —
`compute_cross_domain_coverage`) and rolls up sync failures, disconnected
models, invalid documents, and static document-quality checks into one health
report (`compute_semantic_layer_health`), both served at `/admin/
semantic-layer`. Keboola's own binding-coverage engine
(`connectors/keboola/semantic_layer.py::compute_semantic_coverage`) is one
provider *inside* the cross-domain report, not a competitor. An admin can mute
a known finding (`semantic_health_mutes` — always with who/when/why, never
silently) and anyone can flag a wrong answer (`semantic_feedback`,
MCP `flag_semantic_issue`). All three new tables are Postgres-only (see
"Dual-backend discipline" in [`CLAUDE.md`](../../CLAUDE.md)).
