from __future__ import annotations

from unittest.mock import patch

import pytest

from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)

APPLY = "/api/admin/graph/merges/apply"
LIST = "/api/admin/graph/merges"


def _admin(app):
    return {"Authorization": f"Bearer {app['admin_token']}"}


def _switch(on: bool):
    return patch("app.switches.switch_value", side_effect=lambda name: on if name == "graph_merge_tools" else False)


def _seed_pair(app) -> tuple[str, str]:
    if app["backend"] != "pg":
        pytest.skip("the Knowledge Graph is Postgres-only")
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import graph_repo

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO file_corpora (id, slug, name, created_by) VALUES ('col_x', 'col_x', 'col_x', 'analyst1') "
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
                "VALUES ('cf_x', 'col_x', 'x.md', 'sha1', 'indexed')"
            )
        )
    graph = graph_repo()
    ids = []
    for slug in ("northwind-trading", "northwind-trading-co"):
        node_id = graph.create_node(type="client")
        graph.add_alias(fact_id=node_id, type="client", natural_key=f"client:{slug}")
        graph.add_claim(
            fact_id=node_id, corpus_file_id="cf_x", corpus_id="col_x", file_sha256="sha1", quote=f"About {slug}."
        )
        ids.append(node_id)
    return ids[0], ids[1]


def test_merge_routes_need_an_admin_before_saying_the_switch_is_off(seeded_app_both):
    client = seeded_app_both["client"]
    analyst = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    with _switch(False):
        assert client.get(LIST, headers=analyst).status_code == 403
        assert client.get(LIST, headers=_admin(seeded_app_both)).status_code == 404
        assert client.post(APPLY, json={"merges": []}, headers=_admin(seeded_app_both)).status_code == 404


def test_apply_list_and_undo_through_the_routes(seeded_app_both):
    canonical, merged = _seed_pair(seeded_app_both)
    client = seeded_app_both["client"]
    headers = _admin(seeded_app_both)
    entry = {"canonical_id": canonical, "merged_id": merged}
    with _switch(True):
        dry = client.post(APPLY, json={"merges": [entry], "dry_run": True}, headers=headers)
        assert dry.status_code == 200, dry.text
        assert dry.json()["results"][0]["counts"]["claims_moved"] == 1
        assert client.get(LIST, headers=headers).json()["data"] == []

        applied = client.post(APPLY, json={"merges": [entry]}, headers=headers).json()
        assert applied["totals"]["merged"] == 1

        listed = client.get(LIST, headers=headers).json()
        assert listed["has_more"] is False
        assert listed["data"][0]["aliases"] == ["client:northwind-trading-co"]
        merge_id = listed["data"][0]["id"]

        undone = client.post(f"{LIST}/{merge_id}/undo", headers=headers)
        assert undone.status_code == 200, undone.text
        assert undone.json()["claims_gone"] == 0

        again = client.post(f"{LIST}/{merge_id}/undo", headers=headers)
        assert again.status_code == 409
        assert again.json()["detail"]["reason"] == "already_undone"


def test_merge_writes_refuse_a_credential_an_agent_carries(seeded_app_both):
    canonical, merged = _seed_pair(seeded_app_both)
    from app.auth.jwt import create_access_token
    from src.db_pg import get_engine

    import sqlalchemy as sa

    with get_engine().connect() as conn:
        email = conn.execute(sa.text("SELECT email FROM users WHERE id = 'admin1'")).scalar()
    token = create_access_token(
        "admin1", email or "admin@test.com", extra_claims={"scope": "chat", "chat_session_id": "s1"}
    )
    headers = {"Authorization": f"Bearer {token}"}
    entry = {"canonical_id": canonical, "merged_id": merged}
    client = seeded_app_both["client"]
    with _switch(True):
        for url, body in (
            (APPLY, {"merges": [entry]}),
            (f"{LIST}/gm_any/undo", None),
            (f"/api/admin/graph/nodes/{merged}/separate", {"aliases": ["client:x"], "file_glob": "*"}),
        ):
            refused = client.post(url, json=body, headers=headers)
            assert refused.status_code == 403, refused.text
            assert refused.json()["detail"]["code"] == "sandbox_credential_not_allowed"


def test_a_real_apply_is_refused_while_a_batch_is_in_flight(seeded_app_both):
    canonical, merged = _seed_pair(seeded_app_both)
    from connectors.sharepoint.state_store import put
    from src.repositories import source_connections_repo

    source_connections_repo().create(id="conn-x", name="conn-x", source_type="sharepoint", config={})
    put("facts", "conn-x", {"version": 1, "docs": {"cf_x": {"status": "batch-submitted"}}})
    client = seeded_app_both["client"]
    headers = _admin(seeded_app_both)
    entry = {"canonical_id": canonical, "merged_id": merged}
    with _switch(True):
        refused = client.post(APPLY, json={"merges": [entry]}, headers=headers)
        assert refused.status_code == 409
        assert refused.json()["detail"]["reason"] == "facts_batch_in_flight"

        dry = client.post(APPLY, json={"merges": [entry], "dry_run": True}, headers=headers)
        assert dry.status_code == 200
        assert dry.json()["extraction_in_flight"]["reason"] == "facts_batch_in_flight"
        assert dry.json()["totals"]["merged"] == 1


def _stack_admin() -> dict[str, str]:
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id="admin1", email="admin@test.com", token_id=token_id, typ="pat", omit_exp=True)
    access_token_repo().create(
        id=token_id,
        user_id="admin1",
        name="stack",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id[:8],
        surface="stack",
    )
    return {"Authorization": f"Bearer {token}"}


def test_the_merge_tools_answer_only_a_full_surface_admin(seeded_app_both):
    from app.auth.jwt import create_access_token

    canonical, merged = _seed_pair(seeded_app_both)
    client = seeded_app_both["client"]
    entry = {"canonical_id": canonical, "merged_id": merged}
    agent = {
        "Authorization": "Bearer "
        + create_access_token("admin1", "admin@test.com", extra_claims={"scope": "chat", "chat_session_id": "s1"})
    }
    narrowed = _stack_admin()
    with _switch(True):
        applied = client.post(APPLY, json={"merges": [entry]}, headers=_admin(seeded_app_both))
        assert applied.status_code == 200
        merge_id = applied.json()["results"][0]["merge_id"]
        full = client.get(LIST, headers=_admin(seeded_app_both))
        log = client.get(LIST, headers=narrowed)
        log_by_agent = client.get(LIST, headers=agent)
        writes = [
            client.post(APPLY, json={"merges": [entry], "dry_run": True}, headers=narrowed),
            client.post(f"{LIST}/{merge_id}/undo", headers=narrowed),
            client.post(
                f"/api/admin/graph/nodes/{canonical}/separate",
                json={"aliases": ["client:northwind-trading"], "file_glob": "*"},
                headers=narrowed,
            ),
        ]
        after = client.get(LIST, headers=_admin(seeded_app_both))

    assert "client:northwind-trading-co" in full.json()["data"][0]["aliases"]
    assert log.status_code == 403
    assert "northwind" not in log.text
    assert log_by_agent.json()["detail"]["code"] == "sandbox_credential_not_allowed"
    assert [w.status_code for w in writes] == [403, 403, 403]
    assert after.json()["data"][0]["undone_at"] is None
    assert len(after.json()["data"]) == 1
