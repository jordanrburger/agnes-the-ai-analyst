from __future__ import annotations

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from app.api.ontology import _draft_impact, _resolve_document_text, _suggested_sample, _visible_draft
from src.sharepoint_access import read_model
from src.sharepoint_access.scope import (
    ReadScope,
    merge_params,
    read_scope_for_request,
    read_scope_for_user,
)
from tests.db_pg.test_graph_audience import (  # noqa: F401
    _add_member,
    _admin_user,
    _dict_user,
    _grant_collection,
    _make_group,
    _seed_collection,
    _seed_corpus_file,
    _seed_tiered_collection,
    _seed_uploader,
    pg_env,
    repo,
)

COL_A = "col_a"
COL_B = "col_b"


@pytest.fixture
def world(pg_env, repo):  # noqa: F811
    from src.repositories import users_repo

    _seed_uploader("uploader1")
    _seed_collection(collection_id=COL_A, created_by="uploader1")
    _seed_collection(collection_id=COL_B, created_by="uploader1")
    _seed_corpus_file(corpus_id=COL_A, file_id="f_sp")
    _seed_corpus_file(corpus_id=COL_A, file_id="f_up")
    _seed_corpus_file(corpus_id=COL_B, file_id="f_b")
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id = 'f_sp'"))
        for chunk_id, corpus_id, file_id in (("c_sp", COL_A, "f_sp"), ("c_up", COL_A, "f_up"), ("c_b", COL_B, "f_b")):
            conn.execute(
                sa.text("INSERT INTO corpus_chunks (id, corpus_id, file_id, text) VALUES (:i, :c, :f, 'x')"),
                {"i": chunk_id, "c": corpus_id, "f": file_id},
            )

    full_gid = _make_group("rs-full")
    reader_gid = _make_group("rs-readers")
    _seed_tiered_collection(COL_A, [("full", [full_gid])])
    _grant_collection(group_id=reader_gid, collection_id=COL_A)
    _grant_collection(group_id=reader_gid, collection_id=COL_B)

    facts = {}
    for name, corpus_id, file_id, audience in (
        ("sp", COL_A, "f_sp", "full"),
        ("up", COL_A, "f_up", "full"),
        ("b", COL_B, "f_b", None),
    ):
        fact_id = repo.create_node(type="engagement")
        repo.add_alias(fact_id=fact_id, type="engagement", natural_key=f"engagement:{name}")
        repo.add_alias_source(type="engagement", natural_key=f"engagement:{name}", corpus_id=corpus_id)
        repo.add_claim(
            fact_id=fact_id,
            corpus_file_id=file_id,
            corpus_id=corpus_id,
            file_sha256="sha1",
            quote=name,
            attrs={},
            audience=audience,
        )
        facts[name] = fact_id

    users_repo().create(id="reader", email="reader@test.com", name="Reader")
    _add_member("reader", reader_gid)
    _add_member("reader", full_gid)
    return {"admin": _admin_user(pg_env), "facts": facts, "engine": pg_env}


def _ids(engine, relation, params, column="id", where="TRUE"):
    sql = sa.text(f"SELECT {column} FROM {relation} WHERE {where}")
    with engine.connect() as conn:
        return {r[0] for r in conn.execute(sql, params)}


def _surfaces(scope: ReadScope, engine, facts):
    files = scope.readable_files("rf")
    chunks = scope.readable_chunks("rc")
    claims = scope.readable_claims("rcl")
    visible = scope.claim_visible("c")
    revealed = scope.revealed_claim_visible("c")
    alias = scope.alias_visible("fa", "FALSE")
    alias_revealed = scope.alias_visible("fa", "TRUE")
    by_fact = {fid: name for name, fid in facts.items()}
    with engine.connect() as conn:
        claim_rows = conn.execute(
            sa.text(f"SELECT c.fact_id FROM claims c WHERE {visible.text}"), merge_params(visible)
        ).all()
        revealed_rows = conn.execute(
            sa.text(f"SELECT c.fact_id FROM claims c WHERE {revealed.text}"), merge_params(revealed)
        ).all()
        alias_rows = conn.execute(
            sa.text(f"SELECT fa.natural_key FROM node_aliases fa WHERE {alias.text}"), merge_params(alias)
        ).all()
        alias_revealed_rows = conn.execute(
            sa.text(f"SELECT fa.natural_key FROM node_aliases fa WHERE {alias_revealed.text}"),
            merge_params(alias_revealed),
        ).all()
    return {
        "files": _ids(engine, files.text, files.params),
        "chunks": _ids(engine, chunks.text, chunks.params),
        "claims": {by_fact[r[0]] for r in conn_rows(engine, claims)},
        "claim_visible": {by_fact[r[0]] for r in claim_rows},
        "revealed_visible": {by_fact[r[0]] for r in revealed_rows},
        "aliases": {r[0].split(":")[1] for r in alias_rows},
        "aliases_revealed": {r[0].split(":")[1] for r in alias_revealed_rows},
    }


