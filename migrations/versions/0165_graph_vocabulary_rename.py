"""Graph vocabulary alignment: the entity table is `nodes`, not `facts`.

Design: docs/superpowers/specs/2026-09-22-fact-graph-vocabulary-alignment.md

Agnes named two things the opposite of what the knowledge-graph industry
means by them: the `facts` table held ENTITIES (its columns are literally
`(id, type)`) while the actual assertions lived in `claims`. This revision
renames the entity side to `nodes`, closing the `nodes`/`edges` pair that
the producer wire contract (`{"nodes": [...], "edges": [...]}`) has used all
along. `claims`, `edges` and `corrections` keep their names deliberately.

ROLLING-DEPLOY SAFETY. Role-split instances upgrade by a sequential
`/readyz`-gated rolling recreate (scripts/ops/agnes-auto-upgrade.sh), so the
OUTGOING image serves traffic against this new schema for the length of the
rollout. Every renamed table therefore keeps an auto-updatable compatibility
VIEW under its old name, exposing any renamed column under its old name via
`AS`. Verified on PG 16: SELECT/INSERT/UPDATE/DELETE and `INSERT .. ON
CONFLICT` all work through such a view, including inference against the
functional unique index on `claims`. Revision 0166 (next release) drops the
views. It is not the only thing that comes out then, and the pieces do NOT
all expire together — see the retirement checklist in
docs/superpowers/specs/2026-09-22-fact-graph-vocabulary-alignment.md §6b,
which groups them by what actually gates each one (a deploy, stored data,
or never) and states the per-replica precondition to CHECK before
dropping these views. Do not treat "a release has passed" as that check:
`:stable` floats and `rollback-on-smoke-fail` can move it backwards, so an
instance may be serving an older image than the one that renamed these
tables. `alembic current` is necessary but not sufficient — the schema
moving says nothing about which code is reading it, which is why these
views exist at all.

WHAT IS DELIBERATELY *NOT* RENAMED, and why:

  * `claims.fact_id`, `corrections.subject_kind`, `corrections.subject_id`.
    A compatibility view can only carry a table whose name changes — a view
    cannot shadow a table that keeps its own name. `claims` and
    `corrections` keep theirs (the design keeps "claim"; `corrections` has
    no better name), so renaming their columns would either strand the
    outgoing image on the write path or require replacing the table with a
    view. The latter is not available: `tests/db_pg/test_schema_parity.py::
    test_alembic_head_materializes_every_model` introspects
    `get_table_names()`, which excludes views, and that guard exists because
    a schema gap wedges the whole instance at boot. Three column names are a
    far smaller cost than weakening it. The API renames its own wire field
    to `element_id` regardless — a column name and a wire field are
    independent.

  * `subject` -> `element` anywhere, and the `fact_id` COLUMNS. Both were in
    the design; stage 2 found neither can ship safely in this release.
    `corrections.subject_kind` stores the literal `'fact'` and the visibility
    predicate matches that literal directly (`src/repositories/graph_pg.py`,
    `verdict IN ('wrong','restricted')` -> withheld), so renaming the stored
    VALUE while a rolling recreate still has replicas querying `= 'fact'`
    would stop those corrections matching mid-rollout — and a `restricted`
    verdict that silently stops applying IS restricted content becoming
    visible. A vocabulary change must never be able to widen access. With
    `claims.fact_id` pinned by the view constraint above, the other two
    `fact_id` columns stay too: renaming two of three would leave the schema
    disagreeing with itself about what the column holding a node id is
    called, which is worse than all three being consistently behind. All of
    it moves together in a later change that can accept both values for one
    release before flipping.

  * The whole extraction stage (`extraction.facts.*`, `facts_llm_cache`,
    `facts_prompt`, the `sharepoint-facts-extraction` job kind). Those name
    the pipeline that *fills* the graph, which is a different concern. The
    producer module itself still changes where it genuinely speaks about the
    graph — the repository it calls, the ingest request models, the feature
    switch and the endpoint URL — just not in its own stage vocabulary.

Revision ID: 0165_graph_vocabulary_rename
Revises: 0164_sched_response_format
Create Date: 2026-09-22
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0165_graph_vocabulary_rename"
down_revision: Union[str, None] = "0164_sched_response_format"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


#: (old table, new table). Order is irrelevant — renames are metadata-only
#: and foreign keys follow the relation, not its name.
_TABLES: tuple[tuple[str, str], ...] = (
    ("facts", "nodes"),
    ("fact_aliases", "node_aliases"),
    ("fact_alias_sources", "node_alias_sources"),
    ("fact_collection_stats", "graph_collection_stats"),
    ("fact_collection_membership", "node_collection_membership"),
    ("fact_collection_type_counts", "node_collection_type_counts"),
    ("facts_ingest_runs", "graph_ingest_runs"),
)

#: (table AFTER rename, old column, new column).
_COLUMNS: tuple[tuple[str, str, str], ...] = (
    # `facts_count` counts nodes, sits on a renamed table, and is carried by
    # that table's compatibility view — self-contained, so it moves now.
    ("graph_collection_stats", "facts_count", "nodes_count"),
)

#: (old index, new index). Renaming a PK/UNIQUE index renames its constraint
#: with it, which is why the `*_pkey` rows need no separate constraint step.
_INDEXES: tuple[tuple[str, str], ...] = (
    ("facts_pkey", "nodes_pkey"),
    ("idx_facts_type", "idx_nodes_type"),
    ("fact_aliases_pkey", "node_aliases_pkey"),
    ("idx_fact_aliases_fact_id", "idx_node_aliases_fact_id"),
    ("idx_fact_aliases_natural_key", "idx_node_aliases_natural_key"),
    ("fact_alias_sources_pkey", "node_alias_sources_pkey"),
    ("fact_collection_stats_pkey", "graph_collection_stats_pkey"),
    ("fact_collection_membership_pkey", "node_collection_membership_pkey"),
    ("idx_fact_collection_membership_fact_id", "idx_node_collection_membership_fact_id"),
    ("fact_collection_type_counts_pkey", "node_collection_type_counts_pkey"),
    ("facts_ingest_runs_pkey", "graph_ingest_runs_pkey"),
    ("idx_facts_ingest_runs_created_at", "idx_graph_ingest_runs_created_at"),
)

#: old view name -> the SELECT that reproduces the pre-rename shape exactly,
#: column order included. Every column is a plain reference (an `AS` alias is
#: still one), which is what keeps these auto-updatable.
_COMPAT_VIEWS: tuple[tuple[str, str], ...] = (
    ("facts", "SELECT id, type, created_at FROM nodes"),
    ("fact_aliases", "SELECT fact_id, type, natural_key FROM node_aliases"),
    ("fact_alias_sources", "SELECT type, natural_key, corpus_id FROM node_alias_sources"),
    (
        "fact_collection_stats",
        "SELECT corpus_id, nodes_count AS facts_count, claims_count, edges_count, "
        "documents_with_claims, updated_at FROM graph_collection_stats",
    ),
    (
        "fact_collection_membership",
        "SELECT corpus_id, fact_id, claims_count, documents_count "
        "FROM node_collection_membership",
    ),
    ("fact_collection_type_counts", "SELECT corpus_id, type, count FROM node_collection_type_counts"),
    (
        "facts_ingest_runs",
        "SELECT id, created_at, corpus_ids, caller, documents_seen, claims_written, "
        "claims_rejected_count, claims_rejected, deferred, subjects_created, subjects_deleted, "
        "review_items, anonymization, source_urls_rejected_count, source_urls_rejected, "
        "llm_usage, edges_skipped_missing_endpoint FROM graph_ingest_runs",
    ),
)


def upgrade() -> None:
    for old, new in _TABLES:
        op.execute(f"ALTER TABLE {old} RENAME TO {new}")
    for table, old_col, new_col in _COLUMNS:
        op.execute(f"ALTER TABLE {table} RENAME COLUMN {old_col} TO {new_col}")
    for old, new in _INDEXES:
        op.execute(f"ALTER INDEX {old} RENAME TO {new}")
    for view, select in _COMPAT_VIEWS:
        op.execute(f"CREATE VIEW {view} AS {select}")


def downgrade() -> None:
    for view, _ in _COMPAT_VIEWS:
        op.execute(f"DROP VIEW IF EXISTS {view}")
    for old, new in _INDEXES:
        op.execute(f"ALTER INDEX {new} RENAME TO {old}")
    for table, old_col, new_col in _COLUMNS:
        op.execute(f"ALTER TABLE {table} RENAME COLUMN {new_col} TO {old_col}")
    for old, new in _TABLES:
        op.execute(f"ALTER TABLE {new} RENAME TO {old}")
