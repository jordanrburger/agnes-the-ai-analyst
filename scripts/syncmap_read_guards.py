"""Read-path guards of the SharePoint access work, called from ``verify_syncmap``.

Every allow-list lives in ``READ_GUARD_ALLOW`` below, so a later slice extends one place.
The checks return plain tuples (path, line, rule, message, mirror); ``verify_syncmap``
turns them into blocking findings.
"""

from __future__ import annotations

import ast
import re


class _Methods(tuple):
    def format(self, cls: str) -> tuple[str, ...]:
        return tuple(f"{cls}.{name}" for name in self)


def _pairs(path: str, *qualnames: str) -> tuple[tuple[str, str], ...]:
    return tuple((path, qualname) for qualname in qualnames)


_CORPUS_FILES_UNSCOPED = _Methods(
    (
        "delete",
        "get",
        "get_many",
        "get_by_path",
        "list_children",
        "list_ids_outside_sharepoint",
        "has_files_outside_sharepoint",
        "count_by_storage_path",
        "status_counts_for_corpora",
        "in_flight_counts_for_corpora",
        "top_folder_status_counts",
        "extension_status_counts",
        "search_across_corpora",
    )
)
_CORPUS_CHUNKS_UNSCOPED = _Methods(
    (
        "delete_for_file",
        "reusable_vectors",
        "park_vectors",
        "clear_parked_vectors",
        "list_for_file",
        "list_text_for_file",
        "list_for_corpus",
        "list_for_corpus_batch",
        "count_for_corpus",
        "list_missing_embeddings",
        "set_missing_embeddings",
        "has_missing_embeddings",
        "stored_models",
        "drop_retired_vectors",
        "list_files_missing_pages",
        "list_chunk_pages",
    )
)
_CORPUS_FILES_COLLECTION_ONLY = _Methods(("list_for_corpora", "subfolders"))
_CORPUS_CHUNKS_COLLECTION_ONLY = _Methods(
    (
        "count_for_corpora",
        "list_embeddings_for_ids",
        "file_ids_with_text",
        "_path_prefix_clause",
    )
)
_CORPUS_FILE_SOURCES_UNSCOPED = _Methods(
    (
        "anchor_documents",
        "files_for_doc",
        "first_corpus_by_doc_id",
        "get",
        "get_by_source_doc_id",
        "graph_anchored_paths",
        "latest_indexed_changes",
        "pending_extraction_candidates",
        "resolve",
        "resolve_doc_labels",
        "source_modified_at_for",
        "stable_ids",
    )
)

