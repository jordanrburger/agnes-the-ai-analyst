from __future__ import annotations

import json
import logging

import pytest
import sqlalchemy as sa

from src import source_anchors
from src.sharepoint_access.scope import read_scope_for_user
from src.source_anchors import InternalTableAnchorRefused, RowTextOnTableAnchor
from tests.db_pg import test_source_anchors_pg as anchor_tests
from tests.db_pg.test_source_anchors_pg import (
    ADMIN,
    OWNER,
    READER,
    _anchors,
    _artifact,
    _engine,
    _grant_table,
    _share,
    _unshare,
    _user,
    _write_config,
)

pytestmark = pytest.mark.pg_only

repo = anchor_tests.repo

ROW_VALUE = "ACME Corp paid 41,300"


@pytest.fixture(autouse=True)
def _object_store(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())


def _route_on() -> None:
    _write_config(True, extra="  record_route: true\n")


def _table(table_id: str, *, name: str | None = None, source_type: str | None = None) -> str:
    from src.repositories import table_registry_repo

    table_registry_repo().register(id=table_id, name=name or table_id, source_type=source_type)
    return table_id


def _metric(metric_id: str, *, tables: list[str] | None = None, display_name: str = "Monthly revenue") -> str:
    from src.repositories import metric_repo

    metric_repo().create(
        id=metric_id,
        name=metric_id,
        display_name=display_name,
        category="finance",
        sql="SELECT 1",
        tables=tables,
    )
    return metric_id


def _queries(monkeypatch, usage: dict[str, list[str]]) -> None:
    def fake(_service, artifact):
        return {"tables": [], "metrics": [], **usage.get(artifact["id"], {})}

    monkeypatch.setattr("src.artifacts.service.ArtifactsService.head_dependencies", fake)


def _sweep(**kwargs):
    from src.record_route import run_reconcile

    return {row["kind"]: row for row in run_reconcile(**kwargs)["kinds"]}


def _node(kind: str, source_id: str) -> str | None:
    with _engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT fact_id FROM node_aliases WHERE natural_key = :key"), {"key": f"{kind}:id:{source_id}"}
        ).scalar()


def _anchored(kind: str) -> set[str]:
    return set(_anchors().anchor_hashes(kind))


def _table_anchor(table_id: str) -> dict:
    return _anchors().ensure_source_anchor(kind="table", source_id=table_id, name=table_id, source_hash="h")


@pytest.mark.parametrize(
    "claim",
    [
        {"quote": ROW_VALUE},
        {"quote": "orders", "attrs": {"top_customer": ROW_VALUE}},
    ],
)
def test_a_table_anchor_refuses_any_text_but_its_registry_name(repo, claim):
    _table("orders")
    anchor = _table_anchor("orders")
    fact = _anchors().ensure_source_node(
        kind="table", source_id="orders", name="orders", corpus_file_id=anchor["corpus_file_id"]
    )
    with pytest.raises(RowTextOnTableAnchor):
        repo.add_claim(
            fact_id=fact,
            corpus_file_id=anchor["corpus_file_id"],
            corpus_id=anchor["corpus_id"],
            file_sha256="h",
            **claim,
        )
    with _engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM claims")).scalar() == 0


def test_a_table_anchor_refuses_an_edge_claim_and_a_name_not_in_the_registry(repo):
    _table("orders")
    anchor = _table_anchor("orders")
    fact = _anchors().ensure_source_node(
        kind="table", source_id="orders", name="orders", corpus_file_id=anchor["corpus_file_id"]
    )
    edge = repo.create_edge(src=fact, type="uses", dst=fact)
    with pytest.raises(RowTextOnTableAnchor):
        repo.add_claim(
            edge_id=edge,
            corpus_file_id=anchor["corpus_file_id"],
            corpus_id=anchor["corpus_id"],
            file_sha256="h",
            quote="orders",
        )
    with pytest.raises(RowTextOnTableAnchor):
        _anchors().ensure_source_anchor(kind="table", source_id="orders", name=ROW_VALUE, source_hash="h")
    with pytest.raises(RowTextOnTableAnchor):
        _anchors().ensure_source_anchor(kind="table", source_id="unregistered", name="unregistered", source_hash="h")


