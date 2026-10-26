"""``GraphPgRepository.file_graph_summary`` — what the graph learned from
ONE file, for the Library file detail page (TEAG-237).

PG-only (A3). Seeding reuses ``test_graph_audience.py``'s helpers, which
already cover plain and audience-tiered collections. Every visibility
assertion goes through a non-admin caller; admin cases are separate
siblings, never the only proof (``CONTRIBUTING.md`` → "Testing
conventions").
"""

from __future__ import annotations
from src.sharepoint_access.scope import read_scope_for_user as _scope

import datetime as dt

from tests.db_pg.test_graph_audience import (  # noqa: F401 — pg_env/repo are fixtures
    CORPUS_TIERED,
    _add_member,
    _admin_user,
    _dict_user,
    _grant_collection,
    _make_group,
    _seed_collection,
    _seed_corpus_file,
    _seed_matrix,
    _seed_uploader,
    pg_env,
    repo,
)

CORPUS_A = "col_a"
CORPUS_B = "col_b"


def _user(user_id: str) -> dict:
    from src.repositories import users_repo

    users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    return _dict_user(user_id)


def _reader_of(user_id: str, *collection_ids: str) -> dict:
    caller = _user(user_id)
    gid = _make_group(f"readers-{user_id}")
    _add_member(user_id, gid)
    for cid in collection_ids:
        _grant_collection(group_id=gid, collection_id=cid)
    return caller


def _seed_two_files(repo):
    """``col_a`` holds ``cf_a1`` (the probed file) and ``cf_a2``; ``col_b``
    holds ``cf_b1``. ``cf_a1`` names a client and an engagement and links
    them; ``cf_a2`` and ``cf_b1`` disagree with it about the engagement's
    status; ``cf_a2`` also names a person ``cf_a1`` never mentions."""
    _seed_uploader("uploader1")
    _seed_collection(collection_id=CORPUS_A, created_by="uploader1")
    _seed_collection(collection_id=CORPUS_B, created_by="uploader1")
    for cid, fid in ((CORPUS_A, "cf_a1"), (CORPUS_A, "cf_a2"), (CORPUS_B, "cf_b1")):
        _seed_corpus_file(corpus_id=cid, file_id=fid)

    client = repo.create_node(type="client")
    repo.add_alias(fact_id=client, type="client", natural_key="client:northwind", corpus_id=CORPUS_A)
    repo.add_claim(
        fact_id=client,
        corpus_file_id="cf_a1",
        corpus_id=CORPUS_A,
        file_sha256="sha1",
        quote="Northwind is the client.",
        attrs={"industry": "logistics"},
    )
    engagement = repo.create_node(type="engagement")
    repo.add_alias(fact_id=engagement, type="engagement", natural_key="engagement:project-atlas", corpus_id=CORPUS_A)
    repo.add_claim(
        fact_id=engagement,
        corpus_file_id="cf_a1",
        corpus_id=CORPUS_A,
        file_sha256="sha1",
        quote="Project Atlas is active.",
        attrs={"status": "active"},
        document_date=dt.date(2026, 2, 6),
    )
    repo.add_claim(
        fact_id=engagement,
        corpus_file_id="cf_a2",
        corpus_id=CORPUS_A,
        file_sha256="sha1",
        quote="Project Atlas closed in May.",
        attrs={"status": "closed"},
    )
    repo.add_claim(
        fact_id=engagement,
        corpus_file_id="cf_b1",
        corpus_id=CORPUS_B,
        file_sha256="sha1",
        quote="Atlas is on hold.",
        attrs={"status": "on hold"},
    )
    edge = repo.create_edge(src=engagement, type="client_of", dst=client)
    repo.add_claim(
        edge_id=edge, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="Atlas, for Northwind."
    )
    person = repo.create_node(type="person")
    repo.add_alias(fact_id=person, type="person", natural_key="person:ada-lovelace", corpus_id=CORPUS_A)
    repo.add_claim(
        fact_id=person, corpus_file_id="cf_a2", corpus_id=CORPUS_A, file_sha256="sha1", quote="Ada leads it."
    )
    return client, engagement, edge, person


def _attrs(node: dict) -> dict:
    return {a["key"]: (a["value"], a["differs_elsewhere"]) for a in node["attrs"]}


