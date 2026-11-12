from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.sharepoint_access import read_model


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _save(client, token, value):
    return client.post(
        "/api/admin/server-config",
        json={"sections": {"sharepoint": {"read_model": value}}},
        headers=_auth(token),
    )


@pytest.fixture
def sp_client(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    return build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)


def _seed_pending(pg_engine):
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES ('c1', 'c1', 'c1', 'uploader1')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, sp_origin, parent_file_id) VALUES "
                "('f-parent', 'c1', 'a.docx', 'h1', 'sharepoint', NULL), "
                "('f-child', 'c1', 'a.png', 'h2', 'non_sharepoint', 'f-parent')"
            )
        )


def test_switch_to_document_is_accepted_when_nothing_is_pending(sp_client):
    client, token = sp_client
    assert read_model.current() == "collection"
    assert _save(client, token, "document").status_code == 200
    assert read_model.current() == "document"


def test_a_save_keeping_document_is_never_refused(sp_client, pg_engine):
    client, token = sp_client
    assert _save(client, token, "document").status_code == 200
    _seed_pending(pg_engine)
    assert _save(client, token, "document").status_code == 200


def test_switch_to_document_is_refused_while_classification_is_pending(sp_client, pg_engine):
    client, token = sp_client
    _seed_pending(pg_engine)
    r = _save(client, token, "document")
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "sharepoint_origin_classification_pending"
    _save(client, token, "document")
    with pg_engine.connect() as conn:
        queued = conn.execute(
            sa.text("SELECT count(*) FROM jobs WHERE kind = 'sharepoint-origin-classify'")
        ).scalar_one()
    assert queued == 1
    assert read_model.current() == "collection"
