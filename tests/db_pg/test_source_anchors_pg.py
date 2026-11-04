from __future__ import annotations

import dataclasses
import logging
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

from src.sharepoint_access.scope import read_scope_for_user

pytestmark = pytest.mark.pg_only

OWNER = "owner1"
READER = "reader1"
ADMIN = "admin1"
SECRET_QUOTE = "Margin was 41.3 percent"


def _user(user_id: str, *, is_admin: bool = False) -> dict:
    return {"id": user_id, "email": f"{user_id}@test.com", "is_admin": is_admin}


def _write_config(enabled: bool, *, read_model: str = "collection", extra: str = "", artifacts: bool = True) -> None:
    import os

    from app.instance_config import reset_cache

    state = Path(os.environ["DATA_DIR"]) / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(
        f"graph:\n  enabled: true\n  source_anchors: {str(enabled).lower()}\n{extra}"
        f"sharepoint:\n  read_model: {read_model}\nartifacts:\n  enabled: {str(artifacts).lower()}\n"
    )
    reset_cache()


@pytest.fixture
def repo(tmp_path, monkeypatch, pg_engine_at_head):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    engine = db_pg.get_engine()

    from src.repositories import user_group_members_repo, user_groups_repo, users_repo
    from src.repositories.graph_pg import GraphPgRepository
    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine_at_head)
    for user_id in (OWNER, READER, ADMIN):
        users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    admin_gid = user_groups_repo().get_by_name("Admin")["id"]
    user_group_members_repo().add_member(ADMIN, admin_gid, source="test")
    _write_config(True)
    yield GraphPgRepository(engine)
    _write_config(False)


def _anchors():
    from src.repositories import source_anchors_repo

    return source_anchors_repo()


def _engine():
    from src.db_pg import get_engine

    return get_engine()


def _artifact(
    owner: str = OWNER, *, title: str = "Q3 review", visibility: str = "private", agent: str | None = None
) -> str:
    from src.repositories import artifacts_repo

    created = artifacts_repo().create(
        owner_user_id=owner,
        title=title,
        visibility=visibility,
        instance_audience="everyone",
        reader_menu=False,
        created_by_agent_id=agent,
    )
    return created if isinstance(created, str) else created["id"]


def _share(artifact_id: str, user_id: str) -> None:
    from src.repositories import artifacts_repo

    with _engine().begin() as conn:
        artifacts_repo().replace_user_grants(conn, artifact_id, {user_id: "read"}, actor_id=OWNER)


def _unshare(artifact_id: str) -> None:
    from src.repositories import artifacts_repo

    with _engine().begin() as conn:
        artifacts_repo().replace_user_grants(conn, artifact_id, {}, actor_id=OWNER)


def _evidence(repo, kind: str, source_id: str, name: str = "Q3 review", quote: str = SECRET_QUOTE) -> dict:
    if kind == "table":
        from src.repositories import table_registry_repo

        if table_registry_repo().get(source_id) is None:
            table_registry_repo().register(id=source_id, name=source_id)
        name = quote = source_id
    anchor = _anchors().ensure_source_anchor(kind=kind, source_id=source_id, name=name, source_hash=f"hash-{source_id}")
    node = _anchors().ensure_source_node(kind=kind, source_id=source_id, name=name, corpus_file_id=anchor["corpus_file_id"])
    repo.add_claim(
        fact_id=node,
        corpus_file_id=anchor["corpus_file_id"],
        corpus_id=anchor["corpus_id"],
        file_sha256=anchor["sha256"],
        quote=quote,
    )
    return {**anchor, "node": node}


def _document_collection(created_by: str = OWNER) -> tuple[str, str]:
    from src.repositories import corpus_files_repo, file_corpora_repo

    corpus_id = file_corpora_repo().create(
        name=f"Docs {uuid.uuid4().hex[:6]}",
        slug=f"docs-{uuid.uuid4().hex[:6]}",
        description=None,
        created_by=created_by,
    )
    file_id = corpus_files_repo().add(
        corpus_id=corpus_id, filename="doc.md", sha256="doc-sha", file_type="md", size_bytes=1, storage_path="/b/doc.md"
    )
    return corpus_id, file_id


def _grant_collection(corpus_id: str, user_id: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"g-{uuid.uuid4().hex[:6]}", description="t", created_by="t")
    user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="t")
    resource_grants_repo().create(group["id"], "collection", corpus_id, "t", "required")


def _grant_table(table_id: str, user_id: str) -> None:
    from src.repositories import (
        data_packages_repo,
        resource_grants_repo,
        table_registry_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    if table_registry_repo().get(table_id) is None:
        table_registry_repo().register(id=table_id, name=table_id)
    slug = f"p-{uuid.uuid4().hex[:6]}"
    package = data_packages_repo().create(name=slug, slug=slug, description=None, icon=None, color=None, created_by="t")
    data_packages_repo().add_table(package, table_id, added_by="t")
    group = user_groups_repo().create(name=f"g-{uuid.uuid4().hex[:6]}", description="t", created_by="t")
    user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="t")
    resource_grants_repo().create(group["id"], "data_package", package, "t", "required")


def _source_id(evidence: dict) -> str:
    with _engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT source_stable_id FROM corpus_file_sources WHERE corpus_file_id = :id"),
            {"id": evidence["corpus_file_id"]},
        ).scalar_one()


def _visible(repo, scope, node_id: str) -> bool:
    from src.repositories.graph_pg import SubjectNotFound

    try:
        repo.claims(scope, node_id)
    except SubjectNotFound:
        return False
    return True


def _names(repo, scope, node_type: str = "artifact") -> set[str]:
    subjects = repo.search(scope, type=node_type)["subjects"]
    return {alias for subject in subjects for alias in subject["aliases"]}


