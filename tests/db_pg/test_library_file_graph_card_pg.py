"""The Library file page's "Knowledge graph" card
(TEAG-237): the placeholder on `GET /library/{slug}/f/{file_id}` and the
fragment it loads from `GET /library/{slug}/f/{file_id}/facts`.

PG-only (the graph is). Non-admin cases use the seeded ``analyst1``
account, never the admin short-circuit alone.
"""

from __future__ import annotations

import json

import sqlalchemy as sa

from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.db_pg.test_graph_read_pg import _seed_collection, _seed_corpus_file, _seed_uploader

COL = "col_card"
FRAGMENT = {"X-Requested-With": "fetch"}


def _analyst_token():
    from app.auth.jwt import create_access_token

    return create_access_token("analyst1", "analyst@test.com")


def _grant(resource_type: str, resource_id: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    grp = user_groups_repo().create(name=f"g-{resource_type}-{resource_id}", description="t", created_by="t")
    user_group_members_repo().add_member("analyst1", grp["id"], source="admin", added_by="t")
    resource_grants_repo().create(grp["id"], resource_type, resource_id, "t", "required")


def _seed(pg_engine, *, sharepoint: bool = True) -> None:
    """`cf_1` carries an engagement the graph read, `cf_2` disagrees with it
    about the status, `cf_3` was skipped by extraction. With ``sharepoint``
    the collection is fed by a SharePoint connection whose facts ledger
    records those outcomes."""
    from src.repositories import graph_repo

    _seed_uploader("uploader1")
    _seed_collection(collection_id=COL, created_by="uploader1")
    for fid in ("cf_1", "cf_2", "cf_3"):
        _seed_corpus_file(corpus_id=COL, file_id=fid)
    repo = graph_repo()
    nid = repo.create_node(type="engagement")
    repo.add_alias(fact_id=nid, type="engagement", natural_key="engagement:project-atlas", corpus_id=COL)
    repo.add_claim(
        fact_id=nid,
        corpus_file_id="cf_1",
        corpus_id=COL,
        file_sha256="sha1",
        quote="Project Atlas is active.",
        attrs={"status": "active"},
    )
    repo.add_claim(
        fact_id=nid,
        corpus_file_id="cf_2",
        corpus_id=COL,
        file_sha256="sha1",
        quote="Atlas is on hold.",
        attrs={"status": "on hold"},
    )
    if sharepoint:
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO source_connections (id, name, source_type, config) "
                    "VALUES ('conn_sp', 'SharePoint', 'sharepoint', CAST(:cfg AS jsonb))"
                ),
                {"cfg": json.dumps({"scopes": [{"source_scope_id": "drive:x", "collection_id": COL}]})},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO sharepoint_connection_state (connection_id, kind, payload) "
                    "VALUES ('conn_sp', 'facts', CAST(:p AS jsonb))"
                ),
                {
                    "p": json.dumps(
                        {
                            "docs": {
                                "cf_1": {"status": "done", "at": "2026-09-03T12:40:00Z"},
                                "cf_3": {"status": "skipped-no-text", "at": "2026-09-03T12:41:00Z"},
                            }
                        }
                    )
                },
            )


def test_page_points_at_the_card_only_when_the_graph_is_on(tmp_path, monkeypatch, pg_engine):
    client, admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine)
    auth = {"Authorization": f"Bearer {admin}"}

    monkeypatch.delenv("AGNES_GRAPH_ENABLED", raising=False)
    off = client.get(f"/library/{COL}/f/cf_1", headers=auth)
    assert off.status_code == 200
    assert "/f/cf_1/facts" not in off.text

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    on = client.get(f"/library/{COL}/f/cf_1", headers=auth)
    assert on.status_code == 200
    assert f"/library/{COL}/f/cf_1/facts" in on.text
    assert 'id="facts-lazy"' in on.text
    # The page itself carries no graph content; the fragment does.
    assert "Project Atlas" not in on.text


def test_collection_reader_sees_the_file_facts_and_the_disagreement(tmp_path, monkeypatch, pg_engine):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    client, _ = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine)
    _grant("collection", COL)

    resp = client.get(
        f"/library/{COL}/f/cf_1/facts", headers={"Authorization": f"Bearer {_analyst_token()}", **FRAGMENT}
    )
    assert resp.status_code == 200, resp.text
    assert "Knowledge graph" in resp.text and "What the knowledge graph learned" not in resp.text
    assert "Project Atlas" in resp.text
    assert "active" in resp.text
    # The disagreement names the other document and links to it.
    assert "differs elsewhere" in resp.text
    assert "on hold" in resp.text
    assert f'href="/library/{COL}/f/cf_2"' in resp.text
    assert "Read from this file on 2026-09-03" in resp.text


