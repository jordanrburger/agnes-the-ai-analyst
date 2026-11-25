from __future__ import annotations

import pytest
import sqlalchemy as sa

from src import source_anchors
from src.organisation_list import OrganisationIndex, core_of
from src.sharepoint_access.scope import read_scope_for_user
from src.source_anchors import OrganisationListRefused, RowTextOnTableAnchor
from tests.db_pg import test_source_anchors_pg as anchor_tests
from tests.db_pg.test_record_route_pg import _node, _sweep
from tests.db_pg.test_record_skills_memory_pg import _item
from tests.db_pg.test_source_anchors_pg import (
    ADMIN,
    READER,
    _anchors,
    _document_collection,
    _engine,
    _grant_table,
    _user,
    _write_config,
)

pytestmark = pytest.mark.pg_only

repo = anchor_tests.repo

LIST = "crm_accounts"
OTHER = "stranger"
ROWS = [
    ("acct-0001", "Acme Ltd", 91000),
    ("acct-0002", "Acme Inc", 4700),
    ("acct-0003", "Corundum Foods", 15300),
    ("acct-0004", "Osprey Fulfillment Group", 2200),
]
SECRET_REVENUE = "91000"


@pytest.fixture(autouse=True)
def _object_store(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())


@pytest.fixture
def stranger(repo):
    from src.repositories import users_repo

    users_repo().create(id=OTHER, email=f"{OTHER}@test.com", name=OTHER)
    return OTHER


def _on(*, organisations: bool = True, table: str = LIST) -> None:
    _write_config(
        True,
        extra=(
            "  record_route: true\n  record_skills_memory: true\n"
            f"  record_organisations: {str(organisations).lower()}\n"
            f"  organisation_list_table: {table}\n  organisation_list_id_column: account_id\n"
            "  organisation_list_name_column: account_name\n"
            "corporate_memory_v2:\n  enabled: true\n"
        ),
    )


def _list(rows=ROWS, *, table: str = LIST, source_type: str = "local") -> str:
    from src.db import close_analytics_db, get_analytics_db
    from src.repositories import table_registry_repo

    table_registry_repo().register(id=table, name=table, source_type=source_type, query_mode="local")
    conn = get_analytics_db()
    conn.execute(f"CREATE OR REPLACE TABLE {table} (account_id VARCHAR, account_name VARCHAR, revenue INTEGER)")
    conn.executemany(f"INSERT INTO {table} VALUES (?, ?, ?)", list(rows))
    close_analytics_db()
    return table


def _policy(table: str = LIST) -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().set_access_policy(table, f"SELECT * FROM {table} WHERE false", None, "test")


def _scope(user_id: str, *, is_admin: bool = False):
    return read_scope_for_user(_user(user_id, is_admin=is_admin))


def _organisations(repo, user_id: str, *, is_admin: bool = False) -> list[dict]:
    return repo.search(_scope(user_id, is_admin=is_admin), type="organisation", limit=50)["subjects"]


def _named(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row["aliases"] or row["claim_count"]]


def _org_edges(repo, user_id: str) -> set[tuple[str, str]]:
    found = repo.edges(_scope(user_id), edge_type="mentions", dst_type="organisation", limit=100)
    return {(edge["src"], edge["dst"]) for edge in found["edges"]}


def _seed(repo) -> None:
    _on()
    _list()
    _grant_table(LIST, READER)
    _item("mem_acme", statement="Acme Ltd renewed for another year.", title="Renewal")
    _item("mem_corundum", statement="Corundum Foods signed the pilot.", title="Pilot")
    _item("mem_entity", statement="No name in the text.", entities=["Osprey Fulfillment Group plc"], title="Entity")
    _sweep()


def test_two_rows_with_one_name_stay_apart_and_a_mention_matching_both_links_to_neither(repo):
    _seed(repo)

    ltd, inc = _node("organisation", "acct-0001"), _node("organisation", "acct-0002")
    assert ltd and inc and ltd != inc
    assert _org_edges(repo, READER) == {
        (_node("memory", "mem_corundum"), _node("organisation", "acct-0003")),
        (_node("memory", "mem_entity"), _node("organisation", "acct-0004")),
    }
    from src.record_route import organisation_review

    review = organisation_review(_user(ADMIN, is_admin=True))
    assert review["ambiguous"] == [
        {"name": "Acme Ltd", "row_ids": ["acct-0001", "acct-0002"], "mentioned_by": ["memory:mem_acme"]}
    ]
    assert review["rows"] == 4