def _rule_snapshot(scope) -> list[tuple[str, dict]]:
    parts = [
        scope.claim_visible("c"),
        scope.alias_visible("fa", "FALSE"),
        scope.fact_claim_visible("c2", "x.id"),
        scope.edge_endpoint_evidence("e1", all_evidence=False),
        scope.readable_files("f"),
        scope.readable_claims("c"),
    ]
    return [(part.text, part.params) for part in parts]


@pytest.mark.parametrize("enabled", [True, False])
def test_read_rule_is_byte_identical_while_no_anchor_collection_exists(repo, enabled):
    _write_config(enabled)
    corpus_id, _ = _document_collection()
    _grant_collection(corpus_id, READER)
    for principal in (_user(READER), _user(ADMIN, is_admin=True)):
        scope = read_scope_for_user(principal)
        assert scope.anchors is not None
        baseline = dataclasses.replace(scope, anchors=None)
        assert _rule_snapshot(scope) == _rule_snapshot(baseline)
        assert scope.cache_key == baseline.cache_key
        assert scope.unrestricted == baseline.unrestricted
    assert read_scope_for_user(_user(ADMIN, is_admin=True)).unrestricted is True


def test_switch_off_after_anchors_exist_hides_them_from_everyone(repo):
    artifact = _artifact(READER)
    table_evidence = _evidence(repo, "table", "orders", name="orders")
    evidence = _evidence(repo, "artifact", artifact)
    admin = _user(ADMIN, is_admin=True)
    assert _visible(repo, read_scope_for_user(admin), evidence["node"])
    assert _visible(repo, read_scope_for_user(_user(READER)), evidence["node"])

    _write_config(False)

    for principal in (admin, _user(READER), _user(OWNER)):
        scope = read_scope_for_user(principal)
        assert not _visible(repo, scope, evidence["node"])
        assert not _visible(repo, scope, table_evidence["node"])
        assert repo.count_visible_nodes_by_type(scope) == {}
    assert read_scope_for_user(admin).unrestricted is False

    from src.source_anchors import SourceAnchorsDisabled

    with pytest.raises(SourceAnchorsDisabled):
        _evidence(repo, "artifact", _artifact())


def test_document_mode_blocks_writes_and_hides_existing_anchors(repo):
    evidence = _evidence(repo, "artifact", _artifact(READER))
    _write_config(True, read_model="document")

    from src.source_anchors import SourceAnchorsDisabled, anchors_enabled

    assert anchors_enabled() is False
    with pytest.raises(SourceAnchorsDisabled):
        _evidence(repo, "artifact", _artifact())
    for principal in (_user(ADMIN, is_admin=True), _user(READER)):
        assert not _visible(repo, read_scope_for_user(principal), evidence["node"])

    from app.api.admin import _source_anchor_warnings

    assert _source_anchor_warnings({"graph": {"source_anchors": True}})
    assert not _source_anchor_warnings({"graph": {"source_anchors": False}})


def test_unshare_hides_at_once_and_reshare_restores(repo):
    artifact = _artifact()
    evidence = _evidence(repo, "artifact", artifact)
    assert not _visible(repo, read_scope_for_user(_user(READER)), evidence["node"])

    _share(artifact, READER)
    scope = read_scope_for_user(_user(READER))
    claims = repo.claims(scope, evidence["node"])["claims"]
    assert [c["quote"] for c in claims] == [SECRET_QUOTE]
    assert "Q3 review" in _names(repo, scope)

    _unshare(artifact)
    scope = read_scope_for_user(_user(READER))
    assert not _visible(repo, scope, evidence["node"])
    assert repo.count_visible_nodes_by_type(scope) == {}
    assert repo.search(scope, q="Q3 review")["subjects"] == []

    _share(artifact, READER)
    assert _visible(repo, read_scope_for_user(_user(READER)), evidence["node"])


def test_artifacts_feature_off_hides_artifact_claims(repo):
    evidence = _evidence(repo, "artifact", _artifact(READER))
    _write_config(True, artifacts=False)
    assert not _visible(repo, read_scope_for_user(_user(READER)), evidence["node"])
    assert not _visible(repo, read_scope_for_user(_user(ADMIN, is_admin=True)), evidence["node"])


def test_trashed_artifact_hides_its_claims(repo):
    artifact = _artifact(READER)
    evidence = _evidence(repo, "artifact", artifact)
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :id"), {"id": artifact})
    assert not _visible(repo, read_scope_for_user(_user(READER)), evidence["node"])


def test_neighbors_and_edges_follow_the_reader(repo):
    readable = _artifact(READER, title="Readable")
    private = _artifact(title="Private plan")
    a = _evidence(repo, "artifact", readable, name="Readable")
    b = _evidence(repo, "artifact", private, name="Private plan", quote="Private quote")
    edge = repo.create_edge(src=a["node"], type="related", dst=b["node"])
    repo.add_claim(
        edge_id=edge,
        corpus_file_id=b["corpus_file_id"],
        corpus_id=b["corpus_id"],
        file_sha256=b["sha256"],
        quote="Private edge quote",
    )
    scope = read_scope_for_user(_user(READER))
    assert repo.edges(scope, edge_type="related")["edges"] == []
    assert repo.count_visible_edges_by_type(scope) == {}
    assert not _visible(repo, scope, b["node"])
    neighbors = repo.neighbors(scope, subject_id=a["node"])
    assert b["node"] not in {n["id"] for n in neighbors["nodes"]}