def test_claims_cannot_be_moved_onto_a_table_anchor_collection(repo):
    with pytest.raises(ValueError):
        repo.reassign_file_corpus("any-file", "anchor_table")


def test_an_internal_table_is_refused_by_the_writer(repo):
    from connectors.internal.access import INTERNAL_TABLES

    _table("custom_internal", source_type="internal")
    with pytest.raises(InternalTableAnchorRefused):
        _table_anchor("custom_internal")
    with pytest.raises(InternalTableAnchorRefused):
        _table_anchor(INTERNAL_TABLES[0].registry_id)


def test_the_sweep_skips_internal_tables_and_drops_one_that_becomes_internal(repo, monkeypatch):
    from connectors.internal.access import INTERNAL_TABLES
    from src.repositories import table_registry_repo

    _route_on()
    internal = INTERNAL_TABLES[0].registry_id
    table_registry_repo().register(id=internal, name=internal, source_type="internal")
    _table("orders")
    _table("was_public")
    _metric("m1", tables=[internal, "orders"])
    artifact = _artifact()
    _force_queries(monkeypatch, {artifact: {"tables": [internal, "orders"]}})
    _sweep()
    assert _anchored("table") == {"orders", "was_public"}
    assert _node("table", internal) is None

    table_registry_repo().register(id="was_public", name="was_public", source_type="internal")
    _sweep(kinds=("table",))
    assert _anchored("table") == {"orders"}


def test_a_shared_artifact_reader_who_cannot_read_the_table_never_gets_its_name(repo, monkeypatch):
    _route_on()
    _table("secret_table")
    artifact = _artifact(title="Board pack")
    _share(artifact, READER)
    _force_queries(monkeypatch, {artifact: {"tables": ["secret_table"]}})
    _sweep()

    scope = read_scope_for_user(_user(READER))
    source = _node("artifact", artifact)
    table = _node("table", "secret_table")
    found = repo.neighbors(scope, source, depth=1, include_claims=3)
    assert table in {node["id"] for node in found["nodes"]}
    assert "secret_table" not in str(found)
    claims = repo.claims(scope, found["edges"][0]["id"])
    assert "secret_table" not in str(claims)
    assert [c["quote"] for c in claims["claims"]] == ["Board pack"]
    edges = repo.edges(scope, edge_type="uses", include_claims=3)
    assert "secret_table" not in str(edges)
    assert "secret_table" not in str(repo.search(scope, q="secret_table", type="table"))

    _grant_table("secret_table", READER)
    named = repo.neighbors(read_scope_for_user(_user(READER)), source, depth=1)
    assert "secret_table" in str(named)

    _unshare(artifact)
    gone = read_scope_for_user(_user(READER))
    assert repo.neighbors(gone, table, depth=1)["edges"] == []


def _force_queries(monkeypatch, usage: dict[str, dict[str, list[str]]]) -> None:
    real = _rows_with_queries(usage)
    monkeypatch.setattr("src.repositories.artifacts_pg.ArtifactsPgRepository.graph_record_rows", real)
    _queries(monkeypatch, usage)


def _rows_with_queries(usage: dict[str, dict[str, list[str]]]):
    def rows(self):
        with self._engine.connect() as conn:
            found = conn.execute(sa.text("SELECT id, title, status, head_version, updated_at FROM artifacts"))
            return [
                {**dict(row), "queries_key": "k" if row.id in usage else None} for row in found.mappings().all()
            ]

    return rows