def test_collection_reader_sees_only_what_this_file_states(pg_env, repo):
    client, engagement, edge, person = _seed_two_files(repo)
    caller = _reader_of("carla", CORPUS_A)

    s = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A)

    assert s["total_nodes"] == 2 and s["total_edges"] == 1
    assert s["type_counts"] == {"client": 1, "engagement": 1}
    by_id = {n["id"]: n for n in s["nodes"]}
    assert set(by_id) == {client, engagement}  # the person only cf_a2 names is not here
    assert by_id[engagement]["display_name"] == "engagement:project-atlas"
    # This file's value, never cf_a2's; cf_a2 is readable and disagrees.
    assert _attrs(by_id[engagement]) == {"status": ("active", True)}
    assert _attrs(by_id[client]) == {"industry": ("logistics", False)}
    assert [q["quote"] for q in by_id[engagement]["quotes"]] == ["Project Atlas is active."]
    assert by_id[engagement]["quotes"][0]["document_date"] == "2026-02-06"

    (e,) = s["edges"]
    assert e["id"] == edge and e["type"] == "client_of"
    assert e["src"]["display_name"] == "engagement:project-atlas"
    assert e["dst"]["display_name"] == "client:northwind"
    assert [q["quote"] for q in e["quotes"]] == ["Atlas, for Northwind."]
    assert s["limit_applied"] is False


def test_differs_elsewhere_ignores_documents_the_caller_cannot_read(pg_env, repo):
    """cf_b1 disagrees too, but lives in a collection this caller cannot
    read — it must not light the marker. Probed on a file whose ONLY
    disagreeing sibling is unreadable."""
    _, engagement, _, _ = _seed_two_files(repo)
    caller = _reader_of("dora", CORPUS_B)

    s = repo.file_graph_summary(_scope(caller), "cf_b1", corpus_id=CORPUS_B)
    (node,) = s["nodes"]
    assert node["id"] == engagement
    # cf_a1 ("active") and cf_a2 ("closed") are in col_a, which dora cannot read.
    assert _attrs(node) == {"status": ("on hold", False)}


def test_no_access_sees_nothing(pg_env, repo):
    _seed_two_files(repo)
    caller = _reader_of("dave", "col_never_granted")

    s = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A)
    assert s["nodes"] == [] and s["edges"] == [] and s["total_nodes"] == 0 and s["type_counts"] == {}


def test_file_grant_viewer_sees_this_file_and_nothing_else_in_its_collection(pg_env, repo):
    """Decision A: someone who reaches the file only through a per-file
    share sees what THIS file says. The widening must not reach cf_a2 —
    neither its nodes nor its disagreement."""
    client, engagement, _, _ = _seed_two_files(repo)
    caller = _reader_of("finn", "col_never_granted")

    # Control: without the grant signal the same caller sees nothing, so the
    # assertions below prove the widening, not a leak.
    assert repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A)["nodes"] == []

    s = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A, via_file_grant=True)
    by_id = {n["id"]: n for n in s["nodes"]}
    assert set(by_id) == {client, engagement}
    assert _attrs(by_id[engagement]) == {"status": ("active", False)}
    # Its only alias is necessarily the name this file used for it, so it is
    # shown although alias provenance is collection-level (see below).
    assert by_id[engagement]["display_name"] == "engagement:project-atlas"
    assert len(s["edges"]) == 1

    # The same flag on a sibling file changes nothing for cf_a1's summary
    # being scoped: cf_a2's own read names only its own nodes.
    s2 = repo.file_graph_summary(_scope(caller), "cf_a2", corpus_id=CORPUS_A, via_file_grant=True)
    assert {n["type"] for n in s2["nodes"]} == {"engagement", "person"}


def test_wrong_correction_hides_the_node_and_its_edges(pg_env, repo):
    client, engagement, _, _ = _seed_two_files(repo)
    repo.upsert_correction(
        subject_kind="fact",
        subject_id=client,
        natural_keys={"aliases": []},
        verdict="wrong",
        reason="not a client",
        decided_by="admin1",
    )
    caller = _reader_of("gale", CORPUS_A)

    s = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A)
    assert [n["id"] for n in s["nodes"]] == [engagement]
    assert s["edges"] == []  # its only edge points at the withheld node


def test_revealed_node_keeps_attributes_but_blanks_quotes(pg_env, repo):
    _, engagement, _, _ = _seed_two_files(repo)
    repo.upsert_correction(
        subject_kind="fact",
        subject_id=engagement,
        natural_keys={"aliases": []},
        verdict="revealed",
        reason="announced",
        decided_by="admin1",
    )
    caller = _reader_of("hana", CORPUS_A)

    s = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A)
    node = next(n for n in s["nodes"] if n["id"] == engagement)
    assert node["revealed"] is True
    assert node["quotes"] == []
    assert _attrs(node)["status"][0] == "active"