def test_all_evidence_mode_hides_a_subject_with_an_unreadable_anchor(repo):
    corpus_id, file_id = _document_collection()
    _grant_collection(corpus_id, READER)
    evidence = _evidence(repo, "artifact", _artifact())
    repo.add_claim(
        fact_id=evidence["node"],
        corpus_file_id=file_id,
        corpus_id=corpus_id,
        file_sha256="doc-sha",
        quote="Readable document quote",
    )

    scope = read_scope_for_user(_user(READER))
    assert [c["quote"] for c in repo.claims(scope, evidence["node"])["claims"]] == ["Readable document quote"]

    _write_config(True, extra="  visibility_mode: all_evidence\n")
    scope = read_scope_for_user(_user(READER))
    assert scope.all_evidence is True
    assert not _visible(repo, scope, evidence["node"])
    assert repo.count_visible_nodes_by_type(scope) == {}


def test_facet_menu_under_all_evidence_lists_a_subject_search_hides_with_a_readable_name_only(repo):
    corpus_id, file_id = _document_collection()
    _grant_collection(corpus_id, READER)
    evidence = _evidence(repo, "artifact", _artifact(), name="Acquisition of Northwind", quote="Private quote")
    repo.add_alias(fact_id=evidence["node"], type="artifact", natural_key="Northwind Ltd", corpus_id=corpus_id)
    repo.add_claim(
        fact_id=evidence["node"], corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="Readable"
    )
    _write_config(True, extra="  visibility_mode: all_evidence\n")

    scope = read_scope_for_user(_user(READER))
    assert repo.search(scope, type="artifact")["subjects"] == []
    assert not _visible(repo, scope, evidence["node"])

    menu = repo.facet_top_values_for_collections(scope, [corpus_id], types=["artifact"], limit_per_type=20)
    assert [item["label"] for item in menu["artifact"]] == ["Northwind Ltd"]
    typed = repo.facet_top_values_for_collections(scope, [corpus_id], types=["artifact"], limit_per_type=20, q="Acquisition")
    assert typed.get("artifact", []) == []


def test_facet_menu_for_a_partial_admin_leaves_out_unreadable_anchored_subjects(repo):
    theirs = _evidence(repo, "artifact", _artifact(OWNER, title="Theirs"), name="Theirs", quote="their quote")
    _evidence(repo, "artifact", _artifact(ADMIN, title="Mine"), name="Mine")
    scope = read_scope_for_user(_user(ADMIN))
    assert scope.accessible_collection_ids is None
    menu = repo.facet_top_values_for_collections(scope, None, types=["artifact"], limit_per_type=20)
    items = menu.get("artifact", [])
    assert "Theirs" not in {item["label"] for item in items}
    assert theirs["node"] not in {item["fact_id"] for item in items}


def test_a_name_follows_the_file_not_the_collection(repo):
    readable = _artifact(READER, title="Open note")
    private = _artifact(title="Acquisition of Northwind")
    a = _evidence(repo, "artifact", readable, name="Open note")
    b = _evidence(repo, "artifact", private, name="Acquisition of Northwind", quote="Private quote")
    corpus_id, file_id = _document_collection()
    _grant_collection(corpus_id, READER)
    repo.add_claim(
        fact_id=b["node"], corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="Readable quote"
    )
    scope = read_scope_for_user(_user(READER))
    assert _visible(repo, scope, b["node"])
    assert _names(repo, scope) == {"Open note"}
    assert a["node"] in {subject["id"] for subject in repo.search(scope, type="artifact")["subjects"]}
    assert repo.search(scope, q="Northwind")["subjects"] == []


def test_admin_shortcut_needs_every_reader_to_answer_all(repo, super_admin_on):
    other_private = _artifact(title="Someone else's plan")
    evidence = _evidence(repo, "artifact", other_private, name="Someone else's plan")
    admin = _user(ADMIN, is_admin=True)
    scope = read_scope_for_user(admin)
    assert scope.unrestricted is True
    assert scope.admin_fast_path(True) is True
    assert _visible(repo, scope, evidence["node"])

    super_admin_on(["someone-else@test.com"])
    scope = read_scope_for_user(admin)
    assert scope.unrestricted is False
    assert scope.admin_fast_path(True) is False
    assert not _visible(repo, scope, evidence["node"])
    assert evidence["node"] not in {r["id"] for r in repo.search(scope, type="artifact")["subjects"]}


def test_admin_whose_artifact_reader_is_partial_sees_documents_and_readable_anchors_only(repo):
    corpus_id, file_id = _document_collection()
    document_node = repo.create_node(type="client", natural_key="client:northwind", corpus_id=corpus_id)
    repo.add_claim(fact_id=document_node, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="doc")
    own = _evidence(repo, "artifact", _artifact(ADMIN, title="Mine"), name="Mine")
    other = _evidence(repo, "artifact", _artifact(OWNER, title="Theirs"), name="Theirs", quote="their quote")
    scope = read_scope_for_user(_user(ADMIN))
    assert scope.accessible_collection_ids is None
    assert scope.unrestricted is False
    assert _visible(repo, scope, document_node)
    assert _visible(repo, scope, own["node"])
    assert not _visible(repo, scope, other["node"])
    assert _names(repo, scope) == {"Mine"}
    assert _names(repo, scope, "client") == {"client:northwind"}
    assert repo.count_visible_nodes_by_type(scope) == {"artifact": 1, "client": 1}