def test_an_artifacts_real_query_manifest_names_its_tables(repo, monkeypatch):
    from src.artifacts.queries import parse_manifest
    from src.artifacts.service import ArtifactsService, service

    _table("orders")
    manifest = parse_manifest({"queries": [{"name": "by_sql", "sql": "SELECT * FROM orders"}]})
    monkeypatch.setattr(ArtifactsService, "_head_manifest", lambda _self, _artifact: manifest)
    assert service().head_dependencies({"id": "a"})["tables"] == ["orders"]


def test_a_failed_query_lookup_keeps_an_artifacts_links_and_counts_as_an_error(repo, monkeypatch):
    from src.artifacts.service import ArtifactsService

    _route_on()
    _table("orders")
    artifact = _artifact(title="Board pack")
    _force_queries(monkeypatch, {artifact: {"tables": ["orders"]}})
    _sweep(kinds=("table", "artifact"))
    before = _anchors().anchor_hashes("artifact")

    def boom(_service, _artifact):
        raise RuntimeError("catalog down")

    monkeypatch.setattr(ArtifactsService, "head_dependencies", boom)
    report = _sweep(kinds=("artifact",))["artifact"]
    assert (report["status"], report["errors"], report["updated"], report["deleted"]) == ("partial", 1, 0, 0)
    assert _anchors().anchor_hashes("artifact") == before
    admin = read_scope_for_user(_user(ADMIN, is_admin=True))
    assert repo.neighbors(admin, _node("artifact", artifact), depth=1)["edges"]


def test_a_real_lookup_failure_reaches_the_sweep(repo, monkeypatch):
    from src.artifacts.live_data import LiveDataService
    from src.artifacts.queries import parse_manifest

    def boom(_self, _query):
        raise RuntimeError("catalog down")

    monkeypatch.setattr(LiveDataService, "_query_table_ids", boom)
    manifest = parse_manifest({"queries": [{"name": "by_sql", "sql": "SELECT 1"}]})
    from src.artifacts.service import service

    with pytest.raises(RuntimeError):
        service().live_data.dependencies_of(manifest)


def test_searching_a_common_word_finds_only_names_that_contain_it(repo):
    _route_on()
    wanted = _artifact(title="Sales record book")
    other = _artifact(title="Board pack")
    _share(wanted, READER)
    _share(other, READER)
    _sweep(kinds=("artifact",))
    found = repo.search(read_scope_for_user(_user(READER)), q="record")["subjects"]
    assert [s["id"] for s in found] == [_node("artifact", wanted)]


def test_a_document_name_shaped_like_a_record_type_stays_visible(repo):
    from tests.db_pg.test_source_anchors_pg import _document_collection, _grant_collection

    corpus_id, file_id = _document_collection()
    _grant_collection(corpus_id, READER)
    node = repo.create_node(type="artifact", natural_key="artifact:board-pack", corpus_id=corpus_id)
    repo.add_claim(fact_id=node, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="d", quote="Board pack")
    found = repo.search(read_scope_for_user(_user(READER)), q="board-pack")["subjects"]
    assert [s["aliases"] for s in found] == [["artifact:board-pack"]]


def test_a_source_updated_without_a_rename_gets_its_new_date(repo):
    _route_on()
    artifact = _artifact(title="Board pack")
    _sweep(kinds=("artifact",))
    with _engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET updated_at = TIMESTAMP '2031-05-06' WHERE id = :id"), {"id": artifact}
        )
    assert _sweep(kinds=("artifact",))["artifact"]["updated"] == 1
    admin = read_scope_for_user(_user(ADMIN, is_admin=True))
    assert repo.claims(admin, _node("artifact", artifact))["claims"][0]["document_date"] == "2031-05-06"


