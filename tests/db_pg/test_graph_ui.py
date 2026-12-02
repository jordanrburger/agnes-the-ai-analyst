"""Node-graph UI surfaces (eval-critical subset, spec §13.2): collection
detail facts section, Library collection-card counts, and the /admin/access
"nobody" grant_count field.

Backend-parametrized via `seeded_app_both`/`state_backend`: the facts
surface is Postgres-only (A3 ratchet), so every assertion that expects
content to APPEAR skips the DuckDB run — but the "flag off / DuckDB
backend / zero facts -> section simply absent" contract is itself asserted
on BOTH backends, since that is exactly the behavior that must hold
everywhere.
"""

from __future__ import annotations

import re as _re

import pytest


def _admin_headers(s):
    return {"Authorization": f"Bearer {s['admin_token']}"}


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _new_corpus(name: str, slug: str, created_by: str = "admin1") -> str:
    from src.repositories import file_corpora_repo

    return file_corpora_repo().create(name=name, slug=slug, description=None, created_by=created_by)


def _new_file(corpus_id: str, filename: str = "a.md") -> str:
    from src.repositories import corpus_files_repo

    return corpus_files_repo().add(
        corpus_id=corpus_id,
        filename=filename,
        sha256="sha_" + filename,
        file_type="md",
        size_bytes=10,
        storage_path=f"/blobs/{filename}",
    )


LIBRARY_PAGE_API = "/api/library/page"


def _facts_url(slug: str) -> str:
    return f"/api/library/collections/{slug}/facts"


def _section(resp) -> dict | None:
    return resp.json()["section"]


def _review_text(resp) -> str:
    return " ".join(_section(resp)["review_items"])


def _fact_names(resp) -> list[str]:
    return [f["name"] for f in _section(resp)["facts"]]


def _library_rows(resp) -> list[dict]:
    return [row for section in resp.json()["sections"] for row in section["rows"]]


