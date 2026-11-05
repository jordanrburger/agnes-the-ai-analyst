from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.sharepoint_access.scope import read_scope_for_request, read_scope_for_user
from tests.db_pg.test_record_route_pg import _node, _sweep, _table
from tests.db_pg.test_record_skills_memory_pg import ON, _plugin
from tests.db_pg.test_source_anchors_pg import _document_collection, _engine, _write_config

pytestmark = pytest.mark.pg_only

ADMIN = "admin1"
LIBRARY_PAGE_API = "/api/library/page"
ALL_EVIDENCE = "  visibility_mode: all_evidence\n"


def _admin(**extra) -> dict:
    return {"id": ADMIN, "email": "admin@test.com", "is_admin": True, **extra}


def _skill_anchor(node: str) -> dict:
    with _engine().connect() as conn:
        row = conn.execute(
            sa.text("SELECT corpus_file_id, corpus_id, file_sha256 FROM claims WHERE fact_id = :node"), {"node": node}
        ).one()
    return {"corpus_file_id": row[0], "corpus_id": row[1], "file_sha256": row[2]}


def _graph_with_a_refusing_kind() -> dict:
    from src.repositories import graph_repo

    _write_config(True, extra=ON)
    _table("gold_orders")
    _sweep()
    source = _plugin()
    _sweep()
    skill_node = _node("skill", source)
    assert skill_node
    repo = graph_repo()
    corpus_id, file_id = _document_collection(ADMIN)
    document_only = repo.create_node(type="client", natural_key="client:northwind", corpus_id=corpus_id)
    mixed = repo.create_node(type="client", natural_key="client:contoso", corpus_id=corpus_id)
    for node in (document_only, mixed):
        repo.add_claim(fact_id=node, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="doc")
    repo.add_claim(fact_id=mixed, quote="named by a skill", **_skill_anchor(skill_node))
    return {
        "repo": repo,
        "corpus_id": corpus_id,
        "document_only": document_only,
        "mixed": mixed,
        "skill_node": skill_node,
    }


def _library_page(client, token: str, monkeypatch) -> tuple[str, dict]:
    from src.repositories.graph_pg import GraphPgRepository

    calls = {"approx": 0, "exact": 0}
    approx = GraphPgRepository.approximate_counts_for_collections
    exact = GraphPgRepository.count_visible_nodes_for_collections

    def _approx(self, corpus_ids):
        calls["approx"] += 1
        return approx(self, corpus_ids)

    def _exact(self, scope, corpus_ids):
        calls["exact"] += 1
        return exact(self, scope, corpus_ids)

    monkeypatch.setattr(GraphPgRepository, "approximate_counts_for_collections", _approx)
    monkeypatch.setattr(GraphPgRepository, "count_visible_nodes_for_collections", _exact)
    response = client.get(LIBRARY_PAGE_API, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    assert "anchor_" not in response.text
    return response.text, calls


def test_library_counts_stay_on_the_rollup_when_a_kind_refuses(seeded_app_both, state_backend, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    graph = _graph_with_a_refusing_kind()

    scope = read_scope_for_user(_admin())
    assert scope.reads_all_collections is True
    assert scope.unrestricted is False
    exact = graph["repo"].count_visible_nodes_for_collections(scope, [graph["corpus_id"]])
    assert exact == {graph["corpus_id"]: 2}

    page, calls = _library_page(seeded_app_both["client"], seeded_app_both["admin_token"], monkeypatch)
    assert "2 facts" in page
    assert calls == {"approx": 1, "exact": 0}


def test_under_all_evidence_a_library_count_leaves_out_a_subject_a_refusing_kind_hides(
    seeded_app_both, state_backend, monkeypatch
):
    if state_backend != "pg":
        pytest.skip("PG-only")
    graph = _graph_with_a_refusing_kind()
    _write_config(True, extra=ALL_EVIDENCE + ON)

    page, calls = _library_page(seeded_app_both["client"], seeded_app_both["admin_token"], monkeypatch)
    assert "1 fact" in page and "2 facts" not in page
    assert calls == {"approx": 0, "exact": 1}


def test_a_narrowed_or_ordinary_admin_keeps_the_checked_counts(seeded_app_both, state_backend, super_admin_on):
    if state_backend != "pg":
        pytest.skip("PG-only")
    _graph_with_a_refusing_kind()

    assert read_scope_for_user(_admin()).document_evidence_open is True
    assert read_scope_for_request(_admin(credential_surface="stack")).document_evidence_open is False

    super_admin_on(["someone-else@test.com"])
    assert read_scope_for_user(_admin()).document_evidence_open is False