def test_type_only_search_gives_the_same_answer_through_either_evidence_test(repo, monkeypatch):
    from src.sharepoint_access.scope import AnyEvidenceSql, ReadScope, Sql

    _route_on()
    readable = _artifact(title="Readable one")
    hidden = _artifact(title="Hidden one")
    _table("orders")
    _share(readable, READER)
    _grant_table("orders", READER)
    _force_queries(monkeypatch, {hidden: {"tables": ["orders"]}})
    _sweep()

    def listed() -> dict[str, list[str]]:
        scope = read_scope_for_user(_user(READER))
        return {t: sorted(s["id"] for s in repo.search(scope, type=t)["subjects"]) for t in ("artifact", "table")}

    with_join = listed()
    assert _node("artifact", readable) in with_join["artifact"]
    assert _node("artifact", hidden) not in with_join["artifact"]
    assert with_join["table"] == [_node("table", "orders")]

    def correlated(_self, vis_ec):
        return AnyEvidenceSql(
            test="EXISTS (SELECT 1 FROM counted_claims cc WHERE cc.subject_id = cand.subject_id)"
            f" OR EXISTS (SELECT 1 FROM endpoint_claims ec WHERE ec.subject_id = cand.subject_id AND {vis_ec})"
        )

    with monkeypatch.context() as patched:
        patched.setattr(ReadScope, "any_evidence_sql", correlated)
        assert listed() == with_join

    _write_config(False, extra="  record_route: true\n")
    assert read_scope_for_user(_user(READER)).any_evidence_sql(Sql("TRUE", {})).cte == ""


def test_a_metric_is_read_only_with_every_table_it_names(repo):
    from src.source_anchors import read_kind

    _table("t_one")
    _table("t_two")
    _grant_table("t_one", READER)
    _metric("needs_one", tables=["t_one"])
    _metric("needs_both", tables=["t_one", "t_two"])
    _metric("unresolved", tables=["not_registered"])
    _metric("names_none", tables=None)
    assert read_kind("metric", _user(READER)) == {"needs_one", "names_none"}


def test_a_failing_metric_reader_returns_nothing(repo, monkeypatch, caplog):
    from src.source_anchors import read_kind

    def boom(*_args, **_kwargs):
        raise RuntimeError("metric store down")

    monkeypatch.setattr("src.repositories.metrics_pg.MetricPgRepository.list", boom)
    with caplog.at_level(logging.ERROR):
        assert read_kind("metric", _user(READER)) == frozenset()


def test_metric_claims_follow_the_table_rule_and_carry_only_the_display_name(repo, monkeypatch):
    _route_on()
    _table("revenue")
    _metric("m_rev", tables=["revenue"], display_name="Net revenue")
    _sweep(kinds=("table", "metric"))

    node = _node("metric", "m_rev")
    assert repo.claims(read_scope_for_user(_user(ADMIN, is_admin=True)), node)["claims"][0]["quote"] == "Net revenue"
    from src.repositories.graph_pg import SubjectNotFound

    with pytest.raises(SubjectNotFound):
        repo.claims(read_scope_for_user(_user(READER)), node)
    _grant_table("revenue", READER)
    reader = read_scope_for_user(_user(READER))
    assert repo.claims(reader, node)["claims"][0]["source_record"] == {
        "kind": "metric",
        "id": "m_rev",
        "url": None,
        "label": "record",
    }
    with monkeypatch.context() as patched:
        patched.setattr("app.instance_config.get_metric_governance_enabled", lambda: True)
        assert repo.claims(reader, node)["claims"][0]["source_record"]["url"] == "/metric-catalog/m_rev"
    found = repo.neighbors(reader, _node("table", "revenue"), depth=1)
    assert {edge["type"] for edge in found["edges"]} == {"computed_from"}


def test_a_multi_word_or_short_name_is_found_only_by_someone_who_may_read_it(repo):
    _route_on()
    _table("secret_sales")
    _metric("m_arr", tables=["secret_sales"], display_name="ARR")
    _metric("m_net", tables=["secret_sales"], display_name="Net revenue")
    _sweep(kinds=("table", "metric"))
    for q in ("arr", "net revenue", "Net Revenue"):
        assert repo.search(read_scope_for_user(_user(READER)), q=q)["subjects"] == []
    _grant_table("secret_sales", READER)
    reader = read_scope_for_user(_user(READER))
    assert [s["aliases"] for s in repo.search(reader, q="arr")["subjects"]] == [["ARR"]]
    assert [s["aliases"] for s in repo.search(reader, q="Net Revenue")["subjects"]] == [["Net revenue"]]