def test_a_failing_reader_or_unknown_kind_hides_claims_even_from_admins(repo, monkeypatch, caplog):
    evidence = _evidence(repo, "artifact", _artifact(READER))
    with _engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO file_corpora (id, slug, name, created_by, origin) "
                "VALUES ('anchor_mystery', 'anchor_mystery', 'x', 'system', 'graph_anchor')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256) "
                "VALUES ('cf_mystery', 'anchor_mystery', 'Mystery', 'h')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_file_sources (corpus_file_id, corpus_id, source_stable_id) "
                "VALUES ('cf_mystery', 'anchor_mystery', 'm1')"
            )
        )
    mystery = repo.create_node(type="mystery", natural_key="mystery:id:m1")
    repo.add_claim(fact_id=mystery, corpus_file_id="cf_mystery", corpus_id="anchor_mystery", file_sha256="h", quote="m")

    admin_scope = read_scope_for_user(_user(ADMIN, is_admin=True))
    assert not _visible(repo, admin_scope, mystery)
    assert admin_scope.unrestricted is False
    assert not _visible(repo, read_scope_for_user(_user(READER)), mystery)

    from src import source_anchors

    def boom(_principal):
        raise RuntimeError("reader down")

    monkeypatch.setitem(source_anchors._READERS, "artifact", boom)
    with caplog.at_level(logging.ERROR, logger="src.source_anchors"):
        assert not _visible(repo, read_scope_for_user(_user(READER)), evidence["node"])
    assert "reader failed" in caplog.text


def test_a_failing_existence_check_hides_anchors(repo, monkeypatch):
    evidence = _evidence(repo, "artifact", _artifact(READER))
    from src import source_anchors

    def boom(*_args, **_kwargs):
        raise RuntimeError("database down")

    monkeypatch.setattr(source_anchors.SourceAnchorGate, "_on_connection", boom)
    scope = read_scope_for_user(_user(ADMIN, is_admin=True))
    assert scope.unrestricted is False
    assert not _visible(repo, scope, evidence["node"])


def test_over_the_limit_hides_that_callers_anchors(repo, monkeypatch, caplog):
    first = _evidence(repo, "artifact", _artifact(READER, title="One"), name="One")
    _evidence(repo, "artifact", _artifact(READER, title="Two"), name="Two")
    from src import source_anchors

    monkeypatch.setattr(source_anchors, "MAX_READABLE_ANCHORS", 1)
    with caplog.at_level(logging.WARNING, logger="src.source_anchors"):
        assert not _visible(repo, read_scope_for_user(_user(READER)), first["node"])
    assert "more than 1 source anchors" in caplog.text


def test_reader_sets_resolve_before_the_read_connection_opens(repo):
    artifact = _artifact(READER)
    evidence = _evidence(repo, "artifact", artifact)
    corpus_id, _ = _document_collection()
    _grant_collection(corpus_id, READER)
    engine = _engine()
    held = {"now": 0, "peak": 0}

    def checkout(*_args):
        held["now"] += 1
        held["peak"] = max(held["peak"], held["now"])

    def checkin(*_args):
        held["now"] -= 1

    sa.event.listen(engine, "checkout", checkout)
    sa.event.listen(engine, "checkin", checkin)
    try:
        for read in (
            lambda s: repo.claims(s, evidence["node"]),
            lambda s: repo.search(s, type="artifact"),
            lambda s: repo.count_visible_nodes_by_type(s),
            lambda s: repo.neighbors(s, subject_id=evidence["node"]),
        ):
            read(read_scope_for_user(_user(READER)))
    finally:
        sa.event.remove(engine, "checkout", checkout)
        sa.event.remove(engine, "checkin", checkin)
    assert held["peak"] == 1


def test_cached_results_do_not_cross_callers_or_outlive_an_unshare(repo):
    artifact = _artifact()
    _evidence(repo, "artifact", artifact)
    _share(artifact, READER)
    with_access = read_scope_for_user(_user(READER)).cache_key
    without = read_scope_for_user({"id": OWNER + "x", "email": "x@test.com"}).cache_key
    assert with_access != without
    _unshare(artifact)
    assert read_scope_for_user(_user(READER)).cache_key != with_access


def test_revealed_correction_outranks_the_reader_but_withholds_the_source(repo):
    evidence = _evidence(repo, "artifact", _artifact())
    repo.upsert_correction(
        subject_kind="fact",
        subject_id=evidence["node"],
        natural_keys=None,
        verdict="revealed",
        reason="test",
        decided_by=ADMIN,
    )
    claims = repo.claims(read_scope_for_user(_user(READER)), evidence["node"])["claims"]
    assert [(c["document"], c["quote"]) for c in claims] == [(None, "")]


def test_switch_off_also_hides_anchored_claims_on_a_revealed_subject(repo):
    corpus_id, file_id = _document_collection()
    _grant_collection(corpus_id, READER)
    only_anchor = _evidence(repo, "artifact", _artifact(OWNER, title="Only anchor"), name="Only anchor")
    mixed = _evidence(repo, "artifact", _artifact(OWNER, title="Mixed"), name="Mixed name", quote="Anchored quote")
    repo.add_alias(fact_id=mixed["node"], type="artifact", natural_key="Document name", corpus_id=corpus_id)
    repo.add_claim(
        fact_id=mixed["node"],
        corpus_file_id=file_id,
        corpus_id=corpus_id,
        file_sha256="doc-sha",
        quote="Document quote",
        attrs={"source": "document"},
    )
    with _engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE claims SET attrs = CAST(:attrs AS JSONB) WHERE corpus_file_id = :file"),
            {"attrs": '{"source": "anchor"}', "file": mixed["corpus_file_id"]},
        )
    for evidence in (only_anchor, mixed):
        repo.upsert_correction(
            subject_kind="fact",
            subject_id=evidence["node"],
            natural_keys=None,
            verdict="revealed",
            reason="test",
            decided_by=ADMIN,
        )
    outsider = _user("stranger")
    assert _visible(repo, read_scope_for_user(outsider), only_anchor["node"])

    _write_config(False)
    for principal in (outsider, _user(READER), _user(ADMIN, is_admin=True)):
        scope = read_scope_for_user(principal)
        assert not _visible(repo, scope, only_anchor["node"])
        assert only_anchor["node"] not in {s["id"] for s in repo.search(scope, type="artifact")["subjects"]}

    reader = read_scope_for_user(_user(READER))
    claims = repo.claims(reader, mixed["node"])["claims"]
    assert [c["attrs"] for c in claims] == [{"source": "document"}]
    aliases = {a for s in repo.search(reader, type="artifact")["subjects"] for a in s["aliases"]}
    assert "Mixed name" not in aliases
    assert "Document name" in aliases