def test_a_mention_links_once_the_row_is_corrected(repo):
    _seed(repo)
    _list([*ROWS[:1], ("acct-0002", "Ajax Supplies", 4700), *ROWS[2:]])
    _sweep()

    assert (_node("memory", "mem_acme"), _node("organisation", "acct-0001")) in _org_edges(repo, READER)
    assert _node("organisation", "acct-0002") is not None


def test_only_the_name_enters_and_no_caller_sees_a_row_id(repo, stranger):
    _seed(repo)

    with _engine().connect() as conn:
        quotes = conn.execute(
            sa.text("SELECT quote FROM claims WHERE corpus_id = 'anchor_organisation' ORDER BY quote")
        ).scalars()
        assert list(quotes) == ["Acme Inc", "Acme Ltd", "Corundum Foods", "Osprey Fulfillment Group"]
        assert (
            conn.execute(
                sa.text("SELECT count(*) FROM claims WHERE quote LIKE :v"), {"v": f"%{SECRET_REVENUE}%"}
            ).scalar()
            == 0
        )
    for user_id in (READER, OTHER):
        scope = _scope(user_id)
        node = _node("organisation", "acct-0003")
        seen = [
            repo.search(scope, type="organisation", limit=50, include_claims=3),
            repo.edges(scope, edge_type="mentions", include_claims=3, limit=100),
            repo.neighbors(scope, node, depth=1, include_claims=3),
        ]
        assert "acct-" not in str(seen)
    labels = {row.get("display_name") or row.get("name") for row in _organisations(repo, READER)}
    assert "acct-0002" not in str(labels)


def test_the_reader_is_all_or_nothing_and_clear_of_the_anchor_cap(repo, stranger, monkeypatch):
    _seed(repo)
    monkeypatch.setattr(source_anchors, "MAX_READABLE_ANCHORS", 1)

    assert len(_organisations(repo, READER)) == 4
    assert len(_organisations(repo, ADMIN, is_admin=True)) == 4
    assert _organisations(repo, OTHER) == []
    assert source_anchors.read_kind("organisation", _user(READER)) is None
    assert source_anchors.read_kind("organisation", _user(OTHER)) == frozenset()

    def broken(*_args, **_kwargs):
        raise RuntimeError("registry down")

    monkeypatch.setattr("src.rbac.get_accessible_tables", broken)
    assert source_anchors.read_kind("organisation", _user(READER)) == frozenset()
    assert _organisations(repo, READER) == []


def test_a_policy_attached_after_the_rows_went_in_hides_them_at_once_and_the_sweep_removes_them(repo):
    _seed(repo)
    assert len(_organisations(repo, READER)) == 4

    _policy()
    assert _named(_organisations(repo, READER)) == []
    assert _named(_organisations(repo, ADMIN, is_admin=True)) == []
    assert "Corundum" not in str(_organisations(repo, READER))
    assert _anchors().anchor_hashes("organisation")

    report = _sweep()
    assert report["organisation"]["status"] == "list_refused"
    assert report["organisation"]["deleted"] == 4
    assert _anchors().anchor_hashes("organisation") == {}
    assert _org_edges(repo, READER) == set()
    assert _organisations(repo, READER) == []


def test_the_writer_refuses_while_a_policy_is_attached_or_the_table_is_internal(repo, monkeypatch):
    _on()
    _list()
    _policy()
    with pytest.raises(OrganisationListRefused):
        _anchors().ensure_source_anchor(kind="organisation", source_id="acct-0001", name="Acme Ltd", source_hash="h")

    _list(table="agnes_sessions_copy", source_type="internal")
    _on(table="agnes_sessions_copy")
    with pytest.raises(OrganisationListRefused):
        _anchors().ensure_source_anchor(kind="organisation", source_id="acct-0001", name="Acme Ltd", source_hash="h")
    assert _sweep()["organisation"]["status"] == "list_refused"