def test_an_unchanged_source_writes_nothing_and_a_rename_keeps_the_node(repo):
    from src.repositories import artifacts_repo

    _route_on()
    artifact = _artifact(title="Old title")
    assert _sweep(kinds=("artifact",))["artifact"]["created"] == 1
    node = _node("artifact", artifact)
    assert _sweep(kinds=("artifact",))["artifact"]["unchanged"] == 1

    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET title = 'New title' WHERE id = :id"), {"id": artifact})
    assert artifacts_repo().get(artifact)["title"] == "New title"
    assert _sweep(kinds=("artifact",))["artifact"]["updated"] == 1
    assert _node("artifact", artifact) == node
    admin = read_scope_for_user(_user(ADMIN, is_admin=True))
    assert [c["quote"] for c in repo.claims(admin, node)["claims"]] == ["New title"]
    with _engine().connect() as conn:
        names = conn.execute(sa.text("SELECT natural_key FROM node_aliases WHERE fact_id = :id"), {"id": node})
        assert "Old title" not in {row[0] for row in names}


def test_an_error_reading_a_kind_stops_that_kind_and_deletes_nothing(repo, monkeypatch):
    _route_on()
    _table("orders")
    _sweep(kinds=("table",))

    def boom(_self):
        raise RuntimeError("registry down")

    monkeypatch.setattr("src.repositories.table_registry_pg.TableRegistryPgRepository.list_all", boom)
    report = _sweep(kinds=("table",))["table"]
    assert report["status"] == "error"
    assert report["deleted"] == 0
    assert _anchored("table") == {"orders"}


def test_the_sweep_never_reads_through_a_reader(repo, monkeypatch):
    _route_on()
    _table("orders")
    _sweep(kinds=("table",))

    def refuse(_principal):
        raise AssertionError("a sweep asked a reader")

    monkeypatch.setitem(source_anchors._READERS, "table", refuse)
    assert _sweep(kinds=("table",))["table"]["deleted"] == 0
    assert _anchored("table") == {"orders"}


def test_a_run_deleting_too_many_stops_unless_a_person_allows_it(repo):
    from src.repositories import table_registry_repo

    _route_on()
    tables = [_table(f"t{i}") for i in range(8)]
    _sweep(kinds=("table",))
    for table_id in tables[:6]:
        table_registry_repo().unregister(table_id)

    stopped = _sweep(kinds=("table",))["table"]
    assert stopped["status"] == "stopped_large_delete"
    assert (stopped["would_delete"], stopped["anchors"]) == (6, 8)
    assert _anchored("table") == set(tables)

    allowed = _sweep(kinds=("table",), allow_large_delete=True)["table"]
    assert allowed["deleted"] == 6
    assert _anchored("table") == set(tables[6:])


def test_the_job_ignores_a_large_delete_flag_in_its_payload(repo):
    from src.record_route import run_reconcile_job
    from src.repositories import table_registry_repo

    _route_on()
    tables = [_table(f"t{i}") for i in range(8)]
    _sweep(kinds=("table",))
    for table_id in tables[:6]:
        table_registry_repo().unregister(table_id)
    result = run_reconcile_job({"allow_large_delete": True})
    assert result["kinds"][0]["status"] == "stopped_large_delete"
    assert _anchored("table") == set(tables)