def test_admin_without_reach_cannot_correct_or_read_a_private_artifacts_subject(repo, super_admin_on):
    from fastapi import HTTPException

    from app.api.graph import GraphCorrectionRequest, list_corrections, upsert_correction
    from src.sharepoint_access.admin_surface import redact_ingest_runs

    private = _artifact(OWNER, title="Acquisition of Northwind")
    evidence = _evidence(repo, "artifact", private, name="Acquisition of Northwind", quote="secret")
    super_admin_on(["someone-else@test.com"])
    admin = _user(ADMIN, is_admin=True)

    with pytest.raises(HTTPException) as refused:
        upsert_correction(
            "fact",
            evidence["node"],
            GraphCorrectionRequest(verdict="revealed", reason="x"),
            user=admin,
            scope=read_scope_for_user(admin),
        )
    assert refused.value.status_code == 404
    assert not _visible(repo, read_scope_for_user(_user(READER)), evidence["node"])

    repo.upsert_correction(
        subject_kind="fact",
        subject_id=evidence["node"],
        natural_keys={"aliases": ["Acquisition of Northwind"]},
        verdict="wrong",
        reason="an earlier decision",
        decided_by=OWNER,
    )
    exported = list_corrections(user=admin, scope=read_scope_for_user(admin))["corrections"]
    assert "Acquisition of Northwind" not in str(exported)

    run = {"corpus_ids": [evidence["corpus_id"]], "review_items": ["Acquisition of Northwind"]}
    redacted = redact_ingest_runs(read_scope_for_user(admin), [run])
    assert "Acquisition of Northwind" not in str(redacted)


def test_correction_response_omits_names_a_partial_admin_cannot_read(repo, super_admin_on):
    from app.api.graph import GraphCorrectionRequest, upsert_correction

    corpus_id, file_id = _document_collection(ADMIN)
    evidence = _evidence(repo, "artifact", _artifact(OWNER, title="Private title"), name="Private title", quote="q")
    repo.add_claim(fact_id=evidence["node"], corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="d")
    super_admin_on(["someone-else@test.com"])
    admin = _user(ADMIN, is_admin=True)
    out = upsert_correction(
        "fact",
        evidence["node"],
        GraphCorrectionRequest(verdict="wrong", reason="x"),
        user=admin,
        scope=read_scope_for_user(admin),
    )
    assert out["natural_keys"] is None


def test_revealed_never_shows_the_name_of_a_source_the_reader_cannot_open(repo):
    private = _artifact(OWNER, title="Acquisition of Northwind")
    evidence = _evidence(repo, "artifact", private, name="Acquisition of Northwind", quote="secret")
    corpus_id, file_id = _document_collection()
    _grant_collection(corpus_id, READER)
    repo.add_claim(
        fact_id=evidence["node"],
        corpus_file_id=file_id,
        corpus_id=corpus_id,
        file_sha256="doc-sha",
        quote="doc quote",
        attrs={"price": "10M"},
    )
    repo.add_claim(
        fact_id=evidence["node"],
        corpus_file_id=evidence["corpus_file_id"],
        corpus_id=evidence["corpus_id"],
        file_sha256=evidence["sha256"],
        quote="private quote",
        attrs={"price": "99M"},
    )
    repo.upsert_correction(
        subject_kind="fact",
        subject_id=evidence["node"],
        natural_keys=None,
        verdict="revealed",
        reason="t",
        decided_by=ADMIN,
    )
    scope = read_scope_for_user(_user(READER))

    summary = repo.collection_graph_summary(scope, corpus_id)
    row = next(f for f in summary["facts"] if f["id"] == evidence["node"])
    assert row["display_name"] == evidence["node"]
    entries = [entry for conflict in row["conflicts"] for entry in conflict["entries"]]
    assert {entry["value"] for entry in entries} == {"10M", "99M"}
    assert {entry["document_name"] for entry in entries} == {"doc.md", ""}

    assert _names(repo, scope) == set()
    assert repo.search(scope, q="Northwind")["subjects"] == []
    assert evidence["node"] in {subject["id"] for subject in repo.search(scope, type="artifact")["subjects"]}

    claims = repo.claims(scope, evidence["node"])["claims"]
    assert "Acquisition of Northwind" not in str(claims)

    _share(private, READER)
    assert "Acquisition of Northwind" in _names(repo, read_scope_for_user(_user(READER)))


def test_file_card_never_shows_an_anchor_key_alias(repo):
    first = _evidence(repo, "artifact", _artifact(OWNER, title="Shared title"), name="Shared title", quote="one")
    second_id = _artifact(OWNER, title="Shared title")
    second = _evidence(repo, "artifact", second_id, name="Shared title", quote="two")
    assert second["node"] != first["node"]
    corpus_id, file_id = _document_collection()
    _grant_collection(corpus_id, READER)
    repo.add_claim(fact_id=second["node"], corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="d")

    scope = read_scope_for_user(_user(READER))
    card = repo.file_graph_summary(scope, file_id, corpus_id=corpus_id)
    shown = {node["id"]: node["display_name"] for node in card["nodes"]}
    assert shown == {second["node"]: second["node"]}
    assert second_id not in str(card)

    _share(second_id, READER)
    named = repo.file_graph_summary(read_scope_for_user(_user(READER)), file_id, corpus_id=corpus_id)
    assert {node["display_name"] for node in named["nodes"]} == {f"Shared title [{second_id}]"}