@pytest.mark.parametrize(
    "claim",
    [
        {"quote": f"Acme Ltd paid {SECRET_REVENUE}"},
        {"quote": "Acme Ltd", "attrs": {"revenue": SECRET_REVENUE}},
    ],
)
def test_an_organisation_anchor_takes_its_name_and_nothing_else(repo, claim):
    _seed(repo)
    anchor = _anchors().ensure_source_anchor(
        kind="organisation", source_id="acct-0001", name="Acme Ltd", source_hash="h"
    )
    with pytest.raises(OrganisationListRefused):
        repo.add_claim(
            fact_id=_node("organisation", "acct-0001"),
            corpus_file_id=anchor["corpus_file_id"],
            corpus_id=anchor["corpus_id"],
            file_sha256="h",
            **claim,
        )


def test_row_text_on_the_list_tables_own_anchor_is_refused(repo):
    _seed(repo)
    _sweep()
    anchor = _anchors().ensure_source_anchor(kind="table", source_id=LIST, name=LIST, source_hash="h")
    for quote in ("Acme Ltd", f"Acme Ltd paid {SECRET_REVENUE}"):
        with pytest.raises(RowTextOnTableAnchor):
            repo.add_claim(
                fact_id=_node("table", LIST),
                corpus_file_id=anchor["corpus_file_id"],
                corpus_id=anchor["corpus_id"],
                file_sha256="h",
                quote=quote,
            )
    with _engine().connect() as conn:
        quotes = conn.execute(sa.text("SELECT quote FROM claims WHERE corpus_id = 'anchor_table'")).scalars()
        assert set(quotes) <= {LIST}


def test_a_memory_reader_who_cannot_read_the_list_sees_no_name_from_it(repo, stranger):
    _seed(repo)

    scope = _scope(OTHER)
    node = _node("organisation", "acct-0004")
    found = repo.neighbors(scope, _node("memory", "mem_entity"), depth=1, include_claims=3)
    assert node in {row["id"] for row in found["nodes"]}
    assert "Osprey" not in str(found)
    assert repo.search(scope, q="Osprey", type="organisation")["subjects"] == []


def test_switched_off_the_sweep_skips_the_list_and_hides_what_it_wrote(repo):
    _seed(repo)
    _on(organisations=False)

    assert _named(_organisations(repo, READER)) == []
    assert source_anchors.read_kind("organisation", _user(READER)) == frozenset()
    assert _sweep()["organisation"]["status"] == "skipped"
    assert len(_anchors().anchor_hashes("organisation")) == 4
    assert _organisations(repo, READER) == []


def test_a_name_from_other_evidence_is_seen_or_proposed_for_a_reviewed_merge(repo):
    _seed(repo)
    corpus_id, file_id = _document_collection()
    anchor_tests._grant_collection(corpus_id, READER)
    nodes = {}
    for key in ("organisation:corundum-foods", "organisation:acme", "organisation:globex"):
        nodes[key] = repo.create_node(type="organisation", natural_key=key, corpus_id=corpus_id)
        repo.add_claim(
            fact_id=nodes[key], corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote=key
        )
    from src.record_route import organisation_review

    review = organisation_review(_user(ADMIN, is_admin=True))
    assert review["proposed_merges"] == [
        {"canonical_id": _node("organisation", "acct-0003"), "merged_id": nodes["organisation:corundum-foods"]}
    ]
    assert review["names_seen"] == [{"node_id": nodes["organisation:globex"], "names": ["organisation:globex"]}]
    assert {
        "node_id": nodes["organisation:acme"],
        "names": ["organisation:acme"],
        "row_ids": ["acct-0001", "acct-0002"],
    } in review["ambiguous"]