def conn_rows(engine, claims):
    with engine.connect() as conn:
        return conn.execute(sa.text(f"SELECT fact_id FROM {claims.text}"), claims.params).all()


def test_collection_mode_keeps_today_rules_and_emits_no_file_join(world, monkeypatch):
    monkeypatch.setattr(read_model, "current", lambda: "collection")
    scope = read_scope_for_request(_dict_user("reader"))
    got = _surfaces(scope, world["engine"], world["facts"])
    assert got["files"] == {"f_sp", "f_up", "f_b"}
    assert got["chunks"] == {"c_sp", "c_up", "c_b"}
    assert got["claims"] == got["claim_visible"] == {"sp", "up", "b"}
    assert got["aliases"] == {"sp", "up", "b"}
    assert got["revealed_visible"] == {"sp", "up", "b"}
    assert "corpus_files" not in scope.readable_chunks("x").text
    assert "corpus_files" not in scope.readable_claims("x").text
    assert scope.membership_shortcuts_valid
    assert not scope.unrestricted

    narrowed = scope.narrowed([COL_B])
    narrowed_files = narrowed.readable_files("rf")
    assert _ids(world["engine"], narrowed_files.text, narrowed_files.params) == {"f_b"}
    assert not narrowed.can_read_corpus(COL_A)
    assert narrowed.cache_key != scope.cache_key
    widened = narrowed.widened_by_file_grant(COL_A)
    assert widened.can_read_corpus(COL_A)
    assert widened.accessible_collection_ids == narrowed.accessible_collection_ids | {COL_A}
    narrowed_claims = {r[0] for r in conn_rows(world["engine"], narrowed.readable_claims("c"))}
    widened_claims = {r[0] for r in conn_rows(world["engine"], widened.readable_claims("c"))}
    assert narrowed_claims < widened_claims


def test_document_mode_hides_sharepoint_origin_from_a_collection_reader(world, monkeypatch):
    monkeypatch.setattr(read_model, "current", lambda: "document")
    scope = read_scope_for_request(_dict_user("reader"))
    got = _surfaces(scope, world["engine"], world["facts"])
    assert got["files"] == {"f_up", "f_b"}
    assert got["chunks"] == {"c_up", "c_b"}
    assert got["claims"] == got["claim_visible"] == got["revealed_visible"] == {"up", "b"}
    assert got["aliases"] == got["aliases_revealed"] == {"b"}
    assert not scope.membership_shortcuts_valid
    assert scope.sp_allows_file("f_up")
    assert not scope.sp_allows_file("f_sp")
    assert not scope.sp_allows_file("missing")
    assert scope.widened_by_file_grant(COL_A).file_visible("f").text == (
        "f.sp_origin <> 'sharepoint' AND "
        "NOT EXISTS (SELECT 1 FROM document_source_collections dsc WHERE dsc.collection_id = f.corpus_id)"
    )


