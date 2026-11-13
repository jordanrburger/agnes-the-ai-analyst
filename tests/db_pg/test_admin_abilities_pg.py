from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.graph import GraphCorrectionRequest, list_corrections, upsert_correction
from src.sharepoint_access.admin_surface import redact_ingest_runs
from src.sharepoint_access.scope import read_scope_for_request, read_scope_for_user
from tests.db_pg import test_source_anchors_pg as anchor_tests
from tests.db_pg.test_admin_document_reads_pg import ALL_EVIDENCE, _admin, _doc_claim, split_graph
from tests.db_pg.test_record_skills_memory_pg import ON
from tests.db_pg.test_source_anchors_pg import _write_config

pytestmark = pytest.mark.pg_only

repo = anchor_tests.repo
__all__ = ["repo", "split_graph"]

HIDDEN = ("secret-skill", "skill:id:")


def _narrowed() -> dict:
    return _admin(credential_surface="stack")


def _correct(subject_kind: str, subject_id: str, user: dict, scope) -> dict:
    return upsert_correction(
        subject_kind, subject_id, GraphCorrectionRequest(verdict="wrong", reason="r"), user=user, scope=scope
    )


@pytest.fixture
def abilities(repo, split_graph):
    graph = split_graph
    refused = graph["refused"]["node"]
    mixed = graph["nodes"]["mixed"]
    tool = repo.create_node(type="tool", natural_key="secret-skill", corpus_id=graph["corpus_id"])
    _doc_claim(repo, graph, fact_id=tool)
    edge = repo.create_edge(src=mixed, type="relies_on", dst=refused)
    _doc_claim(repo, graph, edge_id=edge)
    return {**graph, "refused_node": refused, "mixed_node": mixed, "tool": tool, "edge_to_skill": edge}


def test_an_admin_corrects_what_they_can_read_and_gets_a_404_for_the_rest(repo, abilities):
    admin = _admin()
    scope = read_scope_for_user(admin)
    assert scope.admin_surface_open is False and scope.reads_all_collections is True

    with pytest.raises(HTTPException) as refused:
        _correct("fact", abilities["refused_node"], admin, read_scope_for_user(admin))
    assert refused.value.status_code == 404
    assert not any(name in str(refused.value.detail) for name in HIDDEN)

    with pytest.raises(HTTPException) as unknown:
        _correct("fact", "f_does_not_exist", admin, read_scope_for_user(admin))
    assert (unknown.value.status_code, unknown.value.detail) == (refused.value.status_code, refused.value.detail)

    mixed = _correct("fact", abilities["mixed_node"], admin, read_scope_for_user(admin))
    assert mixed["natural_keys"] == {"aliases": ["client:mixed"]}

    tool = _correct("fact", abilities["tool"], admin, read_scope_for_user(admin))
    assert tool["natural_keys"] == {"aliases": ["secret-skill"]}

    edge = _correct("edge", abilities["edge_to_skill"], admin, read_scope_for_user(admin))
    assert edge["natural_keys"] == ["client:mixed", "relies_on", None]


def test_the_corrections_list_names_only_what_the_admin_can_read(repo, abilities):
    admin = _admin()
    for kind, subject in (
        ("fact", abilities["mixed_node"]),
        ("fact", abilities["tool"]),
        ("edge", abilities["edge_to_skill"]),
    ):
        _correct(kind, subject, admin, read_scope_for_user(admin))
    repo.upsert_correction(
        subject_kind="fact",
        subject_id=abilities["refused_node"],
        natural_keys=repo.natural_keys_for("fact", abilities["refused_node"]),
        verdict="wrong",
        reason="decided by someone with the grant",
        decided_by="owner1",
    )
    repo.upsert_correction(
        subject_kind="fact",
        subject_id="f_deleted",
        natural_keys={"aliases": ["client:gone"]},
        verdict="wrong",
        reason="r",
        decided_by="owner1",
    )
    stored = {c["subject_id"]: c["natural_keys"] for c in repo.list_wrong_corrections()}
    assert any(name.startswith("skill:id:") for name in stored[abilities["refused_node"]]["aliases"])

    listed = {
        c["subject_id"]: c["natural_keys"]
        for c in list_corrections(user=admin, scope=read_scope_for_user(admin))["corrections"]
    }
    assert set(listed) == {
        abilities["mixed_node"],
        abilities["tool"],
        abilities["edge_to_skill"],
        abilities["nodes"]["withheld"],
        abilities["edges"]["withheld"],
    }
    assert listed[abilities["mixed_node"]] == {"aliases": ["client:mixed"]}
    assert listed[abilities["tool"]] == {"aliases": ["secret-skill"]}
    assert listed[abilities["edge_to_skill"]] == ["client:mixed", "relies_on", None]
    assert "skill:id:" not in str(listed)

    for scope in (read_scope_for_request(_narrowed()),):
        unchanged = {
            c["subject_id"]: c["natural_keys"] for c in list_corrections(user=admin, scope=scope)["corrections"]
        }
        assert abilities["refused_node"] not in unchanged
        assert set(unchanged.values()) == {None}


def test_an_ordinary_admin_under_super_admin_mode_keeps_todays_answers(repo, abilities, super_admin_on):
    admin = _admin()
    _correct("fact", abilities["mixed_node"], admin, read_scope_for_user(admin))
    super_admin_on(["someone-else@test.com"])
    scope = read_scope_for_user(admin)
    assert scope.reads_all_collections is False

    out = _correct("fact", abilities["tool"], admin, read_scope_for_user(admin))
    assert out["natural_keys"] is None
    listed = list_corrections(user=admin, scope=read_scope_for_user(admin))["corrections"]
    assert listed and {c["natural_keys"] is None for c in listed} == {True}
    with pytest.raises(HTTPException):
        _correct("fact", abilities["refused_node"], admin, read_scope_for_user(admin))


def test_ingest_reports_stay_whole_for_documents_and_redacted_for_the_rest(repo, abilities):
    scope = read_scope_for_user(_admin())
    runs = [
        {"corpus_ids": [abilities["corpus_id"]], "review_items": ["client:mixed"]},
        {"corpus_ids": ["anchor_skill"], "review_items": ["secret-skill"]},
        {"corpus_ids": [], "review_items": ["unknown"]},
    ]
    shown = redact_ingest_runs(scope, runs)
    assert shown[0]["review_items"] == ["client:mixed"]
    assert shown[1]["review_items"] == [] and shown[2]["review_items"] == []
    for narrowed in (read_scope_for_request(_narrowed()),):
        assert redact_ingest_runs(narrowed, runs)[1]["review_items"] == []


def test_sharepoint_scope_counts_follow_document_evidence(repo, abilities, monkeypatch, super_admin_on):
    from app.api import admin_sharepoint

    row = {"config": {"scopes": [{"collection_id": abilities["corpus_id"]}]}}
    monkeypatch.setattr(admin_sharepoint, "_sharepoint_connection_or_404", lambda _id: row)

    counted = admin_sharepoint.facts_graph_counts("c1", _user=_admin())
    assert counted["graph_counts_kind"] == "approximate" and counted["facts"] >= 4

    assert admin_sharepoint.facts_graph_counts("c1", _user=_narrowed())["graph_counts_kind"] == "unavailable"

    _write_config(True, extra=ALL_EVIDENCE + ON)
    assert admin_sharepoint.facts_graph_counts("c1", _user=_admin())["graph_counts_kind"] == "unavailable"

    _write_config(True, extra=ON)
    super_admin_on(["someone-else@test.com"])
    assert admin_sharepoint.facts_graph_counts("c1", _user=_admin())["graph_counts_kind"] == "unavailable"