READ_GUARD_ALLOW: dict[str, dict[str, tuple]] = {
    "read_tables": {
        "prefixes": (
            "src/sharepoint_access/scope.py",
            "src/sharepoint_access/acl_facets.py",
            "src/sharepoint_access/collection_stats.py",
            "src/repositories/sp_origin_pg.py",
            "src/repositories/ops_export_pg.py",
            "src/repositories/graph_alias_provenance_pg.py",
            "src/repositories/graph_merge_pg.py",
            "src/facts/merge_plan.py",
            "scripts/facts_merge_plan.py",
            "src/repositories/graph_resolution_pg.py",
            "scripts/facts_resolution_plan.py",
            "scripts/ontology/off_vocabulary_report.py",
            "src/repositories/source_anchors_pg.py",
            "src/source_anchors.py",
            "src/models/",
            "src/ingest/runner.py",
            "src/ingest/bundle.py",
            "src/search/collection_copy.py",
            "src/search/collection_mirror.py",
            "src/knowledge_packaging.py",
            "connectors/sharepoint/",
            "app/api/admin_extraction.py",
            "app/resource_types.py",
            "migrations/",
            "tests/",
            "scripts/syncmap_read_guards.py",
            "scripts/facts_quality_report.py",
            "scripts/eval/wide_company/facts_export.py",
            "scripts/eval/graph_reader.py",
            "src/graph_typed_values.py",
            "scripts/graph/rebuild_typed_values.py",
        ),
        "functions": (
            *_pairs("src/sharepoint_access/graph_ingest.py", "resolve_ordinary_document"),
            *_pairs(
                "src/repositories/document_reader_access_pg.py",
                "DocumentReaderAccessPgRepository.reserve_collection",
                "DocumentReaderAccessPgRepository._release_empty_reservation",
                "DocumentReaderAccessPgRepository.publish",
                "DocumentReaderAccessPgRepository.set_workbook_evidence",
                "DocumentReaderAccessPgRepository.visible_file_ids",
                "DocumentReaderAccessPgRepository.file_hashes",
            ),
            *_pairs(
                "src/repositories/graph_pg.py",
                "GraphPgRepository.add_alias_source",
                "GraphPgRepository.create_edge",
                "GraphPgRepository.delete_claims_for_file",
                "GraphPgRepository._delete_file_evidence",
                "GraphPgRepository.reassign_file_corpus",
                "GraphPgRepository.ingest_batch",
                "GraphPgRepository.sweep_orphans",
                "GraphPgRepository._resolve_alias",
                "GraphPgRepository._propose_duplicate_candidates",
                "GraphPgRepository._bump_collection_stats_impl",
                "GraphPgRepository._decrement_collection_stats_impl",
                "GraphPgRepository._rebuild_one_collection_stats",
                "GraphPgRepository.rebuild_collection_stats",
                "GraphPgRepository.collection_stats_consistency_check",
                "GraphPgRepository.claims_count_by_file",
                "GraphPgRepository.approximate_counts_for_collections",
                "GraphPgRepository.natural_keys_for",
                "GraphPgRepository._subject_label",
                "GraphPgRepository._subject_status",
                "GraphPgRepository._subject_statuses",
                "GraphPgRepository._node_visible_sql",
                "GraphPgRepository.facet_top_values_for_collections",
                "_latest_date_attribute_conflicts_sql",
            ),
            *_pairs(
                "scripts/eval/coverage_check.py",
                "StoredReader.documents",
                "StoredReader.documents_by_id",
                "StoredReader.chunks_for",
                "StoredReader.batch",
            ),
            *_pairs("src/sharepoint_access/typed_search.py", "candidate_ids"),
            *_pairs(
                "src/repositories/file_corpora_pg.py",
                "FileCorporaPgRepository.keep_folder_if_not_single",
                "FileCorporaPgRepository.retire_if_empty",
            ),
            *_pairs(
                "src/repositories/file_corpora.py",
                "FileCorporaRepository.keep_folder_if_not_single",
                "FileCorporaRepository.retire_if_empty",
            ),
            *_pairs(
                "src/repositories/corpus_files_pg.py",
                *_CORPUS_FILES_UNSCOPED.format("CorpusFilesPgRepository"),
            ),
            *_pairs(
                "src/repositories/corpus_files.py",
                *_CORPUS_FILES_UNSCOPED.format("CorpusFilesRepository"),
                *_CORPUS_FILES_COLLECTION_ONLY.format("CorpusFilesRepository"),
            ),
            *_pairs("src/search/collection_mirror.py", "sync_chunks", "sync_chunk_vectors"),
            *_pairs(
                "src/repositories/corpus_chunks_pg.py",
                *_CORPUS_CHUNKS_UNSCOPED.format("CorpusChunksPgRepository"),
                "CorpusChunksPgRepository.scan_missing_embeddings",
                "CorpusChunksPgRepository.sample_vector_shapes",
                "CorpusChunksPgRepository.has_side_vectors",
            ),
            *_pairs(
                "src/repositories/corpus_chunks.py",
                *_CORPUS_CHUNKS_UNSCOPED.format("CorpusChunksRepository"),
                *_CORPUS_CHUNKS_COLLECTION_ONLY.format("CorpusChunksRepository"),
            ),
            *_pairs(
                "src/repositories/corpus_file_sources_pg.py",
                *_CORPUS_FILE_SOURCES_UNSCOPED.format("CorpusFileSourcesPgRepository"),
            ),
            *_pairs(
                "src/repositories/sharepoint_acl_pg.py",
                "SharePointAclPgRepository.ingested_items",
                "SharePointAclPgRepository.unbound_sharepoint_files",
                "SharePointAclPgRepository.orphan_files",
                "SharePointAclPgRepository.files_not_ready",
                "SharePointAclPgRepository._collections_of",
            ),
            *_pairs(
                "src/repositories/sp_content_dependencies_pg.py",
                "SpContentDependenciesPgRepository.sharepoint_files",
            ),
            *_pairs(
                "src/repositories/sharepoint_collection_consolidation_pg.py",
                "SharePointCollectionConsolidationPgRepository.consolidate",
                "SharePointCollectionConsolidationPgRepository.preview",
            ),
        ),
    },
    "read_model_switch": {
        "prefixes": (
            "src/sharepoint_access/read_model.py",
            "app/switches.py",
            "app/api/admin.py",
            "tests/",
            "migrations/",
            "scripts/syncmap_read_guards.py",
        ),
        "functions": (),
    },
    "sp_tables": {
        "prefixes": (
            "src/repositories/__init__.py",
            "src/accounts/references.py",
            "src/sharepoint_access/predicate.py",
            "src/sharepoint_access/dependencies.py",
            "src/repositories/sharepoint_acl_pg.py",
            "src/repositories/sharepoint_drive_sync_pg.py",
            "src/repositories/sharepoint_fence_pg.py",
            "src/repositories/sharepoint_memberships_pg.py",
            "src/repositories/sp_content_dependencies_pg.py",
            "migrations/",
            "scripts/migrate_duckdb_to_pg/__init__.py",
            "src/models/",
            "tests/",
            "scripts/syncmap_read_guards.py",
        ),
        "functions": (),
    },
    "frozen_growth": {
        "prefixes": (
            "connectors/sharepoint/crawler.py",
            "src/repositories/graph_pg.py",
            "app/api/admin_sharepoint.py",
            "connectors/sharepoint/facts_extraction.py",
        ),
        "functions": (),
    },
}