def test_trash_and_unshare_write_nothing(repo):
    _route_on()
    artifact = _artifact()
    _share(artifact, READER)
    _sweep(kinds=("artifact",))
    before = _anchors().anchor_hashes("artifact")
    _unshare(artifact)
    assert _sweep(kinds=("artifact",))["artifact"]["unchanged"] == 1
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :id"), {"id": artifact})
    report = _sweep(kinds=("artifact",))["artifact"]
    assert (report["created"], report["updated"], report["deleted"]) == (0, 0, 0)
    assert _anchors().anchor_hashes("artifact") == before


def test_hooks_remove_a_gone_source_and_its_name_at_once_even_with_the_switch_off(repo):
    from src.record_route import forget_source_record

    _route_on()
    artifact = _artifact(title="Purged title")
    _sweep(kinds=("artifact",))
    _write_config(False)
    forget_source_record("artifact", artifact)
    with _engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM claims")).scalar() == 0
        names = conn.execute(sa.text("SELECT natural_key FROM node_aliases")).scalars().all()
    assert "Purged title" not in names
    assert _anchors().anchor_hashes("artifact") == {}


def test_a_failed_hook_does_not_fail_the_source_operation(repo, monkeypatch, caplog):
    from src.record_route import forget_source_record

    def boom(_self, **_kwargs):
        raise RuntimeError("graph down")

    monkeypatch.setattr("src.repositories.source_anchors_pg.SourceAnchorsPgRepository.delete_source_anchor", boom)
    with caplog.at_level(logging.ERROR):
        forget_source_record("table", "orders")
    assert "the next sweep will" in caplog.text


def test_off_states_write_nothing(repo):
    from src.record_route import RecordRouteOff, run_reconcile, run_reconcile_job

    _table("orders")
    _write_config(True, extra="  record_route: false\n")
    with pytest.raises(RecordRouteOff):
        run_reconcile()
    assert run_reconcile_job({}) == {"status": "off"}
    _write_config(False, extra="  record_route: true\n")
    assert run_reconcile_job({}) == {"status": "off"}
    _write_config(True, read_model="document", extra="  record_route: true\n  source_anchors_document_mode: false\n")
    assert run_reconcile_job({}) == {"status": "off"}
    with _engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM file_corpora WHERE id LIKE 'anchor_%'")).scalar() == 0


def test_a_citation_opens_the_source_and_is_withheld_from_a_revealed_reader(repo):
    _route_on()
    artifact = _artifact(title="Board pack")
    _share(artifact, READER)
    _sweep(kinds=("artifact",))
    node = _node("artifact", artifact)
    reader = read_scope_for_user(_user(READER))
    claim = repo.claims(reader, node)["claims"][0]
    assert claim["source_record"] == {
        "kind": "artifact",
        "id": artifact,
        "url": f"/artifacts/{artifact}",
        "label": "record",
    }
    assert claim["document"]["name"] == "Board pack"

    _unshare(artifact)
    repo.upsert_correction(
        subject_kind="fact", subject_id=node, natural_keys=None, verdict="revealed", reason="test", decided_by=ADMIN
    )
    revealed = repo.claims(read_scope_for_user(_user(READER)), node)
    for row in revealed["claims"]:
        assert "source_record" not in row
        assert row["document"] is None
    assert "Board pack" not in str(revealed)
    assert "Board pack" not in str(repo.neighbors(read_scope_for_user(_user(READER)), node, depth=1))


def test_a_file_card_never_links_an_anchored_claim_to_a_collection(repo):
    from app.web.file_graph_view import build_view
    from tests.db_pg.test_source_anchors_pg import _document_collection

    corpus_id, file_id = _document_collection()
    artifact = _artifact(title="Board pack")
    _share(artifact, OWNER)
    anchor = _anchors().ensure_source_anchor(kind="artifact", source_id=artifact, name="Board pack", source_hash="h")
    node = _anchors().ensure_source_node(
        kind="artifact", source_id=artifact, name="Board pack", corpus_file_id=anchor["corpus_file_id"]
    )
    repo.add_claim(
        fact_id=node,
        corpus_file_id=anchor["corpus_file_id"],
        corpus_id=anchor["corpus_id"],
        file_sha256="h",
        quote="Board pack",
        attrs={"status": "final"},
    )
    repo.add_claim(
        fact_id=node, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="d", quote="draft", attrs={"status": "draft"}
    )
    card = repo.file_graph_summary(read_scope_for_user(_user(OWNER)), file_id, corpus_id=corpus_id)
    document = card["nodes"][0]["attrs"][0]["elsewhere"][0]["documents"][0]
    assert document["collection_slug"] is None
    assert document["source_url"] == f"/artifacts/{artifact}"
    assert f"/artifacts/{artifact}" in str(build_view(card, status={}))