def test_saving_a_refused_list_table_is_rejected(repo):
    from fastapi import HTTPException

    from app.api.admin import _validate_organisation_list

    _list()
    _validate_organisation_list({"organisation_list_table": LIST})
    _policy()
    with pytest.raises(HTTPException) as policied:
        _validate_organisation_list({"organisation_list_table": LIST})
    assert policied.value.detail["error"] == "organisation_list_access_policy_attached"
    with pytest.raises(HTTPException) as internal:
        _validate_organisation_list({"organisation_list_table": "agnes_sessions"})
    assert internal.value.detail["error"] == "organisation_list_internal_table"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Corundum Foods, Inc. signed.", {"r3"}),
        ("We met Corundum Foods yesterday.", {"r3"}),
        ("Corundum Foods East signed.", set()),
        ("Big Corundum Foods merger.", set()),
        ("the corundum foods deal", set()),
        ("Osprey Fulfillment signed.", {"r4"}),
        ("A Corundum-foods report.", set()),
        ("Zeta renewed.", set()),
        ("Zeta, Inc. renewed.", {"r5"}),
        ("zeta inc renewed.", set()),
        ("We use TessaLoop for consent.", {"r6"}),
        ("Plan the TESSALOOP import.", set()),
        ("It works as well as before.", set()),
        ("Zeta a.s. renewed.", {"r5"}),
        ("Zeta, s.r.o. renewed.", {"r5"}),
        ("Zeta spol. s r.o. renewed.", {"r5"}),
        ("Zeta a b renewed.", set()),
        ("We met Kestrel Stavby yesterday.", {"r8"}),
        ("Kestrel Stavby a.s. signed.", {"r8"}),
        ("Marlin Logistika s.r.o. signed.", {"r9"}),
        ("Wren Servis signed.", {"r10"}),
        ("Pelican Doprava signed.", {"r11"}),
        ("Pelican Doprava spol. s.r.o. signed.", {"r11"}),
        ("Wren Servis spol. s.r.o. signed.", {"r10"}),
    ],
)
def test_a_text_mention_links_only_a_whole_name(text, expected):
    index = OrganisationIndex.from_rows(
        [
            ("r1", "Acme Ltd"),
            ("r2", "Acme Inc"),
            ("r3", "Corundum Foods"),
            ("r4", "Osprey Fulfillment Group"),
            ("r5", "Zeta"),
            ("r6", "TessaLoop"),
            ("r7", "heron.company"),
            ("r8", "Kestrel Stavby a.s."),
            ("r9", "Marlin Logistika s.r.o."),
            ("r10", "Wren Servis spol. s r.o."),
            ("r11", "Pelican Doprava spol. s.r.o."),
        ]
    )
    assert index.in_text(text)[0] == expected
    assert index.in_text("Acme Ltd renewed.") == (set(), {("acme",)})
    assert index.in_text("Acme renewed.") == (set(), set())


@pytest.mark.parametrize(
    ("name", "core"),
    [
        ("Kestrel Stavby a.s.", ("kestrel", "stavby")),
        ("Kestrel Stavby, A. S.", ("kestrel", "stavby")),
        ("Marlin Logistika s.r.o.", ("marlin", "logistika")),
        ("Marlin Logistika s. r. o", ("marlin", "logistika")),
        ("Wren Servis spol. s r.o.", ("wren", "servis")),
        ("Wren Servis spol. s.r.o.", ("wren", "servis")),
        ("Wren Servis spol.s.r.o.", ("wren", "servis")),
        ("Heron Partners S.A.", ("heron", "partners")),
        ("J.P. Heron", ("j", "p", "heron")),
    ],
)
def test_a_dotted_legal_form_is_dropped_like_any_other(name, core):
    assert core_of(name) == core


def test_two_rows_differing_only_in_a_dotted_legal_form_share_a_name():
    index = OrganisationIndex.from_rows([("r1", "Kestrel Stavby a.s."), ("r2", "Kestrel Stavby s.r.o.")])
    assert index.in_entities(["kestrel stavby"]) == (set(), {("kestrel", "stavby")})


def test_two_rows_with_the_identical_name_get_two_nodes_labelled_without_their_ids(repo):
    _on()
    _list([("acct-0101", "Northwind Traders", 1), ("acct-0102", "Northwind Traders", 2)])
    _grant_table(LIST, READER)
    _item("mem_northwind", statement="Northwind Traders asked for a discount.", title="Discount")
    _sweep()

    first, second = _node("organisation", "acct-0101"), _node("organisation", "acct-0102")
    assert first and second and first != second
    found = _organisations(repo, READER)
    assert len(found) == 2
    assert "acct-" not in str(found)
    assert _org_edges(repo, READER) == set()