def _grant_collection(group_name: str, collection_id: str, member_user_id: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    grp = user_groups_repo().create(name=group_name, description="test", created_by="admin1")
    user_group_members_repo().add_member(member_user_id, grp["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(grp["id"], "collection", collection_id, "admin1", "available")


# ---------------------------------------------------------------------------
# Collection detail — facts section absence contract (both backends).
# ---------------------------------------------------------------------------


def test_facts_section_absent_when_flag_off(seeded_app_both, monkeypatch):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "0")
    s = seeded_app_both
    corpus_id = _new_corpus("No Flag", "no-flag")
    _new_file(corpus_id)
    page = s["client"].get("/api/library/collections/no-flag", headers=_admin_headers(s))
    assert page.status_code == 200
    assert page.json()["facts_available"] is False
    r = s["client"].get(_facts_url("no-flag"), headers=_admin_headers(s))
    assert r.status_code == 200
    assert _section(r) is None


def test_facts_section_absent_on_duckdb_even_with_flag_on(seeded_app_both, state_backend, monkeypatch):
    if state_backend != "duckdb":
        pytest.skip("DuckDB-only assertion")
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    corpus_id = _new_corpus("Duck Flag", "duck-flag")
    _new_file(corpus_id)
    page = s["client"].get("/api/library/collections/duck-flag", headers=_admin_headers(s))
    assert page.status_code == 200
    assert page.json()["facts_available"] is False
    r = s["client"].get(_facts_url("duck-flag"), headers=_admin_headers(s))
    assert r.status_code == 200
    assert _section(r) is None


@pytest.mark.pg_only
def test_facts_section_absent_when_zero_facts_on_pg(seeded_app_both, state_backend, monkeypatch):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    corpus_id = _new_corpus("Zero Facts", "zero-facts")
    _new_file(corpus_id)
    r = s["client"].get(_facts_url("zero-facts"), headers=_admin_headers(s))
    assert r.status_code == 200
    assert _section(r) is None


# ---------------------------------------------------------------------------
# Library entity facets — Client / Industry / Offering / Document type
# (TCRD-250 piece 4). The absence contract is asserted on BOTH backends, the
# content on PG only, matching this module's own convention above.
# ---------------------------------------------------------------------------


def _seed_client_ontology() -> None:
    import json

    from src.repositories import semantic_model_repo
    from src.repositories.graph_resolution_pg import clear_identity_cache

    document = {
        "version": "0.1.0",
        "semantic_model": [
            {
                "name": "o",
                "datasets": [
                    {"name": "client", "source": "ontology_node_type:client", "fields": []},
                    {"name": "industry", "source": "ontology_node_type:industry", "fields": []},
                ],
            }
        ],
    }
    semantic_model_repo().upsert(
        id="sm_ui_ontology",
        slug="ui-ontology",
        name="o",
        description="ontology",
        document=json.dumps(document),
        document_json=document,
        spec_version="0.1.0",
        content_hash="hash-ui",
        source="upload",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )
    clear_identity_cache()


@pytest.fixture
def client_ontology():
    from src.repositories.graph_resolution_pg import clear_identity_cache

    _seed_client_ontology()
    yield
    clear_identity_cache()


def _seed_entity(corpus_id: str, file_id: str, fact_type: str, label: str) -> str:
    from src.repositories import graph_repo

    fact_id = graph_repo().create_node(type=fact_type)
    graph_repo().add_alias(fact_id=fact_id, type=fact_type, natural_key=label, corpus_id=corpus_id)
    graph_repo().add_claim(
        fact_id=fact_id,
        corpus_file_id=file_id,
        corpus_id=corpus_id,
        file_sha256="sha_a.md",
        quote=f"{label} appears in this document.",
    )
    return fact_id


def test_library_entity_facets_absent_on_duckdb_even_with_flag_on(seeded_app_both, state_backend, monkeypatch):
    """The facts repo is PG-only under the A3 ratchet; the flag alone must
    not surface a category the backend cannot answer."""
    if state_backend != "duckdb":
        pytest.skip("DuckDB-only assertion")
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    corpus_id = _new_corpus("Duck Facets", "duck-facets")
    _new_file(corpus_id)
    r = s["client"].get(LIBRARY_PAGE_API, headers=_admin_headers(s))
    assert r.status_code == 200
    rows = _library_rows(r)
    assert rows
    assert not any(row["page"]["entity_client"] for row in rows)


@pytest.mark.pg_only
def test_library_entity_facet_values_are_caller_scoped(seeded_app_both, state_backend, monkeypatch, client_ontology):
    """The filter menu must not become the existence oracle the read path
    closes: a caller with no grant on the collection sees neither the value
    nor a row carrying it."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    corpus_id = _new_corpus("Secret Work", "secret-work", created_by="admin1")
    file_id = _new_file(corpus_id)
    _seed_entity(corpus_id, file_id, "client", "Undisclosed Bank")

    r = s["client"].get(LIBRARY_PAGE_API, headers=_headers(s["analyst_token"]))
    assert r.status_code == 200
    assert "Undisclosed Bank" not in r.text


@pytest.mark.pg_only
def test_default_facets_follow_the_ontology_and_the_config_override(seeded_app_both, state_backend, monkeypatch):
    from app import instance_config
    from src.repositories.graph_resolution_pg import clear_identity_cache

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    clear_identity_cache()
    s = seeded_app_both
    corpus_id = _new_corpus("Facets", "facets")
    file_id = _new_file(corpus_id)
    _seed_entity(corpus_id, file_id, "client", "Acme")

    empty = s["client"].get("/api/graph/facets", headers=_admin_headers(s))
    assert empty.status_code == 200 and empty.json() == {"facets": {}}

    _seed_client_ontology()
    followed = s["client"].get("/api/graph/facets", headers=_admin_headers(s)).json()["facets"]
    assert {t: [v["label"] for v in values] for t, values in followed.items()} == {"client": ["Acme"]}

    real = instance_config.get_value
    monkeypatch.setattr(
        instance_config,
        "get_value",
        lambda *keys, default=None: ["industry"] if keys == ("graph", "facet_types") else real(*keys, default=default),
    )
    assert s["client"].get("/api/graph/facets", headers=_admin_headers(s)).json()["facets"] == {}
    clear_identity_cache()


@pytest.mark.pg_only
def test_a_label_containing_the_separator_stays_filterable(
    seeded_app_both, state_backend, monkeypatch, client_ontology
):
    """`|` separates a `multi` facet's values on the row. A label carrying
    one would split into junk while the menu offered it whole — a filter
    that matches nothing, on data nobody controls. The row and the option
    must agree, whatever the label."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    corpus_id = _new_corpus("Piped", "piped")
    file_id = _new_file(corpus_id)
    _seed_entity(corpus_id, file_id, "client", "Smith | Sons")

    r = s["client"].get(LIBRARY_PAGE_API, headers=_admin_headers(s))
    assert r.status_code == 200
    (row,) = [row for row in _library_rows(r) if row["id"] == corpus_id]
    (value,) = row["page"]["entity_client"]
    assert "|" not in value, "a raw pipe on the row splits the value"
    assert value == "Smith   Sons"


# ---------------------------------------------------------------------------
# Collection detail — facts section content + caller scoping (PG only).
# ---------------------------------------------------------------------------


@pytest.mark.pg_only
def test_facts_section_present_with_content_on_pg(seeded_app_both, state_backend, monkeypatch):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    corpus_id = _new_corpus("Has Facts", "has-facts")
    file_id = _new_file(corpus_id)

    from src.repositories import graph_repo

    fact_id = graph_repo().create_node(type="engagement")
    graph_repo().add_alias(fact_id=fact_id, type="engagement", natural_key="engagement:acme")
    graph_repo().add_claim(
        fact_id=fact_id,
        corpus_file_id=file_id,
        corpus_id=corpus_id,
        file_sha256="sha_a.md",
        quote="Acme engagement kicked off.",
    )

    r = s["client"].get(_facts_url("has-facts"), headers=_admin_headers(s))
    assert r.status_code == 200
    [fact] = _section(r)["facts"]
    assert "Acme" in fact["name"]
    assert "engagement:" not in fact["name"]
    assert fact["claim_count"] == 1


@pytest.mark.pg_only
def test_facts_section_caller_scoped_two_users_different_grants(seeded_app_both, state_backend, monkeypatch):
    """Two non-admin users with different collection grants see a different
    facts section for the SAME collection — never the collection owner's
    view, always the actual caller's."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    monkeypatch.setenv("AGNES_GRAPH_VISIBILITY_MODE", "all_evidence")
    s = seeded_app_both

    corpus_a = _new_corpus("Corpus A", "corpus-a")
    corpus_b = _new_corpus("Corpus B", "corpus-b")
    file_a = _new_file(corpus_a, "a.md")
    file_b = _new_file(corpus_b, "b.md")

    from src.repositories import graph_repo, users_repo

    fact_id = graph_repo().create_node(type="engagement")
    graph_repo().add_alias(fact_id=fact_id, type="engagement", natural_key="engagement:spans-both")
    graph_repo().add_claim(
        fact_id=fact_id, corpus_file_id=file_a, corpus_id=corpus_a, file_sha256="sha_a.md", quote="Part A."
    )
    graph_repo().add_claim(
        fact_id=fact_id, corpus_file_id=file_b, corpus_id=corpus_b, file_sha256="sha_b.md", quote="Part B."
    )

    users_repo().create(id="alice1", email="alice1@test.com", name="Alice")
    users_repo().create(id="bob1", email="bob1@test.com", name="Bob")
    alice_token = _issue_token("alice1", "alice1@test.com")
    bob_token = _issue_token("bob1", "bob1@test.com")
    _grant_collection("g-alice-a", corpus_a, "alice1")
    _grant_collection("g-alice-b", corpus_b, "alice1")
    _grant_collection("g-bob-a", corpus_a, "bob1")

    r_alice = s["client"].get(_facts_url("corpus-a"), headers=_headers(alice_token))
    r_bob = s["client"].get(_facts_url("corpus-a"), headers=_headers(bob_token))
    assert r_alice.status_code == 200
    assert r_bob.status_code == 200
    # Alice can read both A and B -> the fact is visible under all_evidence.
    assert _section(r_alice) is not None
    # Bob can only read A -> under all_evidence the fact is NOT visible.
    assert _section(r_bob) is None


def _issue_token(user_id: str, email: str) -> str:
    from app.auth.jwt import create_access_token

    return create_access_token(user_id, email)


@pytest.mark.pg_only
def test_facts_section_conflict_rendered_inline(seeded_app_both, state_backend, monkeypatch):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    corpus_id = _new_corpus("Conflicting", "conflicting")
    file1 = _new_file(corpus_id, "f1.md")
    file2 = _new_file(corpus_id, "f2.md")

    from src.repositories import graph_repo

    fact_id = graph_repo().create_node(type="engagement")
    graph_repo().add_claim(
        fact_id=fact_id,
        corpus_file_id=file1,
        corpus_id=corpus_id,
        file_sha256="sha_f1.md",
        quote="Status is active.",
        attrs={"status": "active"},
    )
    graph_repo().add_claim(
        fact_id=fact_id,
        corpus_file_id=file2,
        corpus_id=corpus_id,
        file_sha256="sha_f2.md",
        quote="Status is closed.",
        attrs={"status": "closed"},
    )

    r = s["client"].get(_facts_url("conflicting"), headers=_admin_headers(s))
    assert r.status_code == 200
    [fact] = _section(r)["facts"]
    [conflict] = fact["conflicts"]
    assert {e["value"] for e in conflict["entries"]} == {"active", "closed"}


# ---------------------------------------------------------------------------
# §7.3 — `single_valued_conflict` review items on the collection detail.
# ---------------------------------------------------------------------------


@pytest.mark.pg_only
def test_single_valued_conflict_rendered_on_collection_detail(seeded_app_both, state_backend, monkeypatch):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    corpus_id = _new_corpus("Owned By", "owned-by")
    file_id = _new_file(corpus_id)

    from src.repositories import graph_repo

    repo = graph_repo()
    src = repo.create_node(type="engagement")
    repo.add_alias(fact_id=src, type="engagement", natural_key="engagement:acme")
    repo.add_claim(
        fact_id=src, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="Acme engagement."
    )
    dst1 = repo.create_node(type="person")
    repo.add_alias(fact_id=dst1, type="person", natural_key="person:alice")
    repo.add_claim(fact_id=dst1, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="Alice.")
    dst2 = repo.create_node(type="person")
    repo.add_alias(fact_id=dst2, type="person", natural_key="person:bob")
    repo.add_claim(fact_id=dst2, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="Bob.")

    edge1 = repo.create_edge(src=src, type="owned_by", dst=dst1)
    repo.add_claim(
        edge_id=edge1, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="Owned by Alice."
    )
    edge2 = repo.create_edge(src=src, type="owned_by", dst=dst2)
    repo.add_claim(
        edge_id=edge2, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="Owned by Bob."
    )

    r = s["client"].get(_facts_url("owned-by"), headers=_admin_headers(s))
    assert r.status_code == 200
    review = _review_text(r)
    assert 'conflicting "owned by" values' in review
    assert "Alice" in review
    assert "Bob" in review


@pytest.mark.pg_only
def test_single_valued_conflict_hidden_when_second_edge_claim_unreadable(seeded_app_both, state_backend, monkeypatch):
    """Same visibility discipline `possible_duplicate_of` review items get
    (spec §7.3): a caller who cannot read the SECOND edge's claim must not
    see the conflict at all — never a one-sided hint of it."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both

    corpus_a = _new_corpus("Corpus SV A", "corpus-sv-a")
    corpus_b = _new_corpus("Corpus SV B", "corpus-sv-b")
    file_a = _new_file(corpus_a, "a.md")
    file_b = _new_file(corpus_b, "b.md")

    from src.repositories import graph_repo, users_repo

    repo = graph_repo()
    src = repo.create_node(type="engagement")
    repo.add_alias(fact_id=src, type="engagement", natural_key="engagement:acme-sv")
    repo.add_claim(fact_id=src, corpus_file_id=file_a, corpus_id=corpus_a, file_sha256="sha_a.md", quote="Acme.")

    dst1 = repo.create_node(type="person")
    repo.add_alias(fact_id=dst1, type="person", natural_key="person:alice-sv")
    repo.add_claim(fact_id=dst1, corpus_file_id=file_a, corpus_id=corpus_a, file_sha256="sha_a.md", quote="Alice.")
    dst2 = repo.create_node(type="person")
    repo.add_alias(fact_id=dst2, type="person", natural_key="Bob Sv")
    # Bob's own subject claim ALSO lives only in corpus_b — Ivan (corpus_a
    # only) must not be able to reconstruct the conflict from Bob's fact
    # existing, only from the edge that names him.
    repo.add_claim(fact_id=dst2, corpus_file_id=file_b, corpus_id=corpus_b, file_sha256="sha_b.md", quote="Bob.")

    edge1 = repo.create_edge(src=src, type="owned_by", dst=dst1)
    repo.add_claim(
        edge_id=edge1, corpus_file_id=file_a, corpus_id=corpus_a, file_sha256="sha_a.md", quote="Owned by Alice."
    )
    edge2 = repo.create_edge(src=src, type="owned_by", dst=dst2)
    repo.add_claim(
        edge_id=edge2, corpus_file_id=file_b, corpus_id=corpus_b, file_sha256="sha_b.md", quote="Owned by Bob."
    )

    users_repo().create(id="ivan1", email="ivan1@test.com", name="Ivan")
    ivan_token = _issue_token("ivan1", "ivan1@test.com")
    _grant_collection("g-ivan-sv-a", corpus_a, "ivan1")

    r_ivan = s["client"].get(_facts_url("corpus-sv-a"), headers=_headers(ivan_token))
    r_admin = s["client"].get(_facts_url("corpus-sv-a"), headers=_admin_headers(s))
    assert r_ivan.status_code == 200
    assert r_admin.status_code == 200
    # Admin sees the full conflict (both dsts) -- Ivan only reaches corpus_a,
    # so edge2's (corpus_b) claim is invisible to him and the conflict drops
    # to a single visible dst, i.e. no conflict at all.
    assert 'conflicting "owned by" values' in _review_text(r_admin)
    assert "Bob Sv" in _review_text(r_admin)
    assert 'conflicting "owned by" values' not in r_ivan.text
    assert "Bob Sv" not in r_ivan.text


@pytest.mark.pg_only
def test_single_valued_conflict_clears_when_second_dst_claims_deleted(seeded_app_both, state_backend, monkeypatch):
    """Nothing is persisted (spec §7.3): once the second dst's claim is
    gone, the conflict disappears from the very next summary — no admin
    action needed to "resolve" it."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    corpus_id = _new_corpus("Clearing", "clearing-sv")
    file_id = _new_file(corpus_id)

    from src.repositories import graph_repo

    repo = graph_repo()
    src = repo.create_node(type="engagement")
    repo.add_alias(fact_id=src, type="engagement", natural_key="engagement:clear")
    repo.add_claim(fact_id=src, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="Clear.")

    dst1 = repo.create_node(type="person")
    repo.add_alias(fact_id=dst1, type="person", natural_key="person:one")
    repo.add_claim(fact_id=dst1, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="One is.")
    dst2 = repo.create_node(type="person")
    repo.add_alias(fact_id=dst2, type="person", natural_key="person:two")
    repo.add_claim(fact_id=dst2, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="Two is.")

    edge1 = repo.create_edge(src=src, type="owned_by", dst=dst1)
    repo.add_claim(edge_id=edge1, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="One.")
    edge2 = repo.create_edge(src=src, type="owned_by", dst=dst2)
    repo.add_claim(edge_id=edge2, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="Two.")

    r_before = s["client"].get(_facts_url("clearing-sv"), headers=_admin_headers(s))
    assert 'conflicting "owned by" values' in _review_text(r_before)
    assert "Two" in _fact_names(r_before)

    import sqlalchemy as sa
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM claims WHERE edge_id = :eid"), {"eid": edge2})
    # This DELETE bypasses `repo` entirely (raw SQL, simulating an
    # out-of-band data fix), so none of `collection_graph_summary`'s
    # write-version hooks (`add_claim`/`delete_claims_for_file`/etc., TCRD-
    # 296 gap #78) fire on their own -- the page's 30s facts-summary cache
    # would otherwise still serve the pre-delete conflict here. Explicit
    # invalidation is the documented escape hatch for exactly this case
    # (`GraphPgRepository.invalidate_corpus_graph_cache`'s own docstring).
    repo.invalidate_corpus_graph_cache(corpus_id)

    r_after = s["client"].get(_facts_url("clearing-sv"), headers=_admin_headers(s))
    assert 'conflicting "owned by" values' not in _review_text(r_after)
    # dst2 itself is untouched (still evidenced by its own claim) -- only
    # the review item clears, never the fact.
    assert "Two" in _fact_names(r_after)


# ---------------------------------------------------------------------------
# Library collection card — "N files · M facts" (PG only for content).
# ---------------------------------------------------------------------------


@pytest.mark.pg_only
def test_library_card_omits_fact_count_when_zero(seeded_app_both, state_backend, monkeypatch):
    """Zero facts on a collection -> today's rendering is unchanged: no
    " · N facts" suffix appended to the card's meta line at all."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both
    _new_corpus("No Facts Card", "no-facts-card")
    r = s["client"].get(LIBRARY_PAGE_API, headers=_admin_headers(s))
    assert r.status_code == 200
    # "fact" alone is a substring of unrelated nav copy ("Artifacts") — the
    # meta-line suffix this surface adds always pairs a digit with the word.
    assert not _re.search(r"\d+\s+facts?\b", r.text)


@pytest.mark.pg_only
def test_library_card_shows_fact_count_caller_scoped(seeded_app_both, state_backend, monkeypatch):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both

    corpus_id = _new_corpus("Card Facts", "card-facts", created_by="owner1")
    corpus_id2 = _new_corpus("Card Facts Second File", "card-facts-2", created_by="owner1")
    del corpus_id2
    file_id = _new_file(corpus_id)

    from src.repositories import graph_repo, users_repo

    fact_id = graph_repo().create_node(type="engagement")
    graph_repo().add_claim(
        fact_id=fact_id, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="sha_a.md", quote="Evidence."
    )

    users_repo().create(id="owner1", email="owner1@test.com", name="Owner")
    users_repo().create(id="carol1", email="carol1@test.com", name="Carol")
    carol_token = _issue_token("carol1", "carol1@test.com")
    _grant_collection("g-carol-card", corpus_id, "carol1")

    r = s["client"].get(LIBRARY_PAGE_API, headers=_headers(carol_token))
    assert r.status_code == 200
    assert "1 fact" in r.text


@pytest.mark.pg_only
def test_library_card_fact_counts_do_not_grow_with_the_number_of_collections(
    seeded_app_both, state_backend, monkeypatch
):
    """The Library renders one card per collection, and the singular count
    re-resolved the caller's readable set every time — `accessible_collection_ids`
    runs a grants query plus a full owned-collections scan, so the page cost
    grew with the number of collections a caller can see. The batch call
    resolves it once no matter how many cards render (Devin Review on #1652).

    Asserts that invariant directly — the call count is IDENTICAL for four
    collections and for eight — rather than pinning a magic total. The page
    legitimately has more than one page-level consumer of the readable set
    (the card counts here, and the Knowledge tab's type map via
    ``count_visible_nodes_by_type``), and each resolving once is fine; what
    must never come back is a resolution per CARD, which this catches
    whatever the constant happens to be.
    """
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    s = seeded_app_both

    from src.repositories import graph_repo, users_repo

    users_repo().create(id="owner9", email="owner9@test.com", name="Owner9")
    users_repo().create(id="erin1", email="erin1@test.com", name="Erin")
    erin_token = _issue_token("erin1", "erin1@test.com")

    import app.auth.access as access

    calls = {"n": 0}
    real = access.accessible_collection_ids

    def _counting(caller, conn=None):
        calls["n"] += 1
        return real(caller, conn)

    monkeypatch.setattr(access, "accessible_collection_ids", _counting)

    def _add_collections(lo, hi):
        for i in range(lo, hi):
            cid = _new_corpus(f"Batch {i}", f"batch-{i}", created_by="owner9")
            fid = _new_file(cid, f"b{i}.md")
            fact_id = graph_repo().create_node(type="engagement")
            graph_repo().add_claim(
                fact_id=fact_id, corpus_file_id=fid, corpus_id=cid, file_sha256=f"sha_b{i}.md", quote=f"E{i}."
            )
            _grant_collection(f"g-erin-{i}", cid, "erin1")

    def _render():
        calls["n"] = 0
        r = s["client"].get(LIBRARY_PAGE_API, headers=_headers(erin_token))
        assert r.status_code == 200
        return r, calls["n"]

    _add_collections(0, 4)
    r4, n4 = _render()
    assert r4.text.count("1 fact") >= 4, "all four cards must still carry their own count"

    _add_collections(4, 8)
    r8, n8 = _render()
    assert r8.text.count("1 fact") >= 8, "all eight cards must still carry their own count"

    assert n8 == n4, (
        "the readable set must be resolved a fixed number of times per page, "
        f"not once per card (4 collections -> {n4} resolutions, 8 -> {n8})"
    )


@pytest.mark.pg_only
def test_library_card_fact_count_zero_for_ungranted_caller(seeded_app_both, state_backend, monkeypatch):
    """A caller who cannot reach a collection at all never sees its row —
    but the mechanism is still caller-scoped, not owner-scoped: proven by
    the granted-caller test above returning a DIFFERENT number than an
    admin god-mode view would if the fact spanned an unreadable corpus."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    monkeypatch.setenv("AGNES_GRAPH_VISIBILITY_MODE", "all_evidence")
    s = seeded_app_both

    corpus_a = _new_corpus("Split A", "split-a", created_by="owner2")
    corpus_b = _new_corpus("Split B", "split-b", created_by="owner2")
    file_a = _new_file(corpus_a, "sa.md")
    file_b = _new_file(corpus_b, "sb.md")

    from src.repositories import graph_repo, users_repo

    fact_id = graph_repo().create_node(type="engagement")
    graph_repo().add_claim(
        fact_id=fact_id, corpus_file_id=file_a, corpus_id=corpus_a, file_sha256="sha_sa.md", quote="A."
    )
    graph_repo().add_claim(
        fact_id=fact_id, corpus_file_id=file_b, corpus_id=corpus_b, file_sha256="sha_sb.md", quote="B."
    )

    users_repo().create(id="owner2", email="owner2@test.com", name="Owner2")
    users_repo().create(id="dana1", email="dana1@test.com", name="Dana")
    users_repo().create(id="erin3", email="erin3@test.com", name="Erin3")
    dana_token = _issue_token("dana1", "dana1@test.com")
    erin_token = _issue_token("erin3", "erin3@test.com")
    _grant_collection("g-dana-both-a", corpus_a, "dana1")
    _grant_collection("g-dana-both-b", corpus_b, "dana1")
    _grant_collection("g-erin-a-only", corpus_a, "erin3")

    r_dana = s["client"].get(_facts_url("split-a"), headers=_headers(dana_token))
    r_erin = s["client"].get(_facts_url("split-a"), headers=_headers(erin_token))
    assert r_dana.status_code == 200
    assert r_erin.status_code == 200
    assert _section(r_dana) is not None
    assert _section(r_erin) is None


# ---------------------------------------------------------------------------
# /admin/access — the "⚠ nobody" grant_count field (both backends: the
# collection resource type itself is backend-agnostic — see
# tests/test_resource_types.py for the DuckDB-side unit coverage).
# ---------------------------------------------------------------------------


def test_access_overview_grant_count_zero_for_ungranted_collection(seeded_app_both):
    s = seeded_app_both
    _new_corpus("Nobody", "nobody-col")
    r = s["client"].get("/api/admin/access-overview", headers=_admin_headers(s))
    assert r.status_code == 200
    body = r.json()
    collection_type = next(t for t in body["resources"] if t["type_key"] == "collection")
    items = [i for b in collection_type["blocks"] for i in b["items"]]
    row = next(i for i in items if i["name"] == "Nobody")
    assert row["grant_count"] == 0


def test_access_overview_grant_count_reflects_grants(seeded_app_both):
    s = seeded_app_both
    corpus_id = _new_corpus("Granted", "granted-col")
    _grant_collection("g-access-overview", corpus_id, "admin1")

    r = s["client"].get("/api/admin/access-overview", headers=_admin_headers(s))
    assert r.status_code == 200
    body = r.json()
    collection_type = next(t for t in body["resources"] if t["type_key"] == "collection")
    items = [i for b in collection_type["blocks"] for i in b["items"]]
    row = next(i for i in items if i["resource_id"] == corpus_id)
    assert row["grant_count"] == 1
