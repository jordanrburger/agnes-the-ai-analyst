from __future__ import annotations

import ast
import functools
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ("app", "cli", "services", "src", "connectors")

RAW_READERS: dict[tuple[str, str], str] = {
    (
        "app/api/authoring_suggestions.py",
        "_replay_semantic_model",
    ): "pending-suggestion bookkeeping for the document just applied",
    ("src/semantic/dataset_links.py", "clear_link"): "validity check of the stored document; no content is served",
    ("src/semantic/dataset_links.py", "_datasets"): "dataset names only; annotations never change names",
    ("src/semantic/dataset_links.py", "_model_row"): "validity check of the stored document; no content is served",
    ("src/semantic/dataset_links.py", "unmapped_datasets"): "dataset sources only; annotations never change them",
    ("src/semantic/orphans.py", "_live_dataset_table_ids"): "dataset sources only; annotations never change them",
    (
        "connectors/keboola/semantic_layer.py",
        "_store_ossie_documents",
    ): "prunes what the source's own previous document projected",
    ("app/api/semantic_models.py", "update_semantic_model"): "admin edit of an Agnes-owned document",
    ("app/api/semantic_models.py", "delete_semantic_model"): "prune of the stored document on delete",
    ("app/api/semantic_models.py", "semantic_models_bundle"): "receives rows _accessible_valid_rows made effective",
    (
        "app/web/semantic_layer_view.py",
        "document_models",
    ): "receives rows readable_semantic_model_rows and _readable_model_for_link made effective",
    ("app/web/semantic_layer_view.py", "projected_metric_ids"): "metric ids only; annotations never change names",
    ("src/corporate_memory/source_gaps.py", "semantic_layer_names"): "model names only; annotations never change names",
    (
        "src/corporate_memory/source_gaps.py",
        "_model_terms",
    ): "metric and glossary names only; annotations never change names",
    (
        "src/semantic/annotation_review.py",
        "_source_owned_model",
    ): "checks the stored row exists, is valid and is owned by a source",
    (
        "src/semantic/annotation_review.py",
        "decide_locked",
    ): "an annotation's base is the source's own text, never the effective text",
    (
        "src/semantic/annotation_review.py",
        "volatile_counts_for",
    ): "re-derives the volatile-count check decide_locked ran on the stored document",
    ("src/semantic/cache_render.py", "render_semantic_cache"): "receives rows its callers made effective",
    ("src/search/ontology_map.py", "_has_ontology"): "receives rows _ontology_state made effective",
    (
        "src/semantic/coverage.py",
        "_metrics_missing_relationships",
    ): "health check over the document's structure, not its text",
    (
        "src/semantic/importer.py",
        "allocate_model_slugs",
    ): "matches stored rows to incoming documents by the source's own upstream id",
    (
        "src/semantic/importer.py",
        "_keep_reserved_replacement_slugs",
    ): "matches stored rows to incoming documents by the source's own model name",
    (
        "src/semantic/importer.py",
        "release_repurposed_access",
    ): "compares the stored row's own upstream id with the incoming document's",
    (
        "src/semantic/importer.py",
        "stored_upstream_ids",
    ): "collects the stored rows' own upstream ids to tell a reused row's model apart",
    ("src/semantic/metric_owner_routes.py", "metric_id_for_address"): "metric ids only; annotations never change names",
    ("src/semantic/projection.py", "_sibling_column_claims"): "prune scoping over stored documents",
    (
        "src/semantic/projection.py",
        "_stored_model_candidates",
    ): "maps projected models back to their stored row ids by model key",
    ("src/semantic_coverage.py", "tables_without_semantic_coverage"): "coverage bookkeeping over dataset bindings",
}


def _reads(node: ast.AST) -> bool:
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and node.slice.value == "document_json":
        return True
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and bool(node.args)
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "document_json"
    )


def _calls_effective(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
    return name.startswith("effective_")


def _own_nodes(func: ast.AST):
    stack = list(ast.iter_child_nodes(func))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


@functools.cache
def _hits() -> frozenset[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for directory in SCAN_DIRS:
        for path in (ROOT / directory).rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            if "/tests/" in f"/{rel}" or "/repositories/" in rel:
                continue
            text = path.read_text(encoding="utf-8")
            if "document_json" not in text:
                continue
            tree = ast.parse(text)
            for func in ast.walk(tree):
                if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                nodes = list(_own_nodes(func))
                if any(_reads(n) for n in nodes) and not any(_calls_effective(n) for n in nodes):
                    found.add((rel, func.name))
    return frozenset(found)


def test_document_readers_go_through_the_effective_document():
    unexplained = sorted(_hits() - set(RAW_READERS))
    assert not unexplained, (
        "These functions read a semantic model's document_json without calling an effective_* helper. "
        "Serve the effective document (src/semantic/effective.py), or add the function to RAW_READERS "
        f"with the reason it must see the source's own document: {unexplained}"
    )


def test_raw_reader_allowlist_has_no_stale_entries():
    stale = sorted(set(RAW_READERS) - _hits())
    assert not stale, f"Remove these RAW_READERS entries; they no longer read document_json raw: {stale}"