def test_question_four_answers_across_sources_and_keeps_a_customer_apart_from_a_vendor_sharing_its_name(repo):
    from src.record_route import organisation_review
    from src.repositories import graph_merge_repo

    _on()
    _list(
        [
            ("acct-c1", "Acme Ltd", 91000),
            ("acct-v1", "Acme Inc", 4700),
            ("acct-c2", "Corundum Foods", 15300),
        ]
    )
    _grant_table(LIST, READER)
    _item("mem_both", statement="Acme Ltd raised its prices.", title="Prices")
    _item("mem_c2", statement="Corundum Foods renewed for two years.", title="Renewal")
    _sweep()
    corpus_id, file_id = _document_collection()
    anchor_tests._grant_collection(corpus_id, READER)
    documents = {}
    for key, quote in (
        ("organisation:acme-ltd", "Acme Ltd invoiced us for the kick-off workshop."),
        ("organisation:acme-inc", "Acme Inc shipped the replacement servers."),
        ("organisation:corundum-foods", "Corundum Foods named a new data lead."),
    ):
        documents[key] = repo.create_node(type="organisation", natural_key=key, corpus_id=corpus_id)
        repo.add_claim(
            fact_id=documents[key], corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote=quote
        )

    customer, vendor, other = (_node("organisation", r) for r in ("acct-c1", "acct-v1", "acct-c2"))
    review = organisation_review(_user(ADMIN, is_admin=True))
    assert review["proposed_merges"] == [{"canonical_id": other, "merged_id": documents["organisation:corundum-foods"]}]
    assert {tuple(e["row_ids"]) for e in review["ambiguous"]} == {("acct-c1", "acct-v1")}
    merges = graph_merge_repo()
    merges.merge_nodes(canonical_id=other, merged_id=documents["organisation:corundum-foods"], merged_by=ADMIN)
    merges.merge_nodes(canonical_id=customer, merged_id=documents["organisation:acme-ltd"], merged_by=ADMIN)
    merges.merge_nodes(canonical_id=vendor, merged_id=documents["organisation:acme-inc"], merged_by=ADMIN)
    _sweep()

    scope = _scope(READER)

    def known(node: str) -> tuple[set[str], set[str]]:
        quotes = {c["quote"] for c in repo.claims(scope, node)["claims"]}
        sources = {row["id"] for row in repo.neighbors(scope, node, depth=1)["nodes"]} - {node}
        return quotes, sources

    other_quotes, other_sources = known(other)
    assert other_quotes == {"Corundum Foods", "Corundum Foods named a new data lead."}
    assert other_sources == {_node("memory", "mem_c2")}
    customer_quotes, customer_sources = known(customer)
    assert customer_quotes == {"Acme Ltd", "Acme Ltd invoiced us for the kick-off workshop."}
    assert customer_sources == set()
    vendor_quotes, _ = known(vendor)
    assert vendor_quotes == {"Acme Inc", "Acme Inc shipped the replacement servers."}
    assert not customer_quotes & vendor_quotes
    cited = [c.get("source_record") for c in repo.claims(scope, customer)["claims"] if c.get("source_record")]
    assert cited == [{"kind": "organisation", "id": LIST, "url": f"/catalog/t/{LIST}", "label": "record"}]
    assert [
        e["mentioned_by"] for e in organisation_review(_user(ADMIN, is_admin=True))["ambiguous"] if e.get("name")
    ] == [["memory:mem_both"]]


def test_a_mention_swept_before_its_row_has_a_record_creates_no_node_and_links_on_the_next_sweep(repo, stranger):
    _on()
    _list()
    _item("mem_corundum", statement="Corundum Foods signed the pilot.", title="Pilot")
    _sweep(kinds=("memory",))

    assert _node("organisation", "acct-0003") is None
    _sweep()
    assert (_node("memory", "mem_corundum"), _node("organisation", "acct-0003")) in _org_edges(repo, OTHER)