def test_ontology_draft_evidence_and_counts_follow_the_callers_text_restriction(world, monkeypatch):
    from src.repositories import users_repo

    monkeypatch.setattr(read_model, "current", lambda: "document")
    low_gid = _make_group("rs-low")
    _grant_collection(group_id=low_gid, collection_id=COL_A)
    users_repo().create(id="low", email="low@test.com", name="Low")
    _add_member("low", low_gid)
    user = _dict_user("low")
    scope = read_scope_for_request(user)
    assert scope.can_read_corpus(COL_A) and scope.sp_allows_file("f_up")

    quote = {"quote": "q", "collection_id": COL_A, "file_id": "f_up"}
    draft = _visible_draft({"node_types": {"t": {"builder_example": quote}}, "dry_run_results": quote}, scope)
    assert draft["node_types"] == {"t": {}} and draft["dry_run_results"] is None
    with pytest.raises(HTTPException) as refused:
        _resolve_document_text(COL_A, "f_up", user, scope)
    assert refused.value.status_code == 404
    with pytest.raises(HTTPException) as empty:
        _suggested_sample(COL_A, 4, scope, user)
    assert empty.value.status_code == 422

    with world["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET processing_status = 'indexed'"))
    sample = {"document_sample": [{"collection_id": COL_B, "file_id": "f_b"}]}
    assert _draft_impact(sample, scope)["in_scope"]["documents"] == 0
    assert _draft_impact(sample, read_scope_for_request(_dict_user("reader")))["in_scope"]["documents"] == 1


def test_individual_file_search_respects_sharepoint_and_tiered_text_gates(world):
    from dataclasses import replace

    from app.api.collections import _document_search_scope
    from src.repositories import corpus_chunks_repo, resource_grants_repo, users_repo

    user = _dict_user("file-reader")
    users_repo().create(id=user["id"], email=user["email"], name="File Reader")
    readers = _make_group("individual-file-readers")
    _add_member(user["id"], readers)
    _seed_corpus_file(corpus_id=COL_B, file_id="f_acl_denied", sha256="acl-denied")
    for file_id in ("f_acl_denied", "f_up", "f_b"):
        resource_grants_repo().create(readers, "corpus_file", file_id, "test-fixture", "required")
    chunks = corpus_chunks_repo()
    chunks.add_many([{"corpus_id": COL_B, "file_id": "f_acl_denied", "ordinal": 0, "text": "garnet invoice"}])
    with world["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id = 'f_acl_denied'"))
        conn.execute(sa.text("UPDATE corpus_chunks SET text = 'garnet invoice'"))

    reader = replace(read_scope_for_request(user), sp_enforced=True)
    scope, collections = _document_search_scope(user, reader)
    assert collections == []
    assert [row["file_id"] for row in chunks.search_candidates(scope, "garnet", limit=10)] == ["f_b"]
    assert [row["file_id"] for row in chunks.search_by_filename(scope, ["md"], limit=10)] == ["f_b"]
    assert chunks.search_candidates(scope.narrowed([COL_A]), "garnet", limit=10) == []
    narrowed = chunks.search_candidates(scope.narrowed([COL_B]), "garnet", limit=10)
    assert [row["file_id"] for row in narrowed] == ["f_b"]


def test_document_mode_bypass_only_for_authenticated_admin_request(world, monkeypatch):
    monkeypatch.setattr(read_model, "current", lambda: "document")
    admin = world["admin"]

    request_scope = read_scope_for_request({**admin, "credential_surface": "all"})
    got = _surfaces(request_scope, world["engine"], world["facts"])
    assert got["files"] == {"f_sp", "f_up", "f_b"}
    assert got["claims"] == {"sp", "up", "b"}
    assert request_scope.unrestricted
    assert request_scope.membership_shortcuts_valid

    internal_scope = read_scope_for_user(admin)
    got = _surfaces(internal_scope, world["engine"], world["facts"])
    assert internal_scope.accessible_collection_ids == {"col_a", "col_b"}
    assert got["files"] == {"f_up", "f_b"}
    assert got["chunks"] == {"c_up", "c_b"}
    assert got["claims"] == {"up", "b"}
    assert got["aliases"] == {"b"}
    assert not internal_scope.unrestricted
    quotes = {
        name: {"builder_example": {"quote": "q", "collection_id": COL_A, "file_id": name}} for name in ("f_sp", "f_up")
    }
    draft = _visible_draft({"node_types": quotes, "dry_run_results": quotes["f_sp"]["builder_example"]}, internal_scope)
    assert draft["node_types"] == {"f_sp": {}, "f_up": quotes["f_up"]}
    assert draft["dry_run_results"] is None

    stack_scope = read_scope_for_request({**admin, "credential_surface": "stack"})
    assert not stack_scope.bypass
    assert not stack_scope.unrestricted