READ_TABLES = (
    "claims",
    "corpus_files",
    "corpus_chunks",
    "corpus_file_sources",
    "nodes",
    "edges",
    "node_aliases",
    "node_alias_sources",
    "node_alias_file_sources",
    "node_collection_membership",
    "node_collection_acl_membership",
    "edge_collection_membership",
    "graph_collection_stats",
    "node_collection_type_counts",
)
READ_MODELS = (
    "Claim",
    "CorpusFile",
    "CorpusChunk",
    "CorpusFileSource",
    "Node",
    "Edge",
    "NodeAlias",
    "NodeAliasSource",
    "NodeAliasFileSource",
    "NodeCollectionMembership",
    "NodeCollectionAclMembership",
    "EdgeCollectionMembership",
    "GraphCollectionStats",
    "NodeCollectionTypeCounts",
)
SP_MODELS_PATH = "src/models/sharepoint_access.py"

Hit = tuple[str, int, str, str, str]

_SQL_GAP = r"(?:\s|\\n|\\t|\+|[rRfFbB]?[\"'])*"
_TABLE_RE = re.compile(
    rf"\b(?:FROM|JOIN){_SQL_GAP}(?:\w+\.)?(?:\"|')?({'|'.join(READ_TABLES)})\b",
    re.IGNORECASE,
)
_ORM_RE = re.compile(rf"\bselect\(\s*({'|'.join(READ_MODELS)})\b")
_SWITCH_RE = re.compile(r"sharepoint_read_model|[\"']read_model[\"']")


def _allowed_path(check: str, path: str) -> bool:
    return path.startswith(READ_GUARD_ALLOW[check]["prefixes"])


def _function_spans(tree: ast.Module) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                walk(child, f"{prefix}{child.name}.")
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname = f"{prefix}{child.name}"
                spans.append((child.lineno, child.end_lineno or child.lineno, qualname))
                walk(child, f"{qualname}.")
            else:
                walk(child, prefix)

    walk(tree, "")
    return spans


def _allowed_function(check: str, path: str, line: int, spans: list[tuple[int, int, str]]) -> bool:
    pairs = {fn for p, fn in READ_GUARD_ALLOW[check]["functions"] if p == path}
    if not pairs:
        return False
    for start, end, qualname in spans:
        if start <= line <= end and any(qualname == fn or qualname.startswith(f"{fn}.") for fn in pairs):
            return True
    return False


def _line_of(source: str, offset: int) -> int:
    return source.count("\n", 0, offset) + 1


def _hits(regex: re.Pattern[str], source: str, added_linenos: set[int]) -> list[tuple[int, str]]:
    found = []
    for match in regex.finditer(source):
        first, last = _line_of(source, match.start()), _line_of(source, match.end())
        if any(n in added_linenos for n in range(first, last + 1)):
            found.append((last, match.group(1) if match.groups() else match.group(0)))
    return found


