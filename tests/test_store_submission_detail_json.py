"""``GET /api/admin/store/submissions/{id}/detail`` — the typed read model
the React rebuild of the submission-detail page consumes, and the
``response_model``s newly added to the existing untyped submission-admin
routes (no wire-shape change)."""

from __future__ import annotations

import pytest

from src.db import get_system_db
from tests.test_admin_store_submissions import (
    TestAdminDelete,
    _create_admin,
    _create_user,
    _seed_quarantined_entity,
)


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    from fastapi.testclient import TestClient
    from src.db import close_system_db

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    close_system_db()
    yield TestClient(shared_app)
    close_system_db()


class TestDetailEndpointAuth:
    def test_requires_admin(self, web_client):
        _, user_cookies = _create_user(web_client, "plain@x.com")
        conn = get_system_db()
        (sid,) = TestAdminDelete._seed(conn, eid="auth-probe")
        conn.close()
        r = web_client.get(f"/api/admin/store/submissions/{sid}/detail", cookies=user_cookies)
        assert r.status_code == 403

    def test_missing_submission_is_404(self, web_client):
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/api/admin/store/submissions/nonexistent/detail", cookies=admin_cookies)
        assert r.status_code == 404


class TestDetailEndpointShape:
    def test_happy_path(self, web_client):
        user_id, user_cookies = _create_user(web_client, "author@x.com")
        entity_id, sub_id = _seed_quarantined_entity(user_id, "author@x.com")
        _, admin_cookies = _create_admin(web_client)

        r = web_client.get(f"/api/admin/store/submissions/{sub_id}/detail", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        body = r.json()

        assert body["sub"]["id"] == sub_id
        assert body["sub"]["entity_id"] == entity_id
        assert body["submission_delete_scope"] == "item"
        assert body["entity_manage_url"] == ""
        assert body["delete_blocked_reason"] == ""
        assert body["other_count"] == 0
        assert body["override_email"] == ""
        assert body["entity_installer_count"] == 0
        assert len(body["sibling_submissions"]) == 1
        assert body["sibling_submissions"][0]["id"] == sub_id
        assert body["sibling_submissions"][0]["is_current"] is True
        assert isinstance(body["submission_audit_rows"], list)
        assert isinstance(body["entity_audit_rows"], list)
        assert isinstance(body["guardrails_llm_ready"], bool)

    def test_no_entity_scopes_delete_to_record(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "legacy@x.com")
        conn = get_system_db()
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="legacy@x.com",
            type="skill",
            name="legacy",
            version="1.0.0",
            status="blocked_inline",
            entity_id=None,
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/api/admin/store/submissions/{sid}/detail", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["submission_delete_scope"] == "record"
        assert body["sibling_submissions"] == []

    def test_dependents_name_every_reason_that_applies(self, web_client):
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        sids = TestAdminDelete._seed(conn, eid="ent-both-json", visibility="approved", installs=12, versions=2)
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/api/admin/store/submissions/{sids[-1]}/detail", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["submission_delete_scope"] == "elsewhere"
        assert body["entity_manage_url"] == "/marketplace/flea/ent-both-json"
        assert body["delete_blocked_reason"] == "12 people have it installed, it is published and it has other versions"
        assert len(body["sibling_submissions"]) == 2

    def test_override_email_resolves_from_override_by(self, web_client):
        user_id, _ = _create_user(web_client, "author2@x.com")
        entity_id, sub_id = _seed_quarantined_entity(user_id, "author2@x.com")
        admin_id, admin_cookies = _create_admin(web_client, "admin2@x.com")

        r = web_client.post(
            f"/api/admin/store/submissions/{sub_id}/override",
            json={"reason": "manually reviewed"},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text

        r = web_client.get(f"/api/admin/store/submissions/{sub_id}/detail", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["override_email"] == "admin2@x.com"
        assert any(row["action"] == "store.submission.overridden" for row in body["submission_audit_rows"])


class TestExistingSubmissionRoutesResponseModels:
    def test_get_single_submission_keeps_the_dict_shape(self, web_client):
        user_id, _ = _create_user(web_client, "single@x.com")
        _, sub_id = _seed_quarantined_entity(user_id, "single@x.com")
        _, admin_cookies = _create_admin(web_client, "admin3@x.com")

        r = web_client.get(f"/api/admin/store/submissions/{sub_id}", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["id"] == sub_id
        assert body["status"] == "blocked_llm"
        assert "inline_checks" in body
        assert "llm_findings" in body

    def test_override_response_keeps_the_dict_shape(self, web_client):
        user_id, _ = _create_user(web_client, "override-shape@x.com")
        entity_id, sub_id = _seed_quarantined_entity(user_id, "override-shape@x.com")
        _, admin_cookies = _create_admin(web_client, "admin4@x.com")

        r = web_client.post(
            f"/api/admin/store/submissions/{sub_id}/override",
            json={"reason": "manually reviewed"},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True, "submission_id": sub_id, "entity_id": entity_id}

    def test_retry_response_keeps_the_dict_shape(self, web_client):
        from pathlib import Path

        from app.utils import get_store_dir

        user_id, _ = _create_user(web_client, "retry-shape@x.com")
        entity_id, sub_id = _seed_quarantined_entity(
            user_id, "retry-shape@x.com", status="review_error"
        )
        store_dir = get_store_dir()
        plugin_dir = store_dir / entity_id / "versions" / "v1" / "plugin"
        assert Path(plugin_dir).exists()
        _, admin_cookies = _create_admin(web_client, "admin5@x.com")

        r = web_client.post(f"/api/admin/store/submissions/{sub_id}/retry", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True, "submission_id": sub_id, "status": "pending_llm"}