def test_a_bare_node_never_shows_its_row_id_as_a_name(repo):
    _seed(repo)
    corpus_id, file_id = _document_collection()
    anchor_tests._grant_collection(corpus_id, READER)
    named = repo.create_node(type="organisation", natural_key="organisation:globex", corpus_id=corpus_id)
    bare = repo.create_node(type="organisation", natural_key="organisation:id:acct-0009")
    edge = repo.create_edge(src=named, type="mentions", dst=bare)
    for claim in ({"fact_id": named}, {"edge_id": edge}):
        repo.add_claim(**claim, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="Globex")

    summary = repo.file_graph_summary(_scope(READER), file_id, corpus_id=corpus_id)
    assert bare in str(summary)
    assert "acct-0009" not in str(summary)


def test_only_a_policy_or_an_internal_table_passes_the_delete_guard(repo, monkeypatch):
    from src.repositories import table_registry_repo

    _on()
    _list([(f"acct-{n:04d}", f"Partner Number {n}", n) for n in range(10)])
    _sweep()

    def broken(_config):
        raise RuntimeError("warehouse down")

    with monkeypatch.context() as patched:
        patched.setattr("src.record_route.list_rows", broken)
        assert _sweep()["organisation"]["status"] == "error"
    assert len(_anchors().anchor_hashes("organisation")) == 10

    _on(table="no_such_table")
    assert _sweep()["organisation"]["status"] == "stopped_large_delete"
    _on()
    table_registry_repo().unregister(LIST)
    assert _sweep()["organisation"]["status"] == "stopped_large_delete"
    assert len(_anchors().anchor_hashes("organisation")) == 10
    _list([(f"acct-{n:04d}", f"Partner Number {n}", n) for n in range(10)])
    _policy()
    assert _sweep()["organisation"]["status"] == "list_refused"
    assert _anchors().anchor_hashes("organisation") == {}


def test_switched_off_records_keep_admins_on_the_slow_path_until_removed(repo):
    from src.record_route import RecordSwitchOn, remove_records

    _seed(repo)
    assert _scope(ADMIN, is_admin=True).anchors.reads.every_kind_all is False
    with pytest.raises(RecordSwitchOn):
        remove_records("organisation")
    assert len(_anchors().anchor_hashes("organisation")) == 4

    _on(organisations=False)
    assert _named(_organisations(repo, READER)) == []
    assert _scope(ADMIN, is_admin=True).anchors.reads.every_kind_all is False
    assert remove_records("organisation")["anchors_removed"] == 4
    with _engine().connect() as conn:
        assert (
            conn.execute(sa.text("SELECT count(*) FROM claims WHERE corpus_id = 'anchor_organisation'")).scalar() == 0
        )
    assert remove_records("organisation")["anchors_removed"] == 0

    _on()
    assert _sweep()["organisation"]["created"] == 4
    assert len(_organisations(repo, READER)) == 4


def test_switching_the_list_table_repoints_citations_and_keeps_the_nodes(repo):
    _seed(repo)
    node = _node("organisation", "acct-0003")
    second = _list(table="crm_second")
    _grant_table(second, READER)
    _on(table=second)

    assert _sweep()["organisation"]["updated"] == 4
    assert _node("organisation", "acct-0003") == node
    cited = [c["source_record"] for c in repo.claims(_scope(READER), node)["claims"] if c.get("source_record")]
    assert [c["id"] for c in cited] == [second]


def _document_organisations(repo, *names: str) -> tuple[str, dict[str, str]]:
    corpus_id, file_id = _document_collection()
    nodes = {}
    for name in names:
        nodes[name] = repo.create_node(type="organisation", natural_key=f"organisation:{name}", corpus_id=corpus_id)
        repo.add_claim(
            fact_id=nodes[name], corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote=name
        )
    return corpus_id, nodes


def test_the_review_refuses_a_caller_without_the_list_including_a_narrowed_admin(repo, stranger):
    from src.organisation_list import CallerCannotReadOrganisationList
    from src.record_route import organisation_review

    _seed(repo)
    with pytest.raises(CallerCannotReadOrganisationList):
        organisation_review(_user(OTHER))
    admin = _user(ADMIN, is_admin=True)
    assert organisation_review(admin)["rows"] == 4
    with pytest.raises(CallerCannotReadOrganisationList):
        organisation_review({**admin, "credential_surface": "stack"})