def check_read_tables(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Hit]:
    out: list[Hit] = []
    for path, lines in added.items():
        source = sources.get(path)
        if source is None or not path.endswith(".py") or _allowed_path("read_tables", path):
            continue
        try:
            spans = _function_spans(ast.parse(source))
        except (SyntaxError, ValueError):
            spans = []
        linenos = {n for n, _ in lines}
        for regex in (_TABLE_RE, _ORM_RE):
            for line, token in _hits(regex, source, linenos):
                if _allowed_function("read_tables", path, line, spans):
                    continue
                out.append(
                    (
                        path,
                        line,
                        "read-scope: knowledge table read outside ReadScope",
                        (
                            f"`{token}` is read here without going through the scope. Read it through a repository "
                            f"method that takes a ReadScope (src/sharepoint_access/scope.py); a writer or a deliberately "
                            f"unscoped system job is registered in READ_GUARD_ALLOW['read_tables'] in "
                            f"scripts/syncmap_read_guards.py."
                        ),
                        "src/sharepoint_access/scope.py",
                    )
                )
    return out


def check_read_model_switch(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Hit]:
    out: list[Hit] = []
    for path, lines in added.items():
        if not path.endswith(".py") or _allowed_path("read_model_switch", path):
            continue
        for lineno, text in lines:
            if _SWITCH_RE.search(text):
                out.append(
                    (
                        path,
                        lineno,
                        "read-scope: read_model switch read outside read_model.current()",
                        (
                            "The sharepoint read_model switch is read in one place. Call "
                            "src.sharepoint_access.read_model.current() instead of reading the switch or the "
                            "`read_model` key."
                        ),
                        "src/sharepoint_access/read_model.py",
                    )
                )
    return out


def sp_table_names(models_source: str | None) -> set[str]:
    if not models_source:
        return set()
    try:
        tree = ast.parse(models_source)
    except (SyntaxError, ValueError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for stmt in node.body:
            if (
                isinstance(stmt, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in stmt.targets)
                and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str)
                and stmt.value.value.startswith("sp_")
            ):
                names.add(stmt.value.value)
    return names


def check_sp_tables(added: dict[str, list[tuple[int, str]]], sp_tables: set[str]) -> list[Hit]:
    if not sp_tables:
        return []
    regex = re.compile(rf"\b({'|'.join(re.escape(t) for t in sorted(sp_tables))})\b")
    out: list[Hit] = []
    for path, lines in added.items():
        if not path.endswith(".py") or _allowed_path("sp_tables", path):
            continue
        for lineno, text in lines:
            match = regex.search(text)
            if match:
                out.append(
                    (
                        path,
                        lineno,
                        "read-scope: sp_* table touched outside the access modules",
                        (
                            f"`{match.group(1)}` belongs to the access layer. Go through src/sharepoint_access "
                            f"(predicate / dependencies / bindings / memberships); a new owner is registered in "
                            f"READ_GUARD_ALLOW['sp_tables'] in scripts/syncmap_read_guards.py."
                        ),
                        "src/sharepoint_access/predicate.py",
                    )
                )
    return out


def check_frozen_growth(numstat: str) -> list[Hit]:
    frozen = READ_GUARD_ALLOW["frozen_growth"]["prefixes"]
    out: list[Hit] = []
    for raw in numstat.splitlines():
        parts = raw.split("\t")
        if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        path = parts[2]
        if path not in frozen:
            continue
        net = int(parts[0]) - int(parts[1])
        if net > 0:
            out.append(
                (
                    path,
                    1,
                    "read-scope: net growth in a frozen file",
                    (
                        f"{path} grew by {net} net lines. New behaviour goes into its own module (src/sharepoint_access "
                        f"or a new connector module); this file may only shrink or stay the same size. The file list is "
                        f"READ_GUARD_ALLOW['frozen_growth'] in scripts/syncmap_read_guards.py."
                    ),
                    "src/sharepoint_access/",
                )
            )
    return out


def check_read_guards(
    added: dict[str, list[tuple[int, str]]],
    sources: dict[str, str],
    numstat: str,
    sp_models_source: str | None,
) -> list[Hit]:
    return [
        *check_read_tables(added, sources),
        *check_read_model_switch(added, sources),
        *check_sp_tables(added, sp_table_names(sp_models_source)),
        *check_frozen_growth(numstat),
    ]