def test_file_card_keeps_a_documents_single_alias_when_anchors_exist(repo):
    _evidence(repo, "artifact", _artifact(OWNER))
    corpus_id, file_id = _document_collection()
    other_corpus, _other_file = _document_collection()
    _grant_collection(corpus_id, READER)
    node = repo.create_node(type="client", natural_key="client:single", corpus_id=other_corpus)
    repo.add_claim(fact_id=node, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="d")
    card = repo.file_graph_summary(read_scope_for_user(_user(READER)), file_id, corpus_id=corpus_id)
    assert {n["display_name"] for n in card["nodes"]} == {"client:single"}


def test_revealed_document_subject_withholds_unreadable_document_names_in_conflicts(repo):
    corpus_id, file_id = _document_collection()
    node = repo.create_node(type="client", natural_key="client:x", corpus_id=corpus_id)
    repo.add_claim(
        fact_id=node, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="q1", attrs={"a": "1"}
    )
    second = _document_collection()
    repo.add_claim(
        fact_id=node, corpus_file_id=second[1], corpus_id=second[0], file_sha256="doc-sha", quote="q2", attrs={"a": "2"}
    )
    repo.upsert_correction(
        subject_kind="fact", subject_id=node, natural_keys=None, verdict="revealed", reason="t", decided_by=ADMIN
    )
    summary = repo.collection_graph_summary(read_scope_for_user(_user(READER)), corpus_id)
    entries = [entry for conflict in summary["facts"][0]["conflicts"] for entry in conflict["entries"]]
    assert {entry["value"] for entry in entries} == {"1", "2"}
    assert {entry["document_name"] for entry in entries} == {""}


def test_a_private_file_does_not_borrow_the_name_of_a_readable_file_with_the_same_name(repo):
    readable_corpus, readable_file = _document_collection()
    private_corpus, private_file = _document_collection()
    _grant_collection(readable_corpus, READER)
    node = repo.create_node(type="client", natural_key="client:y", corpus_id=readable_corpus)
    repo.add_claim(
        fact_id=node,
        corpus_file_id=readable_file,
        corpus_id=readable_corpus,
        file_sha256="doc-sha",
        quote="q1",
        attrs={"a": "readable"},
    )
    repo.add_claim(
        fact_id=node,
        corpus_file_id=private_file,
        corpus_id=private_corpus,
        file_sha256="doc-sha",
        quote="q2",
        attrs={"a": "private"},
    )
    repo.upsert_correction(
        subject_kind="fact", subject_id=node, natural_keys=None, verdict="revealed", reason="t", decided_by=ADMIN
    )
    summary = repo.collection_graph_summary(read_scope_for_user(_user(READER)), readable_corpus)
    entries = [entry for conflict in summary["facts"][0]["conflicts"] for entry in conflict["entries"]]
    assert {entry["value"]: entry["document_name"] for entry in entries} == {"readable": "doc.md", "private": ""}


@pytest.mark.parametrize("surface", ["stack", "unknown-value"])
def test_narrowed_admin_credential_gets_no_all_answer_from_the_artifact_reader(repo, surface):
    from src.source_anchors import read_kind

    private = _evidence(repo, "artifact", _artifact(OWNER, title="Private"), name="Private", quote="p")
    mine_id = _artifact(ADMIN, title="Mine")
    mine = _evidence(repo, "artifact", mine_id, name="Mine")
    narrowed = {**_user(ADMIN, is_admin=True), "credential_surface": surface}
    readable = read_kind("artifact", narrowed)
    assert readable is not None
    assert mine_id in readable
    scope = read_scope_for_user(narrowed)
    assert scope.unrestricted is False
    assert not _visible(repo, scope, private["node"])
    assert _visible(repo, scope, mine["node"])

    full = {**_user(ADMIN, is_admin=True), "credential_surface": "all"}
    assert read_kind("artifact", full) is None
    assert _visible(repo, read_scope_for_user(full), private["node"])


def test_paused_admin_gets_no_all_answer_from_the_artifact_reader(repo, monkeypatch):
    from src.source_anchors import read_kind

    monkeypatch.setattr("app.auth.elevation.admin_bypass_paused", lambda _user_id: True)
    assert read_kind("artifact", _user(ADMIN, is_admin=True)) is not None


def test_grants_on_anchor_collections_are_refused_and_ignored(repo):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.source_anchors import SourceAnchorGrantRefused

    evidence = _evidence(repo, "artifact", _artifact())
    group = user_groups_repo().create(name="anchor-grant", description="t", created_by="t")
    user_group_members_repo().add_member(READER, group["id"], source="admin", added_by="t")
    with pytest.raises(SourceAnchorGrantRefused):
        resource_grants_repo().create(group["id"], "collection", evidence["corpus_id"], "t", "required")
    with pytest.raises(SourceAnchorGrantRefused):
        resource_grants_repo().ensure_grant(group["id"], "collection", evidence["corpus_id"], "t", scope="everyone")

    from src.repositories.resource_grants import ResourceGrantsRepository

    duckdb_side = ResourceGrantsRepository(None)
    with pytest.raises(SourceAnchorGrantRefused):
        duckdb_side.create(group["id"], "collection", evidence["corpus_id"], "t", "required")
    with pytest.raises(SourceAnchorGrantRefused):
        duckdb_side.ensure_grant(group["id"], "collection", evidence["corpus_id"], "t")

    with _engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id) "
                "VALUES ('forced', :g, 'collection', :c)"
            ),
            {"g": group["id"], "c": evidence["corpus_id"]},
        )
    scope = read_scope_for_user(_user(READER))
    assert evidence["corpus_id"] not in (scope.accessible_collection_ids or frozenset())
    assert not scope.can_read_corpus(evidence["corpus_id"])
    assert not _visible(repo, scope, evidence["node"])