def test_audience_variants_collapse_to_the_callers_best(pg_env, repo):
    full_gid, reader_gid, _, _, fact_mixed = _seed_matrix(pg_env, repo)

    top = _user("ivy")
    _add_member("ivy", reader_gid)
    _add_member("ivy", full_gid)
    s = repo.file_graph_summary(_scope(top), "cf_mixed", corpus_id=CORPUS_TIERED)
    (node,) = s["nodes"]
    assert node["id"] == fact_mixed
    assert _attrs(node) == {"budget": ("$20k", False)}
    assert [q["quote"] for q in node["quotes"]] == ["The contract value is $20k."]

    reader = _user("jon")
    _add_member("jon", reader_gid)
    s = repo.file_graph_summary(_scope(reader), "cf_mixed", corpus_id=CORPUS_TIERED)
    # Holds no class on the tiered scope: neither tagged variant is readable.
    assert s["nodes"] == []


def test_admin_sees_every_variant(pg_env, repo):
    _, _, _, _, fact_mixed = _seed_matrix(pg_env, repo)
    admin = _admin_user(pg_env)

    s = repo.file_graph_summary(_scope(admin), "cf_mixed", corpus_id=CORPUS_TIERED)
    (node,) = s["nodes"]
    assert {a["value"] for a in node["attrs"]} == {"$20k", "<redacted>"}
    assert node["claim_count"] == 2


def test_limits_cap_the_list_and_say_so(pg_env, repo):
    _seed_uploader("uploader1")
    _seed_collection(collection_id=CORPUS_A, created_by="uploader1")
    _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_a1")
    for i in range(4):
        nid = repo.create_node(type="person")
        repo.add_claim(fact_id=nid, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote=f"P{i}.")
    caller = _reader_of("kim", CORPUS_A)

    s = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A, node_limit=3)
    assert s["total_nodes"] == 4
    assert len(s["nodes"]) == 3
    assert s["type_counts"] == {"person": 4}
    assert s["limit_applied"] is True


def test_all_evidence_mode_hides_a_node_with_evidence_the_caller_cannot_read(pg_env, repo, monkeypatch):
    """Under `all_evidence` a node is visible only when EVERY claim on it is
    readable. The engagement has a claim in col_b, which this col_a reader
    cannot read, so this file's card must drop it (and the edge naming it)
    even though this file's own claim is readable — the file view reuses the
    graph's gate rather than relaxing it."""
    monkeypatch.setenv("AGNES_GRAPH_VISIBILITY_MODE", "all_evidence")
    client, engagement, _, _ = _seed_two_files(repo)
    caller = _reader_of("lena", CORPUS_A)

    s = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A)
    assert [n["id"] for n in s["nodes"]] == [client]
    assert s["edges"] == []


def test_file_grant_viewer_gets_a_sole_alias_but_not_one_of_several(pg_env, repo):
    """Alias provenance is per collection, not per file. `cf_a1` links the
    client to two partners. The first has ONE alias, which is therefore the
    name `cf_a1` itself used for it: the file-share viewer sees it. The
    second is a merged node with TWO aliases; which one `cf_a1` used is not
    recorded, and the other may exist only because `cf_a2` minted it — so
    the file-share viewer gets the opaque id. A collection reader, who may
    open `cf_a2`, sees a name for both."""
    client, _, _, _ = _seed_two_files(repo)
    sole = repo.create_node(type="client")
    repo.add_alias(fact_id=sole, type="client", natural_key="client:fabrikam", corpus_id=CORPUS_A)
    merged = repo.create_node(type="client")
    repo.add_alias(fact_id=merged, type="client", natural_key="client:contoso", corpus_id=CORPUS_A)
    repo.add_alias(fact_id=merged, type="client", natural_key="client:contoso-holdings", corpus_id=CORPUS_A)
    repo.add_claim(
        fact_id=merged, corpus_file_id="cf_a2", corpus_id=CORPUS_A, file_sha256="sha1", quote="Contoso Holdings."
    )
    links = {}
    for dst, rel in ((sole, "partner_of"), (merged, "supplier_of")):
        links[dst] = repo.create_edge(src=client, type=rel, dst=dst)
        repo.add_claim(
            edge_id=links[dst], corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote=f"{rel}."
        )

    sharer = _reader_of("nia", "col_never_granted")
    s = repo.file_graph_summary(_scope(sharer), "cf_a1", corpus_id=CORPUS_A, via_file_grant=True)
    dst_name = {e["dst"]["id"]: e["dst"]["display_name"] for e in s["edges"]}
    assert dst_name[sole] == "client:fabrikam"
    assert dst_name[merged] == merged  # opaque id: never either merged alias
    assert "contoso" not in repr(s).lower()

    reader = _reader_of("omar", CORPUS_A)
    s = repo.file_graph_summary(_scope(reader), "cf_a1", corpus_id=CORPUS_A)
    dst_name = {e["dst"]["id"]: e["dst"]["display_name"] for e in s["edges"]}
    assert dst_name[sole] == "client:fabrikam"
    assert dst_name[merged] == "client:contoso"


