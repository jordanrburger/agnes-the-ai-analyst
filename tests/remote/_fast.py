from __future__ import annotations

from fnmatch import fnmatchcase

EXCLUDED_MARKERS = ("llm", "heavy", "ui", "codex", "sadpath", "disposable")

FAST_PATTERNS = (
    "test_route_sweep.py*",
    "test_rbac_matrix.py*",
    "test_auth_guards.py*",
    "test_mcp_parity.py*",
    "test_query_guards.py*",
    "test_admin_config.py::test_flag_sweep*",
    "test_content_store.py::test_upload_keeps_private_item_owner_only*",
    "test_content_store.py::test_bundle_roundtrip_matches_upload*",
    "test_content_store.py::test_put_replaces_docs*",
    "test_content_store.py::test_archive_delete*",
    "test_content_store.py::test_contributed_skill_create_read_delete*",
    "test_content_collections.py::test_rename_collection*",
    "test_content_collections.py::test_replace_by_path_keeps_the_id_and_swaps_the_content*",
    "test_content_collections.py::test_delete_text_file_removes_its_token*",
    "test_content_collections.py::test_delete_collection_hides_files_and_tables*",
)


def is_fast(node_id: str) -> bool:
    return any(fnmatchcase(node_id, pattern) for pattern in FAST_PATTERNS)