def test_file_share_viewer_sees_this_file_without_the_collection(tmp_path, monkeypatch, pg_engine):
    """Decision A on TEAG-237, through the real route: the analyst holds a
    grant on `cf_1` alone. They see what it says, but not the disagreement
    that lives in a sibling file they cannot open."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    client, _ = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine)
    _grant("corpus_file", "cf_1")
    auth = {"Authorization": f"Bearer {_analyst_token()}", **FRAGMENT}

    resp = client.get(f"/library/{COL}/f/cf_1/facts", headers=auth)
    assert resp.status_code == 200, resp.text
    assert "Project Atlas" in resp.text
    assert "differs elsewhere" not in resp.text

    # The sibling is not theirs: same 404 as the page.
    assert client.get(f"/library/{COL}/f/cf_2/facts", headers=auth).status_code == 404


def test_no_access_is_a_404(tmp_path, monkeypatch, pg_engine):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    client, _ = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine)

    resp = client.get(
        f"/library/{COL}/f/cf_1/facts", headers={"Authorization": f"Bearer {_analyst_token()}", **FRAGMENT}
    )
    assert resp.status_code == 404


def test_extraction_outcomes_are_said_in_plain_words(tmp_path, monkeypatch, pg_engine):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    client, admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine)
    _seed_corpus_file(corpus_id=COL, file_id="cf_4")  # in a managed collection, never reached
    auth = {"Authorization": f"Bearer {admin}", **FRAGMENT}

    skipped = client.get(f"/library/{COL}/f/cf_3/facts", headers=auth)
    assert "no readable text" in skipped.text
    not_yet = client.get(f"/library/{COL}/f/cf_4/facts", headers=auth)
    assert "Not extracted yet." in not_yet.text


def test_uploaded_file_the_graph_never_reads_gets_no_card(tmp_path, monkeypatch, pg_engine):
    """No connection feeds the collection and no claim names the file: the
    fragment is empty, so the page shows no card rather than a promise of an
    extraction nobody will run."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    client, admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine, sharepoint=False)

    resp = client.get(f"/library/{COL}/f/cf_3/facts", headers={"Authorization": f"Bearer {admin}", **FRAGMENT})
    assert resp.status_code == 200
    assert resp.text.strip() == ""


def test_fragment_is_empty_when_the_graph_is_off(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("AGNES_GRAPH_ENABLED", raising=False)
    client, admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine)

    resp = client.get(f"/library/{COL}/f/cf_1/facts", headers={"Authorization": f"Bearer {admin}", **FRAGMENT})
    assert resp.status_code == 200
    assert resp.text.strip() == ""


def test_without_javascript_the_card_is_a_page_of_its_own(tmp_path, monkeypatch, pg_engine):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    client, admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine)

    resp = client.get(f"/library/{COL}/f/cf_1/facts", headers={"Authorization": f"Bearer {admin}"})
    assert resp.status_code == 200
    assert "<html" in resp.text.lower()
    assert f'href="/library/{COL}/f/cf_1"' in resp.text
    assert "Project Atlas" in resp.text


def test_a_restricted_principal_gets_a_404_not_a_crash(tmp_path, monkeypatch, pg_engine):
    """A live agent-session token resolves to an AgentPrincipal, not a user
    dict. The file page and its graph card are a person's Library view, so it
    must answer the same 404 as no access, never a 500 from `user["id"]`."""
    from fastapi import HTTPException

    from app.auth.session_principal import AgentPrincipal
    from app.web.router import _resolve_library_file

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine)
    principal = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"collection": frozenset({COL})},
    )
    try:
        _resolve_library_file(COL, "cf_1", principal, None)
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("expected a 404")


def test_the_collection_pages_refuse_a_restricted_principal_with_a_404(tmp_path, monkeypatch, pg_engine):
    """The collection page and its Facts fragment share the file page's
    guard: a live agent-session principal gets a 404, never a 500."""
    import asyncio

    from fastapi import HTTPException

    from app.auth.session_principal import AgentPrincipal
    from app.web.router import library_detail, library_graph_section

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed(pg_engine)
    principal = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"collection": frozenset({COL})},
    )
    for call in (
        lambda: library_graph_section(COL, request=None, user=principal, conn=None),
        lambda: library_detail(COL, request=None, user=principal, conn=None),
    ):
        try:
            result = call()
            if asyncio.iscoroutine(result):
                asyncio.run(result)
        except HTTPException as exc:
            assert exc.status_code == 404
        else:
            raise AssertionError("expected a 404")