def test_shared_agent_run_by_a_non_owner_reaches_only_the_intersection(repo):
    from app.auth.session_principal import AgentPrincipal
    from src.agent_scope_intersection import resolve_caller_authority
    from src.repositories import agents_repo
    from src.source_anchors import read_kind

    for table in ("both_hold", "owner_only"):
        _grant_table(table, OWNER)
    _grant_table("both_hold", READER)
    _grant_table("caller_only", READER)
    agents_repo().create(id="agent1", owner_user_id=OWNER, name="A", slug="shared-agent", tables_mode="selected")
    agents_repo().set_scope(
        "agent1", [("table", "both_hold"), ("table", "owner_only"), ("table", "caller_only")], granted_by=OWNER
    )
    intersection = resolve_caller_authority("agent1", READER)
    principal = AgentPrincipal(
        session_id="s1",
        agent_id="agent1",
        owner_user_id=OWNER,
        owner_email=f"{OWNER}@test.com",
        intersection=intersection,
        caller_user_id=READER,
        caller_email=f"{READER}@test.com",
    )
    tables = read_kind("table", principal)
    assert tables is not None
    assert "both_hold" in tables
    assert "owner_only" not in tables
    assert "caller_only" not in tables

    held = _evidence(repo, "table", "both_hold", name="both_hold")
    owner_only = _evidence(repo, "table", "owner_only", name="owner_only")
    scope = read_scope_for_user(principal)
    assert _visible(repo, scope, held["node"])
    assert not _visible(repo, scope, owner_only["node"])

    in_intersection = _artifact(READER, title="In intersection")
    out_of_intersection = _artifact(READER, title="Reader holds, agent does not")
    published_for_owner = _artifact(OWNER, title="Agent wrote for owner", agent="agent1")
    published_for_caller = _artifact(READER, title="Agent wrote for caller", agent="agent1")
    principal = dataclasses.replace(principal, intersection={**intersection, "artifact": frozenset({in_intersection})})
    assert read_kind("artifact", principal) == frozenset({in_intersection, published_for_caller})
    assert out_of_intersection not in (read_kind("artifact", principal) or frozenset())
    assert published_for_owner not in (read_kind("artifact", principal) or frozenset())


def test_co_session_caller_reads_only_the_live_intersection(repo):
    from app.auth.session_principal import SessionPrincipal
    from src.source_anchors import read_kind

    both = _artifact(READER, title="Both")
    only_reader = _artifact(READER, title="Reader only")
    trashed = _artifact(READER, title="Trashed")
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :id"), {"id": trashed})
    principal = SessionPrincipal(
        session_id="s1",
        participant_user_ids=[READER, OWNER],
        participant_emails=[f"{READER}@test.com", f"{OWNER}@test.com"],
        intersection={"artifact": frozenset({both, trashed}), "table": frozenset({"t_both"})},
    )
    assert read_kind("artifact", principal) == frozenset({both})
    tables = read_kind("table", principal)
    assert tables is not None
    assert "t_both" in tables
    assert "t_other" not in tables

    readable = _evidence(repo, "artifact", both, name="Both")
    hidden = _evidence(repo, "artifact", only_reader, name="Reader only")
    table = _evidence(repo, "table", "t_both", name="t_both")
    other = _evidence(repo, "table", "t_other", name="t_other")
    scope = read_scope_for_user(principal)
    assert _visible(repo, scope, readable["node"])
    assert _visible(repo, scope, table["node"])
    assert not _visible(repo, scope, hidden["node"])
    assert not _visible(repo, scope, other["node"])


def test_channel_principal_reads_only_its_intersection(repo):
    from app.auth.session_principal import ChannelPrincipal
    from src.source_anchors import read_kind

    held = _artifact(READER, title="Held")
    other = _artifact(READER, title="Other")
    fields = {f.name for f in dataclasses.fields(ChannelPrincipal)}
    values = {name: f"{name}-value" for name in fields}
    values["intersection"] = {"artifact": frozenset({held})}
    principal = ChannelPrincipal(**values)
    readable = read_kind("artifact", principal)
    assert readable == frozenset({held})
    assert other not in readable


@pytest.mark.parametrize("persona", [READER, OWNER, "stranger", ADMIN])
def test_artifact_reader_matches_the_artifact_read_rule(repo, persona):
    from app.artifacts.access import effective_level, readable_artifact_ids
    from src.repositories import artifacts_repo, users_repo

    if users_repo().get_by_id(persona) is None:
        users_repo().create(id=persona, email=f"{persona}@test.com", name=persona)
    ids = [
        _artifact(READER, title="reader own"),
        _artifact(OWNER, title="owner own"),
        _artifact(OWNER, title="instance", visibility="instance"),
    ]
    shared = _artifact(OWNER, title="shared")
    _share(shared, READER)
    ids.append(shared)
    user = _user(persona, is_admin=persona == ADMIN)
    readable = readable_artifact_ids(user)
    for artifact_id in ids:
        level = effective_level(user, artifacts_repo().get(artifact_id))
        assert (readable is None or artifact_id in readable) == (level is not None), artifact_id


def test_rename_keeps_the_node_and_same_titles_stay_apart(repo):
    artifact = _artifact(READER, title="Old title")
    first = _evidence(repo, "artifact", artifact, name="Old title")
    second = _evidence(repo, "artifact", artifact, name="New title")
    assert second["node"] == first["node"]
    assert second["corpus_file_id"] == first["corpus_file_id"]
    assert second["sha256"] == first["sha256"]
    with _engine().connect() as conn:
        aliases = {
            row[0]
            for row in conn.execute(
                sa.text("SELECT natural_key FROM node_aliases WHERE fact_id = :id"), {"id": first["node"]}
            )
        }
    assert aliases == {f"artifact:id:{artifact}", "New title", "artifact:new-title:record"}

    other = _evidence(repo, "artifact", _artifact(OWNER, title="New title"), name="New title")
    assert other["node"] != first["node"]
    assert not _visible(repo, read_scope_for_user(_user(READER)), other["node"])
    assert _visible(repo, read_scope_for_user(_user(READER)), first["node"])