def test_the_review_shows_only_names_and_sources_the_caller_may_read(repo, stranger):
    from src.record_route import organisation_review
    from tests.db_pg.test_record_skills_memory_pg import _group_with

    _seed(repo)
    _item("mem_group", scope=f"group:{_group_with(OTHER)}", statement="Acme Ltd asked for terms.", title="Terms")
    corpus_id, _nodes = _document_organisations(repo, "globex", "corundum-foods")

    reader = organisation_review(_user(READER))
    assert reader["names_seen"] == [] and reader["proposed_merges"] == []
    assert [e["mentioned_by"] for e in reader["ambiguous"]] == [["memory:mem_acme"]]
    assert "globex" not in str(reader)

    anchor_tests._grant_collection(corpus_id, READER)
    granted = organisation_review(_user(READER))
    assert [e["names"] for e in granted["names_seen"]] == [["organisation:globex"]]
    assert len(granted["proposed_merges"]) == 1


def test_a_full_page_of_merges_does_not_hide_a_name_seen(repo):
    from src.record_route import organisation_review

    _on()
    _list([(f"acct-{n}", f"Partner Number {n}", n) for n in range(4)])
    _sweep()
    corpus_id, _nodes = _document_organisations(repo, *[f"partner-number-{n}" for n in range(4)], "globex")
    anchor_tests._grant_collection(corpus_id, READER)

    review = organisation_review(_user(ADMIN, is_admin=True), limit=2)
    assert len(review["proposed_merges"]) == 2
    assert [e["names"] for e in review["names_seen"]] == [["organisation:globex"]]
    assert review["truncated"] is True


def test_the_review_lists_a_readable_skill_not_swept_yet_and_only_for_its_readers(repo, stranger):
    from src.record_route import organisation_review
    from tests.db_pg.test_record_skills_memory_pg import _grant_plugin, _plugin

    _seed(repo)
    source = _plugin(body="Acme Ltd asked for new terms.")
    _grant_plugin(READER)
    _grant_table(LIST, OTHER)

    def mentioned(user_id: str) -> list[str]:
        return [s for e in organisation_review(_user(user_id))["ambiguous"] for s in e["mentioned_by"]]

    assert f"skill:{source}" in mentioned(READER)
    assert f"skill:{source}" not in mentioned(OTHER)


def test_a_cut_list_of_mentions_is_reported(repo):
    from src.record_route import organisation_review

    _seed(repo)
    _item("mem_second", statement="Acme Ltd also asked for terms.", title="Terms")

    review = organisation_review(_user(READER), limit=1)
    assert [len(e["mentioned_by"]) for e in review["ambiguous"]] == [1]
    assert review["truncated"] is True


def test_a_list_row_is_never_merged_away_and_a_document_node_still_merges_into_it(repo):
    from src.repositories import graph_merge_repo
    from src.repositories.graph_merge_pg import MergeRefused

    _seed(repo)
    corundum, acme = _node("organisation", "acct-0003"), _node("organisation", "acct-0001")
    _corpus_id, documents = _document_organisations(repo, "corundum-foods")
    document = documents["corundum-foods"]
    merges = graph_merge_repo()

    for canonical, merged in ((acme, corundum), (document, corundum)):
        with pytest.raises(MergeRefused) as refused:
            merges.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by=ADMIN)
        assert refused.value.reason == "listed_organisation"
        assert "acct-" not in refused.value.message
    assert _node("organisation", "acct-0003") == corundum

    merges.merge_nodes(canonical_id=corundum, merged_id=document, merged_by=ADMIN)
    assert _node("organisation", "acct-0003") == corundum


def test_remove_says_when_another_sweep_held_the_lock(repo):
    from src.record_route import remove_records
    from src.repositories.graph_pg import _SWEEP_LOCK_ID

    _seed(repo)
    _on(organisations=False)
    with _engine().connect() as holder:
        holder.execute(sa.text("SELECT pg_advisory_lock(:key)"), {"key": _SWEEP_LOCK_ID})
        holder.commit()
        report = remove_records("organisation")
        holder.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _SWEEP_LOCK_ID})
        holder.commit()

    assert report["anchors_removed"] == 4
    assert report["orphan_sweep_skipped"] is True
    assert report["orphans_deleted"] == 0