def test_elsewhere_names_the_disagreeing_document(pg_env, repo):
    _seed_two_files(repo)
    caller = _reader_of("pia", CORPUS_A)

    s = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A)
    node = next(n for n in s["nodes"] if n["type"] == "engagement")
    (status,) = node["attrs"]
    (other,) = status["elsewhere"]  # cf_b1 ("on hold") is in col_b, unreadable
    assert other["value"] == "closed"
    assert [d["file_id"] for d in other["documents"]] == ["cf_a2"]
    assert other["documents"][0]["collection_slug"] == CORPUS_A


def test_an_edge_heavy_file_does_not_crowd_out_its_nodes(pg_env, repo, monkeypatch):
    """Nodes and edges are capped separately: with one shared cap, edge
    claims (which sort first) filled it and the file's nodes vanished."""
    import src.repositories.graph_pg as graph_pg

    monkeypatch.setattr(graph_pg, "_CLAIMS_FETCH_CAP", 3)
    _seed_uploader("uploader1")
    _seed_collection(collection_id=CORPUS_A, created_by="uploader1")
    _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_a1")
    a = repo.create_node(type="client")
    b = repo.create_node(type="client")
    repo.add_claim(fact_id=a, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="A.")
    for i in range(4):
        e = repo.create_edge(src=a, type=f"rel_{i}", dst=b)
        repo.add_claim(edge_id=e, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote=f"E{i}.")
    caller = _reader_of("quin", CORPUS_A)

    s = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A)
    assert [n["id"] for n in s["nodes"]] == [a]
    assert s["limit_applied"] is True


def test_the_quotes_shown_are_the_newest(pg_env, repo):
    _seed_uploader("uploader1")
    _seed_collection(collection_id=CORPUS_A, created_by="uploader1")
    _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_a1")
    nid = repo.create_node(type="client")
    for month in (1, 4, 2, 3):
        repo.add_claim(
            fact_id=nid,
            corpus_file_id="cf_a1",
            corpus_id=CORPUS_A,
            file_sha256="sha1",
            quote=f"Month {month}.",
            document_date=dt.date(2026, month, 1),
        )
    caller = _reader_of("rita", CORPUS_A)

    (node,) = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A, quotes_per_subject=2)["nodes"]
    assert [q["quote"] for q in node["quotes"]] == ["Month 4.", "Month 3."]


def test_the_quotes_kept_cover_every_attribute_the_row_shows(pg_env, repo):
    """Three quotes per row, but four claims: the three newest restate the
    name, the oldest alone gives the region. The region must keep its quote."""
    _seed_uploader("uploader1")
    _seed_collection(collection_id=CORPUS_A, created_by="uploader1")
    _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_a1")
    nid = repo.create_node(type="client")
    repo.add_claim(
        fact_id=nid,
        corpus_file_id="cf_a1",
        corpus_id=CORPUS_A,
        file_sha256="sha1",
        quote="Region is EMEA.",
        attrs={"region": "EMEA"},
        document_date=dt.date(2026, 1, 1),
    )
    for month in (2, 3, 4):
        repo.add_claim(
            fact_id=nid,
            corpus_file_id="cf_a1",
            corpus_id=CORPUS_A,
            file_sha256="sha1",
            quote=f"Northwind, month {month}.",
            attrs={"name": "Northwind"},
            document_date=dt.date(2026, month, 1),
        )
    caller = _reader_of("sven", CORPUS_A)

    (node,) = repo.file_graph_summary(_scope(caller), "cf_a1", corpus_id=CORPUS_A, quotes_per_subject=3)["nodes"]
    quotes = [q["quote"] for q in node["quotes"]]
    assert "Region is EMEA." in quotes
    assert quotes[0] == "Northwind, month 4."  # still newest first
    assert len(quotes) == 3