def test_a_citation_reaches_an_agent_fenced(repo):
    from src.mcp_tooling import protect_graph_content

    fenced = protect_graph_content(
        {
            "claims": [
                {
                    "quote": "Board pack",
                    "document": {"name": "Board pack"},
                    "source_record": {"kind": "metric", "id": "evil id", "url": "/metric-catalog/evil%20id", "label": "record"},
                }
            ]
        }
    )
    assert fenced["untrusted"] is True
    assert fenced["claims"][0]["source_record"]["id"] != "evil id"


def test_the_extraction_fingerprint_does_not_move_with_a_real_sweep_and_an_ontology(repo, monkeypatch):
    from connectors.sharepoint.facts_extraction import _ontology_models, build_system_prompt
    from connectors.sharepoint.facts_ontology import render_ontology
    from connectors.sharepoint.facts_prompt import prompt_fingerprint, resolve_extraction_prompt
    from src.repositories import semantic_model_repo

    def fingerprint() -> tuple[str, str]:
        text, _origin = resolve_extraction_prompt()
        ontology = render_ontology(_ontology_models())
        return ontology, prompt_fingerprint(build_system_prompt(text, ontology))

    document = {
        "semantic_model": [
            {
                "name": "company",
                "datasets": [
                    {"name": "client", "source": "ontology_node_type:client", "description": "A paying customer"}
                ],
            }
        ]
    }
    semantic_model_repo().upsert(
        id="sm1",
        slug="company",
        name="company",
        description=None,
        document="semantic_model: []",
        document_json=json.dumps(document),
        spec_version="0",
        content_hash="h",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )
    _write_config(False)
    off = fingerprint()
    assert "client" in off[0]
    _route_on()
    _table("orders")
    _metric("m1", tables=["orders"])
    _artifact()
    _sweep()
    with _engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM claims")).scalar() >= 3
    assert fingerprint() == off
    assert len(_ontology_models()) == 1


def test_a_table_or_metric_answer_says_data_apps_are_unknown_once_switched_on(repo):
    from app.api.graph import GraphEdgesRequest, GraphNeighborsRequest, facts_edges, facts_neighbors

    _write_config(True, extra="  record_route: true\n  record_unknown_sources: false\n")
    _table("revenue")
    _metric("m_rev", tables=["revenue"])
    _sweep(kinds=("table", "metric"))
    admin = _user(ADMIN, is_admin=True)
    scope = read_scope_for_user(admin)
    around_table = GraphNeighborsRequest(subject_id=_node("table", "revenue"))

    assert "not_tracked" not in facts_neighbors(around_table, user=admin, scope=scope)

    _write_config(True, extra="  record_route: true\n  record_unknown_sources: true\n")
    for answer in (
        facts_neighbors(around_table, user=admin, scope=scope),
        facts_edges(GraphEdgesRequest(edge_type="computed_from"), user=admin, scope=scope),
    ):
        untracked = {entry["kind"]: entry["dependents"] for entry in answer["not_tracked"]}
        assert untracked["data_app"] == "unknown"
        assert set(untracked.values()) == {"unknown"}
    assert "not_tracked" not in facts_edges(GraphEdgesRequest(edge_type="mentions"), user=admin, scope=scope)