def test_deleting_an_anchor_leaves_no_phantom_graph_counts(repo):
    evidence = _evidence(repo, "artifact", _artifact(READER), name="Counted")
    repo.rebuild_collection_stats()
    assert repo.collection_stats_consistency_check(evidence["corpus_id"])["consistent"] is True
    _anchors().delete_source_anchor(kind="artifact", source_id=_source_id(evidence))
    assert repo.collection_stats_consistency_check(evidence["corpus_id"])["consistent"] is True


def test_an_anchor_always_points_at_the_sources_own_page(repo):
    first = _anchors().ensure_source_anchor(kind="artifact", source_id="art/2", name="A", source_hash="h1")
    with _engine().connect() as conn:
        url = conn.execute(
            sa.text("SELECT source_url FROM corpus_file_sources WHERE corpus_file_id = :id"),
            {"id": first["corpus_file_id"]},
        ).scalar()
    assert url == "/artifacts/art%2F2"


def test_deleting_an_anchor_removes_its_claims_and_files(repo):
    evidence = _evidence(repo, "artifact", _artifact(READER), name="Doomed")
    assert _anchors().delete_source_anchor(kind="artifact", source_id=_source_id(evidence)) is True
    with _engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM claims WHERE fact_id = :f"), {"f": evidence["node"]}).scalar() == 0
        assert conn.execute(sa.text("SELECT count(*) FROM corpus_files WHERE id = :f"), {"f": evidence["corpus_file_id"]}).scalar() == 0


def test_anchor_stores_identity_and_source_hash(repo):
    first = _anchors().ensure_source_anchor(kind="artifact", source_id="art1", name="A", source_hash="h1")
    _anchors().ensure_source_anchor(kind="artifact", source_id="art1", name="B", source_hash="h2")
    with _engine().connect() as conn:
        row = (
            conn.execute(
                sa.text(
                    "SELECT f.filename, f.sha256, f.storage_path, f.processing_status, s.source_stable_id, "
                    "s.source_sha256, s.source_url, s.source_doc_id FROM corpus_files f "
                    "JOIN corpus_file_sources s ON s.corpus_file_id = f.id WHERE f.id = :id"
                ),
                {"id": first["corpus_file_id"]},
            )
            .mappings()
            .one()
        )
    assert dict(row) == {
        "filename": "B",
        "sha256": "h2",
        "storage_path": None,
        "processing_status": "indexed",
        "source_stable_id": "art1",
        "source_sha256": "h2",
        "source_url": "/artifacts/art1",
        "source_doc_id": None,
    }
    assert _anchors().delete_source_anchor(kind="artifact", source_id="art1") is True
    assert _anchors().delete_source_anchor(kind="artifact", source_id="art1") is False


@pytest.mark.parametrize("kind", ["skill", "memory", "person", "nonsense"])
def test_kinds_without_a_reader_are_refused(repo, kind):
    from src.source_anchors import UnknownAnchorKind, read_kind

    with pytest.raises(UnknownAnchorKind):
        _anchors().ensure_source_anchor(kind=kind, source_id="x", name="x", source_hash="h")
    assert read_kind(kind, _user(ADMIN, is_admin=True)) == frozenset()


def test_graph_prefixed_source_ids_are_refused(repo):
    with pytest.raises(ValueError):
        _anchors().ensure_source_anchor(kind="table", source_id="graph:abc", name="x", source_hash="h")


def test_anchors_stay_out_of_collection_and_file_listings(repo):
    from src.repositories import corpus_files_repo, file_corpora_repo

    evidence = _evidence(repo, "artifact", _artifact(), name="Findable secret title")
    collections = file_corpora_repo()
    assert evidence["corpus_id"] not in {c["id"] for c in collections.list()}
    assert evidence["corpus_id"] not in {c["id"] for c in collections.list_all()}
    assert collections.get(evidence["corpus_id"]) is None
    assert collections.get(evidence["corpus_id"], include_deleted=True) is None
    assert collections.get_by_slug(evidence["corpus_id"]) is None
    assert collections.slugs_for_ids([evidence["corpus_id"]]) == {}

    files = corpus_files_repo()
    assert files.search_across_corpora("Findable secret") == []
    admin_scope = read_scope_for_user(_user(ADMIN, is_admin=True))
    assert files.match_filenames(admin_scope, ["Findable secret title"]) == []
    assert files.list_for_corpora([evidence["corpus_id"]], scope=admin_scope)[evidence["corpus_id"]] == []


def test_extraction_fingerprint_does_not_move(repo):
    from connectors.sharepoint.facts_extraction import _ontology_models, build_system_prompt
    from connectors.sharepoint.facts_ontology import render_ontology
    from connectors.sharepoint.facts_prompt import prompt_fingerprint, resolve_extraction_prompt

    def fingerprint() -> str:
        text, _origin = resolve_extraction_prompt()
        return prompt_fingerprint(build_system_prompt(text, render_ontology(_ontology_models())))

    _write_config(False)
    off_before = fingerprint()
    _write_config(True)
    on_empty = fingerprint()
    _evidence(repo, "artifact", _artifact())
    on_with_anchors = fingerprint()
    _write_config(False)
    off_after = fingerprint()
    assert off_before == on_empty == on_with_anchors == off_after
