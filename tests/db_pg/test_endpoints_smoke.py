"""Smoke tests — happy-path HTTP status + response shape for every endpoint group.

Depth: HTTP status code + top-level response shape only.
All tests run twice via seeded_app_both (DuckDB-only + Postgres).
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime

import pyarrow as pa
import pytest

from app.api.ui_previews import PREVIEW_SWITCHES
from tests._page_refusal import refused_with
from tests.helpers.factories import (
    make_agent_zip,
    make_bad_desc_zip,
    make_no_name_zip,
    make_plugin_zip,
    make_security_fail_zip,
    make_skill_zip,
)

pytestmark = pytest.mark.integration


def _admin_headers(s):
    return {"Authorization": f"Bearer {s['admin_token']}"}


def _analyst_headers(s):
    return {"Authorization": f"Bearer {s['analyst_token']}"}


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


class TestAuthSmoke:
    def test_bootstrap_returns_403_after_seeding(self, seeded_app_both):
        """Bootstrap window is closed once a user with a password exists."""
        from argon2 import PasswordHasher

        from src.repositories import users_repo

        users_repo().update(id="admin1", password_hash=PasswordHasher().hash("admin-pass"))
        r = seeded_app_both["client"].post(
            "/auth/bootstrap",
            json={
                "email": "new@test.com",
                "password": "newpass123",
                "name": "New",
            },
        )
        assert r.status_code in (403, 409), r.text

    def test_llm_provision_refuses_without_the_bootstrap_token(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/auth/llm/provision",
            json={"provider": "vertex", "vertex": {"project_id": "agnes-fleet-vertex", "region": "eu"}},
        )
        assert r.status_code == 403, r.text

    def test_password_login_returns_token(self, seeded_app_both):
        """Password login endpoint is reachable (401 expected — no password set)."""
        r = seeded_app_both["client"].post(
            "/auth/password/login",
            json={
                "email": "admin@test.com",
                "password": "wrong",
            },
        )
        assert r.status_code == 401, r.text

    def test_token_with_password_user(self, seeded_app_both):
        """POST /auth/token returns 200 + access_token for a user with a password_hash."""
        from argon2 import PasswordHasher

        from src.repositories import users_repo

        ph = PasswordHasher()
        users_repo().create(
            id="pw-user1",
            email="pw@test.com",
            name="PwUser",
            password_hash=ph.hash("test-password"),
        )
        r = seeded_app_both["client"].post(
            "/auth/token",
            json={
                "email": "pw@test.com",
                "password": "test-password",
            },
        )
        assert r.status_code == 200, r.text
        assert "access_token" in r.json()


class TestSupportSecretsSmoke:
    """The support mirror's vault-backed secrets. Status + shape on both
    backends: ``system_secrets`` is a frozen pre-A3 pair, so the round trip
    works on DuckDB and Postgres alike."""

    def test_round_trip(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            path = "/api/admin/support-secrets/AGNES_SUPPORT_PUSH_SECRET"
            assert c.put(path, json={"value": "p" * 40}, headers=h).status_code == 200
            r = c.get("/api/admin/support-secrets", headers=h)
            assert r.status_code == 200, r.text
            rows = {row["name"]: row for row in r.json()["secrets"]}
            assert rows["AGNES_SUPPORT_PUSH_SECRET"]["source"] == "vault"
            assert "p" * 40 not in r.text
            assert c.delete(path, headers=h).status_code == 204
        finally:
            _reset_ephemeral_key_for_tests()


class TestDataAppFilesSecretsSmoke:
    def test_round_trip_never_echoes_the_value(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            path = "/api/admin/data-app-files-secrets/access_key"
            assert c.put(path, json={"value": "AKIA-sensitive-value"}, headers=h).status_code == 204
            r = c.get("/api/admin/data-app-files-secrets", headers=h)
            assert r.status_code == 200, r.text
            rows = {row["name"]: row for row in r.json()["secrets"]}
            assert rows["access_key"]["has_value"] is True
            assert rows["secret_key"]["has_value"] is False
            assert "AKIA-sensitive-value" not in r.text
            assert c.delete(path, headers=h).status_code == 204
            again = c.get("/api/admin/data-app-files-secrets", headers=h)
            assert {row["name"]: row["has_value"] for row in again.json()["secrets"]}["access_key"] is False
        finally:
            _reset_ephemeral_key_for_tests()


class TestAiProviderKeySmoke:
    @pytest.mark.parametrize(
        ("flag", "path"),
        [
            ("llm_model_routing_enabled", "/api/admin/ai/providers/gw/key"),
            (None, "/api/admin/ai/chat-gateway/key"),
        ],
    )
    def test_round_trip_never_echoes_the_value(self, seeded_app_both, monkeypatch, flag, path):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            if flag is not None:
                assert c.get(path, headers=h).status_code == 404
                switch_on = {"sections": {"features": {flag: True}}}
                assert c.post("/api/admin/server-config", json=switch_on, headers=h).status_code == 200
            assert c.put(path, json={"value": "sk-gw-sensitive-value"}, headers=h).status_code == 204
            r = c.get(path, headers=h)
            assert r.status_code == 200, r.text
            assert r.json() == {"set": True, "configured": False}
            assert "sk-gw-sensitive-value" not in r.text
            assert c.delete(path, headers=h).status_code == 204
            assert c.get(path, headers=h).json()["set"] is False
        finally:
            _reset_ephemeral_key_for_tests()


class TestDataAppSecretsSmoke:
    def test_round_trip_never_echoes_the_value(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app import instance_config
        from app.secrets_vault import _reset_ephemeral_key_for_tests
        from src.repositories import data_apps_repo

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        _reset_ephemeral_key_for_tests()
        instance_config._instance_config = None
        try:
            data_apps_repo().create(slug="secretsapp", name="Secrets App", owner_user_id="admin1")
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            base = "/api/data-apps/secretsapp/secrets"
            assert c.put(f"{base}/API_KEY", json={"value": "sensitive-value-123"}, headers=h).status_code == 200
            listing = c.get(base, headers=h)
            assert listing.status_code == 200, listing.text
            assert [row["name"] for row in listing.json()["secrets"]] == ["API_KEY"]
            assert "sensitive-value-123" not in listing.text
            assert c.put(f"{base}/AGNES_TOKEN", json={"value": "x"}, headers=h).status_code == 422
            assert c.delete(f"{base}/API_KEY", headers=h).status_code == 200
            assert c.get(base, headers=h).json() == {"secrets": []}
        finally:
            instance_config._instance_config = None
            _reset_ephemeral_key_for_tests()


@pytest.mark.pg_only
class TestDataPackageQualityReportSmoke:
    def test_report_is_stored_shown_and_removed(self, seeded_app_both, registered_table_both, monkeypatch):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        table_id = registered_table_both["table_id"]
        pkg = c.post("/api/admin/data-packages", json={"slug": "quality-smoke", "name": "Quality"}, headers=h)
        assert pkg.status_code == 201, pkg.text
        pkg_id = pkg.json()["id"]
        assert c.post(f"/api/admin/data-packages/{pkg_id}/tables", json={"table_id": table_id}, headers=h).is_success
        doc = {
            "schema": "quality-report/v1",
            "source": {"name": "Example Score", "url": "javascript:alert(1)"},
            "score": {"value": 87.6, "max": 100},
            "grade": {"label": "Good", "tone": "good"},
            "notices": [{"severity": "warning", "label": "Held", "text": "No glossary"}],
            "tables": [{"table_id": table_id, "score": {"value": 94, "max": 100}}, {"table_id": "not-in-package"}],
            "findings": [{"text": "Docs disagree with the data", "link": "https://example.org/f"}],
            "measured_at": "2026-11-05T06:00:00Z",
        }
        url = f"/api/admin/data-packages/{pkg_id}/quality-report"
        put = c.put(url, json=doc, headers=h)
        assert put.status_code == 200, put.text
        stored = put.json()["quality_report"]
        assert stored["source"]["url"] is None
        assert [t["table_id"] for t in stored["tables"]] == [table_id]
        assert stored["findings"] == [{"text": "Docs disagree with the data", "link": "https://example.org/f"}]
        older = c.put(url, json={**doc, "measured_at": "2026-11-01T06:00:00Z"}, headers=h)
        assert older.status_code == 409
        bad = c.put(url, json={k: v for k, v in doc.items() if k != "schema"}, headers=h)
        assert bad.status_code == 422 and "schema" in bad.text
        assert c.put(url, json=doc, headers=_analyst_headers(seeded_app_both)).status_code == 403
        assert c.put(url, json={**doc, "findings": ["plain text"]}, headers=h).status_code == 422
        nan = c.put(url, json={**doc, "score": {"value": "NaN", "max": 100}}, headers=h)
        assert nan.status_code == 422 and "score" in nan.text
        share = c.put(url, json={**doc, "components": [{"label": "Docs", "share": 140}]}, headers=h)
        assert share.status_code == 422 and "share" in share.text
        assert c.put(url, json={**doc, "summary": "x" * 300_000}, headers=h).status_code == 413
        from app import switches
        from app.api.stack_views import package_detail_payload

        hidden = c.get("/api/data-packages/quality-smoke/detail", headers=h).json()
        assert hidden["quality_report"] is None and hidden["quality_reports_shown"] is False
        assert package_detail_payload(pkg_id)["quality"] is None
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "package_quality_report" or real(name))
        detail = c.get("/api/data-packages/quality-smoke/detail", headers=h)
        assert detail.status_code == 200, detail.text
        assert detail.json()["quality_report"]["score"] == {"value": 87.6, "max": 100}
        assert detail.json()["quality_reports_shown"] is True
        assert package_detail_payload(pkg_id)["quality"]["notice"]["label"] == "Held"
        readers = c.post("/api/admin/groups", json={"name": "quality-readers"}, headers=h).json()["id"]
        assert c.post(f"/api/admin/groups/{readers}/members", json={"email": "analyst@test.com"}, headers=h).is_success
        grant = {"group_id": readers, "resource_type": "data_package", "resource_id": pkg_id}
        assert c.post("/api/admin/grants", json=grant, headers=h).status_code == 201
        schema = c.get(f"/api/v2/schema/{table_id}", headers=_analyst_headers(seeded_app_both))
        assert schema.status_code == 200, schema.text
        marks = schema.json()["quality"]
        assert marks[0]["package"]["id"] == pkg_id and marks[0]["table"]["score"]["value"] == 94
        listed = c.get("/api/v2/catalog", headers=_analyst_headers(seeded_app_both)).json()["tables"]
        mark = next(t for t in listed if t["id"] == table_id)["quality"]
        assert mark["package"]["id"] == pkg_id and mark["table"]["score"]["value"] == 94
        assert mark["score"] == {"value": 87.6, "max": 100} and mark["measured_at"].startswith("2026-11-05")
        assert "recommendations" not in mark and "summary" not in mark
        monkeypatch.setattr(switches, "switch_value", real)
        off = c.get("/api/v2/catalog", headers=_analyst_headers(seeded_app_both)).json()["tables"]
        assert "quality" not in next(t for t in off if t["id"] == table_id)
        assert c.delete(url, headers=h).status_code == 204
        assert c.get(f"/api/admin/data-packages/{pkg_id}", headers=h).json()["quality_report"] is None


@pytest.mark.pg_only
class TestPackageAccessRequestsSmoke:
    def _setup(self, s, registered_table_both, destination, monkeypatch):
        from cryptography.fernet import Fernet

        from src.repositories import table_registry_repo

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        c, h = s["client"], _admin_headers(s)
        table_id = registered_table_both["table_id"]
        policy = "SELECT * FROM smoke_orders WHERE list_contains($user_groups, 'finance')"
        table_registry_repo().set_access_policy(table_id, policy, None, "admin1")
        pkg = c.post("/api/admin/data-packages", json={"slug": "orders-pkg", "name": "Orders"}, headers=h).json()
        assert c.post(f"/api/admin/data-packages/{pkg['id']}/tables", json={"table_id": table_id}, headers=h).is_success
        readers = c.post("/api/admin/groups", json={"name": "readers"}, headers=h).json()["id"]
        assert c.post(f"/api/admin/groups/{readers}/members", json={"email": "analyst@test.com"}, headers=h).is_success
        grant = {"group_id": readers, "resource_type": "data_package", "resource_id": pkg["id"]}
        assert c.post("/api/admin/grants", json=grant, headers=h).status_code == 201
        sections = {
            "features": {"package_access_requests": True},
            "access_policies": {"enabled": True},
            "access_requests": {
                "destination": destination,
                "url_template": "https://tickets.example.org/new?package={package}&slug={package_slug}&table={table}&who={user_email}&why={reason}",
                "webhook_url": "https://hooks.example.org/access",
            },
        }
        assert c.post("/api/admin/server-config", json={"sections": sections}, headers=h).status_code == 200
        monkeypatch.setattr("app.services.package_access_requests.time.sleep", lambda _s: None)
        return c, h, pkg, table_id

    def _detail(self, c, s):
        r = c.get("/api/data-packages/orders-pkg/detail", headers=_analyst_headers(s))
        assert r.status_code == 200, r.text
        return r.json()

    def test_url_destination_opens_the_filled_https_address(self, seeded_app_both, registered_table_both, monkeypatch):
        c, h, pkg, table_id = self._setup(seeded_app_both, registered_table_both, "url", monkeypatch)
        a = _analyst_headers(seeded_app_both)
        assert self._detail(c, seeded_app_both)["tables"][0]["access"]["state"] == "no_access"
        url = "/api/data-packages/orders-pkg/access-requests"
        assert c.post(url, json={"tables": ["not-a-table"]}, headers=a).status_code == 422
        made = c.post(url, json={"tables": [table_id], "reason": "need it & more"}, headers=a)
        assert made.status_code == 200, made.text
        body = made.json()
        assert body["created"] is True and body["request"]["status"] == "opened"
        assert body["url"] == (
            "https://tickets.example.org/new?package=Orders&slug=orders-pkg&table="
            f"{table_id}&who=analyst%40test.com&why=need%20it%20%26%20more"
        )
        pat = c.post("/auth/tokens", json={"name": "cli"}, headers=a)
        assert pat.status_code in (200, 201), pat.text
        token_headers = {"Authorization": f"Bearer {pat.json()['token']}"}
        again = c.post(url, json={"tables": [table_id]}, headers=token_headers).json()
        assert again["created"] is False and again["request"]["id"] == body["request"]["id"]
        assert self._detail(c, seeded_app_both)["tables"][0]["access_request"]["status"] == "opened"
        bad = {"access_requests": {"url_template": "http://tickets.example.org/{table}"}}
        assert c.post("/api/admin/server-config", json={"sections": bad}, headers=h).status_code == 422

    def test_webhook_destination_signs_retries_and_decision_never_grants(
        self, seeded_app_both, registered_table_both, monkeypatch
    ):
        c, h, pkg, table_id = self._setup(seeded_app_both, registered_table_both, "webhook", monkeypatch)
        a = _analyst_headers(seeded_app_both)
        url = "/api/data-packages/orders-pkg/access-requests"
        assert (
            c.put("/api/admin/access-requests/webhook-secret", json={"value": "s" * 24}, headers=h).status_code == 204
        )
        sent = []

        def fake_post(target, secret, payload, timeout_s=None):
            sent.append((target, secret, payload))
            if len(sent) < 3:
                raise OSError("down")
            return 200, b'{"request_id": "REQ-7", "status_url": "https://tickets.example.org/REQ-7"}'

        monkeypatch.setattr("app.chat.webhook_delivery.post_signed_for_answer", fake_post)
        made = c.post(url, json={"tables": [table_id], "reason": "quarter close"}, headers=a)
        assert made.status_code == 200, made.text
        assert len(sent) == 3 and sent[0][0] == "https://hooks.example.org/access" and sent[0][1] == "s" * 24
        assert set(sent[0][2]) == {"package_id", "tables", "user", "reason", "requested_at"}
        assert sent[0][2]["user"] == "analyst@test.com" and sent[0][2]["tables"] == [table_id]
        assert made.json()["request"]["receiver_request_id"] == "REQ-7"
        assert made.json()["request"]["status_url"] == "https://tickets.example.org/REQ-7"
        shown = self._detail(c, seeded_app_both)["tables"][0]["access_request"]
        assert shown["status"] == "pending" and shown["receiver_request_id"] == "REQ-7"

        decision = "/api/admin/data-packages/access-requests/decision"
        assert c.post(decision, json={"request_id": "REQ-7", "decision": "declined"}, headers=a).status_code == 403
        done = c.post(decision, json={"request_id": "REQ-7", "decision": "declined", "note": "Ask finance"}, headers=h)
        assert done.status_code == 200, done.text
        detail = self._detail(c, seeded_app_both)["tables"][0]
        assert detail["access"]["state"] == "no_access"
        assert (
            detail["access_request"]["status"] == "declined"
            and detail["access_request"]["decision_note"] == "Ask finance"
        )
        assert c.post(decision, json={"request_id": "REQ-7", "decision": "approved"}, headers=h).status_code == 409
        again = c.post(url, json={"tables": [table_id]}, headers=a)
        assert again.status_code == 200, again.text
        assert again.json()["created"] is True and len(again.json()["requests"]) == 1

    def test_failed_delivery_is_readable_and_access_clears_the_request(
        self, seeded_app_both, registered_table_both, monkeypatch
    ):
        c, h, pkg, table_id = self._setup(seeded_app_both, registered_table_both, "webhook", monkeypatch)
        a = _analyst_headers(seeded_app_both)
        c.put("/api/admin/access-requests/webhook-secret", json={"value": "s" * 24}, headers=h)
        url = "/api/data-packages/orders-pkg/access-requests"

        def refused(target, secret, payload, timeout_s=None):
            raise ValueError("refused")

        monkeypatch.setattr("app.chat.webhook_delivery.post_signed_for_answer", refused)
        failed = c.post(url, json={"tables": [table_id]}, headers=a)
        assert failed.status_code == 502 and failed.json()["detail"]["code"] == "access_request_delivery_failed"
        assert self._detail(c, seeded_app_both)["tables"][0]["access_request"] is None

        monkeypatch.setattr(
            "app.chat.webhook_delivery.post_signed_for_answer", lambda *args, **kw: (200, b'{"request_id": "R-1"}')
        )
        assert c.post(url, json={"tables": [table_id]}, headers=a).status_code == 200
        group = c.post("/api/admin/groups", json={"name": "finance"}, headers=h).json()["id"]
        member = c.post(f"/api/admin/groups/{group}/members", json={"email": "analyst@test.com"}, headers=h)
        assert member.status_code == 201, member.text
        cleared = self._detail(c, seeded_app_both)["tables"][0]
        assert cleared["access"] is None and cleared["access_request"] is None

    def test_off_shows_nothing_and_the_right_is_refused_for_everyone(
        self, seeded_app_both, registered_table_both, monkeypatch
    ):
        c, h, pkg, table_id = self._setup(seeded_app_both, registered_table_both, "off", monkeypatch)
        a = _analyst_headers(seeded_app_both)
        detail = self._detail(c, seeded_app_both)
        assert detail["request_access"] is None and detail["tables"][0]["access_request"] is None
        off = c.post("/api/data-packages/orders-pkg/access-requests", json={"tables": [table_id]}, headers=a)
        assert off.status_code == 404 and off.json()["detail"]["code"] == "access_requests_off"
        everyone = next(g["id"] for g in c.get("/api/admin/groups", headers=h).json() if g["name"] == "Everyone")
        grant = {
            "group_id": everyone,
            "resource_type": "data_package_access_decision",
            "resource_id": "data_package_access_decision",
        }
        assert c.post("/api/admin/grants", json=grant, headers=h).status_code == 422
        own = c.post("/api/admin/groups", json={"name": "approvers"}, headers=h).json()["id"]
        assert c.post("/api/admin/grants", json={**grant, "group_id": own}, headers=h).status_code == 201
        assert (
            c.post("/api/admin/grants", json={**grant, "group_id": own, "scope": "everyone"}, headers=h).status_code
            == 422
        )


@pytest.mark.pg_only
class TestDataAppLabelsSmoke:
    def test_label_round_trip_and_filter(self, seeded_app_both, monkeypatch):
        from app import instance_config
        from src.repositories import data_apps_repo

        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        instance_config._instance_config = None
        try:
            data_apps_repo().create(slug="labelled", name="Labelled", owner_user_id="admin1")
            data_apps_repo().create(slug="plain", name="Plain", owner_user_id="admin1")
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            put = c.put("/api/data-apps/labelled/labels", json={"add": [" Q3 ", "ops"]}, headers=h)
            assert put.status_code == 200, put.text
            assert put.json() == {"slug": "labelled", "labels": ["ops", "q3"]}
            assert c.put("/api/data-apps/labelled/labels", json={"add": ["x" * 41]}, headers=h).status_code == 400
            assert c.put("/api/data-apps/missing/labels", json={"add": ["a"]}, headers=h).status_code == 404
            assert c.get("/api/data-apps/labels", headers=h).json()["data"] == [
                {"label": "ops", "count": 1},
                {"label": "q3", "count": 1},
            ]
            listed = {a["slug"]: a for a in c.get("/api/data-apps", headers=h).json()}
            assert listed["labelled"]["my_labels"] == ["ops", "q3"]
            assert listed["plain"]["my_labels"] == []
            only = c.get("/api/data-apps", params={"label": "OPS"}, headers=h).json()
            assert [a["slug"] for a in only] == ["labelled"]
        finally:
            instance_config._instance_config = None


@pytest.mark.pg_only
class TestBrainArtifactsSmoke:
    def test_brain_toggle_and_backfill(self, seeded_app_both, monkeypatch):
        from tests.artifacts.fakes import FakeObjectStore

        monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
        monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
        monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
        monkeypatch.setattr("src.artifacts.brain.available", lambda: True)
        c = seeded_app_both["client"]
        owner, admin = _analyst_headers(seeded_app_both), _admin_headers(seeded_app_both)
        made = c.post("/api/artifacts", json={"markdown": "# Smoke\n\nbody\n", "title": "Smoke"}, headers=owner)
        assert made.status_code == 201, made.text
        artifact_id = made.json()["id"]
        assert c.patch(f"/api/artifacts/{artifact_id}", json={"status": "final"}, headers=owner).status_code == 200
        removed = c.put(f"/api/artifacts/{artifact_id}/brain", json={"added": False}, headers=owner)
        assert removed.status_code == 200, removed.text
        assert removed.json()["state"] == "declined"
        listed = c.post("/api/admin/brain-artifacts/backfill", json={"limit": 1, "dry_run": True}, headers=admin)
        assert listed.status_code == 200, listed.text
        assert {"added", "skipped_no_description", "skipped_no_description_total", "failed", "remaining"} <= set(
            listed.json()
        )
        assert c.post("/api/admin/brain-artifacts/backfill", json={}, headers=owner).status_code == 403


@pytest.mark.pg_only
class TestRecentArtifactsSmoke:
    def test_recent_artifacts_round_trip(self, seeded_app_both, monkeypatch):
        from app import switches
        from tests.artifacts.fakes import FakeObjectStore

        store = FakeObjectStore()
        real = switches.switch_value
        monkeypatch.setattr(
            switches, "switch_value", lambda name: True if name == "artifact_recently_opened" else real(name)
        )
        monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
        monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
        monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        made = c.post("/api/artifacts", json={"markdown": "# Smoke"}, headers=h)
        assert made.status_code == 201, made.text
        artifact_id = made.json()["id"]
        assert c.post(f"/api/artifacts/{artifact_id}/opened", headers=h).status_code == 204
        listed = c.get("/api/me/recent-artifacts", headers=h)
        assert listed.status_code == 200 and [i["artifact_id"] for i in listed.json()["items"]] == [artifact_id]
        assert c.get("/api/me/recent-artifacts/settings", headers=h).json()["server_retention_days"] == 90
        assert c.put("/api/me/recent-artifacts/settings", json={"retention_days": 30}, headers=h).status_code == 200
        assert (
            c.post("/api/me/recent-artifacts/remove", json={"artifact_id": artifact_id}, headers=h).status_code == 204
        )
        assert c.delete("/api/me/recent-artifacts", headers=h).status_code == 204


@pytest.mark.pg_only
class TestArtifactThumbsSmoke:
    def test_list_thumb_and_bundle_revalidation(self, seeded_app_both, monkeypatch):
        import base64
        from io import BytesIO

        from PIL import Image

        from app import switches
        from tests.artifacts.fakes import FakeObjectStore

        store = FakeObjectStore()
        real = switches.switch_value
        monkeypatch.setattr(
            switches, "switch_value", lambda name: True if name == "artifact_static_previews" else real(name)
        )
        monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
        monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
        monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
        buffer = BytesIO()
        Image.new("RGB", (1200, 630), (40, 120, 200)).save(buffer, format="PNG")
        cover = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        made = c.post("/api/artifacts", json={"markdown": "# Smoke", "cover": cover}, headers=h)
        assert made.status_code == 201, made.text
        artifact_id = made.json()["id"]
        row = next(r for r in c.get("/api/artifacts", headers=h).json()["data"] if r["id"] == artifact_id)
        assert row["thumb"]["widths"] == [720, 480, 240]
        assert row["thumb"]["placeholder"].startswith("data:image/webp;base64,")
        bundle = c.get(
            "/api/artifacts/thumbs", params={"w": 480, "ids": f"{artifact_id},{artifact_id},missing"}, headers=h
        )
        assert bundle.status_code == 200, bundle.text
        assert set(bundle.json()) == {artifact_id}
        assert bundle.headers["cache-control"] == "private, no-cache"
        assert bundle.json()[artifact_id]["sha"] == row["thumb"]["sha"]["480"]
        assert base64.b64decode(bundle.json()[artifact_id]["webp"])[8:12] == b"WEBP"
        again = c.get(
            "/api/artifacts/thumbs",
            params={"w": 480, "ids": f"missing,{artifact_id}"},
            headers={**h, "If-None-Match": bundle.headers["etag"]},
        )
        assert again.status_code == 304 and again.content == b""
        from src.repositories import audit_repo

        audited, _ = audit_repo().query(action="artifact.thumbs.read", limit=10)
        assert sorted(row["params"]["not_modified"] for row in audited) == [False, True]
        assert all(artifact_id not in str(row["params"]) for row in audited)
        anonymous = c.get("/api/artifacts/thumbs", params={"w": 480, "ids": artifact_id})
        assert anonymous.status_code == 401 and anonymous.headers["cache-control"] == "no-store"
        cover_copy = c.get(f"/api/artifacts/{artifact_id}/cover", params={"w": 480}, headers=h)
        assert cover_copy.headers["content-type"] == "image/webp"


@pytest.mark.pg_only
class TestArtifactViewerStateSmoke:
    def test_viewer_state_routes_answer(self, seeded_app_both, monkeypatch):
        from app import switches
        from tests.artifacts.fakes import FakeObjectStore

        store = FakeObjectStore()
        real = switches.switch_value
        on = {"artifact_viewer", "artifact_live_cursors"}
        monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
        monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
        monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
        monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        made = c.post("/api/artifacts", json={"markdown": "# Smoke"}, headers=h)
        assert made.status_code == 201, made.text
        base = f"/api/artifacts/{made.json()['id']}"
        status = c.get(f"{base}/data-status", params={"version": 1}, headers=h)
        assert status.status_code == 200 and status.json()["mode"] == "none", status.text
        assert status.json()["frame"]["state"] == "unknown"
        progress = c.get(f"{base}/data-progress", params={"version": 1}, headers=h)
        assert progress.status_code == 200 and progress.json() == {"state": "idle"}
        roster = c.get(f"{base}/presence", params={"version": 1}, headers=h)
        assert roster.status_code == 200 and set(roster.json()) == {
            "enabled",
            "visibility",
            "count",
            "people",
            "head_version",
        }
        choice = c.put("/api/me/artifact-live-cursors", json={"visibility": "hidden"}, headers=h)
        assert choice.status_code == 200 and choice.json() == {"visibility": "hidden"}


@pytest.mark.pg_only
class TestDataAppTrashSmoke:
    def test_trash_hides_reserves_slug_and_restores(self, seeded_app_both, monkeypatch):
        from app import instance_config
        from src.repositories import data_apps_repo

        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        instance_config._instance_config = None
        try:
            binned = data_apps_repo().create(slug="binned", name="Binned", owner_user_id="admin1")
            data_apps_repo().create_draft(parent_app_id=binned, slug="binned--zs", branch="zs", owner_user_id="admin1")
            c, admin, analyst = (
                seeded_app_both["client"],
                _admin_headers(seeded_app_both),
                _analyst_headers(seeded_app_both),
            )
            trashed = c.post("/api/data-apps/binned/trash", headers=admin)
            assert trashed.status_code == 200, trashed.text
            assert trashed.json()["trashed_at"] is not None
            from app.api.data_apps import release_op_lease, try_acquire_op_lease

            assert data_apps_repo().get_by_slug("binned--zs") is None
            for leased in ("binned--zs", "binned"):
                acquired, lease_holder = try_acquire_op_lease(leased)
                assert acquired, leased
                release_op_lease(leased, lease_holder)
            assert c.post("/api/data-apps/binned/trash", headers=admin).status_code == 200
            assert "binned" not in [a["slug"] for a in c.get("/api/data-apps", headers=admin).json()]
            in_trash = c.get("/api/data-apps", params={"trashed": "true"}, headers=admin).json()
            assert [a["slug"] for a in in_trash] == ["binned"]
            assert c.get("/api/data-apps/binned", headers=admin).json()["trashed_at"] is not None
            assert c.get("/api/data-apps/binned", headers=analyst).status_code == 404
            assert c.post("/api/data-apps/binned/restore", headers=analyst).status_code == 404
            changed = c.patch("/api/data-apps/binned", json={"description": "x"}, headers=admin)
            assert changed.status_code == 409 and changed.json()["detail"]["error"] == "data_app_trashed"
            taken = c.post("/api/data-apps", json={"slug": "binned", "name": "Other"}, headers=admin)
            assert taken.status_code == 409 and taken.json()["detail"] == "slug_in_trash"

            restored = c.post("/api/data-apps/binned/restore", headers=admin)
            assert restored.status_code == 200 and restored.json()["trashed_at"] is None
            assert c.post("/api/data-apps/binned/restore", headers=admin).status_code == 409

            assert c.post("/api/data-apps/binned/trash", headers=admin).status_code == 200
            assert c.delete("/api/data-apps/binned", headers=admin).status_code == 204
            assert c.get("/api/data-apps/binned", headers=admin).status_code == 404
            assert data_apps_repo().get_by_slug("binned", include_trashed=True) is None
        finally:
            instance_config._instance_config = None


@pytest.mark.pg_only
class TestDataAppAlertsSmoke:
    def test_alerts_round_trip(self, seeded_app_both, monkeypatch):
        from app import instance_config
        from src.repositories import data_apps_repo

        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        instance_config._instance_config = None
        try:
            data_apps_repo().create(slug="alerted", name="Alerted", owner_user_id="admin1")
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            body = c.get("/api/data-apps/alerted/alerts", headers=h).json()
            assert body["settings"]["events"] == ["deploy_succeeded", "deploy_failed", "app_error"]
            assert body["settings"]["bell"] is True
            put = c.put("/api/data-apps/alerted/alerts", json={"events": ["deploy_failed"], "bell": False}, headers=h)
            assert put.status_code == 200, put.text
            assert put.json()["settings"]["events"] == ["deploy_failed"]
            link = "https://acme.slack.com/archives/C0123ABCDEF"
            added = c.post("/api/data-apps/alerted/alerts/slack-channels", json={"channel": link}, headers=h)
            assert added.json() == {"channel_id": "C0123ABCDEF", "created": True}
            bad = c.post("/api/data-apps/alerted/alerts/slack-channels", json={"channel": "#general"}, headers=h)
            assert bad.status_code == 422
            refused = c.post(
                "/api/data-apps/alerted/alerts/webhooks", json={"url": "http://example.com/hook"}, headers=h
            )
            assert refused.status_code == 422
            for bad_url in ("https://user:pw@example.com/hook", "https://example.com:abc/hook", "https://[::1/hook"):
                hook = c.post("/api/data-apps/alerted/alerts/webhooks", json={"url": bad_url}, headers=h)
                assert hook.status_code == 422, bad_url
            assert c.delete("/api/data-apps/alerted/alerts/slack-channels/C0123ABCDEF", headers=h).status_code == 204
            assert c.get("/api/data-apps/alerted/alerts/deliveries", headers=h).json()["data"] == []
        finally:
            instance_config._instance_config = None


class TestVoiceSecretsSmoke:
    def test_round_trip(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            path = "/api/admin/voice-secrets/gemini_api_key"
            assert c.put(path, json={"value": "g" * 40}, headers=h).status_code == 200
            r = c.get("/api/admin/voice-secrets", headers=h)
            assert r.status_code == 200, r.text
            rows = {row["name"]: row for row in r.json()["secrets"]}
            assert rows["gemini_api_key"]["has_value"] is True
            assert rows["twilio_auth_token"]["has_value"] is False
            assert "g" * 40 not in r.text
            assert c.delete(path, headers=h).status_code == 204
            assert c.put("/api/admin/voice-secrets/other", json={"value": "x"}, headers=h).status_code == 400
        finally:
            _reset_ephemeral_key_for_tests()


class TestTeamsSecretsSmoke:
    def test_round_trip(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            path = "/api/admin/teams-secrets/app_password"
            assert c.put(path, json={"value": "p" * 40}, headers=h).status_code == 200
            r = c.get("/api/admin/teams-secrets", headers=h)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["secrets"] == [{"name": "app_password", "source": "vault", "has_value": True, "usable": True}]
            assert body["messaging_endpoint"].endswith("/api/teams/messages")
            assert "p" * 40 not in r.text
            assert c.delete(path, headers=h).status_code == 204
            assert c.put("/api/admin/teams-secrets/other", json={"value": "x"}, headers=h).status_code == 400
        finally:
            _reset_ephemeral_key_for_tests()


class TestGoogleChatSmoke:
    def test_key_round_trip_behind_the_switch(self, seeded_app_both, monkeypatch):
        import json

        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        assert c.get("/api/admin/google-chat", headers=h).json()["detail"] == {"kind": "google_chat_disabled"}
        switch_on = {"sections": {"google_chat": {"enabled": True}}}
        assert c.post("/api/admin/server-config", json=switch_on, headers=h).status_code == 200
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import rsa

            pem = (
                rsa.generate_private_key(public_exponent=65537, key_size=2048)
                .private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
                .decode()
            )
            path = "/api/admin/google-chat/service-account-key"
            key = {
                "type": "service_account",
                "client_email": "agnes-chat@example.iam.gserviceaccount.com",
                "private_key": pem,
                "private_key_id": "k-1",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
            bad = c.put(path, json={"value": json.dumps({**key, "token_uri": "https://evil.test/token"})}, headers=h)
            assert bad.status_code == 422 and pem not in bad.text
            not_pem = c.put(path, json={"value": json.dumps({**key, "private_key": "secret-material"})}, headers=h)
            assert not_pem.status_code == 422 and "secret-material" not in not_pem.text
            assert c.put(path, json={"value": json.dumps(key)}, headers=h).status_code == 200
            r = c.get("/api/admin/google-chat", headers=h)
            assert r.json() == {
                "enabled": True,
                "has_key": True,
                "usable": True,
                "client_email": "agnes-chat@example.iam.gserviceaccount.com",
                "key_id": "k-1",
            }
            assert "PRIVATE KEY" not in r.text
            assert c.delete(path, headers=h).status_code == 204
            assert c.get("/api/admin/google-chat", headers=h).json()["has_key"] is False
            gone = c.delete("/api/admin/google-chat/bindings/no-such-user", headers=h)
            assert gone.status_code == 404 and gone.json()["detail"] == {"kind": "user_not_found"}
        finally:
            _reset_ephemeral_key_for_tests()


class TestTeamsBindSmoke:
    def test_link_round_trip(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        if seeded_app_both["backend"] == "duckdb":
            for path in ("/api/teams/bind/preview", "/api/teams/bind"):
                r = c.post(path, json={"code": "x"}, headers=h)
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
            return
        from services.teams_bot import binding

        account = binding.TeamsAccount(tenant_id="t-1", aad_object_id="aad-1", display_name="Dana Teams")
        code = binding.issue_code(account)
        pat = TestCliAuthRescopeSmoke._mint_pat("analyst1", "analyst@test.com", surface="all")
        refused = c.post("/api/teams/bind", json={"code": code}, headers={"Authorization": f"Bearer {pat}"})
        assert refused.status_code == 403, refused.text
        preview = c.post("/api/teams/bind/preview", json={"code": code}, headers=h)
        assert preview.status_code == 200, preview.text
        assert preview.json() == {"display_name": "Dana Teams"}
        linked = c.post("/api/teams/bind", json={"code": code}, headers=h)
        assert linked.status_code == 201, linked.text
        assert binding.user_id_for("t-1", "aad-1") == "analyst1"
        assert c.post("/api/teams/bind", json={"code": code}, headers=h).status_code == 400
        assert c.post("/api/teams/bind/preview", json={"code": "nope"}, headers=h).status_code == 400


class TestTeamsMessagesSmoke:
    APP_ID = "11111111-1111-1111-1111-111111111111"
    TENANT_ID = "22222222-2222-2222-2222-222222222222"
    SERVICE_URL = "https://smba.trafficmanager.net/emea/"

    def _token(self, key, kid, service_url):
        import time

        import jwt as pyjwt

        from services.teams_bot import sigverify

        now = int(time.time())
        claims = {"aud": self.APP_ID, "iss": sigverify.BOTFRAMEWORK_ISSUER, "exp": now + 600, "serviceurl": service_url}
        return pyjwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})

    def _activity(self, tenant_id=None):
        return {
            "type": "message",
            "channelId": "msteams",
            "serviceUrl": self.SERVICE_URL,
            "conversation": {"id": "a:1", "conversationType": "personal", "tenantId": tenant_id or self.TENANT_ID},
            "from": {"id": "29:1", "aadObjectId": "aad-7", "name": "Dana Teams"},
            "recipient": {"id": "28:bot"},
            "text": "hello",
        }

    def test_activity_round_trip(self, seeded_app_both, monkeypatch):
        import json

        from cryptography.hazmat.primitives.asymmetric import rsa
        from jwt.algorithms import RSAAlgorithm

        from services.teams_bot import events, sender, sigverify

        c, admin = seeded_app_both["client"], _admin_headers(seeded_app_both)
        path = "/api/teams/messages"
        assert c.post(path, json=self._activity()).status_code == 503
        ids = {"sections": {"teams": {"app_id": self.APP_ID, "tenant_id": self.TENANT_ID}}}
        assert c.post("/api/admin/server-config", json=ids, headers=admin).status_code == 200
        assert c.post(path, json=self._activity()).status_code == 401

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(RSAAlgorithm.to_jwk(key.public_key())) | {"kid": "k1", "endorsements": ["msteams"]}
        monkeypatch.setitem(sigverify._JWKS_CACHE, "k1", jwk)
        scheduled, sent = [], []
        monkeypatch.setattr(events, "schedule", scheduled.append)

        async def capture(service_url, conversation_id, text):
            sent.append(text)
            return True

        monkeypatch.setattr(sender, "send_text", capture)

        import httpx

        def connector(request):
            if request.url.host == "login.microsoftonline.com":
                return httpx.Response(200, json={"access_token": "bot-token", "expires_in": 3600})
            if request.url.path == "/emea/v3/conversations/a:1/members/29:1":
                return httpx.Response(200, json={"id": "29:1", "name": "Dana Teams"})
            return httpx.Response(404)

        monkeypatch.setattr(sender, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(connector)))
        sender.forget_token()
        signed = {"Authorization": f"Bearer {self._token(key, 'k1', self.SERVICE_URL)}"}
        moved = {"Authorization": f"Bearer {self._token(key, 'k1', 'https://smba.trafficmanager.net/amer/')}"}
        assert c.post(path, json=self._activity(), headers=moved).status_code == 401
        webchat = self._activity() | {"channelId": "webchat"}
        assert c.post(path, json=webchat, headers=signed).status_code == 401
        if seeded_app_both["backend"] == "duckdb":
            refused = c.post(path, json=self._activity(), headers=signed)
            assert refused.status_code == 501 and refused.json()["error"] == "requires_postgres_backend"
            return
        assert c.post(path, json=self._activity(), headers=signed).status_code == 503
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            password = c.put("/api/admin/teams-secrets/app_password", json={"value": "p" * 40}, headers=admin)
            assert password.status_code == 200
            installed = self._activity() | {
                "type": "conversationUpdate",
                "from": {"id": "29:1", "aadObjectId": "aad-7"},
                "membersAdded": [{"id": "28:bot"}],
            }
            accepted = c.post(path, json=installed, headers=signed)
            assert accepted.status_code == 202 and accepted.json() == {"ok": True}
            self._linked_after_redeem(c, path, signed, scheduled, sent, seeded_app_both)
        finally:
            sender.forget_token()
            _reset_ephemeral_key_for_tests()

    def _linked_after_redeem(self, c, path, signed, scheduled, sent, seeded):
        import asyncio

        from services.teams_bot import events

        asyncio.run(scheduled.pop())
        assert "/teams/bind#code=" in sent[-1]
        code = sent[-1].split("#code=", 1)[1].split()[0]
        linked = c.post("/api/teams/bind", json={"code": code}, headers=_analyst_headers(seeded))
        assert linked.status_code == 201, linked.text
        installed = self._activity() | {
            "type": "conversationUpdate",
            "from": {"id": "29:1", "aadObjectId": "aad-7"},
            "membersAdded": [{"id": "28:bot"}],
        }
        assert c.post(path, json=installed, headers=signed).status_code == 202
        asyncio.run(scheduled.pop())
        assert sent[-1] == events.linked_message("Agnes")
        assert c.post(path, json=self._activity(), headers=signed).status_code == 202
        asyncio.run(scheduled.pop())
        assert sent[-1] in (events.no_access_message("Agnes"), events.chat_unavailable_message())
        assert c.post(path, json=self._activity(tenant_id="other-tenant"), headers=signed).status_code == 202
        assert c.post(path, json=self._activity() | {"type": "typing"}, headers=signed).status_code == 202
        assert scheduled == [] and len(sent) == 3


class TestPhoneNumbersSmoke:
    def test_status_shapes(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        responses = {
            "numbers": c.get("/api/me/phone-numbers", headers=h),
            "calls": c.get("/api/me/phone-calls", headers=h),
            "verify": c.post("/api/me/phone-numbers/missing/verify", json={"code": "123456"}, headers=h),
            "delete": c.delete("/api/me/phone-numbers/missing", headers=h),
            "report": c.post("/api/me/phone-calls/missing/report", headers=h),
        }
        start = c.post("/api/me/phone-numbers", json={"number": "+420600000001"}, headers=h)
        assert start.status_code == 503 and start.json()["error"] == "voice_not_configured"
        if seeded_app_both["backend"] == "duckdb":
            assert {k: r.status_code for k, r in responses.items()} == dict.fromkeys(responses, 501)
            return
        assert responses["numbers"].json() == {"numbers": []}
        assert responses["calls"].json() == {"calls": []}
        assert responses["verify"].status_code == 410
        assert responses["delete"].status_code == 404
        assert responses["report"].status_code == 404

    def test_enrolment_refuses_a_personal_access_token(self, seeded_app_both):
        c = seeded_app_both["client"]
        pat = TestCliAuthRescopeSmoke._mint_pat("analyst1", "analyst@test.com", surface="all")
        h = {"Authorization": f"Bearer {pat}"}
        refused = {
            "start": c.post("/api/me/phone-numbers", json={"number": "+420600000001"}, headers=h),
            "verify": c.post("/api/me/phone-numbers/missing/verify", json={"code": "123456"}, headers=h),
            "delete": c.delete("/api/me/phone-numbers/missing", headers=h),
        }
        assert {k: r.status_code for k, r in refused.items()} == dict.fromkeys(refused, 403)
        listed = c.get("/api/me/phone-numbers", headers=h)
        assert listed.status_code == (501 if seeded_app_both["backend"] == "duckdb" else 200)


class TestPreferredLanguageSmoke:
    def test_round_trip(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        read = c.get("/api/me/preferences/language", headers=h)
        write = c.put("/api/me/preferences/language", json={"language": "cs"}, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert (read.status_code, write.status_code) == (501, 501)
            return
        assert read.json() == {"language": None}
        assert write.status_code == 200 and write.json() == {"language": "cs"}
        assert c.get("/api/me/preferences/language", headers=h).json() == {"language": "cs"}
        assert c.put("/api/me/preferences/language", json={"language": "xx"}, headers=h).status_code == 422


class TestArtifactCommentEmailsSmoke:
    def test_closed_while_switched_off(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        read = c.get("/api/me/preferences/artifact-comment-emails", headers=h)
        write = c.put(
            "/api/me/preferences/artifact-comment-emails", json={"artifact_comment_emails": "none"}, headers=h
        )
        assert (read.status_code, write.status_code) == (409, 409)


class TestApprovalLevelSmoke:
    def test_round_trip_behind_the_switch(self, seeded_app_both, monkeypatch):
        from app import switches

        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get("/api/me/preferences/approval-level", headers=h).status_code == 404
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "approval_levels" or real(name))
        read = c.get("/api/me/preferences/approval-level", headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert read.status_code == 501
            return
        assert read.json() == {"level": "ask", "limit": "except_critical", "effective": "ask"}
        write = c.put("/api/me/preferences/approval-level", json={"level": "except_critical"}, headers=h)
        assert write.json() == {"level": "except_critical", "limit": "except_critical", "effective": "except_critical"}
        assert c.put("/api/me/preferences/approval-level", json={"level": "everything"}, headers=h).status_code == 400
        assert c.put("/api/me/preferences/approval-level", json={"level": "yolo"}, headers=h).status_code == 422
        missing = c.put("/api/me/preferences/approval-level/agents/nope", json={"level": "everything"}, headers=h)
        assert missing.status_code == 404


class TestPeopleAndCapabilitiesSmoke:
    def test_round_trip(self, seeded_app_both):
        c, admin, analyst = (
            seeded_app_both["client"],
            _admin_headers(seeded_app_both),
            _analyst_headers(seeded_app_both),
        )
        switches = {"sections": {"features": {"people": True}}}
        assert c.post("/api/admin/server-config", json=switches, headers=admin).status_code == 200
        reads = {
            "people": c.get("/api/directory/people", params={"q": "analyst"}, headers=analyst),
            "units": c.get("/api/directory/units", headers=analyst),
            "lines": c.get("/api/directory/reporting-lines", headers=analyst),
            "groups": c.get("/api/directory/groups", headers=analyst),
            "group": c.get("/api/directory/groups/nope", headers=analyst),
            "route": c.get("/api/directory/route", params={"topic": "analyst"}, headers=analyst),
            "resolve": c.get("/api/directory/resolve", params={"address": "manager:analyst@test.com"}, headers=analyst),
            "changes": c.get("/api/directory/changes", headers=analyst),
            "job": c.get("/api/directory/me/job-description", headers=analyst),
            "help": c.get("/api/v1/help-records", headers=analyst),
            "find": c.get("/api/directory/capabilities", params={"q": "refund"}, headers=analyst),
            "mine": c.get("/api/directory/me/capabilities", headers=analyst),
            "evidence": c.get("/api/v1/capability-evidence/unknown", headers=analyst),
            "corrections": c.get("/api/admin/directory/corrections", headers=admin),
            "orphans": c.get("/api/admin/directory/orphans", headers=admin),
            "differences": c.get("/api/admin/directory/differences", headers=admin),
            "unmatched": c.get("/api/admin/directory/unmatched", headers=admin),
            "departed": c.get("/api/admin/directory/departed", headers=admin),
            "main_source": c.get("/api/admin/directory/main-source", headers=admin),
            "main_preview": c.post("/api/admin/directory/main-source/preview", json={"source": None}, headers=admin),
            "only": c.get("/api/admin/directory/only-in-provider", headers=admin),
            "notices": c.get("/api/admin/directory/provider-notices", headers=admin),
            "alias": c.post(
                "/api/admin/directory/people/analyst@test.com/aliases",
                json={"email": "ana.old@test.com"},
                headers=admin,
            ),
            "unalias": c.delete("/api/admin/directory/people/analyst@test.com/aliases/ana.old@test.com", headers=admin),
            "link": c.post("/api/admin/directory/people/analyst@test.com/link", json={}, headers=admin),
            "unlink": c.delete("/api/admin/directory/people/analyst@test.com/link", headers=admin),
            "photo": c.get("/api/directory/people/analyst@test.com/photo", headers=analyst),
            "edit": c.patch("/api/admin/directory/people/analyst@test.com", json={"title": "Lead"}, headers=admin),
            "release": c.delete("/api/admin/directory/people/analyst@test.com/edits/title", headers=admin),
            "rank": c.patch("/api/admin/directory/sources/hr", json={"rank": 1}, headers=admin),
            "plan": c.post(
                "/api/admin/directory/sources/hr/imports",
                json={"rows": [{"email": "analyst@test.com", "unit": "Data"}]},
                headers=admin,
            ),
            "history": c.get("/api/admin/directory/sources/hr/imports", headers=admin),
            "absences": c.put(
                "/api/admin/directory/sources/hr/absences",
                json={"rows": [{"email": "analyst@test.com", "start_date": "2026-01-05", "end_date": "2026-01-09"}]},
                headers=admin,
            ),
        }
        if seeded_app_both["backend"] == "duckdb":
            for r in reads.values():
                assert r.status_code == 501, r.text
            return
        for name in (
            "people",
            "units",
            "lines",
            "groups",
            "route",
            "changes",
            "job",
            "help",
            "find",
            "mine",
            "corrections",
            "orphans",
            "differences",
            "unmatched",
            "departed",
            "main_source",
            "main_preview",
            "only",
            "notices",
            "absences",
        ):
            assert reads[name].status_code == 200, (name, reads[name].text)
        assert reads["resolve"].status_code in (200, 404), reads["resolve"].text
        assert reads["group"].status_code == 404
        assert reads["group"].json()["detail"]["error"] == "people_group_not_found"
        assert reads["alias"].status_code == 200 and reads["unalias"].status_code == 200
        assert reads["link"].status_code == 422 and reads["unlink"].status_code in (200, 404)
        assert reads["photo"].status_code == 404
        assert reads["edit"].status_code == 200, reads["edit"].text
        assert reads["edit"].json()["record"]["title"] == "Lead"
        assert reads["release"].status_code == 200, reads["release"].text
        assert reads["release"].json()["edits"] == []
        assert (reads["rank"].status_code, reads["rank"].json()["detail"]["error"]) == (
            404,
            "directory_source_not_found",
        )
        assert (reads["plan"].status_code, reads["history"].status_code) == (201, 200)
        plan_id = reads["plan"].json()["plan_id"]
        imports = f"/api/admin/directory/sources/hr/imports/{plan_id}"
        assert c.get(imports, headers=admin).status_code == 200
        assert c.post(f"{imports}/apply", json={}, headers=admin).status_code == 200
        reverted = c.post(f"{imports}/revert", headers=admin)
        assert reverted.status_code == 201, reverted.text
        removed = c.delete("/api/admin/directory/sources/hr", headers=admin)
        assert (removed.status_code, removed.json()["removed_count"]) == (200, 1)
        assert isinstance(reads["people"].json()["data"], list)
        assert isinstance(reads["units"].json()["units"], list)
        assert isinstance(reads["lines"].json()["nodes"], list)
        assert reads["evidence"].status_code == 404
        assert reads["evidence"].json()["detail"]["error"] == "capability_evidence_not_found"
        job = {"text": "I answer for refunds.", "responsibilities": [{"text": "Refunds"}]}
        assert c.put("/api/directory/me/job-description", json=job, headers=analyst).status_code == 200
        declared = c.post("/api/directory/me/capabilities", json={"name": "Refund disputes"}, headers=analyst)
        assert declared.status_code == 201, declared.text
        assert declared.json()["state"] == "declared"
        found = c.get("/api/directory/capabilities", params={"q": "refund"}, headers=analyst).json()["data"]
        assert [item["name"] for item in found] == ["Refund disputes"]
        retired = c.delete(f"/api/directory/me/capabilities/{declared.json()['id']}", headers=analyst)
        assert retired.status_code == 200 and retired.json()["state"] == "retired"
        assert c.get("/api/v1/help-records", headers=analyst).json()["data"] == []


class TestAgentComputerSmoke:
    def test_closed_while_switched_off_and_read_behind_the_switch(self, seeded_app_both, monkeypatch):
        import uuid

        from src.repositories import agents_repo

        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        agents_repo().create(
            id=str(uuid.uuid4()), owner_user_id="analyst1", name="Smoke Watch", slug="smoke-watch", status="ready"
        )
        base = "/api/v1/agents/smoke-watch/computer"
        off = c.get(base, headers=h)
        assert (off.status_code, off.json()["detail"]) == (404, "computers_disabled")
        monkeypatch.setattr("src.computers.config.switch_value", lambda name: name == "computers")
        read = c.get(base, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert read.status_code == 501
            return
        assert read.json() == {"computer": None, "source": "owner_default", "view_path": None}
        assert c.get("/api/v1/agents/nope/computer", headers=h).status_code == 404
        hibernate = c.post(f"{base}/hibernate", headers=h)
        assert (hibernate.status_code, hibernate.json()["detail"]) == (404, "computer_not_found")


class TestComputerLoginsSmoke:
    def test_closed_while_switched_off_and_round_trips_behind_the_switches(self, seeded_app_both, monkeypatch):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        off = c.get("/api/v1/computers/x/logins", headers=h)
        assert (off.status_code, off.json()["detail"]) == (404, "computers_disabled")
        monkeypatch.setattr(
            "src.computers.config.switch_value",
            lambda name: name in ("computers", "computer_browser"),
        )
        if seeded_app_both["backend"] == "duckdb":
            assert c.get("/api/v1/computers/x/logins", headers=h).status_code == 501
            return
        from cryptography.fernet import Fernet

        from src.repositories import computers_repo

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        row = computers_repo().create("analyst1", "smoke box", "vm", "agnes-computer/1", 2, 4096, 20, False)
        base = f"/api/v1/computers/{row['id']}/logins"
        assert c.get(base, headers=h).json() == []
        added = c.post(base, json={"origin": "Example.com", "username": "me", "password": "s3cret-pass"}, headers=h)
        assert added.status_code == 201
        assert added.json()["origin"] == "https://example.com"
        assert "s3cret-pass" not in added.text
        listed = c.get(base, headers=h)
        assert [r["username"] for r in listed.json()] == ["me"] and "s3cret-pass" not in listed.text
        assert c.get(f"{base}/check", headers=h).json()["connected"] is False
        assert c.post(f"{base}/fill", json={"site": "example.com"}, headers=h).status_code == 403
        assert c.delete(f"{base}/{added.json()['id']}", headers=h).status_code == 204
        assert c.delete(f"{base}/{added.json()['id']}", headers=h).status_code == 404


class TestComputerTeachSmoke:
    def test_closed_while_switched_off_and_records_behind_the_switches(self, seeded_app_both, monkeypatch):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        off = c.post("/api/v1/computers/x/teach/start", headers=h)
        assert (off.status_code, off.json()["detail"]) == (404, "computers_disabled")
        monkeypatch.setattr(
            "src.computers.config.switch_value",
            lambda name: name in ("computers", "computer_browser"),
        )
        if seeded_app_both["backend"] == "duckdb":
            assert c.get("/api/v1/computers/x/teach", headers=h).status_code == 501
            return
        from cryptography.fernet import Fernet

        from src.repositories import computers_repo

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        row = computers_repo().create("analyst1", "teach box", "vm", "agnes-computer/1", 2, 4096, 20, False)
        computers_repo().update(row["id"], status="running")
        base = f"/api/v1/computers/{row['id']}"
        refused = c.post(f"{base}/teach/start", headers=h)
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "screen_not_held")
        assert c.post(f"{base}/take-control", headers=h).status_code == 200
        started = c.post(f"{base}/teach/start", headers=h)
        assert started.status_code == 201 and started.json()["status"] == "recording"
        assert c.post(f"{base}/teach/start", headers=h).json()["detail"]["code"] == "recording_in_progress"
        empty = c.post(f"{base}/teach/stop", json={"name": "empty-task"}, headers=h)
        assert (empty.status_code, empty.json()["detail"]["code"]) == (409, "nothing_recorded")
        assert c.post(f"{base}/hand-back", headers=h).status_code == 200
        listed = c.get(f"{base}/teach", headers=h).json()
        assert [(r["id"], r["status"], r["stop_reason"]) for r in listed] == [
            (started.json()["id"], "stopped", "hand_back")
        ]
        assert c.get(f"{base}/teach/extension/poll", headers=h).status_code == 403


class TestComputerScreensSmoke:
    def test_closed_while_switched_off_and_the_store_lists_sites_only_behind_the_switch(
        self, seeded_app_both, monkeypatch
    ):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        off = c.get("/api/v1/computers/x/login-store", headers=h)
        assert (off.status_code, off.json()["detail"]) == (404, "computers_disabled")
        monkeypatch.setattr(
            "src.computers.config.switch_value",
            lambda name: name in ("computers", "computer_browser"),
        )
        if seeded_app_both["backend"] == "duckdb":
            assert c.get("/api/v1/computers/x/login-store", headers=h).status_code == 501
            return
        from cryptography.fernet import Fernet

        from src.repositories import computers_repo

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        row = computers_repo().create("analyst1", "screens box", "vm", "agnes-computer/1", 2, 4096, 20, False)
        base = f"/api/v1/computers/{row['id']}/login-store"
        assert c.get(base, headers=h).json() == {"sites": [], "captured_at": None}
        assert c.delete(base, headers=h).status_code == 204
        assert c.get(f"{base}/extension/poll", headers=h).status_code == 403
        assert c.post(f"{base}/capture", json={"sites": []}, headers=h).status_code == 403


class TestPhonePinSmoke:
    def test_round_trip(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        responses = {
            "read": c.get("/api/me/phone-pin", headers=h),
            "set": c.put("/api/me/phone-pin", json={"pin": "482913"}, headers=h),
        }
        if seeded_app_both["backend"] == "duckdb":
            for r in responses.values():
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert responses["read"].json()["is_set"] is False
        assert responses["set"].status_code == 200, responses["set"].text
        assert responses["set"].json()["is_set"] is True and "482913" not in responses["set"].text
        assert c.put("/api/me/phone-pin", json={"pin": "12"}, headers=h).status_code == 422
        assert c.delete("/api/me/phone-pin", headers=h).status_code == 204
        assert c.delete("/api/me/phone-pin", headers=h).status_code == 404

    def test_change_refuses_a_personal_access_token(self, seeded_app_both):
        c = seeded_app_both["client"]
        pat = TestCliAuthRescopeSmoke._mint_pat("analyst1", "analyst@test.com", surface="all")
        h = {"Authorization": f"Bearer {pat}"}
        assert c.put("/api/me/phone-pin", json={"pin": "482913"}, headers=h).status_code == 403
        assert c.delete("/api/me/phone-pin", headers=h).status_code == 403


class TestTwilioWebhooksSmoke:
    def test_unsigned_requests_refused(self, seeded_app_both):
        c = seeded_app_both["client"]
        form = {"CallSid": "CA" + "0" * 32, "AccountSid": "AC" + "0" * 32, "CallStatus": "completed"}
        responses = [
            c.post(path, data=form, headers={"X-Twilio-Signature": "forged"})
            for path in (
                "/api/voice/twilio/incoming",
                "/api/voice/twilio/status",
                "/api/voice/twilio/extension",
                "/api/voice/twilio/pin",
                "/api/voice/twilio/outbound/opening",
            )
        ]
        if seeded_app_both["backend"] == "duckdb":
            for r in responses:
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
            return
        for r in responses:
            assert r.status_code == 403, r.text


class TestVoiceCurrentCallSmoke:
    def test_no_active_call(self, seeded_app_both):
        c = seeded_app_both["client"]
        r = c.get("/api/v1/voice/calls/current", headers=_admin_headers(seeded_app_both))
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        assert r.json() is None


class TestCollectionFolderReindexSmoke:
    def test_a_collection_without_a_sharepoint_source_refuses_and_an_unknown_job_is_404(self, seeded_app_both):
        client, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        collection_id = client.post("/api/collections", json={"name": "Folder Reindex Smoke"}, headers=h).json()["id"]

        r = client.post(f"/api/collections/{collection_id}/folder-reindex", json={"path": "Projects"}, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"
        else:
            assert r.status_code == 404 and r.json() == {"error": "folder_not_reindexable"}
        r = client.get(f"/api/collections/{collection_id}/folder-reindex/job_unknown", headers=h)
        assert r.status_code == 404, r.text


class TestSourceCredentialsSmoke:
    def test_status_and_idempotent_disconnect(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        r = c.get("/api/source-credentials", headers=h)
        d = c.delete("/api/source-credentials/bigquery", headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"
            assert d.status_code == 501
            return
        assert r.status_code == 200, r.text
        assert [row["connection"] for row in r.json()] == ["bigquery"]
        assert d.status_code == 204


class TestOtlpHeadersSmoke:
    """The OTLP trace collector's auth headers, a ``system_secrets`` vault row
    (a frozen pre-A3 pair), so the round trip works on both backends.
    Behaviour is in tests/test_admin_otlp_headers.py."""

    _PATH = "/api/admin/observability/otlp-headers"

    def test_headers_round_trip_never_echoes_the_value(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            assert c.get(self._PATH, headers=h).json() == {"has_value": False}
            assert c.put(self._PATH, json={"value": "authorization=Bearer smoke-tok"}, headers=h).status_code == 204
            r = c.get(self._PATH, headers=h)
            assert r.status_code == 200 and r.json() == {"has_value": True}
            assert "smoke-tok" not in r.text
            assert c.delete(self._PATH, headers=h).status_code == 204
            assert c.get(self._PATH, headers=h).json() == {"has_value": False}
        finally:
            _reset_ephemeral_key_for_tests()

    def test_status_and_test_without_a_collector(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = c.get("/api/admin/observability/otlp-status", headers=h)
        assert r.status_code == 200 and r.json()["source"] is None
        r = c.post("/api/admin/observability/otlp-test", headers=h)
        assert r.status_code == 200 and r.json()["ok"] is False


class TestContentSystemsSmoke:
    @staticmethod
    def _payload(purpose: str) -> dict:
        return {
            "schema": 1,
            "skill": {"name": "smoke-review", "title": "Smoke review", "description": "A smoke-test content system."},
            "purpose": purpose,
            "sections": [{"id": "summary", "title": "Summary", "answers": "What happened?", "presence": "required"}],
            "checklist": ["The summary comes first."],
        }

    def test_read_routes(self, seeded_app_both, monkeypatch):
        from src.content_systems import starters

        monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        ref = starters.latest_versions()[0].ref
        responses = [
            c.get("/api/content-systems", headers=h),
            c.get(f"/api/content-systems/{ref}", headers=h),
            c.get(f"/api/content-systems/{ref}/page", headers=h),
            c.post("/api/content-systems/check", json={"content_system": ref, "markdown": "# Draft"}, headers=h),
        ]
        for resp in responses:
            if seeded_app_both["backend"] == "duckdb":
                assert resp.status_code == 501, resp.text
                assert resp.json()["error"] == "requires_postgres_backend"
            else:
                assert resp.status_code == 200, resp.text

    def test_store_write_routes(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.api.store.get_guardrails_enabled", lambda: False)
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        created = c.post(
            "/api/store/entities/content-system",
            json={"payload": self._payload("Say what happened in the smoke test.")},
            headers=h,
        )
        assert created.status_code == 201, created.text
        updated = c.put(
            f"/api/store/entities/{created.json()['id']}/content-system",
            json={"payload": self._payload("Say what happened in the smoke test, briefly.")},
            headers=h,
        )
        assert updated.status_code == 200, updated.text


class TestArtifactsUsageTelemetrySmoke:
    """Workspace usage telemetry admin surface. The auth-header vault row is
    ``system_secrets`` (a frozen pre-A3 pair), so its round trip works on both
    backends; status and Send test read the Postgres-only delivery state and
    answer the typed ``501`` on DuckDB. Behaviour (rate limit, partial
    success, header safety) is in tests/test_admin_artifacts_usage_telemetry.py."""

    _BASE = "/api/admin/artifacts/usage-telemetry"

    def test_headers_round_trip_never_echoes_the_value(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            path = f"{self._BASE}/headers"
            assert c.get(path, headers=h).json() == {"has_value": False}
            assert c.put(path, json={"value": "authorization=Bearer smoke-tok"}, headers=h).status_code == 204
            r = c.get(path, headers=h)
            assert r.status_code == 200 and r.json() == {"has_value": True}
            assert "smoke-tok" not in r.text
            assert c.delete(path, headers=h).status_code == 204
            assert c.get(path, headers=h).json() == {"has_value": False}
        finally:
            _reset_ephemeral_key_for_tests()

    def test_status_and_send_test(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        status = c.get(f"{self._BASE}/status", headers=h)
        sent = c.post(f"{self._BASE}/test", headers=h)
        if seeded_app_both["backend"] == "duckdb":
            for r in (status, sent):
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert status.status_code == 200, status.text
        assert {"enabled", "backlog", "paused", "rejected_records"} <= set(status.json())
        # No endpoint configured: the answer is a failed test, never an error.
        assert sent.status_code == 200, sent.text
        assert sent.json()["ok"] is False

    def test_requires_admin(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get(f"{self._BASE}/headers", headers=h).status_code == 403
        assert c.get(f"{self._BASE}/status", headers=h).status_code == 403


class TestSchedulerJobsSmoke:
    def test_lists_rows_with_last_results(self, seeded_app_both):
        import json
        from datetime import UTC, datetime

        from app.utils import get_data_dir
        from src.repositories import jobs_repo

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        state = get_data_dir() / "state"
        state.mkdir(parents=True, exist_ok=True)
        status_file = state / "scheduler_status.json"
        now = datetime.now(UTC).isoformat()
        status_file.write_text(
            json.dumps(
                {
                    "version": 1,
                    "seen_at": now,
                    "rows": [
                        {
                            "name": "jobs-prune",
                            "schedule": "every 1h",
                            "endpoint": "/api/jobs",
                            "method": "POST",
                            "kind": "jobs-prune",
                        },
                        {
                            "name": "audit-prune",
                            "schedule": "daily 05:30",
                            "endpoint": "/api/admin/run-audit-prune",
                            "method": "POST",
                        },
                        {
                            "name": "data-app-idle-reaper",
                            "schedule": "every 5m",
                            "endpoint": "/api/data-apps/reap-idle",
                            "method": "POST",
                        },
                    ],
                    "outcomes": {
                        "audit-prune": {"at": now, "ok": False, "status": 500, "error": "HTTP 500: boom"},
                        "data-app-idle-reaper": {
                            "at": now,
                            "ok": False,
                            "status": 404,
                            "error": 'HTTP 404: {"detail":"data_apps_disabled"}',
                        },
                    },
                    "failures": {
                        "audit-prune": {"at": now, "ok": False, "status": 500, "error": "HTTP 500: boom"},
                        "data-app-idle-reaper": {"at": now, "ok": False, "status": 500, "error": "HTTP 500: earlier"},
                    },
                }
            )
        )
        try:
            repo = jobs_repo()
            repo.enqueue("jobs-prune", {}, max_attempts=1)
            claimed = repo.claim_next(kinds=["jobs-prune"], worker_id="smoke")
            assert claimed is not None
            repo.fail(claimed["id"], "smoke", claimed["lease_token"], "disk full")

            r = c.get("/api/admin/scheduler/jobs", headers=h)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["reported"] is True and body["stale"] is False
            rows = {row["name"]: row for row in body["rows"]}
            assert rows["jobs-prune"]["label"] == "Job history prune"
            assert rows["jobs-prune"]["last_result"]["state"] == "failed"
            assert rows["jobs-prune"]["last_failure"]["error"] == "disk full"
            assert rows["audit-prune"]["last_failure"]["error"] == "HTTP 500: boom"
            assert rows["data-app-idle-reaper"]["last_result"]["state"] == "off"
            assert rows["data-app-idle-reaper"]["last_failure"]["error"] == "HTTP 500: earlier"
            analyst = c.get("/api/admin/scheduler/jobs", headers=_analyst_headers(seeded_app_both))
            assert analyst.status_code == 403
        finally:
            status_file.unlink(missing_ok=True)


class TestMemorySignalsSmoke:
    def test_list(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = c.get("/api/memory/signals", headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        assert set(r.json()) == {"signals", "counts"}

    def test_requires_admin(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get("/api/memory/signals", headers=h).status_code == 403


class TestBrainPagesSmoke:
    def test_hidden_while_switched_off(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get("/api/brain-pages/pages/art_x/sentences/bs_0000000000000000", headers=h).status_code == 404
        assert c.get("/api/brain-pages/pages/art_x/sentences", headers=h).status_code == 404
        assert c.get("/api/brain-pages/pages/art_x/suggestions", headers=h).status_code == 404
        assert c.get("/api/brain-pages/read", headers=h).status_code == 404

    def test_read_lists_pages_under_autopilot(self, seeded_app_both, monkeypatch):
        if seeded_app_both["backend"] == "duckdb":
            return
        monkeypatch.setattr("src.brain_pages.sync.enabled", lambda: True)
        monkeypatch.setattr("src.corporate_memory.delivery.autopilot_on", lambda: True)
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        r = c.get("/api/brain-pages/read", params={"ref": "No such page"}, headers=h)
        assert r.status_code == 200, r.text
        assert r.json() == {"page": None, "pages": []}

    def test_unknown_ids(self, seeded_app_both, monkeypatch):
        if seeded_app_both["backend"] == "duckdb":
            return
        monkeypatch.setattr("src.brain_pages.sync.enabled", lambda: True)
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get("/api/brain-pages/pages/art_x/sentences/bs_0000000000000000", headers=h).status_code == 404
        assert c.get("/api/brain-pages/pages/art_x/sentences", headers=h).status_code == 404
        assert c.get("/api/brain-pages/pages/art_x/suggestions", headers=h).status_code == 404


@pytest.mark.usefixtures("corporate_memory_on")
class TestMemoryReviewSmoke:
    def test_refused_while_corporate_memory_is_off(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.api.memory_review.delivery_enabled", lambda: False)
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = c.get("/api/memory/proposals", headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            return
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == {"code": "feature_disabled", "feature": "corporate_memory"}

    def test_lists(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        for path, key in (("/api/memory/proposals", "proposals"), ("/api/memory/items", "items")):
            r = c.get(path, headers=h)
            if seeded_app_both["backend"] == "duckdb":
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
                continue
            assert r.status_code == 200, r.text
            assert r.json()[key] == []

    def test_unknown_ids(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        responses = [
            c.get("/api/memory/proposals/prop_x", headers=h),
            c.patch("/api/memory/proposals/prop_x", json={"decision": "reject"}, headers=h),
            c.get("/api/memory/items/mem_x", headers=h),
            c.post("/api/memory/items/mem_x/retire", json={}, headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 4, [r.text for r in responses]
            assert {r.json()["error"] for r in responses} == {"requires_postgres_backend"}
        else:
            assert [r.status_code for r in responses] == [404] * 4, [r.text for r in responses]

    def test_autopilot_run_is_admin_only_and_404_while_its_switch_is_off(self, seeded_app_both, monkeypatch):
        from app import switches

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        analyst = c.post("/api/memory/autopilot/runs", json={}, headers=_analyst_headers(seeded_app_both))
        assert analyst.status_code == 403, analyst.text
        off = c.post("/api/memory/autopilot/runs", json={}, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert off.status_code == 501, off.text
            return
        assert off.status_code == 404 and off.json()["detail"]["error"] == "not_found", off.text
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "brain_autopilot" or real(name))
        monkeypatch.setattr("app.instance_config.get_memory_config", lambda: {"approval_policy": "review"})
        on = c.post("/api/memory/autopilot/runs", json={"limit": 5}, headers=h)
        assert on.status_code == 200, on.text
        assert on.json()["open"] == 0 and on.json()["results"] == []
        again = c.post("/api/memory/autopilot/runs", json={"limit": 5, "rejected": True}, headers=h)
        assert again.status_code == 200 and again.json()["open"] == 0, again.text

    def test_reach_widening_is_admin_only_and_needs_autopilot_and_everyone_reach(self, seeded_app_both, monkeypatch):
        from app import switches

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        analyst = c.post("/api/memory/autopilot/widenings", json={}, headers=_analyst_headers(seeded_app_both))
        assert analyst.status_code == 403, analyst.text
        off = c.post("/api/memory/autopilot/widenings", json={}, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert off.status_code == 501, off.text
            return
        assert off.status_code == 404 and off.json()["detail"]["error"] == "not_found", off.text
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "brain_autopilot" or real(name))
        monkeypatch.setattr("app.instance_config.get_memory_config", lambda: {"approval_policy": "review"})
        groups = c.post("/api/memory/autopilot/widenings", json={}, headers=h)
        assert groups.status_code == 409 and groups.json()["detail"]["error"] == "autopilot_reach_is_groups"
        monkeypatch.setattr("src.corporate_memory.reach.autopilot_reach", lambda: "everyone")
        dry = c.post("/api/memory/autopilot/widenings", json={"dry_run": True}, headers=h)
        assert dry.status_code == 200, dry.text
        assert dry.json()["dry_run"] is True and dry.json()["widened_items"] == 0

    def test_merge_answers_404_for_an_unknown_proposal(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        if seeded_app_both["backend"] == "duckdb":
            pytest.skip("the memory review API answers the typed 501 on DuckDB (test_lists)")
        body = {"other_id": "prop_y", "statement": "s", "expected_statement": "s", "expected_other_statement": "s"}
        r = c.post("/api/memory/proposals/prop_x/merge", json=body, headers=h)
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == {"error": "proposal_not_found"}

    def test_requires_a_curator(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        if seeded_app_both["backend"] == "duckdb":
            pytest.skip("the memory review API answers the typed 501 on DuckDB (test_lists)")
        r = c.get("/api/memory/proposals", headers=h)
        assert r.status_code == 403, r.text
        assert r.json()["detail"] == {"error": "not_a_curator"}


class TestMemoryLoopReadsSmoke:
    def test_pipeline_and_impact_answer_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        responses = [c.get("/api/memory/pipeline", headers=h), c.get("/api/memory/impact", headers=h)]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 2, [r.text for r in responses]
            return
        assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
        assert responses[1].json()["comparison"]["basis"] == "all_conversations"
        assert c.get("/api/memory/pipeline", headers=_analyst_headers(seeded_app_both)).status_code == 403

    def test_use_report_is_admin_only_and_404_while_its_switch_is_off(self, seeded_app_both, monkeypatch):

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        assert c.get("/api/memory/use-report", headers=_analyst_headers(seeded_app_both)).status_code == 403
        on = c.get("/api/memory/use-report", headers=h)
        expected = 501 if seeded_app_both["backend"] == "duckdb" else 200
        assert on.status_code == expected, on.text

    def test_use_judge_is_404_while_its_switch_is_off_and_prices_without_starting(self, seeded_app_both, monkeypatch):
        from app import switches

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        body = {"days": 30, "max_usd": 2}
        assert (
            c.post("/api/memory/use-report/judge", json=body, headers=_analyst_headers(seeded_app_both)).status_code
            == 403
        )
        assert c.post("/api/memory/use-report/judge", json=body, headers=h).status_code == 404
        assert c.get("/api/memory/use-report/judge/job_x", headers=h).status_code == 404
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "memory_use_judge" or real(name))
        priced = c.post("/api/memory/use-report/judge", json=body, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert priced.status_code == 501, priced.text
            return
        assert priced.status_code == 200 and priced.json()["started"] is False, priced.text
        assert c.post("/api/memory/use-report/judge", json={**body, "confirm": True}, headers=h).status_code == 409
        missing = c.get("/api/memory/use-report/judge/job_x", headers=h)
        assert missing.json()["detail"]["code"] == "memory_use_judge_run_not_found"
        refused = c.post("/api/jobs", json={"kind": "memory-use-judge", "payload": {}}, headers=h)
        assert refused.status_code == 400, refused.text


class TestMemoryOpenQuestionsSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        base = "/api/memory/open-questions"
        responses = [
            c.get(base, headers=h),
            c.post(f"{base}/q_x/answer", json={"answer": "yes"}, headers=h),
            c.put(f"{base}/q_x/dismissal", json={}, headers=h),
            c.delete(f"{base}/q_x/dismissal", headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 4, [r.text for r in responses]
            return
        assert [r.status_code for r in responses] == [200, 404, 404, 404], [r.text for r in responses]
        assert responses[0].json() == {"questions": [], "total": 0}
        assert c.get(base, headers=_analyst_headers(seeded_app_both)).status_code == 403


class TestMemoryQuestionDecideSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        base = "/api/memory/open-questions"
        responses = [
            c.post(f"{base}/q_x/draft", json={}, headers=h),
            c.post(f"{base}/q_x/resolution", json={"target": "decision", "text": "Yes."}, headers=h),
            c.get("/api/memory/improvements", headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 3, [r.text for r in responses]
            return
        assert [r.status_code for r in responses] == [404, 404, 200], [r.text for r in responses]
        assert [r.json()["detail"]["error"] for r in responses[:2]] == ["question_not_found"] * 2
        assert responses[2].json()["questions"] == []
        assert c.get("/api/memory/improvements", headers=_analyst_headers(seeded_app_both)).status_code == 403
        assert c.post(f"{base}/q_x/draft", json={}, headers=_analyst_headers(seeded_app_both)).status_code == 403


class TestMemoryQuestionOffersSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):

        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        pref = "/api/me/preferences/question-offers"
        from app.api import memory_question_offers

        monkeypatch.setattr(memory_question_offers, "offers_on", lambda: True)
        responses = [
            c.get(pref, headers=h),
            c.put(pref, json={"question_offers": False}, headers=h),
            c.post("/api/question-offers/ask_x/answer", json={"answer": "yes"}, headers=h),
            c.post("/api/question-offers/ask_x/not-me", headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 4, [r.text for r in responses]
            return
        assert [r.status_code for r in responses] == [200, 200, 404, 404], [r.text for r in responses]
        assert [r.json()["detail"]["error"] for r in responses[2:]] == ["ask_not_found"] * 2
        assert responses[0].json() == {"question_offers": True}
        assert c.get(pref, headers=h).json() == {"question_offers": False}
        assert c.get("/api/chat/nope/question-offer", headers=h).status_code in (403, 404)


class TestDecisionOffersSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):
        from app import switches

        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get("/api/decision-offers", headers=h).status_code == 404
        from src.company_decisions import offers

        real = switches.switch_value
        on = {"corporate_memory_v2", "company_decisions", "memory_decision_offers"}
        monkeypatch.setattr(switches, "switch_value", lambda name: name in on or real(name))
        monkeypatch.setattr(offers, "on", lambda: True)
        responses = [
            c.get("/api/decision-offers/do_x", headers=h),
            c.post("/api/decision-offers/do_x/answer", json={"reading": "A"}, headers=h),
            c.post("/api/decision-offers/do_x/not-sure", headers=h),
            c.post("/api/decision-offers/do_x/not-me", headers=h),
            c.get("/api/decision-offers/do_x/people", headers=h),
            c.post("/api/decision-offers/do_x/ask", json={"user_id": "nobody"}, headers=h),
            c.post("/api/decision-offers/items/oi_0000000000000000", headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 7, [r.text for r in responses]
            return
        assert [r.status_code for r in responses] == [404] * 7, [r.text for r in responses]
        assert c.get("/api/decision-offers", headers=h).json()["items"] == []
        assert c.post("/api/decision-offers/stop", json={"enabled": False}, headers=h).status_code == 200
        assert c.get("/api/decision-offers?surface=claude_code", headers=h).status_code == 404
        assert c.get("/api/chat/nope/decision-offer", headers=h).status_code in (403, 404)


class TestMemoryQuestionAsksSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):
        from src.corporate_memory import question_routing

        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        base = "/api/memory/question-asks"
        monkeypatch.setattr("app.api.memory_question_asks.asks_on", lambda: False)
        assert c.get(base, headers=h).status_code == 404
        monkeypatch.setattr(question_routing, "asks_on", lambda: True)
        monkeypatch.setattr("app.api.memory_question_asks.asks_on", lambda: True)
        responses = [
            c.get(base, headers=h),
            c.get(f"{base}/ask_x", headers=h),
            c.post(f"{base}/ask_x/answer", json={"answer": "yes"}, headers=h),
            c.post(f"{base}/ask_x/not-me", headers=h),
            c.post(f"{base}/ask_x/dismissal", json={}, headers=h),
            c.post(f"{base}/ask_x/decision-owners", json={"reason": "a partner call"}, headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 6, [r.text for r in responses]
            return
        assert [r.status_code for r in responses] == [200, 404, 404, 404, 404, 404], [r.text for r in responses]
        assert responses[0].json() == {"asks": []}


class TestMemoryOwnerDigestSmoke:
    def test_the_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):
        from src.corporate_memory import question_routing

        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        monkeypatch.setattr(question_routing, "owners_on", lambda: False)
        assert c.get("/api/memory/owner-digest", headers=h).status_code == 404
        monkeypatch.setattr(question_routing, "owners_on", lambda: True)
        response = c.get("/api/memory/owner-digest", headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert response.status_code == 501, response.text
            return
        assert (response.status_code, response.json()) == (
            200,
            {"data": [], "has_more": False, "next_cursor": None},
        ), response.text


class TestMemorySourceGapsSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        base = "/api/memory/source-gaps"
        responses = [
            c.get(base, headers=h),
            c.put(f"{base}/prop_x/domain", json={"domain_id": None}, headers=h),
            c.post(f"{base}/merge", json={"gap_ids": ["prop_x", "prop_y"]}, headers=h),
            c.post(f"{base}/domain-confirmations", json={"gap_ids": ["prop_x"]}, headers=h),
            c.post("/api/memory/open-questions/domain-confirmations", json={"question_ids": ["q_x"]}, headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 5, [r.text for r in responses]
            return
        assert [r.status_code for r in responses] == [200, 404, 404, 404, 404], [r.text for r in responses]
        assert responses[0].json()["gaps"] == []
        assert c.get(base, headers=_analyst_headers(seeded_app_both)).status_code == 403


class TestMemoryReceivedSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        responses = [
            c.get("/api/memory/received", headers=h),
            c.put("/api/memory/received/mem_x/dismissal", headers=h),
            c.delete("/api/memory/received/mem_x/dismissal", headers=h),
            c.post("/api/memory/received/mem_x/reports", json={"note": "wrong"}, headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 4, [r.text for r in responses]
            assert {r.json()["error"] for r in responses} == {"requires_postgres_backend"}
            return
        assert responses[0].status_code == 200 and responses[0].json() == {"items": []}
        assert [r.status_code for r in responses[1:]] == [404] * 3, [r.text for r in responses]


class TestBrainScoreSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        responses = [
            c.get("/api/admin/brain-score/summary", headers=h),
            c.get("/api/admin/brain-score/sets", headers=h),
            c.get("/api/admin/brain-score/definitions?q=rev", headers=h),
            c.post("/api/admin/brain-score/sets", json={"title": "Smoke"}, headers=h),
            c.get("/api/admin/brain-score/sets/bss_missing", headers=h),
            c.delete("/api/admin/brain-score/personas/bsp_missing", headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 6, [r.text for r in responses]
            assert {r.json()["error"] for r in responses} == {"requires_postgres_backend"}
            return
        assert [r.status_code for r in responses] == [200, 200, 200, 201, 404, 404], [r.text for r in responses]
        assert responses[0].json() is None
        assert responses[1].json() == {"data": [], "has_more": False, "next_cursor": None}

    def test_requires_an_admin(self, seeded_app_both):
        if seeded_app_both["backend"] == "duckdb":
            pytest.skip("the Brain Score API answers the typed 501 on DuckDB")
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        responses = [
            c.get("/api/admin/brain-score/sets", headers=h),
            c.post("/api/admin/brain-score/sets", json={"title": "A"}, headers=h),
        ]
        assert [r.status_code for r in responses] == [403, 403]


@pytest.mark.usefixtures("corporate_memory_on")
class TestMemoryChecksSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        responses = [
            c.get("/api/memory/checks", headers=h),
            c.get("/api/memory/checks/mchk_x", headers=h),
            c.post("/api/memory/proposals/prop_x/evaluations", headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 3, [r.text for r in responses]
            assert {r.json()["error"] for r in responses} == {"requires_postgres_backend"}
            return
        assert [r.status_code for r in responses] == [200, 404, 404], [r.text for r in responses]
        assert responses[0].json() == {"checks": []}
        assert responses[1].json()["detail"] == {"error": "check_not_found"}
        assert responses[2].json()["detail"] == {"error": "proposal_not_found"}

    def test_requires_a_curator(self, seeded_app_both):
        if seeded_app_both["backend"] == "duckdb":
            pytest.skip(
                "the memory review API answers the typed 501 on DuckDB (test_every_route_answers_on_both_backends)"
            )
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        responses = [
            c.get("/api/memory/checks", headers=h),
            c.get("/api/memory/checks/mchk_x", headers=h),
            c.post("/api/memory/proposals/prop_x/evaluations", headers=h),
        ]
        assert [r.status_code for r in responses] == [403] * 3, [r.text for r in responses]
        assert {r.json()["detail"]["error"] for r in responses} == {"not_a_curator"}


class TestSemanticAnnotationsSmoke:
    COVERED_ROUTES = {
        "POST /api/admin/semantic-findings",
        "GET /api/admin/semantic-annotations",
        "GET /api/admin/semantic-annotations/{annotation_id}",
        "GET /api/semantic-models/{slug}/annotations",
    }

    def test_reads(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: True)
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        assert c.get("/api/semantic-models/missing/annotations", headers=h).status_code == 404
        responses = [
            c.get("/api/admin/semantic-annotations", headers=h),
            c.get("/api/admin/semantic-annotations/sann_missing", headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 2, [r.text for r in responses]
            assert {r.json()["error"] for r in responses} == {"requires_postgres_backend"}
            return
        assert responses[0].status_code == 200, responses[0].text
        assert responses[0].json() == {"annotations": []}
        assert responses[1].status_code == 404, responses[1].text
        assert responses[1].json()["detail"] == {"error": "annotation_not_found"}

    def test_submit_validates(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: True)
        monkeypatch.setattr("src.semantic.annotation_review.annotations_enabled", lambda: True)
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = c.post("/api/admin/semantic-findings", json={"address": "bad", "statement": "s"}, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["error"] == "invalid_address"

    def test_requires_admin(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get("/api/admin/semantic-annotations", headers=h).status_code == 403
        assert c.get("/api/admin/semantic-annotations/sann_missing", headers=h).status_code == 403
        r = c.post("/api/admin/semantic-findings", json={"address": "x#y", "statement": "s"}, headers=h)
        assert r.status_code == 403, r.text


class TestArtifactsStoreProbeSmoke:
    def test_probe_answers_a_status_and_never_a_500(self, seeded_app_both):
        c = seeded_app_both["client"]
        r = c.post("/api/admin/artifacts/store-probe", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        assert r.json()["write_checked"] is True
        assert c.post("/api/admin/artifacts/store-probe", headers=_analyst_headers(seeded_app_both)).status_code == 403


class TestArtifactsHandoverSmoke:
    _BASE = "/api/admin/artifacts"

    def test_reads_and_reassign_answer_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        pg = seeded_app_both["backend"] != "duckdb"
        listed = c.get(f"{self._BASE}/deactivated-owners", headers=h)
        owned = c.get(f"{self._BASE}/owned-by/analyst1", headers=h)
        body = {"from_user_id": "analyst1", "new_owner_user_id": "admin1"}
        moved = c.post(f"{self._BASE}/reassign", json=body, headers=h)
        if pg:
            assert (listed.status_code, owned.status_code, moved.status_code) == (200, 200, 200)
            assert set(listed.json()) >= {"data", "has_more", "next_cursor", "total_artifacts"}
            assert set(owned.json()) >= {"data", "has_more", "next_cursor", "owner", "warning_counts", "hidden_count"}
            assert set(moved.json()) >= {"results", "moved", "remaining_owned", "next_after"}
        else:
            assert {listed.status_code, owned.status_code, moved.status_code} == {501}

    def test_requires_admin(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get(f"{self._BASE}/deactivated-owners", headers=h).status_code == 403
        assert c.get(f"{self._BASE}/owned-by/analyst1", headers=h).status_code == 403
        body = {"from_user_id": "analyst1", "new_owner_user_id": "admin1"}
        assert c.post(f"{self._BASE}/reassign", json=body, headers=h).status_code == 403


class TestArtifactsOverviewSmoke:
    _BASE = "/api/admin/artifacts"

    @pytest.fixture(autouse=True)
    def _artifacts_on(self, monkeypatch):
        monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
        monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")

    def test_overview_and_interventions_answer_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        pg = seeded_app_both["backend"] != "duckdb"
        overview = c.get(f"{self._BASE}/overview", params={"section": "services"}, headers=h)
        retried = c.post(f"{self._BASE}/previews/retry-failed", json={"reason": "smoke"}, headers=h)
        if pg:
            assert (overview.status_code, retried.status_code) == (200, 200)
            assert overview.json()["section"] == "services"
            assert set(retried.json()) == {"requeued", "remaining", "cap"}
        else:
            assert {overview.status_code, retried.status_code} == {501}

    def test_requires_admin(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get(f"{self._BASE}/overview", headers=h).status_code == 403
        assert c.post(f"{self._BASE}/previews/retry-failed", json={"reason": "x"}, headers=h).status_code == 403
        assert c.post(f"{self._BASE}/missing/public-link/off", json={"reason": "x"}, headers=h).status_code == 403


class TestArtifactAccessRequestsSmoke:
    _BASE = "/api/artifacts/access-requests"

    @pytest.fixture(autouse=True)
    def _artifacts_on(self, monkeypatch):
        from tests.artifacts.fakes import FakeObjectStore

        monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
        monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
        monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")

    def test_duckdb_answers_typed_501_and_pg_round_trips(self, seeded_app_both):
        c, owner = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        calls = (
            ("post", self._BASE, {"json": {"share_id": "abc"}}),
            ("get", self._BASE, {}),
            ("get", f"{self._BASE}/mine?share_id=abc", {}),
            ("get", f"{self._BASE}/x", {}),
            ("post", f"{self._BASE}/x/decision", {"json": {"decision": "approve"}}),
        )
        if seeded_app_both["backend"] == "duckdb":
            for method, path, kwargs in calls:
                r = getattr(c, method)(path, headers=owner, **kwargs)
                assert r.status_code == 501, (path, r.text)
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert c.get(self._BASE, headers=owner).json() == {"items": []}
        for decision in ("approve", "decline"):
            r = c.post(f"{self._BASE}/x/decision", json={"decision": decision}, headers=owner)
            assert r.status_code == 404
        assert c.get(f"{self._BASE}/mine?share_id=abc", headers=owner).status_code == 404
        assert c.get(f"{self._BASE}/x", headers=owner).status_code == 404
        assert c.post(self._BASE, json={"share_id": "abc"}, headers=owner).status_code == 404


class TestArtifactOwnershipTransferSmoke:
    @pytest.fixture(autouse=True)
    def _artifacts_on(self, monkeypatch):
        from tests.artifacts.fakes import FakeObjectStore

        monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
        monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
        monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")

    def test_duckdb_answers_typed_501_and_pg_round_trips(self, seeded_app_both):
        c, owner = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        calls = (
            ("post", "/api/artifacts/x/ownership-transfer", {"json": {"to_email": "a@test.com"}}),
            ("get", "/api/artifacts/x/ownership-transfer", {}),
            ("get", "/api/artifact-ownership-transfers/x", {}),
            ("post", "/api/artifact-ownership-transfers/x/accept", {}),
            ("post", "/api/artifact-ownership-transfers/x/decline", {}),
            ("post", "/api/artifact-ownership-transfers/x/cancel", {}),
            ("get", "/api/me/artifact-ownership-transfers", {}),
        )
        if seeded_app_both["backend"] == "duckdb":
            for method, path, kwargs in calls:
                r = getattr(c, method)(path, headers=owner, **kwargs)
                assert r.status_code == 501, (path, r.text)
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert c.get("/api/me/artifact-ownership-transfers", headers=owner).json() == {
            "data": [],
            "has_more": False,
            "next_cursor": None,
        }
        assert c.get("/api/artifacts/x/ownership-transfer", headers=owner).json() is None
        assert (
            c.post("/api/artifacts/x/ownership-transfer", json={"to_email": "a@test.com"}, headers=owner).status_code
            == 404
        )
        for path in ("", "/accept", "/decline", "/cancel"):
            method = c.get if path == "" else c.post
            assert method(f"/api/artifact-ownership-transfers/x{path}", headers=owner).status_code == 404, path


class TestDataAppOwnershipOfferSmoke:
    @pytest.fixture(autouse=True)
    def _apps_on(self, seeded_app_both):
        import yaml

        from app import instance_config

        state_dir = seeded_app_both["data_dir"] / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
        instance_config._instance_config = None

    def test_duckdb_answers_typed_501_and_pg_round_trips(self, seeded_app_both):
        c, owner = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        listing = ("get", "/api/data-app-ownership-offers")
        answers = (
            ("post", "/api/data-app-ownership-offers/x/accept"),
            ("post", "/api/data-app-ownership-offers/x/decline"),
            ("post", "/api/data-app-ownership-offers/x/cancel"),
        )
        if seeded_app_both["backend"] == "duckdb":
            for method, path in (listing, *answers):
                r = getattr(c, method)(path, headers=owner)
                assert r.status_code == 501, (path, r.text)
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert c.get("/api/data-app-ownership-offers", headers=owner).json() == {
            "data": [],
            "has_more": False,
            "next_cursor": None,
        }
        for method, path in answers:
            assert getattr(c, method)(path, headers=owner).status_code == 404, path
        nothing = c.get("/api/data-apps/nope/ownership-offers", headers=owner)
        assert nothing.status_code == 200 and nothing.json() == []
        refused = c.post("/api/data-apps/nope/ownership-offers", json={"to_email": "a@test.com"}, headers=owner)
        assert refused.status_code == 404


class TestArtifactPageContextSmoke:
    @pytest.fixture(autouse=True)
    def _artifacts_on(self, monkeypatch):
        from tests.artifacts.fakes import FakeObjectStore

        monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
        monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
        monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")

    def test_unknown_artifact(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/artifacts/missing/page-context", headers=_analyst_headers(seeded_app_both)
        )
        assert r.status_code == (501 if seeded_app_both["backend"] == "duckdb" else 404), r.text


class TestArtifactsStoreCredentialsSmoke:
    _PATH = "/api/admin/artifacts/store-credentials"

    def test_round_trip_never_echoes_a_value(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            r = c.get(self._PATH, headers=h)
            assert r.status_code == 200, r.text
            assert r.json()["access_key_set"] is False and r.json()["secret_key_set"] is False
            r = c.put(self._PATH, json={"access_key": "smoke-ak", "secret_key": "smoke-sk"}, headers=h)
            assert r.status_code == 200, r.text
            assert r.json()["source"] == "vault"
            assert "smoke-ak" not in r.text and "smoke-sk" not in r.text
            r = c.get(self._PATH, headers=h)
            assert r.json() == {"access_key_set": True, "secret_key_set": True, "source": "vault"}
            assert c.delete(self._PATH, headers=h).status_code == 204
            assert c.get(self._PATH, headers=h).json()["access_key_set"] is False
        finally:
            _reset_ephemeral_key_for_tests()

    def test_requires_admin(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get(self._PATH, headers=h).status_code == 403
        assert c.put(self._PATH, json={"access_key": "a", "secret_key": "b"}, headers=h).status_code == 403
        assert c.delete(self._PATH, headers=h).status_code == 403


class TestJiraSecretsSmoke:
    """The Jira connector's vault-backed secrets. Status + shape on both
    backends: ``system_secrets`` is a frozen pre-A3 pair."""

    def test_round_trip(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        monkeypatch.delenv("JIRA_API_TOKEN", raising=False)
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            path = "/api/admin/jira-secrets/api_token"
            assert c.put(path, json={"value": "jira-token-value"}, headers=h).status_code == 204
            r = c.get("/api/admin/jira-secrets", headers=h)
            assert r.status_code == 200, r.text
            rows = {row["name"]: row for row in r.json()["secrets"]}
            assert rows["api_token"]["source"] == "vault"
            assert {row["name"] for row in r.json()["settings"]} >= {"domain", "email"}
            assert "jira-token-value" not in r.text
            assert c.delete(path, headers=h).status_code == 204
        finally:
            _reset_ephemeral_key_for_tests()


class TestGroupSourcesSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.auth.group_sources import okta
        from app.auth.group_sources.okta_client import OktaClient
        from app.secrets_vault import _reset_ephemeral_key_for_tests
        from tests._fake_okta import FakeOkta

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        c, h, backend = seeded_app_both["client"], _admin_headers(seeded_app_both), seeded_app_both["backend"]
        base = "/api/admin/group-sources/okta"
        calls = [
            ("GET", base, None),
            ("PUT", f"{base}/config", {"domain": "acme.okta.com", "client_id": "0oa1"}),
            ("POST", f"{base}/key", None),
            ("POST", f"{base}/test", {}),
            ("PUT", f"{base}/state", {"enabled": True}),
            ("PUT", f"{base}/state", {"enabled": False}),
            ("GET", f"{base}/bindings", None),
            ("DELETE", f"{base}/bindings/u-missing", None),
        ]
        try:
            for method, path, body in calls:
                resp = c.request(method, path, json=body, headers=h)
                if backend == "duckdb":
                    assert resp.status_code == 501, (method, path, resp.text)
                    assert resp.json()["error"] == "requires_postgres_backend", (method, path)
                    continue
                assert resp.status_code in (200, 204, 404), (method, path, resp.text)
                if path.endswith("/key"):
                    fake = FakeOkta(public_jwk=resp.json()["public_jwk"])
                    okta.set_client_factory(
                        lambda domain, client_id, key, fake=fake: OktaClient(domain, client_id, key, http=fake.client())
                    )
        finally:
            okta.set_client_factory(None)
            _reset_ephemeral_key_for_tests()

    def test_every_entra_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.auth.group_sources import entra
        from app.auth.group_sources.entra_client import GraphClient
        from app.secrets_vault import _reset_ephemeral_key_for_tests
        from tests._fake_graph import FakeGraph

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        fake = FakeGraph()
        entra.set_client_factory(
            lambda tenant, client_id, secret: GraphClient(tenant, client_id, secret, http=fake.client())
        )
        c, h, backend = seeded_app_both["client"], _admin_headers(seeded_app_both), seeded_app_both["backend"]
        base = "/api/admin/group-sources/entra"
        calls = [
            ("GET", base, None),
            ("PUT", f"{base}/config", {"tenant_id": fake.tenant_id, "client_id": fake.client_id}),
            ("PUT", f"{base}/client-secret", {"value": fake.client_secret}),
            ("POST", f"{base}/test", {}),
            ("PUT", f"{base}/state", {"enabled": True}),
            ("PUT", f"{base}/state", {"enabled": False}),
            ("GET", f"{base}/bindings", None),
            ("DELETE", f"{base}/bindings/u-missing", None),
            ("DELETE", f"{base}/client-secret", None),
        ]
        try:
            for method, path, body in calls:
                resp = c.request(method, path, json=body, headers=h)
                if backend == "duckdb":
                    assert resp.status_code == 501, (method, path, resp.text)
                    assert resp.json()["error"] == "requires_postgres_backend", (method, path)
                    continue
                assert resp.status_code in (200, 204, 404), (method, path, resp.text)
        finally:
            entra.set_client_factory(None)
            _reset_ephemeral_key_for_tests()

    def test_every_google_group_source_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app import switches
        from app.secrets_vault import _reset_ephemeral_key_for_tests

        original = switches.switch_value
        monkeypatch.setattr(
            switches, "switch_value", lambda name: True if name == "google_group_source" else original(name)
        )
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        c, h, backend = seeded_app_both["client"], _admin_headers(seeded_app_both), seeded_app_both["backend"]
        base = "/api/admin/group-sources/google"
        calls = [
            ("GET", base, None),
            ("PUT", f"{base}/config", {"subject": "boss@example.com"}),
            ("PUT", f"{base}/service-account-key", {"value": "{}"}),
            ("DELETE", f"{base}/service-account-key", None),
            ("POST", f"{base}/test", {}),
            ("PUT", f"{base}/state", {"enabled": False}),
        ]
        try:
            for method, path, body in calls:
                resp = c.request(method, path, json=body, headers=h)
                if backend == "duckdb":
                    assert resp.status_code == 501, (method, path, resp.text)
                    assert resp.json()["error"] == "requires_postgres_backend", (method, path)
                    continue
                assert resp.status_code in (200, 204, 422), (method, path, resp.text)
        finally:
            _reset_ephemeral_key_for_tests()


class TestKeboolaLoginProjectsSmoke:
    """Select-mode Keboola project import surface. Depth per this file's
    contract: status + top-level shape. The default mode is ``disabled``,
    so the GET answers an empty discovery and the POST refuses with the
    mode conflict — deterministic on both backends with no Keboola config."""

    def test_projects_listing_default_mode(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/auth/keboola/projects", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["mode"] == "disabled"
        assert body["discovery_available"] is False
        assert body["projects"] == []

    def test_projects_listing_requires_auth(self, seeded_app_both):
        assert seeded_app_both["client"].get("/api/auth/keboola/projects").status_code == 401

    def test_import_outside_select_mode_conflicts(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/auth/keboola/projects",
            json={"project_ids": ["1"]},
            headers=_analyst_headers(seeded_app_both),
        )
        assert r.status_code == 409, r.text


class TestCliAuthRescopeSmoke:
    """v106 — the `agnes init --as-admin` opt-up endpoint."""

    @staticmethod
    def _mint_pat(user_id: str, email: str, *, surface: str = "stack") -> str:
        import hashlib
        import uuid

        from app.auth.jwt import create_access_token
        from src.repositories import access_token_repo

        tid = str(uuid.uuid4())
        jwt = create_access_token(user_id=user_id, email=email, token_id=tid, typ="pat", omit_exp=True)
        access_token_repo().create(
            id=tid,
            user_id=user_id,
            name="smoke-rescope",
            token_hash=hashlib.sha256(jwt.encode()).hexdigest(),
            prefix=tid[:8],
            surface=surface,
        )
        return jwt

    def test_admin_pat_rescopes_to_full_surface(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.api.cli_auth.elevation_mode", lambda: "self")
        pat = self._mint_pat("admin1", "admin@test.com", surface="stack")
        r = seeded_app_both["client"].post(
            "/cli/auth/rescope-surface",
            headers={"Authorization": f"Bearer {pat}"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["surface"] == "all"
        assert body["token"]
        # The minted row must be surface='all' (auditable in /auth/tokens).
        from app.auth.jwt import verify_token
        from src.repositories import access_token_repo

        jti = (verify_token(body["token"]) or {}).get("jti")
        assert access_token_repo().get_by_id(jti)["surface"] == "all"

    def test_analyst_pat_denied(self, seeded_app_both):
        pat = self._mint_pat("analyst1", "analyst@test.com", surface="stack")
        r = seeded_app_both["client"].post(
            "/cli/auth/rescope-surface",
            headers={"Authorization": f"Bearer {pat}"},
        )
        assert r.status_code == 403, r.text

    def test_session_token_denied(self, seeded_app_both):
        # Admin SESSION credential must be refused — rescope is PAT-only.
        r = seeded_app_both["client"].post(
            "/cli/auth/rescope-surface",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# Health / Version
# ---------------------------------------------------------------------------


class TestHealthSmoke:
    def test_health(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/health")
        assert r.status_code == 200

    def test_health_detailed(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/health/detailed", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        assert "status" in body
        assert "services" in body

    def test_version(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/version")
        assert r.status_code == 200
        assert "version" in r.json()


# ---------------------------------------------------------------------------
# Health probes (LB liveness/readiness — unauthenticated, app/api/health_probes.py)
# ---------------------------------------------------------------------------


class TestHealthProbesSmoke:
    def test_healthz(self, seeded_app_both):
        r = seeded_app_both["client"].get("/healthz")
        assert r.status_code == 200
        assert r.json() == {"status": "alive"}

    def test_readyz(self, seeded_app_both):
        # The write-canary runs on a background timer, not per request, so a
        # fresh app either hasn't run it yet (ReadinessState defaults to
        # ready) or has recorded canary results already — either way the
        # only valid outcomes are 200 (ready) or 503 (not ready).
        r = seeded_app_both["client"].get("/readyz")
        assert r.status_code in (200, 503), r.text
        body = r.json()
        assert body["status"] in ("ready", "not_ready")
        assert "failed_checks" in body
        assert "canary_ready" in body

    def test_canary_write_path(self, seeded_app_both):
        # /readyz's 200-or-503 assertion above tolerates a permanently failing
        # canary, so it can't catch a broken write path on its own. Call the
        # canary directly against the active backend (DuckDB or Postgres, per
        # seeded_app_both) to assert the write genuinely succeeds — otherwise
        # a regression here would ship a /readyz that's always 503 in prod
        # while this suite stays green.
        from app.api.health_probes import _write_canary

        assert _write_canary() is True


# ---------------------------------------------------------------------------
# Metrics (Prometheus scrape endpoint — unauthenticated, app/observability/metrics.py)
# ---------------------------------------------------------------------------


class TestMetricsProbeSmoke:
    def test_metrics(self, seeded_app_both):
        r = seeded_app_both["client"].get("/metrics")
        assert r.status_code == 200
        assert "text/plain" in r.headers["content-type"]
        assert "agnes_http_requests_total" in r.text


# ---------------------------------------------------------------------------
# Me
# ---------------------------------------------------------------------------


class TestMeSmoke:
    def test_me_identity(self, seeded_app_both):
        """GET /api/me (spec §5.5, task-7-review I-2) — must answer 200 on
        both app-state backends; `external_identity` in particular touches
        a Postgres-only repo (A3) and must degrade to `None` rather than a
        500 on the DuckDB side."""
        r = seeded_app_both["client"].get("/api/me", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        assert body["is_admin"] is True
        assert "external_identity" in body

    def test_me_home_stats(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/home-stats", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_me_connections(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/connections", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        assert r.json()["is_admin"] is True

    def test_me_effective_access(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/effective-access", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert "items" in r.json()

    def test_me_super_admins(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/super-admins", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        assert r.json() == {"mode": "off", "super_admins": []}

    def test_me_onboarded(self, seeded_app_both):
        r = seeded_app_both["client"].post("/api/me/onboarded", headers=_admin_headers(seeded_app_both))
        assert r.status_code in (200, 204)

    def test_me_journey_use_anywhere(self, seeded_app_both):
        r = seeded_app_both["client"].post("/api/me/journey/use-anywhere", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        assert r.json() == {"use_anywhere": True}

    def test_me_elevation_toggle(self, seeded_app_both):
        c = seeded_app_both["client"]
        r = c.post(
            "/api/me/elevation",
            json={"paused": True},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        assert r.json()["paused"] is True
        # resume so later smoke classes see god-mode admin behavior
        r = c.post(
            "/api/me/elevation",
            json={"paused": False},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        c.cookies.delete("agnes_elevation")


class TestStudioDomainsSmoke:
    def test_list_domains(self, seeded_app_both, monkeypatch):
        monkeypatch.setenv("AGNES_STUDIO_ENABLED", "1")
        r = seeded_app_both["client"].get("/api/studio/domains", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body and all(set(d) == {"slug", "title", "subtitle"} for d in body)

    def test_get_domain(self, seeded_app_both, monkeypatch):
        monkeypatch.setenv("AGNES_STUDIO_ENABLED", "1")
        r = seeded_app_both["client"].get("/api/studio/domains/skill", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        assert r.json()["submit_directly"] is True

    def test_list_domains_403s_when_studio_disabled(self, seeded_app_both, monkeypatch):
        monkeypatch.setenv("AGNES_STUDIO_ENABLED", "0")
        r = seeded_app_both["client"].get("/api/studio/domains", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["kind"] == "studio_disabled"


# ---------------------------------------------------------------------------
# Me Stats  (DuckDB analytics side — should return 200 even in PG mode)
# ---------------------------------------------------------------------------


class TestMeStatsSmoke:
    def test_stats_sessions(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/stats/sessions", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_stats_tokens(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/stats/tokens", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_stats_queries(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/stats/queries", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    @pytest.mark.parametrize("tab", ["sync", "claude-enterprise"])
    def test_stats_sync(self, seeded_app_both, tab):
        r = seeded_app_both["client"].get(f"/api/me/stats/{tab}", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


class TestUsersSmoke:
    def test_list_users(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/users", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    def test_users_summary(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/users/summary", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert set(r.json()) == {"total", "allowed_domains", "google_synced_group_count"}

    def test_get_user(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/users/admin1", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert "email" in r.json()


# ---------------------------------------------------------------------------
# Service accounts (issue #1534) — PG-only (A3 ratchet).
# ---------------------------------------------------------------------------


class TestAccountEmailChangeSmoke:
    def test_round_trip(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        body = {"email": "renamed@example.com", "dry_run": True}
        r = c.post("/api/users/analyst1/email", json=body, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        assert r.json()["dry_run"] is True
        assert r.json()["new_email"] == "renamed@example.com"


class TestAccountMergeSmoke:
    def test_round_trip(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        from src.repositories import users_repo

        users_repo().create(id="dup-smoke", email="dup-smoke@example.com", name="Duplicate")
        body = {"merged_user_id": "dup-smoke", "keep_email": "survivor", "dry_run": True}
        r = c.post("/api/users/analyst1/merge", json=body, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        assert r.json()["dry_run"] is True
        assert r.json()["merged_id"] == "dup-smoke"
        refused = c.post("/api/users/analyst1/merge", json={**body, "merged_user_id": "analyst1"}, headers=h)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "same_account"


class TestServiceAccountsSmoke:
    def test_create_and_list(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/service-accounts",
            json={"name": "Smoke Bot", "slug": "smoke-bot"},
            headers=_admin_headers(seeded_app_both),
        )
        r2 = seeded_app_both["client"].get("/api/admin/service-accounts", headers=_admin_headers(seeded_app_both))
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
            assert r2.status_code == 501 and r2.json()["error"] == "requires_postgres_backend", r2.text
        else:
            assert r.status_code == 201, r.text
            assert r.json()["name"] == "Smoke Bot"
            assert r2.status_code == 200, r2.text
            assert r.json()["id"] in [a["id"] for a in r2.json()]

    def test_mint_and_lifecycle_update_are_reachable(self, seeded_app_both):
        """Path-param routes: 404 (no such account) on Postgres, 501
        (RequiresPostgresBackend) on DuckDB — never a raw 500 either way."""
        client = seeded_app_both["client"]
        headers = _admin_headers(seeded_app_both)
        r = client.post("/api/admin/service-accounts/does-not-exist/tokens", json={"name": "x"}, headers=headers)
        r2 = client.patch("/api/admin/service-accounts/does-not-exist", json={"active": False}, headers=headers)
        for resp in (r, r2):
            if seeded_app_both["backend"] == "duckdb":
                assert resp.status_code == 501 and resp.json()["error"] == "requires_postgres_backend", resp.text
            else:
                assert resp.status_code == 404, resp.text
                assert resp.json()["detail"] == "Service account not found"

    def test_detail_answers_per_backend(self, seeded_app_both, monkeypatch):
        from app import switches

        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "service_accounts_v2" or real(name))
        client = seeded_app_both["client"]
        headers = _admin_headers(seeded_app_both)
        created = client.post(
            "/api/admin/service-accounts", json={"name": "Detail Bot", "slug": "detail-bot"}, headers=headers
        )
        if seeded_app_both["backend"] == "duckdb":
            r = client.get("/api/admin/service-accounts/does-not-exist", headers=headers)
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
            return
        r = client.get(f"/api/admin/service-accounts/{created.json()['id']}", headers=headers)
        assert r.status_code == 200, r.text
        assert {"groups", "rights", "tokens"} <= set(r.json())

    def test_own_groups_refuse_a_person_per_backend(self, seeded_app_both):
        client = seeded_app_both["client"]
        headers = _admin_headers(seeded_app_both)
        assert client.get("/api/own-groups", headers=headers).status_code == 403
        assert client.post("/api/own-groups", json={"name": "x"}, headers=headers).status_code == 403
        for phase in ("add", "remove"):
            r = client.post(f"/api/own-groups/g/members/{phase}", json={"user_ids": []}, headers=headers)
            assert r.status_code == 403
        assert client.delete("/api/own-groups/g", headers=headers).status_code == 403
        lookup = {"by": "email", "values": ["a@example.com"]}
        assert client.post("/api/users/lookup", json=lookup, headers=headers).status_code == 403
        assert client.put("/api/service-problems", json={"problems": []}, headers=headers).status_code == 403
        policy = {"sql": "SELECT * FROM t WHERE false", "note": "n"}
        assert client.put("/api/access-policies/t", json=policy, headers=headers).status_code == 403


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestIssueConnectorsSmoke:
    def test_admin_routes(self, seeded_app_both):
        s = seeded_app_both
        client, headers = s["client"], _admin_headers(s)
        if s["backend"] != "pg":
            r = client.get("/api/admin/issue-connectors", headers=headers)
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
            return
        created = client.post("/api/admin/issue-connectors", json={"name": "Smoke bot"}, headers=headers)
        assert created.status_code == 201, created.text
        connector_id = created.json()["connector"]["id"]
        base = f"/api/admin/issue-connectors/{connector_id}"
        assert client.get("/api/admin/issue-connectors", headers=headers).status_code == 200
        assert client.get(base, headers=headers).status_code == 200
        patched = client.patch(base, json={"opens_threads": True, "resume_filing": True}, headers=headers)
        assert patched.status_code == 200 and patched.json()["opens_threads"] is True, patched.text
        assert client.post(f"{base}/token", json={}, headers=headers).status_code == 200
        resynced = client.post(f"{base}/resync", headers=headers)
        assert resynced.status_code == 200 and resynced.json()["cursor_epoch"] == 2, resynced.text
        assert client.get("/api/admin/issue-connectors/icn_missing", headers=headers).status_code == 404

    def test_a_connector_token_reaches_only_the_connector_api(self, seeded_app_both):
        s = seeded_app_both
        if s["backend"] != "pg":
            pytest.skip("Issue Connectors need Postgres app-state; test_admin_routes covers the DuckDB 501")
        client, admin = s["client"], _admin_headers(s)
        body = {"name": "Help desk", "match_email_domains": ["Example.com", "firma.xn--p1ai"]}
        created = client.post("/api/admin/issue-connectors", json=body, headers=admin)
        assert created.status_code == 201, created.text
        assert created.json()["connector"]["match_email_domains"] == ["example.com", "firma.xn--p1ai"]
        dup = client.post("/api/admin/issue-connectors", json={"name": "HELP DESK"}, headers=admin)
        assert dup.status_code == 409 and dup.json()["detail"]["error"] == "name_taken", dup.text
        connector_id = created.json()["connector"]["id"]
        token = _bearer(created.json()["token"]["token"])

        me = client.get("/api/issue-connector/v1/me", headers=token)
        assert me.status_code == 200 and me.json()["name"] == "Help desk", me.text
        poster = {"user_id": "U1", "name": "Ana"}
        report = {"thread_ref": "T1", "message_id": "M1", "poster": poster, "body": "Broken"}
        filed = client.post(
            "/api/issue-connector/v1/reports",
            json={**report, "thread_url": "https://chat.example.com/t/1"},
            headers=token,
        )
        assert filed.status_code == 201, filed.text
        via = client.get(f"/api/issues/{filed.json()['report']['id']}", headers=admin).json()["via"]
        assert via["thread_url"] == "https://chat.example.com/t/1", via
        comment = {"thread_ref": "T1", "message_id": "M2", "poster": poster, "body": "", "attachment_count": 1}
        commented = client.post("/api/issue-connector/v1/comments", json=comment, headers=token)
        assert commented.status_code == 201, commented.text
        octets = {**token, "Content-Type": "application/octet-stream"}
        uploaded = client.post(
            f"/api/issue-connector/v1/comments/{commented.json()['comment_id']}/uploads",
            params={"filename": "log.txt"},
            content=b"trace",
            headers=octets,
        )
        assert uploaded.status_code == 201 and uploaded.json()["size_bytes"] == 5, uploaded.text
        shot = client.put(
            f"/api/issue-connector/v1/reports/{filed.json()['report']['id']}/screenshot", content=b"x", headers=octets
        )
        assert shot.status_code == 409 and shot.json()["detail"]["error"] == "screenshot_not_expected", shot.text
        resolve = {"thread_ref": "T1", "actor": poster}
        refused = client.post("/api/issue-connector/v1/resolve", json=resolve, headers=token)
        assert refused.status_code == 403 and refused.json()["detail"]["error"] == "actor_cannot_resolve", refused.text
        answer = {"thread_ref": "T1", "verdict": "escalate"}
        unheld = client.post("/api/issue-connector/v1/answer", json=answer, headers=token)
        assert unheld.status_code == 409 and unheld.json()["detail"]["error"] == "not_held", unheld.text
        followup = {"thread_ref": "T1", "message_id": "M4", "body": "Also try Y."}
        unanswered = client.post("/api/issue-connector/v1/followups", json=followup, headers=token)
        assert unanswered.status_code == 409 and unanswered.json()["detail"]["error"] == "not_answered", unanswered.text
        feed = client.get("/api/issue-connector/v1/feed", params={"from": "now"}, headers=token)
        assert feed.status_code == 200 and feed.json()["events"] == [], feed.text
        acks = {"acks": [{"event_id": "ice_missing", "message_id": "M3"}]}
        acked = client.post("/api/issue-connector/v1/acks", json=acks, headers=token)
        assert acked.status_code == 200 and acked.json()["rejected"][0]["error"] == "unknown_event", acked.text
        links = client.get("/api/issue-connector/v1/links", headers=token)
        assert links.status_code == 200 and links.json()["data"][0]["thread_ref"] == "T1", links.text
        for path in ("/api/admin/issue-connectors", "/api/admin/issues", "/api/health/detailed"):
            refused = client.get(path, headers=token)
            assert refused.status_code == 401, (path, refused.text)
            assert refused.json()["detail"] == "Token scope does not allow this request", (path, refused.text)

        rotated = client.post(f"/api/admin/issue-connectors/{connector_id}/token", json={}, headers=admin)
        assert rotated.status_code == 200 and rotated.json()["revoked_tokens"] == 1, rotated.text
        fresh = _bearer(rotated.json()["token"]["token"])
        assert client.get("/api/issue-connector/v1/me", headers=token).status_code == 401
        assert client.get("/api/issue-connector/v1/me", headers=fresh).status_code == 200

        patched = client.patch(f"/api/admin/issue-connectors/{connector_id}", json={"enabled": False}, headers=admin)
        assert patched.status_code == 200, patched.text
        disabled = client.get("/api/issue-connector/v1/me", headers=fresh)
        assert disabled.status_code == 403 and disabled.json()["detail"]["error"] == "connector_disabled"

    def test_only_a_registered_connector_token_is_a_connector(self, seeded_app_both):
        from app.api.tokens import CreateTokenRequest, mint_pat

        s = seeded_app_both
        if s["backend"] != "pg":
            pytest.skip("Issue Connectors need Postgres app-state; test_admin_routes covers the DuckDB 501")
        client, admin = s["client"], _admin_headers(s)
        account = client.post("/api/admin/service-accounts", json={"name": "Bot", "slug": "plain-bot"}, headers=admin)
        assert account.status_code == 201, account.text
        scoped = mint_pat(
            account.json()["id"],
            account.json()["email"],
            CreateTokenRequest(name="not a connector", expires_in_days=1),
            scopes=["write:issue-connector"],
        )
        for headers in (_bearer(scoped.token), admin):
            r = client.get("/api/issue-connector/v1/me", headers=headers)
            assert r.status_code == 403 and r.json()["detail"]["error"] == "not_a_connector", r.text
        by_hand = client.post(
            f"/api/admin/service-accounts/{account.json()['id']}/tokens",
            json={"name": "x", "scopes": ["write:issue-connector"]},
            headers=admin,
        )
        assert by_hand.status_code in (409, 422), by_hand.text


# ---------------------------------------------------------------------------
# RBAC (groups + grants + access-overview)
# ---------------------------------------------------------------------------


class TestRBACSmoke:
    def test_list_groups(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/groups", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    def test_access_overview(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/access-overview", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_grants_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/grants", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_everyone_scope_reconcile_reports_without_guessing(self, seeded_app_both):
        """The reconciler answers on Postgres and fails clean on DuckDB.

        Asserted per backend rather than as `in (200, 501)`: accepting either
        status on either backend would pass just as happily if the endpoint
        started 501-ing on Postgres, which is the one outcome that would make
        it useless. On DuckDB the 501 must be the TYPED one — the frozen ladder
        has no `scope` column, so there is no half-converted state to close
        there, and a raw 500 would be a different bug wearing the same colour.

        What a freshly seeded instance reports is deliberately NOT pinned to
        one status: the seed leaves people outside the `Everyone` group, so the
        widening guard legitimately fires and the answer is `blocked`. The
        invariant that matters here is that the report is well-formed and
        always carries BOTH guard counts, so an operator can see which arm to
        work down. The three statuses and each guard's write-nothing behaviour
        are pinned in tests/db_pg/test_everyone_scope_reconcile.py.
        """
        r = seeded_app_both["client"].post(
            "/api/admin/grants/reconcile-everyone-scope",
            headers=_admin_headers(seeded_app_both),
        )
        if seeded_app_both["backend"] != "pg":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend", r.text
            return
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] in ("converted", "nothing_to_do", "blocked"), body
        assert isinstance(body["people_outside_group"], int), body
        assert isinstance(body["non_people_inside_group"], int), body
        assert body["dry_run"] is False, body

    def test_everyone_scope_reconcile_is_admin_only(self, seeded_app_both):
        """An analyst cannot flip grant scopes — the gate, not the backend.

        Checked on BOTH backends: the refusal must come from `require_admin`
        before the repository is ever reached, so a non-admin gets 401/403 on
        DuckDB too, never the 501 that would mean the gate let them through and
        the backend stopped them by accident.
        """
        r = seeded_app_both["client"].post(
            "/api/admin/grants/reconcile-everyone-scope",
            headers=_analyst_headers(seeded_app_both),
        )
        assert r.status_code in (401, 403), r.status_code

    def test_resource_types(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/resource-types", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_corpus_file_search(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/access/resources/corpus_file/search?q=xx",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    def test_activity(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/activity", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_activity_health(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/activity/health", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_activity_sync(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/activity/sync", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Admin Simulate — Library preview
# ---------------------------------------------------------------------------


class TestAdminLibraryPreviewSmoke:
    def test_library_preview_for_admin(self, seeded_app_both):
        """200 + the {mode, sections} envelope. A freshly seeded analyst has no
        grants, so sections is legitimately empty — the shape is what this
        asserts; the projection itself is StackResolver.browse, covered where
        the resolver is."""
        r = seeded_app_both["client"].get(
            "/api/admin/users/analyst1/library-preview",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["mode"] in ("auto", "classic")
        assert isinstance(body["sections"], list)

    def test_library_preview_denied_for_non_admin(self, seeded_app_both):
        """Simulate is an admin lens on someone else's Library — 403 even when
        the caller asks about themselves."""
        r = seeded_app_both["client"].get(
            "/api/admin/users/analyst1/library-preview",
            headers=_analyst_headers(seeded_app_both),
        )
        assert r.status_code == 403, r.text

    def test_library_preview_unknown_user_404(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/users/nope-does-not-exist/library-preview",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 404, r.text


# ---------------------------------------------------------------------------
# Admin — force-end a user's sessions without deactivating (issue #1676
# remainder)
# ---------------------------------------------------------------------------


class TestAdminRevokeSessionsSmoke:
    def test_revoke_sessions_honest_per_backend(self, seeded_app_both):
        """200 on both backends. PG actually bumps `session_revoked_before`;
        DuckDB has no such column (A3 ratchet) and stays a documented no-op —
        the response body says which happened rather than always claiming
        success."""
        from src.repositories import users_repo

        backend = seeded_app_both["backend"]
        before = users_repo().get_by_id("analyst1")
        assert before.get("session_revoked_before") is None

        r = seeded_app_both["client"].post(
            "/api/admin/users/analyst1/revoke-sessions",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["revoked"] is (backend == "pg"), body
        assert body["backend_supports_revocation"] is (backend == "pg"), body

        after = users_repo().get_by_id("analyst1")
        if backend == "pg":
            assert after["session_revoked_before"] is not None
        else:
            assert after.get("session_revoked_before") is None

    def test_revoke_sessions_denied_for_non_admin(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/users/analyst1/revoke-sessions",
            headers=_analyst_headers(seeded_app_both),
        )
        assert r.status_code == 403, r.text

    def test_revoke_sessions_unknown_user_404(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/users/nope-does-not-exist/revoke-sessions",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 404, r.text

    def test_revoke_sessions_writes_an_audit_row(self, seeded_app_both):
        from src.repositories import audit_repo

        r = seeded_app_both["client"].post(
            "/api/admin/users/analyst1/revoke-sessions",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200, r.text
        rows, _ = audit_repo().query(action_in=["user.revoke_sessions"])
        assert any(row.get("resource", "").endswith("analyst1") for row in rows), rows


class TestAdminDailyBudgetSmoke:
    def test_topup_raises_todays_cap_and_clears(self, seeded_app_both):
        from app.chat.config import daily_topup_usd
        from src.repositories import users_repo

        client = seeded_app_both["client"]
        path = "/api/admin/users/analyst1/daily-budget"
        if seeded_app_both["backend"] != "pg":
            assert client.get(path, headers=_admin_headers(seeded_app_both)).status_code == 501
            return

        import asyncio
        import dataclasses

        import pytest

        from app.chat.config import ChatConfig
        from app.chat.manager import ChatManager, daily_spend_usd, enforce_sender_limits
        from app.chat.persistence import ChatRepository

        email = users_repo().get_by_id("analyst1")["email"]
        base = client.get(path, headers=_admin_headers(seeded_app_both))
        assert base.status_code == 200, base.text
        cap = base.json()["daily_cap_usd"]
        assert cap > 0 and base.json()["topup"] is None

        chat_repo = ChatRepository(None)
        ChatManager._record_daily_spend(email, cap + 5 - daily_spend_usd(chat_repo, email))
        config = dataclasses.replace(ChatConfig(), daily_anthropic_spend_usd=cap, max_session_tokens=0)
        with pytest.raises(RuntimeError, match="daily_budget_exhausted"):
            asyncio.run(enforce_sender_limits(chat_repo, config, email, "chat-x"))

        raised = client.put(
            path, json={"amount_usd": 30, "reason": "month-end close"}, headers=_admin_headers(seeded_app_both)
        )
        assert raised.status_code == 200, raised.text
        assert raised.json()["effective_cap_usd"] == cap + 30
        assert raised.json()["topup"]["reason"] == "month-end close"
        assert daily_topup_usd(email) == 30
        asyncio.run(enforce_sender_limits(chat_repo, config, email, "chat-x"))

        stale = client.delete(path, params={"day": "2000-01-01"}, headers=_admin_headers(seeded_app_both))
        assert stale.status_code == 409 and stale.json()["detail"]["code"] == "day_changed", stale.text

        cleared = client.delete(path, headers=_admin_headers(seeded_app_both))
        assert cleared.status_code == 204, cleared.text
        assert client.get(path, headers=_admin_headers(seeded_app_both)).json()["topup"] is None
        assert daily_topup_usd(email) == 0

    def test_topup_denied_for_non_admin(self, seeded_app_both):
        r = seeded_app_both["client"].put(
            "/api/admin/users/analyst1/daily-budget",
            json={"amount_usd": 5},
            headers=_analyst_headers(seeded_app_both),
        )
        assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------


class TestSyncSmoke:
    def test_sync_status(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/sync/status", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_sync_manifest(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/sync/manifest", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert "tables" in r.json()

    def test_sync_trigger(self, seeded_app_both):
        # Enqueues a `data-refresh` job (wave-2B job queue) rather than
        # running `_run_sync` inline — nothing to monkeypatch here, the
        # handler only touches `jobs_repo()`, which both backends provide.
        r = seeded_app_both["client"].post("/api/sync/trigger", headers=_admin_headers(seeded_app_both))
        assert r.status_code in (200, 202)
        assert r.json().get("job_id")

    def test_sync_cancel(self, seeded_app_both):
        c = seeded_app_both["client"]
        triggered = c.post("/api/sync/trigger", headers=_admin_headers(seeded_app_both))
        job_id = triggered.json().get("job_id") or triggered.json()["detail"]["job_id"]
        refused = c.post("/api/sync/cancel", json={"job_id": job_id}, headers=_analyst_headers(seeded_app_both))
        assert refused.status_code == 403
        r = c.post("/api/sync/cancel", json={"job_id": job_id}, headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        assert r.json()["cancelled"] == [{"job_id": job_id, "was": "queued"}]
        again = c.post("/api/sync/cancel", json={"job_id": job_id}, headers=_admin_headers(seeded_app_both))
        assert again.status_code == 409
        assert again.json()["detail"]["error"] == "sync_not_active"

    def test_sharepoint_sites(self, seeded_app_both, monkeypatch):
        from app import switches

        monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
        c = seeded_app_both["client"]
        path = "/api/sharepoint/connections/missing/sites"
        assert c.get(path, headers=_admin_headers(seeded_app_both)).status_code == 404
        original = switches.switch_value
        monkeypatch.setattr(
            switches,
            "switch_value",
            lambda name: True if name == "sharepoint_site_registration" else original(name),
        )
        assert c.get(path, headers=_analyst_headers(seeded_app_both)).status_code == 403
        r = c.get(path, headers=_admin_headers(seeded_app_both))
        assert r.status_code == 404 and r.json()["detail"] == "connection_not_found"
        r = c.put(
            "/api/admin/sharepoint/connections/missing/site-registration",
            json={"service_account_ids": [], "group_ids": []},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 404

    def test_sharepoint_certificate_generate(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            c = seeded_app_both["client"]
            created = c.post(
                "/api/admin/source-connections",
                json={"name": "smoke-cert", "source_type": "sharepoint", "config": {}},
                headers=_admin_headers(seeded_app_both),
            )
            assert created.status_code == 201, created.text
            path = f"/api/admin/sharepoint/connections/{created.json()['id']}/certificate"
            assert c.post(path, headers=_analyst_headers(seeded_app_both)).status_code == 403
            r = c.post(path, headers=_admin_headers(seeded_app_both))
            assert r.status_code == 201, r.text
            assert "PRIVATE KEY" not in r.text
            assert c.get(path, headers=_admin_headers(seeded_app_both)).json()["certificate"] is not None
        finally:
            _reset_ephemeral_key_for_tests()

    def test_sync_settings(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/sync/settings", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_sync_table_subscriptions(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/sync/table-subscriptions", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------


class TestCatalogSmoke:
    def test_catalog_tables(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/catalog/tables", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        tables = body if isinstance(body, list) else body.get("tables", [])
        assert isinstance(tables, list)

    def test_catalog_profile_missing(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/catalog/profile/nonexistent-table", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code in (404, 422)

    def test_catalog_profile_refresh_missing(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/catalog/profile/nonexistent-table/refresh", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code in (404, 422)


# ---------------------------------------------------------------------------
# Chat citation panel — one read behind a `sources` chip, composed out of four
# registries chosen by the chip's kind. Smoked on both backends because every
# one of those four is an app-state read: the table registry and its sync
# state, metric_definitions, glossary_terms, and corpus_files.
# ---------------------------------------------------------------------------


class TestChatCitationSmoke:
    def test_citation_for_an_unknown_metric_is_a_shaped_miss(self, seeded_app_both):
        """A ref that resolves to nothing is a 200 with `status="missing"`, not
        an error — the panel always has something to render, and "the answer
        cited something that is not here" is what the reader needs told."""
        r = seeded_app_both["client"].get(
            "/api/chat/citation",
            params={"kind": "metric", "ref": "nope/nope"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "missing"
        assert body["kind"] == "metric"
        assert body["href"], "the page stays reachable even when the ref resolves to nothing"

    def test_citation_for_a_glossary_term_serves_any_caller_holding_chat(self, seeded_app_both):
        """The glossary is deliberately not narrowed per caller, on either
        backend — business vocabulary, not data."""
        from src.repositories import glossary_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

        group = user_groups_repo().create(name="smoke-chat", description="chat", created_by="test")
        user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="test")
        resource_grants_repo().create(group["id"], "chat", "chat", assigned_by="test")
        glossary_repo().create(id="smoke_term", term="Smoke term", definition="A term for the smoke test.")
        r = seeded_app_both["client"].get(
            "/api/chat/citation",
            params={"kind": "glossary", "ref": "Smoke term"},
            headers=_analyst_headers(seeded_app_both),
        )
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["title"] == "Smoke term"

    def test_citation_refuses_a_caller_without_chat(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/chat/citation",
            params={"kind": "glossary", "ref": "Smoke term"},
            headers=_analyst_headers(seeded_app_both),
        )
        assert r.status_code == 403

    def test_citation_rejects_a_kind_outside_the_vocabulary(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/chat/citation",
            params={"kind": "assumption", "ref": "contractors excluded"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 400


# ---------------------------------------------------------------------------
# Chat "Suggested for you" (spec §5.4, desktop-web IA parity Task 6) —
# final-review C-1: had no smoke/behavioral coverage on either app-state
# backend.
# ---------------------------------------------------------------------------


class TestChatSuggestionsSmoke:
    def test_suggestions_answer_the_shape_on_both_backends(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/chat/suggestions", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        assert "items" in body
        assert isinstance(body["items"], list)


# ---------------------------------------------------------------------------
# Connectors — on-demand connector setup prompt (seed-backed, no DB reads;
# smoked on both backends anyway so the auth dependency chain is exercised)
# ---------------------------------------------------------------------------


class TestConnectorsPromptSmoke:
    def test_prompt_known_slug(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/connectors/connector-asana/prompt",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        body = r.json()
        assert body["slug"] == "connector-asana"
        assert body["prompt"]
        assert "{instance_brand}" not in body["prompt"]

    def test_prompt_unknown_slug_404(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/connectors/connector-nope/prompt",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 404
        assert r.json()["detail"]["kind"] == "unknown_connector"

    def test_prompt_requires_auth(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/connectors/connector-asana/prompt")
        assert r.status_code in (401, 403)


# ---------------------------------------------------------------------------
# Data (requires registered_table_both)
# ---------------------------------------------------------------------------


class TestDataSmoke:
    def test_check_access_admin(self, seeded_app_both, registered_table_both):
        table_id = registered_table_both["table_id"]
        r = seeded_app_both["client"].get(
            f"/api/data/{table_id}/check-access",
            headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
        )
        assert r.status_code == 204

    def test_download_admin(self, seeded_app_both, registered_table_both):
        table_id = registered_table_both["table_id"]
        r = seeded_app_both["client"].get(
            f"/api/data/{table_id}/download",
            headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
        )
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Query (requires registered_table_both)
# ---------------------------------------------------------------------------


class TestQuerySmoke:
    def test_query_select_one(self, seeded_app_both, registered_table_both):
        r = seeded_app_both["client"].post(
            "/api/query",
            json={"sql": "SELECT 1 AS n"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        body = r.json()
        assert "rows" in body
        assert "columns" in body

    def test_query_hybrid(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/query/hybrid",
            json={"sql": "SELECT 1", "source": "local"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200, r.text
        assert r.json()["rows"] == [[1]]
        assert r.json()["row_count"] == 1


# ---------------------------------------------------------------------------
# V2 (requires registered_table_both)
# ---------------------------------------------------------------------------


class TestV2Smoke:
    def test_v2_catalog(self, seeded_app_both, registered_table_both):
        r = seeded_app_both["client"].get("/api/v2/catalog", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        tables = body if isinstance(body, list) else body.get("tables", [])
        assert isinstance(tables, list)

    def test_v2_schema(self, seeded_app_both, registered_table_both):
        table_id = registered_table_both["table_id"]
        r = seeded_app_both["client"].get(f"/api/v2/schema/{table_id}", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert "columns" in r.json()

    def test_v2_sample(self, seeded_app_both, registered_table_both):
        table_id = registered_table_both["table_id"]
        r = seeded_app_both["client"].get(f"/api/v2/sample/{table_id}", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_v2_scan(self, seeded_app_both, registered_table_both):
        r = seeded_app_both["client"].post(
            "/api/v2/scan",
            json={"table_id": registered_table_both["table_id"]},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("application/vnd.apache.arrow.stream")
        assert pa.ipc.open_stream(r.content).read_all().num_rows > 0

    def test_v2_scan_estimate(self, seeded_app_both, registered_table_both):
        r = seeded_app_both["client"].post(
            "/api/v2/scan/estimate",
            json={"table_id": registered_table_both["table_id"]},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200, r.text
        assert r.json()["table_id"] == registered_table_both["table_id"]
        assert r.json()["engine"] == "local"
        assert r.json()["estimated_scan_bytes"] == 0


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


class TestMetricsSmoke:
    def test_metrics_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/metrics", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_admin_metrics_create(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/metrics",
            json={},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 201, 422)

    def test_admin_metrics_import(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/metrics/import",
            json={"metrics": []},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 204, 422)


# ---------------------------------------------------------------------------
# Glossary
# ---------------------------------------------------------------------------


class TestGlossarySmoke:
    def test_glossary_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/glossary", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_glossary_search(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/glossary/search", params={"q": "revenue"}, headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 200

    def test_glossary_get_by_id(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/glossary/does-not-exist", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 404


# ---------------------------------------------------------------------------
# User documentation (app/user_docs/) — shipped files, no app-state; behaviour
# is in tests/test_user_docs.py.
# ---------------------------------------------------------------------------


class TestUserDocumentationSmoke:
    def test_api_list_and_get(self, seeded_app_both):
        client, headers = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = client.get("/api/documentation", headers=headers)
        assert r.status_code == 200 and r.json()["count"] > 0
        assert client.get("/api/documentation/getting-started", headers=headers).status_code == 200
        assert client.get("/api/documentation/does-not-exist", headers=headers).status_code == 404

    def test_web_index_and_page(self, seeded_app_both):
        client, headers = seeded_app_both["client"], _admin_headers(seeded_app_both)
        assert client.get("/documentation", headers=headers).status_code == 200
        assert client.get("/documentation/getting-started", headers=headers).status_code == 200


class TestSetupAdvancedSmoke:
    def test_api_guide(self, seeded_app_both):
        client, headers = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = client.get("/api/setup-advanced", headers=headers)
        assert r.status_code == 200
        assert "## Plugins" in r.json()["markdown"]


class TestMcpConnectConfigSmoke:
    def test_config_has_no_token(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/mcp-connect", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        assert body["endpoint_url"].endswith("/api/mcp/sse")
        assert all(body["token_placeholder"] in editor["snippet"] for editor in body["editors"])


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------


class TestMemorySmoke:
    def test_memory_bundle_is_empty_while_corporate_memory_is_off(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/memory/bundle", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert r.json()["approved"] == [] and r.json()["mandatory"] == []


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------


class TestUploadSmoke:
    def test_upload_session(self, seeded_app_both):
        import io

        r = seeded_app_both["client"].post(
            "/api/upload/sessions",
            files={"file": ("test.jsonl", io.BytesIO(b'{"type":"text"}\n'), "application/octet-stream")},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 201)

    def test_retract_session(self, seeded_app_both):
        import io

        client = seeded_app_both["client"]
        headers = _admin_headers(seeded_app_both)
        up = client.post(
            "/api/upload/sessions",
            files={"file": ("retract-me.jsonl", io.BytesIO(b'{"type":"text"}\n'), "application/octet-stream")},
            headers=headers,
        )
        assert up.status_code == 200
        r = client.delete("/api/upload/sessions/retract-me.jsonl", headers=headers)
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["removed"]["transcript_files"] >= 1
        assert body["failed"] == []
        again = client.delete("/api/upload/sessions/retract-me.jsonl", headers=headers)
        assert again.status_code == 200
        assert again.json()["removed"]["transcript_files"] == 0

    def test_upload_artifact(self, seeded_app_both):
        import io

        r = seeded_app_both["client"].post(
            "/api/upload/artifacts",
            files={"file": ("test.html", io.BytesIO(b"<h1>Test</h1>"), "text/html")},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 201)

    def test_upload_local_md(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/upload/local-md",
            json={"content": "# Local doc\nContent.", "path": "test.md"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 201)

    def test_upload_audit_events(self, seeded_app_both):
        """Client-reported CLI audit events land identically on both backends.

        Asserts the accept/reject split too — the server-side action allowlist
        is the security boundary here, and a backend that silently accepted an
        uncataloged action would still return 200.
        """
        r = seeded_app_both["client"].post(
            "/api/upload/audit-events",
            json={
                "events": [
                    {
                        "action": "query.local_offline",
                        "params": {"tables": ["orders"], "sql_hash": "deadbeef01234567", "rows": 1},
                        "observed_at": "2026-08-29T12:00:00Z",
                    },
                    {"action": "not.a.client.action", "params": {}, "observed_at": "2026-08-29T12:00:01Z"},
                ]
            },
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        assert r.json() == {"accepted": 1, "rejected": 1}


# ---------------------------------------------------------------------------
# Admin Registry (register-table, precheck, CRUD)
# ---------------------------------------------------------------------------


class TestServerConfigRedesignSmoke:
    COVERED_ROUTES = {
        "GET /api/admin/server-config/settings",
        "GET /api/admin/server-config/overview",
        "GET /api/admin/server-config/history",
        "GET /api/admin/server-config/connection-tests",
        "POST /api/admin/server-config/connection-tests",
        "DELETE /admin/chat/secrets/anthropic_api_key",
    }

    def test_read_models_answer_for_admins_only(self, seeded_app_both):
        client = seeded_app_both["client"]
        for path in (
            "/api/admin/server-config/settings",
            "/api/admin/server-config/overview",
            "/api/admin/server-config/history",
            "/api/admin/server-config/connection-tests",
        ):
            assert client.get(path, headers=_admin_headers(seeded_app_both)).status_code == 200, path
            assert client.get(path, headers=_analyst_headers(seeded_app_both)).status_code == 403, path

    def test_a_recorded_connection_test_reads_back(self, seeded_app_both):
        client, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        body = {"connection": "card-source-keboola", "ok": True, "text": "Agnes reached Keboola."}
        r = client.post("/api/admin/server-config/connection-tests", json=body, headers=h)
        assert r.status_code == 201
        results = client.get("/api/admin/server-config/connection-tests", headers=h).json()["results"]
        assert results["card-source-keboola"]["ok"] is True

    def test_a_real_save_shows_in_history_on_both_backends(self, seeded_app_both):
        client, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        saved = client.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "Smoke Co"}}, "confirm_danger": True},
            headers=h,
        )
        assert saved.status_code == 200, saved.text
        entries = client.get("/api/admin/server-config/history", headers=h).json()["entries"]
        lines = [c for e in entries for c in e["changes"]]
        assert any(c["key"] == "instance.name" and "Smoke Co" in c["text"] for c in lines)
        assert client.get("/api/admin/server-config/overview", headers=h).status_code == 200

    def test_removing_a_chat_key_set_nowhere_on_the_page_is_refused(self, seeded_app_both):
        r = seeded_app_both["client"].delete(
            "/admin/chat/secrets/anthropic_api_key", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "set_on_server"


class TestAdminRegistrySmoke:
    def test_registry_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/registry", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        tables = body if isinstance(body, list) else body.get("tables", [])
        assert isinstance(tables, list)

    def test_server_config(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/server-config", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_server_config_overlay(self, seeded_app_both):
        h = _admin_headers(seeded_app_both)
        r = seeded_app_both["client"].get("/api/admin/server-config/overlay", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert "sections" in body
        assert "editable_sections" in body
        # Admin-only, mirrors GET /api/admin/server-config.
        r_analyst = seeded_app_both["client"].get(
            "/api/admin/server-config/overlay", headers=_analyst_headers(seeded_app_both)
        )
        assert r_analyst.status_code == 403

    def test_config_surface(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/config-surface", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_register_precheck(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/register-table/precheck",
            json={
                "name": "chk_orders",
                "source_type": "keboola",
                "bucket": "in.c-smoke",
                "source_table": "orders",
                "query_mode": "local",
            },
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 422)

    def test_register_table_crud(self, seeded_app_both):
        h = _admin_headers(seeded_app_both)
        rc = seeded_app_both["client"].post(
            "/api/admin/register-table",
            json={
                "name": "crud_test_table",
                "source_type": "keboola",
                "bucket": "in.c-crud",
                "source_table": "orders",
                "query_mode": "local",
            },
            headers=h,
        )
        assert rc.status_code == 201
        table_id = rc.json()["id"]

        ru = seeded_app_both["client"].put(
            f"/api/admin/registry/{table_id}",
            json={"description": "Updated description for smoke test"},
            headers=h,
        )
        assert ru.status_code == 200

        rd = seeded_app_both["client"].delete(f"/api/admin/registry/{table_id}", headers=h)
        assert rd.status_code == 204

    def test_registry_policy_preview(self, seeded_app_both):
        """Table access policies (Task 14) — the route reads through the
        factory-backed repos (table_registry_repo/users_repo/
        user_group_members_repo/audit_repo) on both backends. The table is
        never synced, so a real analytics-DB read for rows_total/rows_visible
        legitimately 422s (`policy_preview_failed`) on top of the never-synced
        table's `DESCRIBE` failure -- the smoke assertion only cares that the
        route is reachable and behaves identically on DuckDB and Postgres,
        same tolerance `test_register_precheck`/`test_discover_tables` above
        already use for other state-dependent endpoints in this class."""
        h = _admin_headers(seeded_app_both)
        rc = seeded_app_both["client"].post(
            "/api/admin/register-table",
            json={
                "name": "policy_preview_smoke",
                "source_type": "keboola",
                "bucket": "in.c-smoke",
                "source_table": "orders",
                "query_mode": "local",
            },
            headers=h,
        )
        assert rc.status_code == 201
        table_id = rc.json()["id"]

        r = seeded_app_both["client"].post(
            f"/api/admin/registry/{table_id}/policy/preview",
            json={"sql": "SELECT * FROM policy_preview_smoke", "as_groups": ["Everyone"]},
            headers=h,
        )
        assert r.status_code in (200, 422), r.text

    def test_registry_policy_preview_groups(self, seeded_app_both):
        """review plan P1.4 -- same tolerance as `test_registry_policy_preview`
        right above: the table is never synced, so the route's own live
        analytics-DB reads legitimately fail; the smoke assertion only cares
        that the route is reachable and behaves identically on DuckDB and
        Postgres, since it reads through the same factory-backed repos
        (table_registry_repo/user_groups_repo/audit_repo)."""
        h = _admin_headers(seeded_app_both)
        rc = seeded_app_both["client"].post(
            "/api/admin/register-table",
            json={
                "name": "policy_preview_groups_smoke",
                "source_type": "keboola",
                "bucket": "in.c-smoke",
                "source_table": "orders",
                "query_mode": "local",
            },
            headers=h,
        )
        assert rc.status_code == 201
        table_id = rc.json()["id"]

        r = seeded_app_both["client"].post(
            f"/api/admin/registry/{table_id}/policy/preview-groups",
            json={"sql": "SELECT * FROM policy_preview_groups_smoke"},
            headers=h,
        )
        assert r.status_code in (200, 422), r.text

    def test_registry_policy_preview_matrix(self, seeded_app_both):
        """issue #2147 (design doc §13.1) -- the persona-matrix preview reads
        through the same factory-backed repos as the single-persona preview
        and the all-groups sweep above (table_registry_repo / user_groups_repo /
        user_group_members_repo / audit_repo), so the smoke assertion is the
        same: reachable, and identical on DuckDB and Postgres. The table is
        never synced, so a 422 from its own live analytics-DB read is a
        legitimate outcome here."""
        h = _admin_headers(seeded_app_both)
        rc = seeded_app_both["client"].post(
            "/api/admin/register-table",
            json={
                "name": "policy_preview_matrix_smoke",
                "source_type": "keboola",
                "bucket": "in.c-smoke",
                "source_table": "orders",
                "query_mode": "local",
            },
            headers=h,
        )
        assert rc.status_code == 201
        table_id = rc.json()["id"]

        r = seeded_app_both["client"].post(
            f"/api/admin/registry/{table_id}/policy/preview-matrix",
            json={"sql": "SELECT * FROM policy_preview_matrix_smoke", "personas": "policy_groups"},
            headers=h,
        )
        assert r.status_code in (200, 422), r.text

    def test_discover_tables(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/discover-tables", headers=_admin_headers(seeded_app_both))
        assert r.status_code in (200, 503)

    def test_configure(self, seeded_app_both):
        r = seeded_app_both["client"].post("/api/admin/configure", json={}, headers=_admin_headers(seeded_app_both))
        assert r.status_code in (200, 422)

    def test_metadata_get(self, seeded_app_both, registered_table_both):
        r = seeded_app_both["client"].get(
            f"/api/admin/metadata/{registered_table_both['table_id']}",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 404)

    def test_metadata_push(self, seeded_app_both, registered_table_both, monkeypatch):
        monkeypatch.delenv("KBC_STACK_URL", raising=False)
        monkeypatch.delenv("KBC_STORAGE_TOKEN", raising=False)
        r = seeded_app_both["client"].post(
            f"/api/admin/metadata/{registered_table_both['table_id']}/push",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 500, r.text
        assert r.json()["detail"] == "KBC_STACK_URL and KBC_STORAGE_TOKEN must be set"


# ---------------------------------------------------------------------------
# Admin source pipelines  (the /admin/data-sources card strip, as data)
# ---------------------------------------------------------------------------


class TestAdminSourcePipelinesSmoke:
    def test_strip_counts_a_table_against_its_connection(self, seeded_app_both):
        """The strip is a fold over four different repos — table_registry,
        sync_state, data_packages and the grant tables — so it is exactly the
        kind of read that can silently answer "0 tables" on one backend and
        "1" on the other. Registered through the API, read back through the
        endpoint, on both.
        """
        c = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)

        created = c.post(
            "/api/admin/source-connections",
            json={
                "name": "Pipelines Smoke",
                "source_type": "keboola",
                "config": {"stack_url": "https://connection.example.com"},
            },
            headers=h,
        )
        assert created.status_code in (200, 201), created.text
        conn_id = created.json()["id"]

        empty = c.get("/api/admin/source-pipelines", headers=h)
        assert empty.status_code == 200, empty.text
        cells = empty.json()[conn_id]
        # Per-connector shape: Keboola carries the semantic cell, and a fresh
        # connection reports each stage as the state it is actually in.
        assert set(cells) == {"tables", "sync", "semantic", "feeds"}
        assert cells["tables"]["count"] == 0
        assert cells["feeds"]["packages"] == 0

        registered = c.post(
            "/api/admin/register-table",
            json={
                "name": "pipelines_smoke_orders",
                "source_type": "keboola",
                "bucket": "in.c-smoke",
                "source_table": "orders",
                "query_mode": "local",
                "connection_id": conn_id,
            },
            headers=h,
        )
        assert registered.status_code in (200, 201), registered.text
        table_id = registered.json().get("id") or registered.json().get("table_id")

        after = c.get("/api/admin/source-pipelines", headers=h)
        assert after.status_code == 200
        cells = after.json()[conn_id]
        assert cells["tables"]["count"] == 1
        assert cells["tables"]["basis"] == "connection"

        c.delete(f"/api/admin/registry/{table_id}", headers=h)
        c.delete(f"/api/admin/source-connections/{conn_id}", headers=h)

    def test_non_admin_is_refused(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/source-pipelines", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# Admin Doctor  (new-instance deployment gate)
# ---------------------------------------------------------------------------


class TestAdminDoctorSmoke:
    def test_new_instance_doctor_report_shape(self, seeded_app_both):
        """The doctor reads users/groups/grants/agents through the repo
        factories, so running it on both backends is a genuine parity check —
        a backend-split read inside any of the seven checks would surface here."""
        r = seeded_app_both["client"].post(
            "/api/admin/doctor/new-instance",
            headers=_admin_headers(seeded_app_both),
            json={},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] in ("ok", "warning", "error")
        names = [c["name"] for c in body["checks"]]
        assert names == [
            "login-door",
            "email-delivery",
            "chat-grant",
            "agent-scope",
            "app-state-backend",
            "support-mirror",
            "issue-triage",
            "branding",
        ]
        for check in body["checks"]:
            assert check["status"] in ("ok", "warning", "error", "info")
            # A crashed check reports itself; a backend-split bug in a repo
            # read would land here as "check crashed: …" on one backend only.
            assert "check crashed" not in check["detail"], check

    def test_non_admin_is_403(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/doctor/new-instance",
            headers=_analyst_headers(seeded_app_both),
            json={},
        )
        assert r.status_code == 403

    def test_support_bundle_sections_resolve_on_both_backends(self, seeded_app_both):
        """The support doctor's two backend-sensitive collectors, proven live.

        ``schema`` takes an entirely different branch per backend (PG compares
        ``alembic_version`` against the migration head, DuckDB the
        ``schema_version`` table), and ``sync`` reads sync_state ×
        table_registry through the repo factories — where PG hands back
        tz-aware timestamps and DuckDB naive ones. Either divergence would
        show up here as a crashed section on one backend only, which is
        exactly what a section-isolated collector would otherwise hide.
        """
        from src.repositories import sync_state_repo, table_registry_repo

        table_registry_repo().register(id="doctor_ok", name="doctor_ok", source_type="keboola")
        # id != name on purpose: sync_state is keyed on NAME (table_id is
        # sourced from _meta.table_name), so a row whose registry id differs
        # is exactly what an id-keyed lookup would silently miss — and the
        # keying lives in the repo read, so it is worth pinning per backend.
        table_registry_repo().register(id="doctor_bad", name="Doctor Bad", source_type="keboola")
        sync_state_repo().update_sync("doctor_ok", rows=1, file_size_bytes=10, hash="h")
        sync_state_repo().set_error("Doctor Bad", "sync failed on both backends alike")

        r = seeded_app_both["client"].get("/api/admin/doctor/support", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        body = r.json()

        for section in ("build", "schema", "retrieval", "sync", "disk", "process", "secrets"):
            assert section in body, sorted(body)
            detail = body[section].get("detail", "") if isinstance(body[section], dict) else ""
            assert "section crashed" not in detail, (section, detail)

        assert body["schema"]["backend"] in ("duckdb", "postgres")
        assert body["schema"]["status"] == "ok", body["schema"]

        keboola = body["sync"]["sources"]["keboola"]
        assert keboola["tables"] >= 2
        assert keboola["errors"] >= 1
        # Found by name, reported by registry id — the id is what an operator
        # types into `agnes catalog`/`agnes schema`, so that is what the
        # bundle names.
        failing = {e["table_id"] for e in keboola["last_errors"]}
        assert "doctor_bad" in failing, keboola

    def test_support_bundle_non_admin_is_403(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/doctor/support", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 403


# ---------------------------------------------------------------------------
# Admin Store  (submissions queue + reaper)
# ---------------------------------------------------------------------------


class TestAdminStoreSmoke:
    def test_submissions_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/store/submissions", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        items = body if isinstance(body, list) else body.get("items", [])
        assert isinstance(items, list)

    def test_verification_requests_list(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/store/verification-requests", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 200
        body = r.json()
        assert isinstance(body["items"], list)
        assert isinstance(body["total"], int)
        assert isinstance(body["enabled"], bool)

    def test_verification_requests_requires_admin(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/store/verification-requests", headers=_analyst_headers(seeded_app_both)
        )
        assert r.status_code == 403

    def test_submissions_detail_missing(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/store/submissions/nonexistent", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404

    def test_submissions_detail_full_missing(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/store/submissions/nonexistent/detail", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404

    def test_reap_stuck_reviews_empty(self, seeded_app_both):
        r = seeded_app_both["client"].post("/api/admin/run-reap-stuck-reviews", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        assert body.get("ok") is True
        assert body.get("details", {}).get("reaped", -1) == 0

    def test_submissions_override_missing(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/store/submissions/nonexistent/override",
            json={"reason": "test override reason"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 404

    def test_submissions_rescan_missing(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/store/submissions/nonexistent/rescan", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404

    def test_submissions_retry_missing(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/store/submissions/nonexistent/retry", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404

    def test_submissions_delete_missing(self, seeded_app_both):
        r = seeded_app_both["client"].delete(
            "/api/admin/store/submissions/nonexistent", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404

    def test_submissions_bundle_missing(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/store/submissions/nonexistent/bundle.zip", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404


# ---------------------------------------------------------------------------
# Admin Sessions
# ---------------------------------------------------------------------------


class TestAdminSessionsSmoke:
    def test_sessions_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/sessions/list", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_sessions_kpis(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/sessions/kpis", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_sessions_facets(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/sessions/facets", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_sessions_annotation_write(self, seeded_app_both):
        """PG stores it; the frozen DuckDB backend refuses with a typed 501
        rather than a crash — both are a clean answer, neither is a 500."""
        if seeded_app_both["backend"] != "duckdb":
            from src.repositories import usage_repo

            now = datetime.now(UTC)
            usage_repo().upsert_summary(
                {"session_file": "d/s.jsonl", "session_id": "s", "username": "d", "started_at": now, "ended_at": now},
                processor_version=2,
            )
        r = seeded_app_both["client"].put(
            "/api/admin/sessions/d/s.jsonl/annotation",
            headers=_admin_headers(seeded_app_both),
            json={"rating": "good"},
        )
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
        else:
            assert r.status_code == 200, r.text
            assert r.json()["rating"] == "good"

    def test_sessions_annotation_delete(self, seeded_app_both):
        r = seeded_app_both["client"].delete(
            "/api/admin/sessions/d/s.jsonl/annotation", headers=_admin_headers(seeded_app_both)
        )
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
        else:
            assert r.status_code == 204, r.text

    def test_sessions_saved_views_list(self, seeded_app_both):
        """PG answers with the caller's views; the frozen DuckDB backend
        refuses with a typed 501 rather than a crash."""
        r = seeded_app_both["client"].get("/api/admin/sessions/views", headers=_admin_headers(seeded_app_both))
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
        else:
            assert r.status_code == 200, r.text
            assert r.json() == {"views": []}

    def test_sessions_saved_view_save(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/sessions/views",
            headers=_admin_headers(seeded_app_both),
            json={"name": "smoke", "query": {"window": 1440}},
        )
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
        else:
            assert r.status_code == 200, r.text
            assert r.json()["name"] == "smoke"
            assert r.json()["query"] == {"window": 1440}

    def test_sessions_saved_view_delete(self, seeded_app_both):
        r = seeded_app_both["client"].delete(
            "/api/admin/sessions/views/does-not-exist", headers=_admin_headers(seeded_app_both)
        )
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
        else:
            assert r.status_code == 204, r.text

    def test_sessions_search(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/sessions/search", params={"q": "anything"}, headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Store (public listing, categories, owners, preview)
# ---------------------------------------------------------------------------


class TestStoreSmoke:
    def test_reading_and_writing_an_entity_document(self, seeded_app_both):
        """The editing pair. Both refuse an unknown id the same way the rest of
        the store does — 404, without admitting whether the row exists."""
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        assert c.get("/api/store/entities/nope/markdown", headers=h).status_code == 404
        r = c.put(
            "/api/store/entities/nope/from-markdown",
            json={"name": "whatever", "skill_md": "# hi"},
            headers=h,
        )
        assert r.status_code == 404, r.text

    def test_categories(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/store/categories", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    def test_guardrails(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/store/guardrails", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert set(r.json()) >= {
            "min_description_chars",
            "min_command_description_chars",
            "min_distinct_words",
            "min_body_chars",
            "guardrails_enabled",
            "llm_review_ready",
            "title_acronyms",
            "owner_username",
        }

    def test_owners(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/store/owners", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_entities_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/store/entities", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        items = body if isinstance(body, list) else body.get("items", [])
        assert isinstance(items, list)

    def test_entities_preview(self, seeded_app_both):
        import io

        zb = make_skill_zip("preview-skill")
        r = seeded_app_both["client"].post(
            "/api/store/entities/preview",
            files={"file": ("preview-skill.zip", io.BytesIO(zb), "application/zip")},
            data={"type": "skill"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200, r.text

    def test_entities_create_from_markdown(self, seeded_app_both):
        """POST /entities/from-markdown — studio Skill Builder's JSON publish path."""
        r = seeded_app_both["client"].post(
            "/api/store/entities/from-markdown",
            json={
                "name": "smoke-from-markdown",
                "description": (
                    "Use when smoke-testing the from-markdown publish endpoint end to end across both backends."
                ),
                "category": "Other",
                "skill_md": (
                    "Step one: describe the scenario under test in plain language. "
                    "Step two: call the endpoint with a valid payload and capture the response. "
                    "Step three: assert the entity was created with status 201 and a non-empty id field."
                ),
            },
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 201, r.text
        assert r.json()["id"]

    def test_entities_create_from_markdown_agent(self, seeded_app_both):
        """POST /entities/from-markdown with type=agent — Studio Agent Builder's
        JSON publish path; bakes a bare <name>.md instead of <name>/SKILL.md."""
        r = seeded_app_both["client"].post(
            "/api/store/entities/from-markdown",
            json={
                "type": "agent",
                "name": "smoke-from-markdown-agent",
                "description": (
                    "Use when smoke-testing the from-markdown agent publish endpoint across both backends."
                ),
                "category": "Other",
                "skill_md": (
                    "Step one: describe the scenario under test in plain language. "
                    "Step two: call the endpoint with a valid payload and capture the response. "
                    "Step three: assert the entity was created with status 201 and a non-empty id field."
                ),
            },
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["id"]
        assert body["type"] == "agent"

    def test_entities_create_from_components(self, seeded_app_both):
        """POST /entities/from-components — bundle published items into one plugin.

        Composes from an entity created in the same test rather than a fixture
        id: the endpoint resolves every component against the caller's own
        visibility, so a borrowed id would pass or 404 depending on seed order.
        """
        client = seeded_app_both["client"]
        headers = _admin_headers(seeded_app_both)
        body = (
            "Step one: describe the scenario under test in plain language. "
            "Step two: call the endpoint with a valid payload and capture the response. "
            "Step three: assert the entity was created with status 201 and a non-empty id field."
        )
        made = client.post(
            "/api/store/entities/from-markdown",
            json={
                "name": "smoke-compose-part",
                "description": (
                    "Use when smoke-testing the compose endpoint's component resolution across both backends."
                ),
                "category": "Other",
                "skill_md": body,
            },
            headers=headers,
        )
        assert made.status_code == 201, made.text

        r = client.post(
            "/api/store/entities/from-components",
            json={
                "name": "smoke-composed-plugin",
                "description": (
                    "Use when smoke-testing that several published items bundle into one installable plugin."
                ),
                "category": "Other",
                "components": [made.json()["id"]],
            },
            headers=headers,
        )
        assert r.status_code == 201, r.text
        composed = r.json()
        assert composed["id"]
        assert composed["type"] == "plugin"


class TestMcpBuilderSmoke:
    """The two admin builders: their pages, and the turn that opens a conversation."""

    def test_editing_an_unknown_package_is_a_404(self, seeded_app_both):
        """Same reason as the source below: an edit page pointed at nothing
        would render an empty builder that CREATES on save."""
        client, headers = seeded_app_both["client"], _admin_headers(seeded_app_both)
        assert refused_with(client, "/admin/data-packages/does-not-exist/edit", headers=headers) == 404

    def test_editing_an_unknown_source_is_a_404(self, seeded_app_both):
        """The edit page is the create page pointed at a row — so it has to
        refuse an id that is not one, rather than rendering an empty builder
        that would register a second source on save."""
        client, headers = seeded_app_both["client"], _admin_headers(seeded_app_both)
        assert refused_with(client, "/admin/mcp-sources/does-not-exist/edit", headers=headers) == 404

    def test_builder_page_renders_for_an_admin(self, seeded_app_both):
        r = seeded_app_both["client"].get("/admin/mcp-sources/new", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        assert 'id="agnes-spa"' in r.text

    def test_the_old_new_linked_app_path_redirects(self, seeded_app_both):
        """There is no separate create step for a linked app any more:
        publishing them is picking a connected server and reading its list."""
        r = seeded_app_both["client"].get(
            "/admin/linked-apps/new",
            headers=_admin_headers(seeded_app_both),
            follow_redirects=False,
        )
        assert r.status_code == 302, r.text
        assert r.headers["location"] == "/admin/linked-apps"

    def test_the_opening_turn_reports_slots_and_engine(self, seeded_app_both):
        """An empty first message is the builder speaking first; it must come
        back with what is still open, so the panel can show progress."""
        r = seeded_app_both["client"].post(
            "/api/admin/mcp-sources/builder/turn",
            json={"message": "", "history": []},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reply"]
        assert body["engine"] in ("stub", "model")
        assert [s["key"] for s in body["slots"]] == ["endpoint", "auth", "name", "tools"]
        assert not any(s["known"] for s in body["slots"])

    def test_it_writes_nothing(self, seeded_app_both):
        client = seeded_app_both["client"]
        headers = _admin_headers(seeded_app_both)
        before = client.get("/api/admin/mcp-sources", headers=headers)
        client.post(
            "/api/admin/mcp-sources/builder/turn",
            json={"message": "connect our CRM server", "history": []},
            headers=headers,
        )
        after = client.get("/api/admin/mcp-sources", headers=headers)
        assert before.json() == after.json(), "a builder turn registered a source"


# ---------------------------------------------------------------------------
# Flea Upload — state machine, visibility rules
# ---------------------------------------------------------------------------


class TestFleaUploadSmoke:
    def _upload(self, client, headers, zip_bytes, entity_type="skill"):
        import io

        return client.post(
            "/api/store/entities",
            files={"file": ("bundle.zip", io.BytesIO(zip_bytes), "application/zip")},
            data={"type": entity_type},
            headers=headers,
        )

    def test_upload_valid_skill_approved(self, seeded_app_both):
        r = self._upload(
            seeded_app_both["client"], _admin_headers(seeded_app_both), make_skill_zip("smoke-skill-valid")
        )
        assert r.status_code == 201
        assert r.json()["visibility_status"] == "approved"

    def test_entity_status(self, seeded_app_both):
        """GET /entities/{id}/status — owner-facing review-pipeline status."""
        r = self._upload(
            seeded_app_both["client"], _admin_headers(seeded_app_both), make_skill_zip("smoke-skill-status")
        )
        assert r.status_code == 201
        eid = r.json()["id"]
        s = seeded_app_both["client"].get(f"/api/store/entities/{eid}/status", headers=_admin_headers(seeded_app_both))
        assert s.status_code == 200, s.text
        body = s.json()
        assert body["entity_id"] == eid
        assert body["visibility_status"] == "approved"
        assert body["submission"]["status"] == "approved"

    def test_upload_fails_short_description(self, seeded_app_both):
        r = self._upload(
            seeded_app_both["client"], _admin_headers(seeded_app_both), make_bad_desc_zip("smoke-bad-desc")
        )
        assert r.status_code == 422
        assert r.json()["detail"]["code"] == "validation_failed"

    def test_upload_fails_missing_name(self, seeded_app_both):
        r = self._upload(seeded_app_both["client"], _admin_headers(seeded_app_both), make_no_name_zip())
        assert r.status_code in (400, 422)

    def test_upload_fails_security_blocked(self, seeded_app_both):
        r = self._upload(
            seeded_app_both["client"], _admin_headers(seeded_app_both), make_security_fail_zip("smoke-sec-fail")
        )
        assert r.status_code == 422
        assert r.json()["detail"]["code"] == "security_blocked"

    def test_upload_duplicate_name_409(self, seeded_app_both):
        zb = make_skill_zip("smoke-duplicate-skill")
        self._upload(seeded_app_both["client"], _admin_headers(seeded_app_both), zb)
        r2 = self._upload(seeded_app_both["client"], _admin_headers(seeded_app_both), zb)
        assert r2.status_code == 409

    def test_upload_type_mismatch_returns_422(self, seeded_app_both):
        """Uploading a skill zip with type='plugin' declared → validation_failed."""
        # skill zip but type=plugin is a type-mismatch
        r = self._upload(
            seeded_app_both["client"],
            _admin_headers(seeded_app_both),
            make_skill_zip("smoke-type-mismatch"),
            entity_type="plugin",  # wrong type for a skill zip
        )
        # Should fail with validation error (wrong manifest for type)
        assert r.status_code == 422, r.text

    def test_pending_entity_not_visible_to_other_user(self, seeded_app_both, monkeypatch):
        # The entity is expected to STAY `pending`, which needs the guardrail
        # runner to hold it: `src.store_guardrails.runner` reads
        # ANTHROPIC_API_KEY / LLM_API_KEY straight from the process env, and
        # with either present the (mock-approving) review below actually runs
        # and the entity goes visible — so the analyst sees it and the
        # assertions here fail. That env var is process-global state this test
        # does not set, and something in the same xdist worker can leave it
        # behind with a bare `os.environ[...] =` that no monkeypatch reverts
        # (app/chat/runner.py's broker dummy). Pinning it makes the test say
        # what it means instead of flaking on the test distribution.
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            lambda *a, **kw: {
                "risk_level": "low",
                "summary": "mock approve",
                "findings": [],
                "reviewed_by_model": "mock",
                "error": None,
            },
        )
        monkeypatch.setattr("app.api.store.get_guardrails_enabled", lambda: True)
        monkeypatch.setattr("app.api.store.get_guardrails_llm_provider_ready", lambda: True)

        import io

        zb = make_skill_zip("smoke-pending-skill")
        rc = seeded_app_both["client"].post(
            "/api/store/entities",
            files={"file": ("bundle.zip", io.BytesIO(zb), "application/zip")},
            data={"type": "skill"},
            headers=_admin_headers(seeded_app_both),
        )
        assert rc.status_code == 201
        entity = rc.json()
        assert entity["visibility_status"] == "pending"
        entity_id = entity["id"]

        # analyst (non-owner) should NOT see it in list
        rl = seeded_app_both["client"].get("/api/store/entities", headers=_analyst_headers(seeded_app_both))
        assert rl.status_code == 200
        rl_body = rl.json()
        rl_items = rl_body if isinstance(rl_body, list) else rl_body.get("items", [])
        ids_in_list = [e["id"] for e in rl_items]
        assert entity_id not in ids_in_list

        # analyst direct get should be 403/404
        rd = seeded_app_both["client"].get(
            f"/api/store/entities/{entity_id}", headers=_analyst_headers(seeded_app_both)
        )
        assert rd.status_code in (403, 404)

    def test_pending_entity_visible_to_owner(self, seeded_app_both, monkeypatch):
        """Owner (uploader) can see their own pending entity in the store listing."""
        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            lambda *a, **kw: {
                "risk_level": "low",
                "summary": "mock",
                "findings": [],
                "reviewed_by_model": "mock",
                "error": None,
            },
        )
        monkeypatch.setattr("app.api.store.get_guardrails_enabled", lambda: True)
        monkeypatch.setattr("app.api.store.get_guardrails_llm_provider_ready", lambda: True)
        import io

        zb = make_skill_zip("smoke-owner-sees-own-pending")
        rc = seeded_app_both["client"].post(
            "/api/store/entities",
            files={"file": ("bundle.zip", io.BytesIO(zb), "application/zip")},
            data={"type": "skill"},
            headers=_admin_headers(seeded_app_both),
        )
        assert rc.status_code == 201
        entity = rc.json()
        assert entity["visibility_status"] == "pending"
        entity_id = entity["id"]
        # Owner (admin) should see it in their own listing
        rl = seeded_app_both["client"].get("/api/store/entities", headers=_admin_headers(seeded_app_both))
        assert rl.status_code == 200
        rl_body = rl.json()
        rl_items = rl_body if isinstance(rl_body, list) else rl_body.get("items", [])
        ids_in_list = [e["id"] for e in rl_items]
        assert entity_id in ids_in_list, "Owner cannot see their own pending entity in store listing"

    def test_pending_entity_visible_to_admin(self, seeded_app_both, monkeypatch):
        """Admin can GET a pending entity directly."""
        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            lambda *a, **kw: {
                "risk_level": "low",
                "summary": "mock",
                "findings": [],
                "reviewed_by_model": "mock",
                "error": None,
            },
        )
        monkeypatch.setattr("app.api.store.get_guardrails_enabled", lambda: True)
        monkeypatch.setattr("app.api.store.get_guardrails_llm_provider_ready", lambda: True)
        import io

        zb = make_skill_zip("smoke-admin-sees-pending")
        rc = seeded_app_both["client"].post(
            "/api/store/entities",
            files={"file": ("bundle.zip", io.BytesIO(zb), "application/zip")},
            data={"type": "skill"},
            headers=_admin_headers(seeded_app_both),
        )
        assert rc.status_code == 201
        entity = rc.json()
        assert entity["visibility_status"] == "pending"
        entity_id = entity["id"]
        # Admin can see it directly
        r = seeded_app_both["client"].get(
            f"/api/store/entities/{entity_id}",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200, r.text

    def test_approved_entity_visible_to_everyone(self, seeded_app_both):
        import io

        zb = make_skill_zip("smoke-approved-visible")
        rc = seeded_app_both["client"].post(
            "/api/store/entities",
            files={"file": ("bundle.zip", io.BytesIO(zb), "application/zip")},
            data={"type": "skill"},
            headers=_admin_headers(seeded_app_both),
        )
        assert rc.status_code == 201
        entity_id = rc.json()["id"]
        r = seeded_app_both["client"].get(f"/api/store/entities/{entity_id}", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# My Stack
# ---------------------------------------------------------------------------


class TestMyStackSmoke:
    def _upload_skill(self, client, admin_headers, name):
        import io

        r = client.post(
            "/api/store/entities",
            files={"file": ("bundle.zip", io.BytesIO(make_skill_zip(name)), "application/zip")},
            data={"type": "skill"},
            headers=admin_headers,
        )
        assert r.status_code == 201
        return r.json()["id"]

    def test_install_skill_appears_in_stack(self, seeded_app_both):
        client = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)
        entity_id = self._upload_skill(client, h, "stack-install-skill")
        ri = client.post(f"/api/store/entities/{entity_id}/install", headers=h)
        assert ri.status_code in (200, 201)
        rs = client.get("/api/my-stack", headers=h)
        assert rs.status_code == 200
        ids = [e["entity_id"] for e in rs.json().get("store", [])]
        assert entity_id in ids

    def test_install_plugin_appears_in_stack(self, seeded_app_both):
        import io

        client = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)
        r = client.post(
            "/api/store/entities",
            files={"file": ("bundle.zip", io.BytesIO(make_plugin_zip("stack-install-plugin")), "application/zip")},
            data={"type": "plugin"},
            headers=h,
        )
        assert r.status_code == 201
        entity_id = r.json()["id"]
        ri = client.post(f"/api/store/entities/{entity_id}/install", headers=h)
        assert ri.status_code in (200, 201)
        rs = client.get("/api/my-stack", headers=h)
        assert entity_id in [e["entity_id"] for e in rs.json().get("store", [])]

    def test_install_agent_appears_in_stack(self, seeded_app_both):
        import io

        client = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)
        r = client.post(
            "/api/store/entities",
            files={"file": ("bundle.zip", io.BytesIO(make_agent_zip("stack-install-agent")), "application/zip")},
            data={"type": "agent"},
            headers=h,
        )
        assert r.status_code == 201
        entity_id = r.json()["id"]
        ri = client.post(f"/api/store/entities/{entity_id}/install", headers=h)
        assert ri.status_code in (200, 201)
        rs = client.get("/api/my-stack", headers=h)
        assert entity_id in [e["entity_id"] for e in rs.json().get("store", [])]

    def test_uninstall_removes_from_stack(self, seeded_app_both):
        client = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)
        entity_id = self._upload_skill(client, h, "stack-uninstall-skill")
        client.post(f"/api/store/entities/{entity_id}/install", headers=h)
        rd = client.delete(f"/api/store/entities/{entity_id}/install", headers=h)
        assert rd.status_code == 204
        rs = client.get("/api/my-stack", headers=h)
        assert entity_id not in [e["entity_id"] for e in rs.json().get("store", [])]

    def test_cli_my_stack_show_lists_installed(self, cli_client_both, seeded_app_both):
        """agnes my-stack show output contains entity name after install."""
        client = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)
        entity_id = self._upload_skill(client, h, "cli-stack-show-skill")
        client.post(f"/api/store/entities/{entity_id}/install", headers=h)
        result = cli_client_both["invoke"](["my-stack", "show"])
        assert result.exit_code == 0
        assert "cli-stack-show-skill" in result.output

    def test_cli_my_stack_show_after_removal(self, cli_client_both, seeded_app_both):
        """agnes my-stack show output does not contain entity after uninstall."""
        client = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)
        entity_id = self._upload_skill(client, h, "cli-stack-remove-skill")
        client.post(f"/api/store/entities/{entity_id}/install", headers=h)
        client.delete(f"/api/store/entities/{entity_id}/install", headers=h)
        result = cli_client_both["invoke"](["my-stack", "show"])
        assert result.exit_code == 0
        assert "cli-stack-remove-skill" not in result.output


# ---------------------------------------------------------------------------
# Library (desktop-web IA parity, spec §5.1-§5.2) — final-review C-1: none of
# the four routes had ANY smoke/behavioral coverage on both app-state
# backends. `build_library_model` fans out over ~10 repositories, so this is
# the mechanism that would have caught a new route answering differently on
# the frozen DuckDB backend than on Postgres.
# ---------------------------------------------------------------------------


class TestLibrarySmoke:
    def test_list_answers_the_closed_envelope_on_both_backends(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/library", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        assert set(body) == {"generated_for", "definitions", "counts", "tabs", "next_cursor", "load_errors"}
        assert body["generated_for"]["credential"] == "session"

    def test_show_a_data_package_row_on_both_backends(self, seeded_app_both):
        """A Library data-package row resolves via `StackResolver.browse` —
        grant-based, not admin god-mode (same rule `_seed_library_rows` in
        `tests/test_vocabulary_catalog.py` documents) — so this needs a real
        grant even for the admin caller, or `_resolve_row` sees no row at
        all and 404s. `requirement="available"` is passed explicitly
        (matching every real caller — `POST /api/admin/grants`'s own
        Pydantic model always supplies one, `app/api/access.py:1209`):
        leaving it `None` answers `available` on DuckDB (a column DEFAULT)
        but stores a genuine SQL NULL on Postgres, which
        `StackResolver._grants`'s `requirement == "required"`/`"available"`
        split matches neither bucket of — an omitted `requirement` is a
        fixture bug, not a backend one, so this test does not lean on either
        column default."""
        from src.repositories import (
            data_packages_repo,
            resource_grants_repo,
            user_group_members_repo,
            user_groups_repo,
        )

        pkg_id = data_packages_repo().create(
            name="Smoke Test Package",
            slug="library-smoke-package",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        everyone = user_groups_repo().get_by_name("Everyone")
        members = user_group_members_repo()
        # "Auto-membership" is a UX label, not a seeded row (task-13-review
        # T12 fixture note, `tests/test_vocabulary_catalog.py`): the admin
        # caller needs an actual `user_group_members` row here too, same as
        # any other user, or `StackResolver.browse` sees no grant at all.
        if not members.has_membership("admin1", everyone["id"]):
            members.add_member("admin1", everyone["id"], source="test")
        resource_grants_repo().create(
            group_id=everyone["id"],
            resource_type="data_package",
            resource_id=pkg_id,
            assigned_by="admin1",
            requirement="available",
        )
        r = seeded_app_both["client"].get(
            f"/api/library/data_package/{pkg_id}", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 200
        body = r.json()
        assert body["row"]["id"] == pkg_id
        assert "detail" in body and "access" in body

    def test_show_an_unknown_row_is_a_typed_404_on_both_backends(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/library/data_package/does-not-exist", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404
        assert r.json()["detail"]["error"] == "not_found"

    def test_membership_add_then_remove_round_trips_on_both_backends(self, seeded_app_both):
        """`files` (a Collection the caller owns) needs no RBAC grant setup —
        the smallest fixture that exercises the full dispatch + re-read cycle
        (`_dispatch_membership` -> `add_artefact`/`remove_artefact`)."""
        client = seeded_app_both["client"]
        h = _analyst_headers(seeded_app_both)
        rc = client.post("/api/collections", json={"name": "Library Smoke Collection"}, headers=h)
        assert rc.status_code == 201, rc.text
        corpus_id = rc.json()["id"]

        ra = client.post(f"/api/library/files/{corpus_id}/membership", headers=h)
        assert ra.status_code in (200, 201)
        assert ra.json()["row"]["access"]["member"] is True

        rr = client.delete(f"/api/library/files/{corpus_id}/membership", headers=h)
        assert rr.status_code == 200
        assert rr.json()["row"]["access"]["member"] is False

    def test_collection_page_and_facts_answer_on_both_backends(self, seeded_app_both):
        client = seeded_app_both["client"]
        h = _analyst_headers(seeded_app_both)
        rc = client.post("/api/collections", json={"name": "Collection Page Smoke"}, headers=h)
        assert rc.status_code == 201, rc.text
        slug = rc.json()["slug"]

        page = client.get(f"/api/library/collections/{slug}", headers=h)
        assert page.status_code == 200, page.text
        assert page.json()["files_total_all"] == 0
        facts = client.get(f"/api/library/collections/{slug}/facts", headers=h)
        assert facts.status_code == 200, facts.text
        assert client.get("/api/library/collections/no-such-slug", headers=h).status_code == 404

    def test_collection_file_page_answers_on_both_backends(self, seeded_app_both):
        client = seeded_app_both["client"]
        h = _analyst_headers(seeded_app_both)
        rc = client.post("/api/collections", json={"name": "File Page Smoke"}, headers=h)
        assert rc.status_code == 201, rc.text
        slug = rc.json()["slug"]

        corpus_id = rc.json()["id"]
        up = client.post(
            f"/api/collections/{corpus_id}/files",
            files=[("files", ("notes.txt", b"hello", "text/plain"))],
            headers=h,
        )
        assert up.status_code == 201, up.text
        file_id = up.json()[0]["file_id"]

        page = client.get(f"/api/library/collections/{slug}/files/{file_id}", headers=h)
        assert page.status_code == 200, page.text
        assert page.json()["filename"] == "notes.txt"
        graph = client.get(f"/api/library/collections/{slug}/files/{file_id}/graph", headers=h)
        assert graph.status_code == 200, graph.text
        assert client.get(f"/api/library/collections/{slug}/files/no-such-file", headers=h).status_code == 404


# ---------------------------------------------------------------------------
# CLI — CliRunner through in-process transport
# ---------------------------------------------------------------------------


class TestLibraryConnectionsSmoke:
    def test_a_connection_is_listed_shown_and_has_a_page_on_both_backends(self, seeded_app_both):
        from src.repositories import mcp_sources_repo, tool_registry_repo
        from src.repositories.tool_registry import PASSTHROUGH

        mcp_sources_repo().upsert(
            id="src_smoke_tracker",
            name="Smoke Tracker",
            transport="http",
            url="https://tracker.example/mcp",
            scope="per_user",
        )
        tool_registry_repo().upsert(
            tool_id="src_smoke_tracker.create_task",
            source_id="src_smoke_tracker",
            original_name="create_task",
            exposed_name="smoke_create_task",
            mode=PASSTHROUGH,
            description="Create a task.",
            mutating=True,
        )
        client, headers = seeded_app_both["client"], _admin_headers(seeded_app_both)

        listing = client.get("/api/library", params={"section": "mcp_source"}, headers=headers)
        assert listing.status_code == 200, listing.text
        rows = [row for tab in listing.json()["tabs"] for sec in tab["sections"] for row in sec["rows"]]
        assert [(row["kind"], row["id"]) for row in rows] == [("mcp_source", "src_smoke_tracker")]
        assert rows[0]["connection"] == {
            "scope": "per_user",
            "state": "sign_in_needed",
            "connect_path": "/settings/connections",
            "catalog_slug": None,
            "catalog_name": None,
        }

        shown = client.get("/api/library/mcp_source/src_smoke_tracker", headers=headers)
        assert shown.status_code == 200, shown.text
        assert shown.json()["detail"]["tools"] == [
            {
                "name": "smoke_create_task",
                "description": "Create a task.",
                "mutating": True,
                "allowed": True,
                "agents_allowed": True,
                "agents_refusal": None,
            }
        ]

        page = client.get("/connections/src_smoke_tracker", headers=headers)
        assert page.status_code == 200, page.text

        assert refused_with(client, "/connections/no-such-source", headers=headers) == 404


class TestCLISmoke:
    def test_my_stack_show(self, cli_client_both):
        result = cli_client_both["invoke"](["my-stack", "show"])
        assert result.exit_code == 0

    def test_query_select_one(self, cli_client_both, registered_table_both):
        result = cli_client_both["invoke"](["query", "--remote", "SELECT 1 AS n"])
        assert result.exit_code == 0

    def test_diagnose(self, cli_client_both):
        result = cli_client_both["invoke"](["diagnose"])
        assert result.exit_code == 0

    def test_catalog(self, cli_client_both, registered_table_both):
        result = cli_client_both["invoke"](["catalog"])
        assert result.exit_code == 0

    @pytest.mark.parametrize(
        "subcommand",
        [
            pytest.param("store", id="store"),
            pytest.param("marketplace", id="marketplace"),
            pytest.param("snapshot", id="snapshot"),
        ],
    )
    def test_subcommand_help(self, cli_client_both, subcommand):
        result = cli_client_both["invoke"]([subcommand, "--help"])
        assert result.exit_code == 0

    def test_auth_token_list(self, cli_client_both):
        result = cli_client_both["invoke"](["auth", "token", "list"])
        assert result.exit_code == 0

    def test_schema_table(self, cli_client_both, registered_table_both):
        """agnes schema <table_id> exits 0 and prints column info."""
        table_id = registered_table_both["table_id"]
        result = cli_client_both["invoke"](["schema", table_id])
        assert result.exit_code == 0, f"schema failed: {result.output}"


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


class TestTokensSmoke:
    def test_tokens_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/auth/tokens", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_token_create_get_delete(self, seeded_app_both):
        h = _admin_headers(seeded_app_both)
        rc = seeded_app_both["client"].post("/auth/tokens", json={"name": "smoke-token"}, headers=h)
        assert rc.status_code == 201
        assert "token" in rc.json()
        token_id = rc.json()["id"]
        rg = seeded_app_both["client"].get(f"/auth/tokens/{token_id}", headers=h)
        assert rg.status_code == 200
        rd = seeded_app_both["client"].delete(f"/auth/tokens/{token_id}", headers=h)
        assert rd.status_code == 204

    def test_telemetry_token_mint(self, seeded_app_both):
        h = _admin_headers(seeded_app_both)
        r = seeded_app_both["client"].post("/auth/tokens/telemetry", json={"device": "smoke"}, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 201
        assert r.json()["expires_at"] is None

    def test_admin_tokens_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/auth/admin/tokens", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Scripts
# ---------------------------------------------------------------------------


class TestScriptsSmoke:
    def test_scripts_list(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/scripts",
            headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
        )
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class TestSettingsSmoke:
    def test_settings_get(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/settings", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_settings_dataset_put(self, seeded_app_both):
        r = seeded_app_both["client"].put("/api/settings/dataset", json={}, headers=_admin_headers(seeded_app_both))
        assert r.status_code in (200, 422)


# ---------------------------------------------------------------------------
# Marketplaces
# ---------------------------------------------------------------------------


class TestMarketplacesSmoke:
    def test_marketplaces_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/marketplaces", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_marketplace_items(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/marketplace/items", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_marketplace_categories(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/marketplace/categories", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_marketplace_format_guide(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/marketplace/format-guide", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        assert r.json()["markdown"]

    def test_marketplace_curated_missing(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/marketplace/curated/nonexistent-mp/nonexistent-plugin",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "plugin_not_found"

    def test_marketplace_skill_read_missing(self, seeded_app_both, monkeypatch):
        from app import switches

        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "mcp_skill_read" or real(name))
        r = seeded_app_both["client"].get(
            "/api/v2/marketplace/skill?name=nonexistent-skill",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 404, r.text
        assert r.json()["detail"]["error"] == "skill_not_found"

    def test_marketplace_flea_detail_missing(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/marketplace/flea/nonexistent-entity/detail",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "entity_not_found"


# ---------------------------------------------------------------------------
# Admin dashboard signals (the /admin "Needs fixing" zone)
# ---------------------------------------------------------------------------


class TestAdminDashboardSmoke:
    def test_signals_shape(self, seeded_app_both):
        from app.services.admin_dashboard import invalidate_cache

        # The zone-2 TTL cache is process-global, so the duckdb leg of this
        # parametrised fixture would otherwise serve its rollup to the pg leg.
        invalidate_cache()
        r = seeded_app_both["client"].get(
            "/api/admin/dashboard/signals",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        body = r.json()
        assert body["zone"] == "needs_fixing"
        assert isinstance(body["signals"], list)
        # Clear signals are omitted, never returned at zero — an empty list is
        # the healthy state and the page renders it as such.
        for sig in body["signals"]:
            assert sig["count"] > 0 or sig["failed"] is True
            assert set(sig) >= {"key", "title", "zone", "severity", "failed", "count", "href", "blurb"}
        invalidate_cache()

    def test_signals_requires_admin(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/admin/dashboard/signals")
        assert r.status_code in (401, 403)

    def test_overview_returns_setup_chain_and_queues(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/dashboard/overview",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        body = r.json()
        assert isinstance(body["needs_you"], list)
        assert body["setup"]["total"] == len(body["setup"]["steps"])
        assert seeded_app_both["client"].get("/api/admin/dashboard/overview").status_code in (401, 403)

    def test_resources_gated_by_switch_and_shaped(self, seeded_app_both, monkeypatch):
        from app import switches
        from app.services.server_resources import invalidate_cache

        client = seeded_app_both["client"]
        headers = _admin_headers(seeded_app_both)
        real = switches.switch_value
        monkeypatch.setattr(
            switches, "switch_value", lambda name: False if name == "admin_server_resources" else real(name)
        )
        assert client.get("/api/admin/dashboard/resources", headers=headers).status_code == 404
        assert client.get("/api/admin/dashboard/overview", headers=headers).json()["server_resources"] is False

        monkeypatch.setattr(switches, "switch_value", real)
        invalidate_cache()
        r = client.get("/api/admin/dashboard/resources", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) == {"disk", "extracts", "memory", "cpu"}
        assert body["disk"]["data"]["total_bytes"] > 0
        assert body["disk"]["status"] in ("ok", "warning", "error")
        assert isinstance(body["extracts"]["sources"], list)
        assert set(body["cpu"]) == {"logical_count", "quota_cores", "load_1m", "load_5m", "load_15m"}
        assert client.get("/api/admin/dashboard/overview", headers=headers).json()["server_resources"] is True
        assert client.get("/api/admin/dashboard/resources").status_code in (401, 403)
        invalidate_cache()


# ---------------------------------------------------------------------------
# Reports (marketplace usage digest)
# ---------------------------------------------------------------------------


class TestReportsSmoke:
    def test_digest_daily(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/reports/marketplace-digest?period=daily",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        body = r.json()
        for key in (
            "meta",
            "headline_kpis",
            "trend_series",
            "by_source",
            "top_items",
            "installs",
            "marketplace_health",
        ):
            assert key in body

    def test_digest_weekly(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/reports/marketplace-digest?period=weekly",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200
        assert r.json()["meta"]["report_type"] == "weekly"

    def test_digest_bad_period(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/reports/marketplace-digest?period=bogus",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# Privacy (public, unauthenticated statement — CON-2)
# ---------------------------------------------------------------------------


class TestPrivacyPageSmoke:
    def test_answers_without_credentials(self, seeded_app_both):
        r = seeded_app_both["client"].get("/privacy", follow_redirects=False)
        assert r.status_code == 200


class TestUpgradeFreezeSmoke:
    def test_freeze_lifecycle(self, seeded_app_both):
        c = seeded_app_both["client"]
        h = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
        assert c.get("/api/admin/upgrade-freeze", headers=h).json()["active"] is False
        r = c.post("/api/admin/upgrade-freeze", headers=h, json={"hours": 1})
        assert r.status_code == 201 and r.json()["active"] is True
        r = c.delete("/api/admin/upgrade-freeze", headers=h)
        assert r.status_code == 204
        assert c.get("/api/admin/upgrade-freeze", headers=h).json()["active"] is False


# ---------------------------------------------------------------------------
# Read-only view-as
# ---------------------------------------------------------------------------


class TestViewAsSmoke:
    """The two view-as routes, on both backends.

    Behavioural depth lives in tests/test_view_as_readonly.py (the read-only
    guard, narrowing, ticket binding, audit attribution, the banner). What is
    worth re-asserting HERE is the part that is backend-shaped: entering and
    exiting both write an audit row through the frozen DuckDB/Postgres pair,
    and these are the gates that must refuse before any of that is reached.
    """

    def test_a_non_admin_cannot_enter(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/admin/view-as",
            data={"user_id": "admin1", "csrf_token": "x", "next": "/me/profile"},
            headers=_analyst_headers(seeded_app_both),
            follow_redirects=False,
        )
        assert r.status_code == 403, r.text

    def test_an_automation_credential_cannot_enter(self, seeded_app_both):
        """A PAT has no browser to show the banner in and no cookie jar to exit
        with, so the mode would be invisible state on an automation token — the
        route refuses even for a real admin."""
        r = seeded_app_both["client"].post(
            "/admin/view-as",
            data={"user_id": "analyst1", "csrf_token": "x", "next": "/me/profile"},
            headers=_admin_headers(seeded_app_both),
            follow_redirects=False,
        )
        assert r.status_code == 403, r.text

    def test_exiting_without_a_csrf_token_is_refused(self, seeded_app_both):
        """Exit mounts no auth dependency by design (get_current_user resolves
        to the TARGET while the mode is on), so its CSRF check is the gate that
        has to hold."""
        r = seeded_app_both["client"].post(
            "/admin/view-as/exit",
            data={"csrf_token": "", "next": "/me/profile"},
            follow_redirects=False,
        )
        assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# Issue reports (issue reporting step 1) — PG-only per the A3 ratchet
# ---------------------------------------------------------------------------

_ISSUE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

#: Must clear `app.support_config.MIN_SECRET_LENGTH` (32) or the receiver
#: treats it as unset and answers 503 where this test expects 200/401.
_SMOKE_PUSH_SECRET = "smoke-push-secret-" + "x" * 20


def _assert_issue_501(r):
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend", r.text


class TestIssueReportsSmoke:
    """Every issue route answers on Postgres and fails clean on DuckDB.

    Asserted per backend, never as ``in (200, 501)``: the report channel is
    open to any signed-in caller, the queue and resolve are admin-only, and a
    DuckDB-backed instance must answer the TYPED 501 before it ever validates
    a body — a raw 500 or a 422 would be a different bug wearing the same
    colour. Behaviour depth (ownership 404, PNG magic bytes, webhook mirror,
    number sequence) lives in tests/db_pg/test_issues_api_pg.py.
    """

    def _file(self, s, title="Smoke: tables render raw while streaming"):
        return s["client"].post(
            "/api/issues",
            json={"title": title, "body": "smoke", "kind": "bug", "page_url": "/chat"},
            headers=_analyst_headers(s),
        )

    def test_an_unsigned_file_link_is_404_on_either_backend(self, seeded_app_both):
        r = seeded_app_both["client"].get(f"/api/issue-file-links/iss_x/u1/9999999999/{'0' * 64}")
        assert r.status_code == 404, r.text
        assert r.json()["detail"]["error"] == "issue_not_found"

    def test_report_and_mine(self, seeded_app_both):
        s = seeded_app_both
        r = self._file(s)
        if s["backend"] != "pg":
            _assert_issue_501(r)
            _assert_issue_501(s["client"].get("/api/issues/mine", headers=_analyst_headers(s)))
            return
        assert r.status_code == 201, r.text
        row = r.json()
        assert row["status"] == "open" and row["kind"] == "bug" and isinstance(row["number"], int)
        mine = s["client"].get("/api/issues/mine", headers=_analyst_headers(s))
        assert mine.status_code == 200, mine.text
        body = mine.json()
        assert set(body) == {
            "data",
            "count",
            "truncated",
            "categorizes",
            "mirror_gap",
            "responder_queue",
            "facets",
        }
        assert isinstance(body["categorizes"], bool)
        assert any(x["id"] == row["id"] for x in body["data"])

    def test_show_and_comment(self, seeded_app_both):
        s = seeded_app_both
        if s["backend"] != "pg":
            _assert_issue_501(s["client"].get("/api/issues/iss_x", headers=_analyst_headers(s)))
            _assert_issue_501(
                s["client"].post("/api/issues/iss_x/comments", json={"body": "more"}, headers=_analyst_headers(s))
            )
            return
        row = self._file(s).json()
        c = s["client"].post(
            f"/api/issues/{row['id']}/comments", json={"body": "more detail"}, headers=_analyst_headers(s)
        )
        assert c.status_code == 201, c.text
        assert c.json()["author_kind"] == "reporter"
        show = s["client"].get(f"/api/issues/{row['number']}", headers=_analyst_headers(s))
        assert show.status_code == 200, show.text
        assert [x["body"] for x in show.json()["comments"]] == ["more detail"]
        # an admin reads any issue; a reply by the admin is tagged as such
        assert s["client"].get(f"/api/issues/{row['id']}", headers=_admin_headers(s)).status_code == 200
        reply = s["client"].post(f"/api/issues/{row['id']}/comments", json={"body": "on it"}, headers=_admin_headers(s))
        assert reply.status_code == 201 and reply.json()["author_kind"] == "admin", reply.text

    def test_participants(self, seeded_app_both):
        s = seeded_app_both
        h = _analyst_headers(s)
        if s["backend"] != "pg":
            _assert_issue_501(s["client"].get("/api/issues/shared", headers=h))
            _assert_issue_501(s["client"].post("/api/issues/iss_x/participants", json={"email": "a@b.c"}, headers=h))
            _assert_issue_501(s["client"].delete("/api/issues/iss_x/participants/me", headers=h))
            return
        row = self._file(s).json()
        added = s["client"].post(f"/api/issues/{row['id']}/participants", json={"email": "admin@test.com"}, headers=h)
        assert added.status_code == 200 and added.json()["added"] is True, added.text
        shared = s["client"].get("/api/issues/shared", headers=_admin_headers(s))
        assert shared.status_code == 200 and row["id"] in {x["id"] for x in shared.json()["data"]}, shared.text
        gone = s["client"].delete(f"/api/issues/{row['id']}/participants/admin@test.com", headers=h)
        assert gone.status_code == 204, gone.text

    def test_duplicate(self, seeded_app_both):
        s = seeded_app_both
        body = {"of": "1", "reason": "same", "version": 1}
        r = s["client"].post("/api/issues/iss_x/duplicate", json=body, headers=_admin_headers(s))
        if s["backend"] != "pg":
            _assert_issue_501(r)
            return
        assert r.status_code == 404 and r.json()["detail"]["error"] == "not_found", r.text

    def test_awaiting_reporter(self, seeded_app_both):
        s = seeded_app_both
        h = _admin_headers(s)
        assigned = s["client"].post("/api/issues/iss_x/awaiting-reporter", json={"version": 1}, headers=h)
        if s["backend"] != "pg":
            _assert_issue_501(assigned)
            _assert_issue_501(s["client"].post("/api/admin/issues/iss_x/awaiting-reporter", json={}, headers=h))
            return
        assert assigned.status_code == 404 and assigned.json()["detail"]["error"] == "not_found", assigned.text
        row = self._file(s).json()
        marked = s["client"].post(f"/api/admin/issues/{row['id']}/awaiting-reporter", json={}, headers=h)
        assert marked.status_code == 200 and marked.json()["status"] == "awaiting_customer", marked.text

    def test_escalate(self, seeded_app_both):
        s = seeded_app_both
        h = _analyst_headers(s)
        r = s["client"].post("/api/issues/iss_x/escalate", headers=h)
        if s["backend"] != "pg":
            _assert_issue_501(r)
            return
        assert r.status_code == 404 and r.json()["detail"]["error"] == "not_found", r.text
        row = self._file(s).json()
        unheld = s["client"].post(f"/api/issues/{row['id']}/escalate", headers=h)
        assert unheld.status_code == 409 and unheld.json()["detail"]["error"] == "not_held", unheld.text

    def test_screenshot_roundtrip(self, seeded_app_both, tmp_path, monkeypatch):
        s = seeded_app_both
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        png_headers = {**_analyst_headers(s), "Content-Type": "image/png"}
        if s["backend"] != "pg":
            _assert_issue_501(s["client"].put("/api/issues/iss_x/screenshot", content=_ISSUE_PNG, headers=png_headers))
            _assert_issue_501(s["client"].get("/api/issues/iss_x/screenshot", headers=_analyst_headers(s)))
            return
        row = self._file(s).json()
        put = s["client"].put(f"/api/issues/{row['id']}/screenshot", content=_ISSUE_PNG, headers=png_headers)
        assert put.status_code == 204, put.text
        got = s["client"].get(f"/api/issues/{row['id']}/screenshot", headers=_analyst_headers(s))
        assert got.status_code == 200, got.text
        assert got.headers["content-type"].startswith("image/png")
        assert got.content == _ISSUE_PNG

    def test_comment_attachment_404s_when_there_is_nothing_to_serve(self, seeded_app_both):
        """The route's reachable shape on a report with no synced attachment.

        A ref only ever arrives through an inbound tracker push, which this
        class does not stage — so what is asserted here is the answer for an
        id that names nothing, which is also the answer for one whose bytes
        have not landed. The depth (a ref stored, fetched, and served, and
        another report's id refused) is in
        tests/db_pg/test_issue_comment_attachments_pg.py.
        """
        s = seeded_app_both
        if s["backend"] != "pg":
            _assert_issue_501(s["client"].get("/api/issues/iss_x/attachments/26793", headers=_analyst_headers(s)))
            return
        row = self._file(s).json()
        got = s["client"].get(f"/api/issues/{row['id']}/attachments/26793", headers=_analyst_headers(s))
        assert got.status_code == 404, got.text

    def test_comment_upload_round_trip(self, seeded_app_both, tmp_path, monkeypatch):
        """A reporter attaches a file to their own comment and reads it back.

        The whole of step 2 in one pass on Postgres, and the typed 501 on
        DuckDB. Depth — the content-type refusal, the caps, another
        reporter's comment, the inline/download split — is in
        tests/db_pg/test_issue_comment_uploads_pg.py.
        """
        s = seeded_app_both
        octet = {**_analyst_headers(s), "Content-Type": "application/octet-stream"}
        if s["backend"] != "pg":
            _assert_issue_501(
                s["client"].post("/api/issues/iss_x/comments/isc_x/uploads?filename=a.png", content=b"x", headers=octet)
            )
            _assert_issue_501(s["client"].get("/api/issues/iss_x/uploads/deadbeef", headers=_analyst_headers(s)))
            _assert_issue_501(s["client"].delete("/api/issues/iss_x/uploads/deadbeef", headers=_analyst_headers(s)))
            return
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        row = self._file(s).json()
        comment = s["client"].post(
            f"/api/issues/{row['id']}/comments",
            json={"body": "here it is", "attachment_count": 1},
            headers=_analyst_headers(s),
        )
        assert comment.status_code == 201, comment.text
        assert comment.json()["uploads"] == []

        up = s["client"].post(
            f"/api/issues/{row['id']}/comments/{comment.json()['id']}/uploads"
            "?filename=console.png&media_type=image/png",
            content=_ISSUE_PNG,
            headers=octet,
        )
        assert up.status_code == 201, up.text
        got = s["client"].get(f"/api/issues/{row['id']}/uploads/{up.json()['id']}", headers=_analyst_headers(s))
        assert got.status_code == 200, got.text
        assert got.content == _ISSUE_PNG
        assert got.headers["x-content-type-options"] == "nosniff"

        # And the thread carries it, which is what the strip is built from.
        thread = s["client"].get(f"/api/issues/{row['id']}", headers=_analyst_headers(s))
        assert thread.status_code == 200, thread.text
        assert [u["filename"] for u in thread.json()["comments"][0]["uploads"]] == ["console.png"]

        # Unsent, so its uploader may take it back.
        gone = s["client"].delete(f"/api/issues/{row['id']}/uploads/{up.json()['id']}", headers=_analyst_headers(s))
        assert gone.status_code == 204, gone.text

    def test_admin_queue_and_resolve(self, seeded_app_both):
        s = seeded_app_both
        # the gate answers before the backend does, on both backends
        assert s["client"].get("/api/admin/issues", headers=_analyst_headers(s)).status_code == 403
        assert (
            s["client"].post("/api/admin/issues/iss_x/resolve", json={}, headers=_analyst_headers(s)).status_code == 403
        )
        if s["backend"] != "pg":
            _assert_issue_501(s["client"].get("/api/admin/issues", headers=_admin_headers(s)))
            _assert_issue_501(s["client"].post("/api/admin/issues/iss_x/resolve", json={}, headers=_admin_headers(s)))
            return
        row = self._file(s).json()
        queue = s["client"].get("/api/admin/issues", headers=_admin_headers(s))
        assert queue.status_code == 200, queue.text
        assert any(x["id"] == row["id"] for x in queue.json()["data"])
        done = s["client"].post(
            f"/api/admin/issues/{row['id']}/resolve", json={"resolution_note": "fixed"}, headers=_admin_headers(s)
        )
        assert done.status_code == 200 and done.json()["status"] == "resolved", done.text
        again = s["client"].post(f"/api/admin/issues/{row['id']}/resolve", json={}, headers=_admin_headers(s))
        assert again.status_code == 409 and again.json()["detail"]["error"] == "already_resolved", again.text

    def test_admin_issue_triage_health(self, seeded_app_both):
        s = seeded_app_both
        for path in ("/api/admin/issue-triage/health", "/api/admin/issue-triage/history"):
            assert s["client"].get(path, headers=_analyst_headers(s)).status_code == 403
            off = s["client"].get(path, headers=_admin_headers(s))
            assert (off.status_code, off.json()["detail"]["error"]) == (404, "issue_triage_disabled")

    def test_admin_unlink_external(self, seeded_app_both):
        """The recovery route, on both backends.

        Behaviour lives in ``tests/db_pg/test_issue_external_unlink_pg.py``;
        this is the smoke contract — the admin gate answers before the
        backend does, and DuckDB owes the typed 501.
        """
        s = seeded_app_both
        assert (
            s["client"]
            .post("/api/admin/issues/iss_x/unlink-external", json={"reason": "why"}, headers=_analyst_headers(s))
            .status_code
            == 403
        )
        if s["backend"] != "pg":
            _assert_issue_501(
                s["client"].post(
                    "/api/admin/issues/iss_x/unlink-external", json={"reason": "why"}, headers=_admin_headers(s)
                )
            )
            return
        row = self._file(s).json()
        # Nothing is linked on a freshly filed report, so the honest answer
        # is 409 rather than a success that cleared nothing.
        nothing = s["client"].post(
            f"/api/admin/issues/{row['id']}/unlink-external", json={"reason": "why"}, headers=_admin_headers(s)
        )
        assert nothing.status_code == 409, nothing.text
        assert nothing.json()["detail"]["error"] == "not_externally_managed"

        from src.repositories import issue_reports_repo

        issue_reports_repo().mark_external_filed(row["id"], external_key="EXT-1")
        done = s["client"].post(
            f"/api/admin/issues/{row['id']}/unlink-external",
            json={"reason": "tracker decommissioned"},
            headers=_admin_headers(s),
        )
        assert done.status_code == 200, done.text
        assert done.json()["cleared_external_key"] == "EXT-1"
        assert done.json()["external_key"] is None

    def test_support_changes_receiver(self, seeded_app_both, monkeypatch):
        """The inbound receiver, on both backends.

        Three postures, and the ORDER of the first two is the point: with no
        push secret configured the route answers 503 on BOTH backends
        without resolving a repository, which is why it needs no
        ``_PG_ONLY_ROUTE_EXEMPTIONS`` entry in the mutation parity sweep. It
        is only once a caller authenticates that the backend matters, and
        there DuckDB owes the typed 501 like every other PG-only route.
        """
        s = seeded_app_both

        def push(tok):
            return s["client"].post(
                "/api/support/changes",
                json={"contract_version": 1, "changes": []},
                headers={"Authorization": f"Bearer {tok}"},
            )

        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        assert push("anything").status_code == 503

        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", _SMOKE_PUSH_SECRET)
        assert push("wrong").status_code == 401

        answered = push(_SMOKE_PUSH_SECRET)
        if s["backend"] != "pg":
            _assert_issue_501(answered)
            return
        assert answered.status_code == 200, answered.text
        assert answered.json()["ok"] is True


class TestAgentSessionAnswerRoutesSmoke:
    """The two card-answer routes, on BOTH backends.

    Unlike their SSE sibling (`POST .../messages`, exempted below because an
    open stream does not fit this harness) these are ordinary `202` JSON
    POSTs, so they are covered here for real rather than excluded. What the
    sweep adds over `tests/test_agent_sessions_api.py` is the per-backend
    half: the session row, its agent, and the CHAT grant all resolve the same
    way on DuckDB and on Postgres, and the DuckDB side answers TYPED — the
    refusal is `202 {outcome: "failed", reason: "unknown_request"}`, never a
    500.
    """

    #: The one card the fake runtime is holding. Anything else is unknown to
    #: it, which is what the routes must report rather than accept.
    OPEN_CARD = "appr-open"

    @staticmethod
    def _seed_session(env) -> str:
        """An agent owned by **analyst1** plus a session bound to it, and the
        chat grant `require_session_principal` re-checks on every call.

        Not admin1 on purpose: Admin short-circuits every authorization check,
        so a route exercised as an admin proves only that god-mode works.
        """
        import uuid as _uuid

        from app.chat.types import Surface
        from src.repositories import (
            agents_repo,
            chat_session_repo,
            resource_grants_repo,
            user_group_members_repo,
            user_groups_repo,
        )

        everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
        with contextlib.suppress(Exception):
            resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
        agent_id = str(_uuid.uuid4())
        agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Answer Smoke", slug="answer-smoke")
        session = chat_session_repo().create_session(
            user_email="analyst@test.com",
            surface=Surface.API,
            agent_id=agent_id,
        )
        return session.id

    @classmethod
    def _patch_manager(cls, monkeypatch) -> None:
        """A runtime holding exactly one card, so both outcomes are reachable
        without a sandbox: the open id is accepted, anything else comes back
        as the typed refusal."""
        from app.api import agent_sessions
        from app.chat.manager import Delivery, DeliveryOutcome

        class _OneCardManager:
            async def deliver_approval_decision(
                self,
                chat_id,
                request_id,
                decision,
                *,
                sender_email=None,
                by_person=False,
                by_agent=False,
                idempotency_key=None,
                answered_from="unknown",
            ):
                if request_id != cls.OPEN_CARD:
                    return Delivery(DeliveryOutcome.FAILED, "unknown_request")
                return Delivery(DeliveryOutcome.ACCEPTED_LOCAL)

            async def deliver_question_answer(
                self,
                chat_id,
                request_id,
                *,
                answers=None,
                dismissed=False,
                sender_email=None,
                idempotency_key=None,
                answered_from="unknown",
            ):
                if request_id != cls.OPEN_CARD:
                    return Delivery(DeliveryOutcome.FAILED, "unknown_request")
                return Delivery(DeliveryOutcome.ACCEPTED_LOCAL)

        monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: _OneCardManager())

    @staticmethod
    def _headers(env) -> dict:
        return {"Authorization": f"Bearer {env['analyst_token']}"}

    def test_answering_an_open_approval_card_succeeds_on_both_backends(self, seeded_app_both, monkeypatch):
        env = seeded_app_both
        session_id = self._seed_session(env)
        self._patch_manager(monkeypatch)

        r = env["client"].post(
            f"/api/v1/sessions/{session_id}/approvals/{self.OPEN_CARD}",
            json={"decision": "allow"},
            headers=self._headers(env),
        )
        assert r.status_code == 202, r.text
        assert r.json() == {"delivered": True, "outcome": "accepted_local"}

    def test_answering_an_open_question_card_succeeds_on_both_backends(self, seeded_app_both, monkeypatch):
        env = seeded_app_both
        session_id = self._seed_session(env)
        self._patch_manager(monkeypatch)

        r = env["client"].post(
            f"/api/v1/sessions/{session_id}/questions/{self.OPEN_CARD}",
            json={"answers": {"Which environment?": "staging"}},
            headers=self._headers(env),
        )
        assert r.status_code == 202, r.text
        assert r.json() == {"delivered": True, "outcome": "accepted_local"}

    def test_an_unknown_card_is_refused_typed_on_both_backends(self, seeded_app_both, monkeypatch):
        """The refusal the runtime reports must survive the round trip on
        either backend — `202` with a typed body, never a 500."""
        env = seeded_app_both
        session_id = self._seed_session(env)
        self._patch_manager(monkeypatch)

        for suffix, payload in (
            ("approvals/appr-gone", {"decision": "allow"}),
            ("questions/ques-gone", {"dismissed": True}),
        ):
            r = env["client"].post(
                f"/api/v1/sessions/{session_id}/{suffix}",
                json=payload,
                headers=self._headers(env),
            )
            assert r.status_code == 202, r.text
            assert r.json() == {"delivered": False, "outcome": "failed", "reason": "unknown_request"}

    def test_a_malformed_answer_is_rejected_on_both_backends(self, seeded_app_both, monkeypatch):
        """`400`, not a 500 and not a silent dismissal — the same shape on
        either backend."""
        env = seeded_app_both
        session_id = self._seed_session(env)
        self._patch_manager(monkeypatch)

        bad_decision = env["client"].post(
            f"/api/v1/sessions/{session_id}/approvals/{self.OPEN_CARD}",
            json={"decision": "maybe"},
            headers=self._headers(env),
        )
        assert bad_decision.status_code == 400, bad_decision.text
        assert bad_decision.json()["detail"]["code"] == "invalid_decision"

        both_halves = env["client"].post(
            f"/api/v1/sessions/{session_id}/questions/{self.OPEN_CARD}",
            json={"answers": {"Q": "A"}, "dismissed": True},
            headers=self._headers(env),
        )
        assert both_halves.status_code == 400, both_halves.text
        assert both_halves.json()["detail"]["code"] == "invalid_answer"


class TestAdminWalletSecrets:
    def test_round_trip_or_typed_501(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            key = "0x" + "11" * 32
            r = c.put("/api/admin/wallet/key", json={"private_key": key}, headers=h)
            if seeded_app_both["backend"] == "duckdb":
                assert r.status_code == 501
                assert r.json()["error"] == "requires_postgres_backend"
                return
            assert r.status_code == 200, r.text
            assert key[2:] not in r.text
            rpc = c.put("/api/admin/wallet/rpc-url", json={"url": "https://rpc.example.test/k"}, headers=h)
            assert rpc.status_code == 204
            body = c.get("/api/admin/wallet/secrets", headers=h).json()
            assert body["key"] is True and body["rpc_url"] is True
            assert c.delete("/api/admin/wallet/key", headers=h).status_code == 204
        finally:
            _reset_ephemeral_key_for_tests()


class TestWalletMandates:
    def test_round_trip_or_typed_501(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        body = {"daily_usd": "2", "monthly_usd": "10", "frozen": False}
        put = c.put("/api/v1/wallet/allowances/admin1", json=body, headers=h)
        frozen = c.put("/api/v1/wallet/allowances/admin1/freeze", json={"frozen": True, "reason": "smoke"}, headers=h)
        listed = c.get("/api/v1/wallet/allowances", headers=h)
        mandates = c.get("/api/v1/wallet/mandates", headers=h)
        revoked = c.delete("/api/v1/wallet/mandates/missing", headers=h)
        edited = c.patch("/api/v1/wallet/mandates/missing", headers=h, json={"expected_revision": 1, "amount_usd": "2"})
        finance_mandates = c.get("/api/v1/wallet/finance/mandates", headers=h)
        revocation = c.put("/api/v1/wallet/finance/mandates/missing/revocation", headers=h, json={"reason": "smoke"})
        people = c.get("/api/v1/wallet/people", headers=h, params={"q": "admin"})
        funding_users = c.get("/api/v1/wallet/finance/funding-users", headers=h, params={"q": "admin"})
        person = c.get("/api/v1/wallet/finance/people/admin1", headers=h)
        create = c.post(
            "/api/v1/wallet/mandates",
            headers=h,
            json={
                "agent_id": "a",
                "amount_usd": "1",
                "period": "none",
                "task": "t",
                "expires_at": "2099-01-01T00:00:00+00:00",
            },
        )
        assert create.status_code == 404
        assert edited.status_code == 404
        if seeded_app_both["backend"] == "duckdb":
            responses = (
                put,
                frozen,
                listed,
                mandates,
                revoked,
                finance_mandates,
                revocation,
                people,
                funding_users,
                person,
            )
            for r in responses:
                assert r.status_code == 501
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert put.status_code == 200, put.text
        assert frozen.status_code == 200 and frozen.json()["after"]["frozen"] is True, frozen.text
        assert [a["user"]["id"] for a in listed.json()] == ["admin1"]
        assert mandates.json() == []
        assert revoked.status_code == 404
        assert finance_mandates.status_code == 200, finance_mandates.text
        assert finance_mandates.json()["mandates"] == []
        assert revocation.status_code == 404
        assert people.status_code == 200, people.text
        assert "admin1" in [p["id"] for p in people.json()]
        assert funding_users.status_code == 200, funding_users.text
        assert [p["id"] for p in funding_users.json()] == ["admin1"]
        assert person.status_code == 200 and person.json()["id"] == "admin1", person.text


class TestWalletAccess:
    def test_round_trip_or_typed_501(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        buy = c.post(
            "/api/v1/wallet/access",
            headers=h,
            json={"adapter": "apify", "amount_usd": "1", "purpose": "p", "idempotency_key": "k"},
        )
        assert buy.status_code == 404
        listed = c.get("/api/v1/wallet/access", headers=h)
        one = c.get("/api/v1/wallet/access/missing", headers=h)
        share = c.put("/api/v1/wallet/access/missing/sharing", headers=h, json={"sharing": ["self"]})
        usage = c.get("/api/v1/wallet/access/missing/usage", headers=h)
        call = c.post(
            "/api/v1/wallet/access/tools/apify_search_actors/call",
            headers=h,
            json={"arguments": {"keywords": "maps"}},
        )
        if seeded_app_both["backend"] == "duckdb":
            for r in (listed, one, share, usage, call):
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert listed.status_code == 200 and listed.json() == {"accesses": [], "next_offset": None}
        for r in (one, share, usage):
            assert r.status_code == 404, r.text
            assert r.json()["error"] == "access_not_found"
        assert call.status_code == 404
        assert call.json()["error"] == "no_purchased_access"


class TestWalletMyPurchases:
    def test_round_trip_or_typed_501(self, seeded_app_both, monkeypatch):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        off = c.get("/api/v1/wallet/my/purchases", headers=h)
        assert off.status_code == 404 and off.json()["detail"]["kind"] == "wallet_disabled"
        monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")
        r = c.get("/api/v1/wallet/my/purchases", headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["scope"] == {"kind": "person", "agent_id": None}
        assert body["purchases"] == [] and body["last_page"] is True
        assert body["totals"]["purchases"] == 0


class TestWalletFinanceAccess:
    def test_round_trip_or_typed_501(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        base = "/api/v1/wallet/finance/access"
        listed = c.get(base, headers=h)
        usage = c.get(f"{base}/usage", headers=h)
        writes = (
            c.put(f"{base}/missing/revocation", headers=h, json={"reason": "r"}),
            c.put(f"{base}/missing/sharing", headers=h, json={"sharing": ["self"], "reason": "r"}),
            c.delete(f"{base}/missing/sharing-lock", headers=h, params={"reason": "r"}),
            c.post(f"{base}/missing/provisioning", headers=h, json={"reason": "r"}),
            c.post(f"{base}/missing/test-calls", headers=h, json={"tool": "apify_search_actors", "arguments": {}}),
        )
        if seeded_app_both["backend"] == "duckdb":
            for r in (listed, usage, *writes):
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert listed.status_code == 200 and listed.json() == {"accesses": [], "next_offset": None}
        assert usage.status_code == 200 and usage.json()["rows"] == []
        for r in writes:
            assert r.status_code == 404, r.text


class TestWalletPurchases:
    def test_funding_of_an_unrunnable_agent_is_not_found(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = c.get("/api/v1/wallet/funding", headers=h, params={"agent_id": "no-such-agent"})
        assert r.status_code == 404
        assert r.json() == {"error": "agent_not_found"}

    def test_agent_session_required_or_typed_501(self, seeded_app_both):
        from app.auth.jwt import create_access_token
        from app.chat.types import Surface
        from src.repositories import agents_repo, chat_session_repo

        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        body = {
            "url": "https://merchant.example.com/data",
            "max_amount_usd": "1",
            "purpose": "p",
            "expected_deliverable": "d",
            "idempotency_key": "k",
        }
        assert c.post("/api/v1/wallet/purchases", headers=h, json=body).status_code == 403
        assert c.get("/api/v1/wallet/status", headers=h).status_code == 403
        agents_repo().create(id="ag_smoke", owner_user_id="admin1", name="Smoke", slug="smoke")
        session = chat_session_repo().create_session(
            user_email="admin@test.com", surface=Surface.API, agent_id="ag_smoke"
        )
        token = create_access_token(
            "admin1", "admin@test.com", extra_claims={"scope": "chat", "chat_session_id": session.id}
        )
        sh = {"Authorization": f"Bearer {token}"}
        purchase = c.post("/api/v1/wallet/purchases", headers=sh, json=body)
        status = c.get("/api/v1/wallet/status", headers=sh)
        if seeded_app_both["backend"] == "duckdb":
            for r in (purchase, status):
                assert r.status_code == 501
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert purchase.status_code == 402
        assert purchase.json()["error"] == "wallet_disabled"
        assert status.status_code == 200
        assert status.json()["mandate_id"] is None

    def test_discover_or_typed_501(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = c.get("/api/v1/wallet/services", headers=h, params={"query": "weather"})
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 404
        assert r.json() == {"error": "wallet_disabled", "detail": "the wallet is switched off on this instance"}
        from src.repositories import wallet_repo

        at = datetime(2026, 10, 3, tzinfo=UTC)
        repo = wallet_repo()
        repo.upsert_x402_services(
            [
                {
                    "resource": "https://weather.example/now",
                    "method": "GET",
                    "network": "eip155:84532",
                    "description": "Weather now",
                    "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
                    "pay_to": "0x52E29e0d2Aa49bfBfC548C0A9F2196F4aa51f3ea",
                    "scheme": "exact",
                    "amount_atomic": 1000,
                    "max_timeout_s": None,
                    "last_updated": None,
                    "raw": "{}",
                }
            ],
            at,
        )
        repo.finish_x402_sync(at, at)
        r = c.get("/api/v1/wallet/services", headers=h, params={"query": "weather"})
        assert r.status_code == 200
        body = r.json()
        assert body["catalog_synced_at"] == at.isoformat()
        assert [s["resource"] for s in body["services"]] == ["https://weather.example/now"]
        assert body["catalog_stale"] is True
        assert body["catalog_refresh_interval_seconds"] == 3600
        fresh = datetime.now(UTC)
        repo.upsert_x402_services([], fresh)
        repo.finish_x402_sync(fresh, fresh)
        assert c.get("/api/v1/wallet/services", headers=h).json()["catalog_stale"] is False


class TestAdminWalletCatalog:
    def test_non_admin_is_refused_on_both(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get("/api/admin/wallet/catalog", headers=h).status_code == 403
        assert c.post("/api/admin/wallet/catalog/refreshes", headers=h).status_code == 403

    def test_refresh_on_duckdb_is_a_typed_501_even_with_the_switch_off(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.switches.switch_value", lambda name: False)
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        status = c.get("/api/admin/wallet/catalog", headers=h)
        refresh = c.post("/api/admin/wallet/catalog/refreshes", headers=h)
        if seeded_app_both["backend"] == "duckdb":
            for r in (status, refresh):
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
            return
        assert status.status_code == 200, status.text
        assert status.json() == {
            "wallet_enabled": False,
            "last_success_at": None,
            "last_failure_at": None,
            "last_error": None,
            "item_count": 0,
            "stale": True,
            "refresh_interval_seconds": 3600,
        }
        assert refresh.status_code == 409, refresh.text
        assert refresh.json()["detail"]["code"] == "wallet_disabled"

    @pytest.mark.pg_only
    def test_refresh_enqueues_once_and_dedupes(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        first = c.post("/api/admin/wallet/catalog/refreshes", headers=h)
        second = c.post("/api/admin/wallet/catalog/refreshes", headers=h)
        assert first.status_code == 202, first.text
        assert second.status_code == 202, second.text
        assert first.json()["deduped"] is False
        assert second.json() == {"job_id": first.json()["job_id"], "deduped": True}
        from src.repositories import jobs_repo

        job = jobs_repo().get(first.json()["job_id"])
        assert job["kind"] == "wallet-catalog-sync"
        assert job["idempotency_key"] == "wallet-catalog-sync"

    @pytest.mark.pg_only
    def test_status_reports_the_last_failure(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")
        from src.repositories import wallet_repo

        failed = datetime(2026, 10, 3, tzinfo=UTC)
        wallet_repo().fail_x402_sync(failed, "catalog answered 502")
        body = (
            seeded_app_both["client"].get("/api/admin/wallet/catalog", headers=_admin_headers(seeded_app_both)).json()
        )
        assert body["wallet_enabled"] is True
        assert body["last_failure_at"] == failed.isoformat()
        assert body["last_error"] == "catalog answered 502"
        assert body["stale"] is True


class TestWalletFinance:
    def test_round_trip_or_typed_501(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        responses = [
            c.get("/api/v1/wallet/overview", headers=h),
            c.get("/api/v1/wallet/finance/purchases", headers=h),
            c.get("/api/v1/wallet/merchants", headers=h),
            c.get("/api/v1/wallet/merchants/missing", headers=h),
            c.patch("/api/v1/wallet/merchants/missing", headers=h, json={"status": "observed"}),
            c.get("/api/v1/wallet/notices", headers=h),
            c.post("/api/v1/wallet/freeze", headers=h, json={"reason": "smoke"}),
            c.post("/api/v1/wallet/unfreeze", headers=h, json={}),
            c.post("/api/v1/wallet/resume-scan", headers=h, json={"reason": "smoke"}),
            c.get("/api/v1/wallet/finance/purchases/missing", headers=h),
            c.get("/api/v1/wallet/finance/reconciliation", headers=h),
            c.get("/api/v1/wallet/finance/ledger", headers=h),
            c.get("/api/v1/wallet/finance/exposure", headers=h, params={"scope": "wallet"}),
        ]
        if seeded_app_both["backend"] == "duckdb":
            for r in responses:
                assert r.status_code == 501
                assert r.json()["error"] == "requires_postgres_backend"
            return
        (
            overview,
            purchases,
            merchants,
            merchant,
            patched,
            notices,
            freeze,
            unfreeze,
            resume,
            purchase,
            reconciliation,
            ledger,
            exposure,
        ) = responses
        assert notices.status_code == 200 and notices.json() == {"notices": [], "can_manage_notices": True}
        assert overview.status_code == 404
        assert purchases.status_code == 200 and purchases.json()["purchases"] == []
        assert merchants.status_code == 200 and merchants.json() == []
        assert merchant.status_code == 404 and merchant.json()["detail"] == {"code": "merchant_not_found"}
        assert patched.status_code == 404
        assert freeze.status_code == 404 and unfreeze.status_code == 404
        assert resume.status_code == 404
        assert purchase.status_code == 404
        assert reconciliation.status_code == 404
        assert ledger.status_code == 404
        assert exposure.status_code == 404


class TestWalletFinanceR2:
    def test_round_trip_or_typed_501(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        responses = [
            c.get("/api/v1/wallet/finance/trend", headers=h),
            c.get("/api/v1/wallet/finance/top", headers=h, params={"dimension": "merchant"}),
            c.get("/api/v1/wallet/finance/agents", headers=h),
            c.get("/api/v1/wallet/finance/mandates/missing", headers=h),
            c.get("/api/v1/wallet/notices/missing", headers=h),
            c.put("/api/v1/wallet/notices/missing/acknowledgement", headers=h),
            c.put("/api/v1/wallet/notices/missing/resolution", headers=h, json={"note": "smoke"}),
            c.get("/api/v1/wallet/notice-settings", headers=h),
            c.put("/api/v1/wallet/notice-settings", headers=h, json={"email_mode": "urgent"}),
        ]
        if seeded_app_both["backend"] == "duckdb":
            for r in responses:
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
            return
        trend, top, agents, mandate, notice, ack, resolve, settings, changed = responses
        assert trend.status_code == 404 and top.status_code == 404
        assert agents.status_code == 200 and agents.json() == []
        assert mandate.status_code == 404 and mandate.json()["detail"]["code"] == "mandate_not_found"
        for r in (notice, ack, resolve):
            assert r.status_code == 404 and r.json()["detail"]["code"] == "notice_not_found"
        assert settings.status_code == 200 and settings.json()["email_mode"] == "all"
        assert changed.status_code == 200 and changed.json()["email_mode"] == "urgent"


# ---------------------------------------------------------------------------
# Agent runs (agent-operations-surface design, wave 1)
# ---------------------------------------------------------------------------


class TestAgentRunsSmoke:
    """`agent_runs` reads across BOTH backends.

    `agent_runs` is Postgres-only (A3 ratchet), so the two sides owe
    different things and this class asserts both: on Postgres the routes
    actually serve runs, and on DuckDB they answer the typed `501` rather
    than a raw 500. The repo-level behaviour lives in
    `tests/db_pg/test_agent_runs_pg.py`; the DuckDB-side auth/validation
    contract in `tests/test_agent_runs_endpoint.py`.
    """

    @staticmethod
    def _seed_agent(env) -> str:
        """An agent owned by **analyst1**, plus the chat grant the runtime
        principal gates on. Returns the agent id.

        Deliberately NOT admin1: Admin is a god-mode short-circuit on every
        authorization check, so a visibility assertion made as an admin
        proves only that god-mode works. The owner here is an ordinary user,
        which is the case the run surfaces actually have to serve.
        """
        import uuid as _uuid

        from src.repositories import (
            agents_repo,
            resource_grants_repo,
            user_group_members_repo,
            user_groups_repo,
        )

        everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
        # The seeded fixture only puts admin1 in Admin, and this owner is
        # deliberately NOT an admin, so the chat grant has to reach them
        # through a group they are actually in.
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
        with contextlib.suppress(Exception):
            resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
        agent_id = str(_uuid.uuid4())
        agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Run Smoke", slug="run-smoke")
        return agent_id

    @staticmethod
    def _headers(env) -> dict:
        """The non-admin owner's own credential — see `_seed_agent`."""
        return {"Authorization": f"Bearer {env['analyst_token']}"}

    def test_listing_runs_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        self._seed_agent(env)
        r = env["client"].get("/api/v1/agents/run-smoke/runs", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        body = r.json()
        # An agent that has never run answers with an empty list, not a 404
        # — "no runs yet" is a state, not a missing resource.
        assert body["data"] == []
        assert body["has_more"] is False
        assert body["next_cursor"] is None

    def test_a_run_transcript_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        self._seed_agent(env)
        r = env["client"].get("/api/v1/agents/run-smoke/runs/run_x/transcript", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 404, r.text

    def test_cancelling_a_run_is_switch_gated_scoped_to_its_people_and_fails_clean_on_duckdb(
        self, seeded_app_both, monkeypatch
    ):
        env = seeded_app_both
        agent_id = self._seed_agent(env)
        headers = self._headers(env)
        if env["backend"] == "duckdb":
            r = env["client"].post("/api/v1/agent-runs/run_x/cancel", headers=headers)
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        from app import switches
        from src.repositories import agent_runs_repo

        agent_runs_repo().open_run(
            id="run_cancel_own", agent_id=agent_id, owner_user_id="analyst1", trigger_kind="schedule", prompt="p"
        )
        agent_runs_repo().open_run(
            id="run_cancel_theirs",
            agent_id=agent_id,
            owner_user_id="analyst1",
            trigger_kind="manual",
            prompt="p",
            triggered_by_user_id="admin1",
        )
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "agent_run_cancel" else real(name))
        off = env["client"].post("/api/v1/agent-runs/run_cancel_own/cancel", headers=headers)
        assert off.status_code == 409, off.text
        assert off.json()["detail"]["code"] == "feature_disabled"

        monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "agent_run_cancel" else real(name))
        listed = env["client"].get("/api/v1/agents/run-smoke/runs", headers=headers)
        assert listed.status_code == 200, listed.text
        offered = {row["id"]: row["can_cancel"] for row in listed.json()["data"]}
        assert (offered["run_cancel_own"], offered["run_cancel_theirs"]) == (True, False)
        for run_id in ("run_cancel_theirs", "run_cancel_missing"):
            hidden = env["client"].post(f"/api/v1/agent-runs/{run_id}/cancel", headers=headers)
            assert hidden.status_code == 404, hidden.text
            assert hidden.json()["detail"]["code"] == "run_not_found"

        stopped = env["client"].post("/api/v1/agent-runs/run_cancel_own/cancel", headers=headers)
        assert stopped.status_code == 200, stopped.text
        body = stopped.json()
        assert body["state"] == "stopped"
        run = body["run"]
        assert (run["status"], run["dispatched"], run["confirmed"]) == ("cancelled", False, True)
        assert body["payments"]["paid"]["count"] == 0
        again = env["client"].post("/api/v1/agent-runs/run_cancel_own/cancel", headers=headers)
        assert again.status_code == 200, again.text
        assert again.json()["state"] == "already_cancelled"
        relisted = env["client"].get("/api/v1/agents/run-smoke/runs", headers=headers)
        own = next(row for row in relisted.json()["data"] if row["id"] == "run_cancel_own")
        assert (own["can_cancel"], own["cancel_status"]) == (False, "stopped")

        from app.chat.types import Surface
        from src.repositories import chat_session_repo

        chat_session_repo().create_session(
            user_email="analyst@test.com", surface=Surface.API, session_id="chat_cancel_running"
        )
        agent_runs_repo().open_run(
            id="run_cancel_running",
            agent_id=agent_id,
            owner_user_id="analyst1",
            trigger_kind="api",
            prompt="p",
            triggered_by_user_id="analyst1",
            status="running",
        )
        assert agent_runs_repo().bind_dispatch("run_cancel_running", "chat_cancel_running", "turn_running") == "bound"
        requested = env["client"].post("/api/v1/agent-runs/run_cancel_running/cancel", headers=headers)
        assert requested.status_code == 202, requested.text
        running = requested.json()
        assert running["state"] == "requested"
        assert (running["run"]["dispatched"], running["run"]["confirmed"]) == (True, False)
        assert running["run"]["session_id"] == "chat_cancel_running"
        assert running["payments"]["remaining_exposure"]["count"] == 0
        assert agent_runs_repo().get("run_cancel_running")["cancel_requested_at"] is not None
        repeat = env["client"].post("/api/v1/agent-runs/run_cancel_running/cancel", headers=headers)
        assert repeat.status_code == 202, repeat.text

        by_admin = env["client"].post(
            "/api/v1/agent-runs/run_cancel_theirs/cancel", headers={"Authorization": f"Bearer {env['admin_token']}"}
        )
        assert by_admin.status_code == 200, by_admin.text
        assert by_admin.json()["state"] == "stopped"

    @pytest.mark.pg_only
    def test_a_recorded_run_is_readable_acknowledgeable_and_stops_asking(self, seeded_app_both):
        env = seeded_app_both
        agent_id = self._seed_agent(env)

        from src.repositories import agent_runs_repo, agent_schedules_repo

        # The run belongs to a schedule that EXISTS: the owner-level attention
        # set counts only runs the Schedules page can show a row for, and a
        # deleted schedule's failures stop asking (there is nothing left to
        # pause, edit or open).
        agent_schedules_repo().create(id="sch_1", agent_id=agent_id, name="smoke", schedule="daily 06:00", prompt="p")
        agent_runs_repo().open_run(
            id="run_smoke_1",
            agent_id=agent_id,
            owner_user_id="analyst1",
            trigger_kind="schedule",
            prompt="Review the installed skills.",
            trigger_ref="sch_1",
        )
        agent_runs_repo().close_run(
            "run_smoke_1", "failed", error_code="budget_exhausted", summary="Ran out of budget."
        )
        headers = self._headers(env)

        listed = env["client"].get("/api/v1/agents/run-smoke/runs", headers=headers)
        assert listed.status_code == 200, listed.text
        row = listed.json()["data"][0]
        assert row["id"] == "run_smoke_1"
        assert row["status"] == "failed"
        assert row["needs_attention"] is True
        # The list stays cheap to scan: no prompt on it.
        assert "prompt" not in row

        detail = env["client"].get("/api/v1/agents/run-smoke/runs/run_smoke_1", headers=headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["prompt"] == "Review the installed skills."

        transcript = env["client"].get("/api/v1/agents/run-smoke/runs/run_smoke_1/transcript", headers=headers)
        assert transcript.status_code == 403, transcript.text
        assert transcript.json()["detail"]["code"] == "run_transcript_forbidden"

        attention = env["client"].get("/api/v1/agent-runs/attention", headers=headers)
        assert attention.status_code == 200, attention.text
        assert attention.json()["count"] == 1

        acked = env["client"].post("/api/v1/agents/run-smoke/runs/run_smoke_1/acknowledge", headers=headers)
        assert acked.status_code == 200, acked.text
        # Acknowledging is about the reader — the run still failed.
        assert acked.json()["status"] == "failed"
        assert acked.json()["needs_attention"] is False

        after = env["client"].get("/api/v1/agent-runs/attention", headers=headers)
        assert after.json()["count"] == 0

    def test_dismiss_all_clears_every_schedule_in_one_request(self, seeded_app_both):
        env = seeded_app_both
        if env["backend"] == "duckdb":
            r = env["client"].post("/api/v1/agent-runs/attention/acknowledge", headers=self._headers(env))
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        agent_id = self._seed_agent(env)
        from src.repositories import agent_runs_repo, agent_schedules_repo

        for sid in ("sch_a", "sch_b"):
            agent_schedules_repo().create(id=sid, agent_id=agent_id, name=sid, schedule="daily 06:00", prompt="p")
            agent_runs_repo().open_run(
                id=f"run_{sid}",
                agent_id=agent_id,
                owner_user_id="analyst1",
                trigger_kind="schedule",
                prompt="p",
                trigger_ref=sid,
            )
            agent_runs_repo().close_run(f"run_{sid}", "failed", error_code="boom")
        headers = self._headers(env)

        one = env["client"].post(
            "/api/v1/agent-runs/attention/acknowledge", json={"schedule_id": "sch_a"}, headers=headers
        )
        assert one.status_code == 200, one.text
        assert one.json() == {"acknowledged": 1, "count": 1}

        rest = env["client"].post("/api/v1/agent-runs/attention/acknowledge", headers=headers)
        assert rest.json() == {"acknowledged": 1, "count": 0}
        # Dismissed, not rewritten: the run is still failed.
        assert agent_runs_repo().get("run_sch_b")["status"] == "failed"

    def test_another_users_agent_is_not_readable(self, seeded_app_both):
        # The other half of the visibility contract: being able to read your
        # own runs must not mean reading anyone else's.
        env = seeded_app_both
        self._seed_agent(env)
        import uuid as _uuid

        from src.repositories import agents_repo

        agents_repo().create(id=str(_uuid.uuid4()), owner_user_id="admin1", name="Not Yours", slug="not-yours")
        r = env["client"].get("/api/v1/agents/not-yours/runs", headers=self._headers(env))
        assert r.status_code == 404, r.text

    @pytest.mark.pg_only
    def test_an_unknown_run_is_a_404_on_pg(self, seeded_app_both):
        env = seeded_app_both
        self._seed_agent(env)
        r = env["client"].get("/api/v1/agents/run-smoke/runs/run_nope", headers=self._headers(env))
        assert r.status_code == 404, r.text
        assert r.json()["detail"]["code"] == "run_not_found"

    def test_reporting_an_outcome_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        """`POST …/outcome` (autonomous-coding-agents §G). The full RBAC /
        idempotency contract lives in `tests/db_pg/test_agent_run_outcome_pg.py`;
        this is the both-backends smoke: a typed 501 on DuckDB, and on PG a run
        with no session is the documented 409 rather than a crash."""
        env = seeded_app_both
        agent_id = self._seed_agent(env)
        body = {"result": "success", "kind": "pr_merged"}
        if env["backend"] == "duckdb":
            r = env["client"].post("/api/v1/agents/run-smoke/runs/run_x/outcome", json=body, headers=self._headers(env))
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        from src.repositories import agent_runs_repo

        agent_runs_repo().open_run(
            id="run_smoke_outcome", agent_id=agent_id, owner_user_id="analyst1", trigger_kind="api", prompt="x"
        )
        r = env["client"].post(
            "/api/v1/agents/run-smoke/runs/run_smoke_outcome/outcome", json=body, headers=self._headers(env)
        )
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "run_has_no_session"


class TestAgentActivitySmoke:
    """The agent activity surface: the owner-wide schedule listing and the page
    that renders it.

    Run OUTCOMES are Postgres-only, so the DuckDB leg of `seeded_app_both`
    exercises the degraded path on purpose — the listing must still answer 200
    there, with `runs_available` false, because the schedules are real on both
    backends and only their outcomes are not.
    """

    def test_schedule_listing_answers_on_both_backends(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/v1/agent-schedules", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        body = r.json()
        assert isinstance(body.get("data"), list)
        # The flag a client uses to tell "nothing has run" from "we cannot see
        # what ran" — absent, those two render identically.
        assert "runs_available" in body

    def test_schedule_listing_refuses_an_unauthenticated_caller(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/v1/agent-schedules")
        assert r.status_code in (401, 403)

    def test_the_activity_page_renders(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/agents/schedules",
            cookies={"access_token": seeded_app_both["analyst_token"]},
            follow_redirects=False,
        )
        # 200 with agent profiles on, 302 home when the instance has them off —
        # both are the contract; a 500 is not.
        assert r.status_code in (200, 302), r.text


class TestAgentPromptBindingSmoke:
    """Admin binding of an agent's system prompt to an IWT repo file
    (2026-09-21 git-bound-agent-prompts design).

    Backed by a PG-only repository, so this is also the fail-clean check: on
    DuckDB the two routes that touch it must answer a TYPED 501, never a raw
    500. The PUT's 404 precedes any repo touch (`agents` is a full pair), so
    it is deterministic on both backends.
    """

    @staticmethod
    def _seed_agent() -> str:
        """A live agent to bind against. All three routes validate the agent
        now, so a synthetic id would only ever exercise the 404 path."""
        import uuid as _uuid

        from src.repositories import agents_repo

        agent_id = str(_uuid.uuid4())
        agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Bind Smoke", slug="bind-smoke")
        return agent_id

    @staticmethod
    def _url(agent_id: str) -> str:
        return f"/api/admin/agents/{agent_id}/prompt-binding"

    _URL = "/api/admin/agents/smoke-agent/prompt-binding"

    def test_unknown_agent_404s_on_both_backends(self, seeded_app_both):
        """The existence check runs before the PG-only repo is touched, so a
        typo'd id is a 404 everywhere rather than a 501 on one backend."""
        r = seeded_app_both["client"].get(self._URL, headers=_admin_headers(seeded_app_both))
        assert r.status_code == 404, r.text
        assert r.json()["detail"]["code"] == "agent_not_found"

    def test_get_binding(self, seeded_app_both):
        r = seeded_app_both["client"].get(self._url(self._seed_agent()), headers=_admin_headers(seeded_app_both))
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        assert r.json()["source_mode"] == "editor"

    def test_put_unknown_agent_404s_on_both_backends(self, seeded_app_both):
        r = seeded_app_both["client"].put(
            self._URL,
            json={"git_path": "agents/nobody.md"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 404, r.text
        assert r.json()["detail"]["code"] == "agent_not_found"

    def test_delete_binding(self, seeded_app_both):
        r = seeded_app_both["client"].delete(self._url(self._seed_agent()), headers=_admin_headers(seeded_app_both))
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 204, r.text

    def test_requires_admin(self, seeded_app_both):
        r = seeded_app_both["client"].get(self._URL, headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 403, r.text

    def test_inventory_listing(self, seeded_app_both):
        """On DuckDB this must 501 rather than answer 200 with every agent in
        editor mode — a card full of Bind buttons for a feature that cannot
        work is worse than one that says why it is unavailable."""
        r = seeded_app_both["client"].get("/api/admin/agents/prompt-bindings", headers=_admin_headers(seeded_app_both))
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        assert "agents" in r.json()


class TestAdminAgentsInventorySmoke:
    def test_inventory_lists_a_foreign_agent(self, seeded_app_both):
        from src.repositories import agents_repo, users_repo

        s = seeded_app_both
        client = s["client"]
        users_repo().create(id="smoke-agent-owner", email="smoke-agent-owner@test.com", name="Smoke Owner")
        agents_repo().create(
            id="smoke-foreign-agent",
            owner_user_id="smoke-agent-owner",
            name="Smoke foreign agent",
            slug="smoke-foreign-agent",
            status="ready",
        )

        r = client.get("/api/admin/agents", headers=_admin_headers(s))
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) == {
            "rows",
            "total",
            "leaver_count",
            "leaver_tokens",
            "owners",
            "approvals_enabled",
            "pending_total",
        }
        row = next(a for a in body["rows"] if a["id"] == "smoke-foreign-agent")
        assert row["owner_state"] == "active"
        assert row["owner_email"] == "smoke-agent-owner@test.com"
        assert client.get("/api/admin/agents", headers=_analyst_headers(s)).status_code == 403


class TestAgentEffectiveToolsetSmoke:
    def test_self_and_admin_views_answer_on_both_backends(self, seeded_app_both):
        from src.db import SYSTEM_ADMIN_GROUP
        from src.repositories import agents_repo, mcp_sources_repo, tool_registry_repo, user_groups_repo
        from src.repositories.tool_registry import PASSTHROUGH

        s = seeded_app_both
        client = s["client"]
        agents_repo().create(
            id="smoke-toolset-agent",
            owner_user_id="admin1",
            name="Smoke toolset agent",
            slug="smoke-toolset-agent",
            status="ready",
        )
        mcp_sources_repo().upsert(
            id="smoke-toolset-src", name="Smoke toolset", transport="stdio", command="/bin/true", args=[]
        )
        tool_registry_repo().upsert(
            tool_id="smoke-toolset-src.ping",
            source_id="smoke-toolset-src",
            original_name="ping",
            exposed_name="smoke_toolset_ping",
            mode=PASSTHROUGH,
        )
        admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
        tool_registry_repo().add_grant("smoke-toolset-src.ping", admin_group["id"])

        own = client.get("/api/v1/agents/smoke-toolset-agent/tools", headers=_admin_headers(s))
        assert own.status_code == 200, own.text
        assert own.json()["check"] == "ok"
        assert [t["tool_id"] for t in own.json()["tools"]] == ["smoke-toolset-src.ping"]

        seen = client.get("/api/admin/agents/smoke-toolset-agent/tools?user=admin@test.com", headers=_admin_headers(s))
        assert seen.status_code == 200, seen.text
        assert seen.json()["evaluated_user_id"] == "admin1"
        assert [t["tool_id"] for t in seen.json()["tools"]] == ["smoke-toolset-src.ping"]
        assert (
            client.get(
                "/api/admin/agents/smoke-toolset-agent/tools?user=admin@test.com", headers=_analyst_headers(s)
            ).status_code
            == 403
        )


class TestAdminTablesOverviewSmoke:
    def test_overview_reports_a_packaged_tables_delivery(self, seeded_app_both, registered_table_both):
        s = seeded_app_both
        client = s["client"]
        headers = _admin_headers(s)
        table_id = registered_table_both["table_id"]
        pkg = client.post(
            "/api/admin/data-packages",
            json={"slug": "tables-overview-smoke", "name": "TablesOverviewSmoke"},
            headers=headers,
        )
        assert pkg.status_code == 201, pkg.text
        pkg_id = pkg.json()["id"]
        add = client.post(f"/api/admin/data-packages/{pkg_id}/tables", json={"table_id": table_id}, headers=headers)
        assert add.status_code in (200, 201), add.text

        r = client.get("/api/admin/tables/overview", headers=headers)
        assert r.status_code == 200, r.text
        delivery = r.json()["delivery"][table_id]
        assert delivery["packages"] == [{"id": pkg_id, "name": "TablesOverviewSmoke"}]
        assert delivery["people"] == 0
        assert client.get("/api/admin/tables/overview", headers=_analyst_headers(s)).status_code == 403


class TestDataPackageOverviewSmoke:
    """The read model behind the package detail page, on both backends.

    `tests/test_api_package_overview.py` covers 404, RBAC, the arrival lenses and
    Jinja parity on DuckDB. This is the happy path on both, because the service
    reconciles naive (DuckDB) and aware (Postgres) timestamps for a table's last
    sync and a member's last pull, and a mismatch would raise, not differ."""

    def test_index_overview_lists_a_shared_package(self, seeded_app_both):
        """The admin index read model: grants and memory domains are read
        through different repositories on Postgres, so the happy path runs on
        both backends."""
        s = seeded_app_both
        client = s["client"]
        headers = _admin_headers(s)
        pkg = client.post(
            "/api/admin/data-packages", json={"name": "Index Smoke", "slug": "index-smoke"}, headers=headers
        )
        assert pkg.status_code == 201, pkg.text
        grp = client.post("/api/admin/groups", json={"name": "IndexSmokeGroup"}, headers=headers)
        assert grp.status_code == 201, grp.text
        rg = client.post(
            "/api/admin/grants",
            json={
                "group_id": grp.json()["id"],
                "resource_type": "data_package",
                "resource_id": pkg.json()["id"],
                "requirement": "required",
            },
            headers=headers,
        )
        assert rg.status_code in (200, 201), rg.text

        r = client.get("/api/admin/data-packages/overview", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) == {"packages", "domains", "unpackaged_tables"}
        row = next(p for p in body["packages"] if p["id"] == pkg.json()["id"])
        assert [sh["group_name"] for sh in row["sharing"]] == ["IndexSmokeGroup"]
        assert row["sharing"][0]["requirement"] == "required"
        assert client.get("/api/admin/data-packages/overview", headers=_analyst_headers(s)).status_code == 403

    def test_overview_with_a_synced_table_and_a_member_who_pulled(self, seeded_app_both, registered_table_both):
        from datetime import UTC, datetime

        from src.repositories import users_repo

        s = seeded_app_both
        client = s["client"]
        headers = _admin_headers(s)
        pkg = client.post(
            "/api/admin/data-packages", json={"name": "Overview Smoke", "slug": "overview-smoke"}, headers=headers
        )
        assert pkg.status_code == 201, pkg.text
        pkg_id = pkg.json()["id"]
        rt = client.post(
            f"/api/admin/data-packages/{pkg_id}/tables",
            json={"table_id": registered_table_both["table_id"]},
            headers=headers,
        )
        assert rt.status_code == 200, rt.text
        grp = client.post("/api/admin/groups", json={"name": "OverviewSmokeGroup"}, headers=headers)
        assert grp.status_code == 201, grp.text
        group_id = grp.json()["id"]
        client.post(f"/api/admin/groups/{group_id}/members", json={"email": "analyst@test.com"}, headers=headers)
        rg = client.post(
            "/api/admin/grants",
            json={
                "group_id": group_id,
                "resource_type": "data_package",
                "resource_id": pkg_id,
                "requirement": "required",
            },
            headers=headers,
        )
        assert rg.status_code == 201, rg.text
        users_repo().update(id="analyst1", last_pull_at=datetime.now(UTC))

        r = client.get(f"/api/admin/data-packages/{pkg_id}/overview", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert [t["missing"] for t in body["tables"]] == [False]
        assert body["tables"][0]["last_sync"] is not None
        assert body["tables"][0]["age_minutes"] >= 0
        assert [g["group_name"] for g in body["sharing"]] == ["OverviewSmokeGroup"]
        assert body["delivery"]["auto_people"] == 1
        assert body["delivery"]["pulled"] == 1


# ---------------------------------------------------------------------------
# Semantic layer  (canonical Ossie document store + its sources)
# ---------------------------------------------------------------------------


_SEMANTIC_DOC = (
    "version: '0.2.0.dev0'\n"
    "semantic_model:\n"
    "  - name: smoke_model\n"
    "    datasets:\n"
    "      - name: orders\n"
    "        source: db.public.orders\n"
)


class TestSemanticLayerSmoke:
    def test_package_link_and_unlink_are_wired_on_both_backends(self, seeded_app_both):
        from src.repositories import data_packages_repo

        c = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)

        created = c.post("/api/admin/semantic-models", json={"document": _SEMANTIC_DOC}, headers=h)
        assert created.status_code == 201
        slug = created.json()["slug"]

        pkg_id = data_packages_repo().create(
            name="Smoke Pkg", slug="smoke-pkg", description=None, icon=None, color=None, created_by="test"
        )

        linked = c.post(
            f"/api/admin/semantic-models/{slug}/packages",
            json={"package_id": pkg_id},
            headers=h,
        )
        assert linked.status_code == 200, linked.text
        assert linked.json()["package_ids"] == [pkg_id]

        unlinked = c.delete(f"/api/admin/semantic-models/{slug}/packages/{pkg_id}", headers=h)
        assert unlinked.status_code == 200, unlinked.text
        assert unlinked.json()["package_ids"] == []

    def test_detach_and_reattach_are_wired_on_both_backends(self, seeded_app_both):
        """F3 detach/re-attach. A hand-authored model is the wrong subject for
        both (nothing to detach FROM, nothing detached to return), which is
        exactly what makes it a backend-independent smoke probe: the route is
        reachable, admin-gated and answers its own typed refusal rather than
        500ing. On DuckDB the PG-only guard fires first (A3 ratchet), so the
        refusal is the typed 501 instead."""
        c = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)
        backend = seeded_app_both["backend"]

        created = c.post("/api/admin/semantic-models", json={"document": _SEMANTIC_DOC}, headers=h)
        assert created.status_code == 201
        model_id = created.json()["id"]

        detach = c.post(f"/api/admin/semantic-models/{model_id}/detach", json={"confirm_detach": True}, headers=h)
        reattach = c.post(f"/api/admin/semantic-models/{model_id}/reattach", json={"confirm_reattach": True}, headers=h)

        if backend == "duckdb":
            assert detach.status_code == 501, detach.text
            assert reattach.status_code == 501, reattach.text
        else:
            # `source='manual'` — no source to detach from, and not detached.
            assert detach.status_code == 400, detach.text
            assert detach.json()["detail"]["code"] == "not_source_owned"
            assert reattach.status_code == 409, reattach.text
            assert reattach.json()["detail"]["code"] == "not_detached"

    def test_model_crud_and_export(self, seeded_app_both):
        c = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)

        created = c.post("/api/admin/semantic-models", json={"document": _SEMANTIC_DOC}, headers=h)
        assert created.status_code == 201
        model_id = created.json()["id"]

        assert c.get("/api/admin/semantic-models", headers=h).status_code == 200
        assert c.get(f"/api/admin/semantic-models/{model_id}", headers=h).status_code == 200

        # A hand-authored model stays editable; a source-owned one would 409.
        assert (
            c.put(
                f"/api/admin/semantic-models/{model_id}",
                json={"description": "smoke"},
                headers=h,
            ).status_code
            == 200
        )

        exported = c.get("/api/semantic-models/smoke_model.yaml", headers=h)
        assert exported.status_code == 200
        assert exported.text == _SEMANTIC_DOC

        assert c.get("/api/semantic-models/search?q=smoke", headers=h).status_code == 200

        overview = c.get("/api/semantic-models/smoke_model/overview", headers=h)
        assert overview.status_code == 200, overview.text
        assert overview.json()["slug"] == "smoke_model"
        assert overview.json()["counts"]["datasets"] >= 1

        obj = c.get("/api/semantic-models/smoke_model/objects/dataset:orders", headers=h)
        assert obj.status_code == 200, obj.text
        assert obj.json()["object_name"] == "orders"
        assert obj.json()["dataset"]["source"] == "db.public.orders"

        validated = c.post(
            "/api/semantic-models/validate-query",
            json={"sql": "SELECT * FROM orders"},
            headers=h,
        )
        assert validated.status_code == 200
        assert validated.json()["available"] is True

        context = c.get(
            "/api/semantic-models/context",
            params={"selections": '[{"semantic_type": "dataset"}]'},
            headers=h,
        )
        assert context.status_code == 200
        assert context.json()["results"][0]["objects"]

        schema = c.get(
            "/api/semantic-models/schema",
            params={"semantic_types": ["dataset"]},
            headers=h,
        )
        assert schema.status_code == 200
        assert "Dataset" in schema.json()["$defs"]

        # The `agnes pull` delivery channel for the local semantic cache:
        # RBAC-scoped bundle of every accessible status='valid' model.
        bundle = c.get("/api/semantic-models/bundle", headers=h)
        assert bundle.status_code == 200
        body = bundle.json()
        assert body["ttl_seconds"] > 0
        assert body["generated_at"]
        bundled = {m["slug"]: m for m in body["models"]}
        assert "smoke_model" in bundled
        # The renderer needs the document and the hash it caches against —
        # both must actually be carried, not just the row's identity.
        assert bundled["smoke_model"]["document_json"]
        assert bundled["smoke_model"]["content_hash"]

        assert c.delete(f"/api/admin/semantic-models/{model_id}", headers=h).status_code == 204

    def test_apply_branches_on_authority(self, seeded_app_both, monkeypatch):
        """The one write surface (chat-first authoring): an admin's document
        applies directly; a non-admin's lands in the moderation queue and
        never touches ``semantic_models`` before approval.

        The non-admin half files into the STUDIO's suggestion queue, so it
        reads ``get_studio_enabled()`` — off by default since the admin cleanup
        retired that surface, which 403s the branch. Turned on here because the
        branching is what this smoke covers; the disabled behavior is
        ``tests/test_semantic_apply.py::test_non_admin_branch_respects_studio_toggle``.
        """
        monkeypatch.setenv("AGNES_STUDIO_ENABLED", "1")
        c = seeded_app_both["client"]
        doc = _SEMANTIC_DOC.replace("smoke_model", "apply_model")

        applied = c.post(
            "/api/semantic-models/apply",
            json={"document": doc},
            headers=_admin_headers(seeded_app_both),
        )
        assert applied.status_code == 200
        assert applied.json()["outcome"] == "applied"
        assert applied.json()["model"]["slug"] == "apply_model"

        queued = c.post(
            "/api/semantic-models/apply",
            json={"document": _SEMANTIC_DOC.replace("smoke_model", "proposed_model")},
            headers=_analyst_headers(seeded_app_both),
        )
        assert queued.status_code == 200
        assert queued.json()["outcome"] == "submitted_for_review"
        assert (
            c.get("/api/semantic-models/proposed_model.yaml", headers=_admin_headers(seeded_app_both)).status_code
            == 404
        )

        model_id = applied.json()["model"]["id"]
        assert (
            c.delete(f"/api/admin/semantic-models/{model_id}", headers=_admin_headers(seeded_app_both)).status_code
            == 204
        )

    def test_source_crud_and_sync(self, seeded_app_both):
        c = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)

        # `upload` kind so the sync needs no network and no clone.
        created = c.post(
            "/api/admin/semantic-sources",
            json={
                "kind": "upload",
                "name": "smoke source",
                "adapter": "native",
                "config": {"documents": [_SEMANTIC_DOC]},
            },
            headers=h,
        )
        assert created.status_code == 201
        source_id = created.json()["id"]

        assert c.get("/api/admin/semantic-sources", headers=h).status_code == 200
        assert c.get(f"/api/admin/semantic-sources/{source_id}", headers=h).status_code == 200
        assert (
            c.put(
                f"/api/admin/semantic-sources/{source_id}",
                json={"name": "renamed"},
                headers=h,
            ).status_code
            == 200
        )

        assert c.post(f"/api/admin/semantic-sources/{source_id}/sync", headers=h).status_code == 200
        assert (
            c.post("/api/admin/semantic-sources/preview", json={"source_id": source_id}, headers=h).status_code == 200
        )
        assert c.delete(f"/api/admin/semantic-sources/{source_id}", headers=h).status_code == 204

    def test_source_secret_set_and_clear(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        c = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)
        created = c.post(
            "/api/admin/semantic-sources",
            json={
                "kind": "git",
                "name": "private repo",
                "adapter": "native",
                "config": {"repo_url": "https://github.com/org/models.git"},
            },
            headers=h,
        )
        assert created.status_code == 201
        assert created.json()["secret_stored"] is False
        source_id = created.json()["id"]

        assert (
            c.put(f"/api/admin/semantic-sources/{source_id}/secret", json={"value": "tok"}, headers=h).status_code
            == 204
        )
        shown = c.get(f"/api/admin/semantic-sources/{source_id}", headers=h)
        assert shown.json()["secret_stored"] is True
        assert "tok" not in shown.text
        assert c.delete(f"/api/admin/semantic-sources/{source_id}/secret", headers=h).status_code == 204
        assert c.get(f"/api/admin/semantic-sources/{source_id}", headers=h).json()["secret_stored"] is False
        assert c.delete(f"/api/admin/semantic-sources/{source_id}", headers=h).status_code == 204

    def test_scheduled_sweep_syncs_a_registered_source(self, seeded_app_both):
        """The ONE scheduled semantic refresh (#1707 Block 3 step 4), which
        replaced the two per-connector triggers. An `upload`-kind source keeps
        it network-free, so what this smokes is the part that differs per
        backend: reading `semantic_sources` and writing `semantic_models`
        through whichever repo pair is active."""
        c = seeded_app_both["client"]
        h = _admin_headers(seeded_app_both)

        created = c.post(
            "/api/admin/semantic-sources",
            json={
                "kind": "upload",
                "name": "sweep smoke source",
                "adapter": "native",
                "config": {"documents": [_SEMANTIC_DOC]},
            },
            headers=h,
        )
        assert created.status_code == 201
        source_id = created.json()["id"]

        r = c.post("/api/admin/run-semantic-sources-refresh", headers=h)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "ok"
        assert {"synced", "failed", "skipped_disabled", "sources", "run_id"} <= set(body)
        assert {s["id"]: s["status"] for s in body["sources"]}[source_id] == "ok"

        assert c.delete(f"/api/admin/semantic-sources/{source_id}", headers=h).status_code == 204


class TestSessionSensitivitySmoke:
    @staticmethod
    def _on(env, monkeypatch):
        from app.api import admin_session_sensitivity, me_session_ratings
        from src.session_sensitivity.policy import SensitivityConfig

        for module in (admin_session_sensitivity, me_session_ratings):
            monkeypatch.setattr(module, "get_session_sensitivity_config", lambda: SensitivityConfig())
        monkeypatch.setattr(admin_session_sensitivity, "actor_reaches_restricted", lambda actor, conn=None: True)
        return env["client"], {"Authorization": f"Bearer {env['admin_token']}"}

    @staticmethod
    def _pg_or_501(env, r):
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            return None
        assert r.status_code == 200, r.text
        return r.json()

    def test_ratings_serve_on_pg_and_fail_clean_on_duckdb(self, seeded_app_both, monkeypatch):
        client, headers = self._on(seeded_app_both, monkeypatch)
        for path in (
            "/api/me/sessions/ratings",
            "/api/me/sessions/ratings/history",
            "/api/admin/session-analysis/sensitivity/ratings",
            "/api/admin/session-analysis/sensitivity/history",
        ):
            body = self._pg_or_501(seeded_app_both, client.get(path, headers=headers))
            if body is not None:
                assert body["rows"] == []

    def test_backfill_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both, monkeypatch):
        client, headers = self._on(seeded_app_both, monkeypatch)
        window = {"from": "2026-01-01T00:00:00Z", "to": "2026-02-01T00:00:00Z"}
        base = "/api/admin/session-analysis/sensitivity/backfill"
        estimate = self._pg_or_501(seeded_app_both, client.post(f"{base}/estimate", json=window, headers=headers))
        if estimate is not None:
            assert estimate["sessions"] == 0
        run = self._pg_or_501(seeded_app_both, client.post(base, json=window, headers=headers))
        if run is not None:
            assert run["status"] == "enqueued"


class TestSessionAnalysisSmoke:
    """Session-facet analysis (design 2026-09-14) — PG-only surface.

    ``session_facets`` is Postgres-only under the A3 ratchet, so the facet
    API routes must answer a typed ``501 requires_postgres_backend`` on a
    DuckDB app-state instance rather than a raw 500. (The newer clustering
    ``topics`` routes are different: they gate closed before resolving a
    PG-only repo, so they answer an identical 200 on both backends — see
    their own tests below.) The page route is
    template-only and renders on both backends — it fetches its data
    client-side, so a DuckDB instance gets the page plus a failing fetch,
    not a broken render.

    The three ``topics`` routes (design 2026-09-16, Task 9) are a different
    shape: they gate on ``get_session_analysis_clustering_config()`` BEFORE
    ever resolving ``session_topics_repo()`` / ``session_facet_embeddings_
    repo()`` (both PG-only). With clustering off by default in this seeded
    environment, the gate closes on both backends before the PG-only repos
    are ever reached, so DuckDB and Postgres answer IDENTICALLY here — a
    200 ``available: false`` / ``status: skipped`` empty state, never the
    501-on-DuckDB-vs-200-on-PG split the routes above exhibit. That split is
    exercised on the PG side (a real active run, real topic membership) by
    ``tests/db_pg/test_session_topics_repo.py`` and the gate-state fan-out by
    ``tests/db_pg/test_session_topics_api.py`` — this smoke class only proves
    the two backends agree on the happy path a fresh instance actually sees.
    """

    @staticmethod
    def _headers(env) -> dict:
        return {"Authorization": f"Bearer {env['admin_token']}"}

    def test_summary_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].get("/api/admin/session-analysis/summary", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        body = r.json()
        # An instance that has analysed nothing answers with zeroed
        # aggregates, not a 404 — "no facets yet" is a state.
        assert body["total"] == 0
        assert body["by_category"] == []
        assert "enabled" in body

    def test_history_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].get("/api/admin/session-analysis/history?range=all", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["range"] == "all"
        assert len(body["weeks"]) == 4
        assert body["totals"]["conversations"] == 0
        assert body["launch"]["source"] is None

    def test_snapshots_round_trip_on_pg_and_fail_clean_on_duckdb(self, seeded_app_both, monkeypatch):
        env = seeded_app_both
        c, h = env["client"], self._headers(env)
        r = c.post("/api/admin/session-analysis/snapshots", json={"label": "At launch"}, headers=h)
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 201, r.text
        snap = r.json()
        assert snap["label"] == "At launch" and snap["backdated"] is False
        assert snap["payload"]["adoption"]["conversations"] == 0
        listed = c.get("/api/admin/session-analysis/snapshots", headers=h).json()
        assert snap["id"] in {row["id"] for row in listed["snapshots"]} and listed["next_offset"] is None
        assert c.get(f"/api/admin/session-analysis/snapshots/{snap['id']}", headers=h).status_code == 200
        compared = c.get(
            f"/api/admin/session-analysis/snapshots/compare?before={snap['id']}&after={snap['id']}", headers=h
        )
        assert compared.status_code == 200, compared.text
        assert compared.json()["adoption"]["conversations_change"] == 0
        csv = c.get(f"/api/admin/session-analysis/snapshots/{snap['id']}/download?format=csv", headers=h)
        assert csv.status_code == 200 and csv.text.startswith("theme_id,theme,")
        md = c.get(f"/api/admin/session-analysis/snapshots/{snap['id']}/download", headers=h)
        assert md.status_code == 200 and md.text.startswith("# At launch")

    def test_facets_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].get("/api/admin/session-analysis/facets", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        assert r.json()["rows"] == []

    def test_audit_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].get("/api/admin/session-analysis/audit", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        body = r.json()
        # Nothing analysed yet is a state, not an error: every count is zero
        # and the threshold still travels, so the page can render the cards
        # rather than an empty region.
        assert body["total"] == 0
        assert body["low_confidence"] == 0
        assert body["low_confidence_below"] > 0

    def test_tools_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].get("/api/admin/session-analysis/tools", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        assert r.json()["rows"] == []

    def test_backfill_estimate_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].post("/api/admin/session-analysis/backfill/estimate", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["per_conversation_usd"] >= 0
        # No `conversations` parameter supplied, so there is no total to
        # report — the route must not invent a corpus size.
        assert body["estimated_usd"] is None

    def test_page_renders_on_both_backends(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].get("/admin/session-analysis", headers=self._headers(env))
        assert r.status_code == 200, r.text
        assert "Session analysis" in r.text

    def test_status_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].get("/api/admin/session-analysis/status", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["enabled"] is True
        assert "scheduler_requires_restart" not in body

    def test_run_is_refused_while_the_feature_is_off(self, seeded_app_both, monkeypatch):
        """A run costs money per conversation; it must not start when off."""
        env = seeded_app_both
        monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "false")
        r = env["client"].post("/api/admin/session-analysis/run?corpus=both", headers=self._headers(env))
        if env["backend"] == "duckdb":
            assert r.status_code in (409, 501), r.text
            return
        assert r.status_code == 409, r.text

    def test_prompt_disclosure_is_static_and_backend_agnostic(self, seeded_app_both):
        """No repository read behind it (TEAG-37) — it must serve on both
        backends rather than fail clean like everything else on this page."""
        env = seeded_app_both
        r = env["client"].get("/api/admin/session-analysis/prompt-disclosure", headers=self._headers(env))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["system_prompt"]
        assert body["task_categories"]

    def test_extraction_serves_on_pg_and_fails_clean_on_duckdb(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].get(
            "/api/admin/session-analysis/facets/chat/does-not-exist/extraction",
            headers=self._headers(env),
        )
        if env["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        # No facet row stored for this thread — 404, not a 500.
        assert r.status_code == 404, r.text

    def test_reextract_is_refused_while_the_feature_is_off(self, seeded_app_both, monkeypatch):
        """The disabled check runs before any repository read, so both
        backends answer the same way here — unlike the rest of this page."""
        env = seeded_app_both
        monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "false")
        r = env["client"].post(
            "/api/admin/session-analysis/facets/chat/does-not-exist/reextract",
            headers=self._headers(env),
        )
        assert r.status_code == 409, r.text

    def test_capture_is_refused_while_session_analysis_is_off(self, seeded_app_both, monkeypatch):
        env = seeded_app_both
        monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "false")
        r = env["client"].post(
            "/api/admin/session-analysis/facets/chat/does-not-exist/capture",
            headers=self._headers(env),
        )
        assert r.status_code == 409, r.text

    def test_topics_reports_unavailable_identically_on_both_backends(self, seeded_app_both, monkeypatch):
        """Clustering off closes the gate before session_topics_repo() (PG-only)
        is ever resolved, so DuckDB and Postgres answer identically here —
        unlike the summary/facets/status/run routes above, which reach a
        PG-only repo unconditionally and so split 501-vs-200."""
        env = seeded_app_both
        monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "false")
        r = env["client"].get("/api/admin/session-analysis/topics", headers=self._headers(env))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["available"] is False
        assert "not enabled" in body["reason"]
        assert body["topics"] == []
        assert body["drift"] == {"total": 0, "incremental": 0}
        assert body["pending_embeddings"] == 0

    def test_topic_conversations_reports_unavailable_identically_on_both_backends(self, seeded_app_both):
        env = seeded_app_both
        r = env["client"].get("/api/admin/session-analysis/topics/1", headers=self._headers(env))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["topic_id"] == 1
        assert body["conversations"] == []
        assert body["reason"] is not None

    def test_topics_refit_is_skipped_while_clustering_is_off(self, seeded_app_both):
        """Enqueuing a fit costs a KMeans pass; it must not be scheduled when off."""
        env = seeded_app_both
        r = env["client"].post("/api/admin/session-analysis/topics/refit", headers=self._headers(env))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "skipped"
        assert body["reason"] is not None


class TestOtlpIngestSmoke:
    def test_ingest_answers_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        r = c.post("/api/otlp/v1/metrics", content=b"\x0a\x00", headers={**h, "Content-Type": "application/x-protobuf"})
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"
        else:
            assert r.status_code == 200


class TestTelemetryIngestAdminSmoke:
    def test_routes_answer_per_backend(self, seeded_app_both):
        s = seeded_app_both
        c, h = s["client"], _admin_headers(s)
        reads = (
            c.get("/api/admin/telemetry/ingest", headers=h),
            c.get("/api/admin/telemetry/identities", headers=h),
        )
        put = c.put("/api/admin/telemetry/identities/nope", json={"user": "admin@test.com"}, headers=h)
        delete = c.delete("/api/admin/telemetry/identities/nope", headers=h)
        claims = c.get("/api/admin/telemetry/identities/nope/claims", headers=h)
        assert claims.status_code == 404 and claims.json()["detail"]["code"] == "identity_hints_disabled"
        if s["backend"] == "duckdb":
            for r in (*reads, put, delete):
                assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
            return
        for r in reads:
            assert r.status_code == 200, r.text
        assert put.status_code == 404 and delete.status_code == 404

    def test_quiet_routes_answer_per_backend(self, seeded_app_both, monkeypatch):
        from app import switches

        s = seeded_app_both
        c = s["client"]
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "quiet_telemetry" or real(name))
        admin = c.get("/api/admin/telemetry/quiet", headers=_admin_headers(s))
        mine = c.get("/api/me/telemetry", headers=_analyst_headers(s))
        if s["backend"] == "duckdb":
            for r in (admin, mine):
                assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
            return
        assert admin.status_code == 200 and admin.json()["members"] == [], admin.text
        assert mine.status_code == 200 and mine.json()["quiet"] is False, mine.text

    def test_telemetry_health_answers_per_backend(self, seeded_app_both, monkeypatch):
        from app import switches

        s = seeded_app_both
        c = s["client"]
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "telemetry_health" else real(name))
        assert c.get("/api/admin/telemetry/health", headers=_admin_headers(s)).status_code == 404
        monkeypatch.setattr(switches, "switch_value", real)
        admin = c.get("/api/admin/telemetry/health?window=1h", headers=_admin_headers(s))
        if s["backend"] == "duckdb":
            assert admin.status_code == 501 and admin.json()["error"] == "requires_postgres_backend", admin.text
            return
        body = admin.json()
        assert admin.status_code == 200 and body["verdict"]["loss_measured"] is False, admin.text
        assert body["requests"]["total"] == 0 and body["period"]["minutes"] == 60


class TestCantAnswerReportsSmoke:
    def test_routes_answer_per_backend(self, seeded_app_both, monkeypatch):
        from app import switches

        s = seeded_app_both
        c = s["client"]
        real = switches.switch_value
        monkeypatch.setattr(
            switches,
            "switch_value",
            lambda name: name == "data_request_source_hints" or real(name),
        )
        filed = c.post(
            "/api/cant-answer-reports",
            json={"question": "Refunds per country last week?", "missing": "data", "what": "daily refunds by country"},
            headers=_analyst_headers(s),
        )
        listed = c.get("/api/admin/data-requests", headers=_admin_headers(s))
        mine = c.get("/api/cant-answer-reports", headers=_analyst_headers(s))
        if s["backend"] == "duckdb":
            for r in (filed, listed, mine):
                assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
            return
        assert filed.status_code == 201 and filed.json()["outcome"] == "recorded", filed.text
        assert listed.status_code == 200, listed.text
        assert mine.status_code == 200 and [r["state"] for r in mine.json()["items"]] == ["open"], mine.text
        [item] = listed.json()["items"]
        assert item["what"] == "daily refunds by country" and item["people"] == 1
        shown = c.get(f"/api/admin/data-requests/{item['id']}", headers=_admin_headers(s))
        assert shown.status_code == 200 and len(shown.json()["request_reports"]) == 1, shown.text
        started = c.post(f"/api/admin/data-requests/{item['id']}/start", headers=_admin_headers(s))
        assert started.status_code == 200 and started.json()["state"] == "in_progress", started.text
        resolved = c.post(
            f"/api/admin/data-requests/{item['id']}/resolve",
            json={"resolution": "declined", "note": "Not a source we connect."},
            headers=_admin_headers(s),
        )
        assert resolved.status_code == 200 and resolved.json()["state"] == "declined", resolved.text


class TestUiPreviewsSmoke:
    def test_routes_answer_per_backend(self, seeded_app_both, monkeypatch):
        monkeypatch.setitem(PREVIEW_SWITCHES, "example-preview", "example_preview")
        monkeypatch.setattr("app.api.ui_previews.switch_value", lambda _name: False)
        s = seeded_app_both
        c = s["client"]
        calls = (
            c.get("/api/ui-previews/example-preview", headers=_analyst_headers(s)),
            c.put("/api/ui-previews/example-preview/feedback", json={"vote": 1}, headers=_analyst_headers(s)),
            c.post("/api/ui-previews/example-preview/visit", headers=_analyst_headers(s)),
        )
        summary = c.get("/api/admin/ui-previews/example-preview/feedback", headers=_admin_headers(s))
        if s["backend"] != "pg":
            for r in (*calls, summary):
                _assert_issue_501(r)
            return
        for r in calls:
            assert r.status_code == 404 and r.json()["detail"]["error"] == "preview_disabled", r.text
        assert summary.status_code == 200, summary.text
        assert summary.json()["visitors"] == 0


class TestNotificationInboxSmoke:
    def test_routes_answer_per_backend(self, seeded_app_both):
        s = seeded_app_both
        c = s["client"]
        h = _analyst_headers(s)
        listing = c.get("/api/notifications", headers=h)
        count = c.get("/api/notifications/unread-count", headers=h)
        read_all = c.post("/api/notifications/read-all", headers=h)
        seen = c.post("/api/notifications/seen", headers=h)
        one = c.get("/api/notifications/nope", headers=h)
        read_one = c.post("/api/notifications/nope/read", headers=h)
        unread_one = c.post("/api/notifications/nope/unread", headers=h)
        delete_one = c.delete("/api/notifications/nope", headers=h)
        delete_read = c.delete("/api/notifications", params={"section": "updates", "read": "true"}, headers=h)
        if s["backend"] != "pg":
            for r in (listing, count, one, read_all, seen, read_one, unread_one, delete_one, delete_read):
                _assert_issue_501(r)
            return
        assert listing.status_code == 200 and listing.json() == {"items": [], "next_cursor": None}
        counts = count.json()
        assert isinstance(counts.pop("needs_you_new_as_of"), int)
        assert counts == {
            "count": 0,
            "needs_you": 0,
            "needs_you_new": 0,
            "needs_you_badge": 0,
            "needs_fixing": 0,
            "updates_unread": 0,
            "agents_need_you": 0,
        }
        assert read_all.json() == {"marked": 0}
        assert seen.status_code == 204
        assert one.status_code == 404
        assert read_one.status_code == 404
        assert unread_one.status_code == 404 and delete_one.status_code == 404
        assert delete_read.json() == {"deleted": 0}


class TestAgentSharePreviewSmoke:
    def test_unknown_agent_404s(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/agents/nope/share-preview?group_id=everyone", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404, r.text

    def test_preview_for_everyone(self, seeded_app_both):
        import uuid as _uuid

        from src.repositories import agents_repo

        agent_id = str(_uuid.uuid4())
        agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Preview Smoke", slug="preview-smoke")
        r = seeded_app_both["client"].get(
            f"/api/admin/agents/{agent_id}/share-preview?group_id=everyone", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 200, r.text
        assert r.json()["is_everyone"] is True

    def test_requires_admin(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/agents/nope/share-preview?group_id=everyone", headers=_analyst_headers(seeded_app_both)
        )
        assert r.status_code == 403, r.text


class TestAgentAdminToolsSmoke:
    def test_admin_turns_admin_tools_on_for_an_own_unrestricted_agent_only(self, seeded_app_both):
        import uuid as _uuid

        from src import agent_admin_tools
        from src.repositories import agents_repo

        env = seeded_app_both
        admin = _admin_headers(env)
        own_id = str(_uuid.uuid4())
        narrowed_id = str(_uuid.uuid4())
        agents_repo().create(id=own_id, owner_user_id="admin1", name="Admin Own", slug="admin-own")
        agents_repo().create(
            id=narrowed_id, owner_user_id="admin1", name="Admin Narrowed", slug="admin-narrowed", tables_mode="selected"
        )
        path = "/api/me/preferences/admin-tools/agents/{}"

        got = env["client"].get(path.format(own_id), headers=admin)
        if env["backend"] == "duckdb":
            assert got.status_code == 501, got.text
            return
        assert got.status_code == 200, got.text
        assert got.json() == {"agent_id": own_id, "enabled": False, "available": True, "reason": None}
        narrowed = env["client"].get(path.format(narrowed_id), headers=admin).json()
        assert narrowed["available"] is False and narrowed["reason"]
        assert env["client"].get(path.format(own_id), headers=_analyst_headers(env)).status_code == 403

        on = env["client"].put(path.format(own_id), json={"enabled": True}, headers=admin)
        assert on.status_code == 200 and on.json()["enabled"] is True
        assert agent_admin_tools.enabled_for("admin1", agents_repo().get_by_id(own_id)) is True
        refused = env["client"].put(path.format(narrowed_id), json={"enabled": True}, headers=admin)
        assert refused.status_code == 400 and refused.json()["detail"]["error"] == "admin_tools_unavailable"


class TestAgentInstructionRevisionsSmoke:
    def test_history_records_edits_restores_as_a_new_revision_and_fails_clean_on_duckdb(
        self, seeded_app_both, monkeypatch
    ):
        import uuid as _uuid

        from app import switches
        from src.repositories import agents_repo

        env = seeded_app_both
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "agent_instruction_history" or real(name))
        agent_id = str(_uuid.uuid4())
        agents_repo().create(
            id=agent_id, owner_user_id="analyst1", name="History Smoke", slug="history-smoke", system_prompt="Be brief."
        )
        owner = _analyst_headers(env)
        base = f"/api/v1/agents/{agent_id}/instruction-revisions"
        listed = env["client"].get(base, headers=owner)
        if env["backend"] == "duckdb":
            assert listed.status_code == 501, listed.text
            assert listed.json()["error"] == "requires_postgres_backend"
            return
        assert listed.status_code == 200, listed.text
        first = listed.json()["data"][0]["id"]

        edited = env["client"].put(f"/api/v1/agents/{agent_id}", json={"instructions": "Be thorough."}, headers=owner)
        assert edited.status_code == 200, edited.text
        unchanged = env["client"].put(
            f"/api/v1/agents/{agent_id}", json={"instructions": "Be thorough."}, headers=owner
        )
        assert unchanged.status_code == 200, unchanged.text
        body = env["client"].get(base, headers=owner).json()
        assert [r["source"] for r in body["data"]] == ["manual", "manual"]
        assert body["data"][0]["current"] is True and body["instructions_follow"] == "inline"

        shown = env["client"].get(f"{base}/{first}", headers=owner)
        assert shown.status_code == 200 and shown.json()["text"] == "Be brief."

        restored = env["client"].post(f"{base}/{first}/restore", headers=owner)
        assert restored.status_code == 200, restored.text
        assert restored.json()["source"] == "rollback" and restored.json()["restored_from_id"] == first
        assert agents_repo().get_by_id(agent_id)["system_prompt"] == "Be brief."
        assert len(env["client"].get(base, headers=owner).json()["data"]) == 3

        again = env["client"].post(f"{base}/{first}/restore", headers=owner)
        assert again.status_code == 409 and again.json()["detail"]["code"] == "revision_already_current"
        admin = env["client"].post(f"{base}/{first}/restore", headers=_admin_headers(env))
        assert admin.status_code == 403, admin.text
        assert env["client"].get(base, headers=_admin_headers(env)).status_code == 200

    def test_routes_are_closed_while_the_switch_is_off(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/v1/agents/nope/instruction-revisions", headers=_analyst_headers(seeded_app_both)
        )
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "agent_instruction_history_disabled"


class TestAgentBuilderPageContextSmoke:
    def test_page_context_answers_the_callers_own_context(self, seeded_app_both):
        c = seeded_app_both["client"]
        r = c.get("/api/v1/agent-builder/page-context", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["viewer"]["is_admin"] is False
        assert isinstance(body["knowledge"], list)
        assert body["template_prefill"] is None


class TestBrainOverviewSmoke:
    def _on(self, monkeypatch, **extra):
        from app import switches

        real = switches.switch_value
        wanted = {"knowledge": True, "brain_home": True, **extra}
        monkeypatch.setattr(switches, "switch_value", lambda name: wanted[name] if name in wanted else real(name))

    def test_off_answers_404(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/brain/overview", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 404, r.text
        assert r.json()["detail"]["error"] == "brain_home_disabled"

    def test_counts_stay_in_the_callers_reach_and_admins_get_their_block(self, seeded_app_both, monkeypatch):
        from src.repositories import metric_repo

        self._on(monkeypatch, brain_score=True)
        metric_repo().create(
            id="finance/secret_revenue",
            name="secret_revenue",
            display_name="Secret revenue",
            category="finance",
            sql="SELECT 1",
            table_name="secret_ledger",
        )
        c = seeded_app_both["client"]
        analyst = c.get("/api/brain/overview", headers=_analyst_headers(seeded_app_both))
        admin = c.get("/api/brain/overview", headers=_admin_headers(seeded_app_both))
        assert analyst.status_code == 200, analyst.text
        assert admin.status_code == 200, admin.text

        def pages(body):
            out = {}
            for part in body["parts"]:
                for page in part["pages"]:
                    out[page["id"]] = page
                    out.update({sub["id"]: sub for sub in page["sub_pages"]})
            return out

        mine, theirs = pages(analyst.json()), pages(admin.json())
        assert [p["id"] for p in analyst.json()["parts"]] == ["conversations", "learning", "your_brain", "answers"]
        assert mine["metrics"]["count"] == 0
        assert theirs["metrics"]["count"] == 1 and theirs["metrics"]["noun"] == "metric"
        assert mine["review"]["count"] == analyst.json()["waiting"]["count"]
        assert analyst.json()["admin"] is None and "brain_score" not in mine
        assert "brain_score" in theirs
        assert set(admin.json()["admin"]["totals"]) == {"facts", "brain_pages", "domains", "proposals_waiting"}

    def test_a_stack_scoped_admin_token_gets_no_admin_block(self, seeded_app_both, monkeypatch):
        self._on(monkeypatch, brain_score=True)
        c = seeded_app_both["client"]
        stack = TestCliAuthRescopeSmoke._mint_pat("admin1", "admin@test.com", surface="stack")
        full = TestCliAuthRescopeSmoke._mint_pat("admin1", "admin@test.com", surface="all")
        scoped = c.get("/api/brain/overview", headers={"Authorization": f"Bearer {stack}"})
        unscoped = c.get("/api/brain/overview", headers={"Authorization": f"Bearer {full}"})
        assert scoped.status_code == 200, scoped.text
        assert unscoped.status_code == 200, unscoped.text
        assert scoped.json()["admin"] is None
        assert unscoped.json()["admin"] is not None
        answers = next(p for p in scoped.json()["parts"] if p["id"] == "answers")
        assert [page["id"] for page in answers["pages"]] == ["brain_score"]

    def test_conversations_analysed_needs_transcript_access(self, seeded_app_both, monkeypatch, super_admin_on):
        from src.repositories import use_pg

        self._on(monkeypatch)
        monkeypatch.setattr("app.instance_config.get_session_analysis_config", lambda: {"model": "m"})

        def analysed():
            r = seeded_app_both["client"].get("/api/brain/overview", headers=_admin_headers(seeded_app_both))
            assert r.status_code == 200, r.text
            return r.json()["admin"]["conversations_analysed"]

        assert (analysed() is not None) == use_pg()
        super_admin_on(["someone-else@test.com"])
        assert analysed() is None
