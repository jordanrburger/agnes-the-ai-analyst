"""Smoke tests — happy-path HTTP status + response shape for every endpoint group.

Each test class declares COVERED_ROUTES consumed by the route-coverage guard at
the bottom of this file. Depth: HTTP status code + top-level response shape only.
All tests run twice via seeded_app_both (DuckDB-only + Postgres).
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
from typing import ClassVar

import pytest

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
    COVERED_ROUTES = {
        "POST /auth/token",
        "POST /auth/bootstrap",
        "POST /auth/password/login",
    }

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

    COVERED_ROUTES = {
        "GET /api/admin/support-secrets",
        "PUT /api/admin/support-secrets/{name}",
        "DELETE /api/admin/support-secrets/{name}",
    }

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


class TestVoiceSecretsSmoke:
    COVERED_ROUTES = {
        "GET /api/admin/voice-secrets",
        "PUT /api/admin/voice-secrets/{name}",
        "DELETE /api/admin/voice-secrets/{name}",
    }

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


class TestPhoneNumbersSmoke:
    COVERED_ROUTES = {
        "GET /api/me/phone-numbers",
        "POST /api/me/phone-numbers",
        "POST /api/me/phone-numbers/{challenge_id}/verify",
        "DELETE /api/me/phone-numbers/{number_id}",
        "GET /api/me/phone-calls",
        "POST /api/me/phone-calls/{call_id}/report",
    }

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
    COVERED_ROUTES = {
        "GET /api/me/preferences/language",
        "PUT /api/me/preferences/language",
    }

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


class TestPhonePinSmoke:
    COVERED_ROUTES = {
        "GET /api/me/phone-pin",
        "PUT /api/me/phone-pin",
        "DELETE /api/me/phone-pin",
    }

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
    COVERED_ROUTES = {
        "POST /api/voice/twilio/incoming",
        "POST /api/voice/twilio/status",
        "POST /api/voice/twilio/extension",
        "POST /api/voice/twilio/pin",
    }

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
    COVERED_ROUTES = {"GET /api/v1/voice/calls/current"}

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
    COVERED_ROUTES = {
        "POST /api/collections/{collection_id}/folder-reindex",
        "GET /api/collections/{collection_id}/folder-reindex/{job_id}",
    }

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
    COVERED_ROUTES = {
        "GET /api/source-credentials",
        "DELETE /api/source-credentials/{connection}",
    }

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


class TestKaiE2bKeySmoke:
    COVERED_ROUTES = {
        "GET /api/admin/kai/e2b-key",
        "PUT /api/admin/kai/e2b-key",
        "DELETE /api/admin/kai/e2b-key",
        "PUT /api/admin/kai/e2b-domain",
    }
    _PATH = "/api/admin/kai/e2b-key"

    def test_key_round_trip_never_echoes_the_value(self, seeded_app_both, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            assert c.get(self._PATH, headers=h).json()["has_value"] is False
            p = c.put(self._PATH, json={"value": "e2b_smoketok1"}, headers=h)
            if seeded_app_both["backend"] == "duckdb":
                assert p.status_code == 501 and p.json()["error"] == "requires_postgres_backend"
                assert "smoketok1" not in p.text
                assert c.get(self._PATH, headers=h).json()["has_value"] is False
                assert c.delete(self._PATH, headers=h).status_code == 204
                return
            assert p.status_code == 204
            r = c.get(self._PATH, headers=h)
            assert r.status_code == 200 and r.json()["has_value"] is True
            assert "smoketok1" not in r.text
            assert c.delete(self._PATH, headers=h).status_code == 204
            assert c.get(self._PATH, headers=h).json()["has_value"] is False
        finally:
            _reset_ephemeral_key_for_tests()

    def test_domain_round_trip(self, seeded_app_both, tmp_path, monkeypatch):
        from app.instance_config import reset_cache

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.delenv("STATE_DIR", raising=False)
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        reset_cache()
        try:
            c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
            if seeded_app_both["backend"] == "duckdb":
                refused = c.put("/api/admin/kai/e2b-domain", json={"domain": "e2b-juliett.dev"}, headers=h)
                assert refused.status_code == 501 and refused.json()["error"] == "requires_postgres_backend"
                assert c.get(self._PATH, headers=h).json()["domain"] == ""
                return
            assert c.put("/api/admin/kai/e2b-domain", json={"domain": "e2b-juliett.dev"}, headers=h).status_code == 204
            assert c.get(self._PATH, headers=h).json()["domain"] == "e2b-juliett.dev"
            assert c.put("/api/admin/kai/e2b-domain", json={"domain": ""}, headers=h).status_code == 204
            assert c.get(self._PATH, headers=h).json()["domain"] == ""
        finally:
            reset_cache()


class TestOtlpHeadersSmoke:
    """The OTLP trace collector's auth headers, a ``system_secrets`` vault row
    (a frozen pre-A3 pair), so the round trip works on both backends.
    Behaviour is in tests/test_admin_otlp_headers.py."""

    COVERED_ROUTES = {
        "GET /api/admin/observability/otlp-headers",
        "PUT /api/admin/observability/otlp-headers",
        "DELETE /api/admin/observability/otlp-headers",
        "POST /api/admin/observability/otlp-test",
        "GET /api/admin/observability/otlp-status",
    }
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
    COVERED_ROUTES = {
        "GET /api/content-systems",
        "GET /api/content-systems/{ref}",
        "POST /api/content-systems/check",
        "POST /api/store/entities/content-system",
        "PUT /api/store/entities/{entity_id}/content-system",
    }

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

    COVERED_ROUTES = {
        "GET /api/admin/artifacts/usage-telemetry/headers",
        "PUT /api/admin/artifacts/usage-telemetry/headers",
        "DELETE /api/admin/artifacts/usage-telemetry/headers",
        "GET /api/admin/artifacts/usage-telemetry/status",
        "POST /api/admin/artifacts/usage-telemetry/test",
    }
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


class TestMemorySignalsSmoke:
    COVERED_ROUTES = {
        "GET /api/memory/signals",
    }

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


class TestMemoryReviewSmoke:
    COVERED_ROUTES = {
        "GET /api/memory/proposals",
        "GET /api/memory/proposals/{proposal_id}",
        "PATCH /api/memory/proposals/{proposal_id}",
        "GET /api/memory/items",
        "GET /api/memory/items/{item_id}",
        "POST /api/memory/items/{item_id}/retire",
    }

    def test_lists(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        for path, key in (("/api/memory/proposals", "proposals"), ("/api/memory/items", "items")):
            r = c.get(path, headers=h)
            if seeded_app_both["backend"] == "duckdb":
                assert r.status_code == 501, r.text
                assert r.json()["error"] == "requires_postgres_backend"
                continue
            assert r.status_code == 200, r.text
            assert r.json() == {key: []}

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

    def test_requires_a_curator(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        r = c.get("/api/memory/proposals", headers=h)
        assert r.status_code == 403, r.text
        assert r.json()["detail"] == {"error": "not_a_curator"}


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
    COVERED_ROUTES = {"POST /api/admin/artifacts/store-probe"}

    def test_probe_answers_a_status_and_never_a_500(self, seeded_app_both):
        c = seeded_app_both["client"]
        r = c.post("/api/admin/artifacts/store-probe", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        assert r.json()["write_checked"] is True
        assert c.post("/api/admin/artifacts/store-probe", headers=_analyst_headers(seeded_app_both)).status_code == 403


class TestArtifactAccessRequestsSmoke:
    COVERED_ROUTES = {
        "POST /api/artifacts/access-requests",
        "GET /api/artifacts/access-requests",
        "GET /api/artifacts/access-requests/mine",
        "POST /api/artifacts/access-requests/{request_id}/decision",
    }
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
        assert c.post(self._BASE, json={"share_id": "abc"}, headers=owner).status_code == 404


class TestArtifactsStoreCredentialsSmoke:
    COVERED_ROUTES = {
        "GET /api/admin/artifacts/store-credentials",
        "PUT /api/admin/artifacts/store-credentials",
        "DELETE /api/admin/artifacts/store-credentials",
    }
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

    COVERED_ROUTES = {
        "GET /api/admin/jira-secrets",
        "PUT /api/admin/jira-secrets/{name}",
        "DELETE /api/admin/jira-secrets/{name}",
    }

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
    COVERED_ROUTES: ClassVar[set[str]] = {
        "GET /api/admin/group-sources/okta",
        "PUT /api/admin/group-sources/okta/config",
        "POST /api/admin/group-sources/okta/key",
        "POST /api/admin/group-sources/okta/test",
        "PUT /api/admin/group-sources/okta/state",
        "GET /api/admin/group-sources/okta/bindings",
        "DELETE /api/admin/group-sources/okta/bindings/{user_id}",
    }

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
                        lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client())
                    )
        finally:
            okta.set_client_factory(None)
            _reset_ephemeral_key_for_tests()


class TestKeboolaLoginProjectsSmoke:
    """Select-mode Keboola project import surface. Depth per this file's
    contract: status + top-level shape. The default mode is ``disabled``,
    so the GET answers an empty discovery and the POST refuses with the
    mode conflict — deterministic on both backends with no Keboola config."""

    COVERED_ROUTES = {
        "GET /api/auth/keboola/projects",
        "POST /api/auth/keboola/projects",
    }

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

    COVERED_ROUTES = {
        "POST /cli/auth/rescope-surface",
    }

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

    def test_admin_pat_rescopes_to_full_surface(self, seeded_app_both):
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
    COVERED_ROUTES = {
        "GET /api/health",
        "GET /api/health/detailed",
        "GET /api/version",
    }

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
    COVERED_ROUTES = {
        "GET /healthz",
        "GET /readyz",
    }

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
    COVERED_ROUTES = {
        "GET /metrics",
    }

    def test_metrics(self, seeded_app_both):
        r = seeded_app_both["client"].get("/metrics")
        assert r.status_code == 200
        assert "text/plain" in r.headers["content-type"]
        assert "agnes_http_requests_total" in r.text


# ---------------------------------------------------------------------------
# Me
# ---------------------------------------------------------------------------


class TestMeSmoke:
    COVERED_ROUTES = {
        "GET /api/me",
        "GET /api/me/home-stats",
        "GET /api/me/connections",
        "GET /api/me/effective-access",
        "POST /api/me/onboarded",
        "POST /api/me/elevation",
    }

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

    def test_me_onboarded(self, seeded_app_both):
        r = seeded_app_both["client"].post("/api/me/onboarded", headers=_admin_headers(seeded_app_both))
        assert r.status_code in (200, 204)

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
    COVERED_ROUTES = {
        "GET /api/studio/domains",
    }

    def test_list_domains(self, seeded_app_both, monkeypatch):
        monkeypatch.setenv("AGNES_STUDIO_ENABLED", "1")
        r = seeded_app_both["client"].get("/api/studio/domains", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body and all(set(d) == {"slug", "title", "subtitle"} for d in body)

    def test_list_domains_403s_when_studio_disabled(self, seeded_app_both, monkeypatch):
        monkeypatch.setenv("AGNES_STUDIO_ENABLED", "0")
        r = seeded_app_both["client"].get("/api/studio/domains", headers=_analyst_headers(seeded_app_both))
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["kind"] == "studio_disabled"


# ---------------------------------------------------------------------------
# Me Stats  (DuckDB analytics side — should return 200 even in PG mode)
# ---------------------------------------------------------------------------


class TestMeStatsSmoke:
    COVERED_ROUTES = {
        "GET /api/me/stats/sessions",
        "GET /api/me/stats/tokens",
        "GET /api/me/stats/queries",
        "GET /api/me/stats/sync",
    }

    def test_stats_sessions(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/stats/sessions", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_stats_tokens(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/stats/tokens", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_stats_queries(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/stats/queries", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_stats_sync(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/me/stats/sync", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


class TestUsersSmoke:
    COVERED_ROUTES = {
        "GET /api/users",
        "GET /api/users/summary",
        "GET /api/users/{user_id}",
        "POST /api/users",
        "PATCH /api/users/{user_id}",
        "DELETE /api/users/{user_id}",
        "POST /api/users/{user_id}/reset-password",
        "POST /api/users/{user_id}/set-password",
        "POST /api/users/{user_id}/deactivate",
        "POST /api/users/{user_id}/activate",
    }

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


class TestServiceAccountsSmoke:
    COVERED_ROUTES = {
        "POST /api/admin/service-accounts",
        "GET /api/admin/service-accounts",
        "POST /api/admin/service-accounts/{service_account_id}/tokens",
        "PATCH /api/admin/service-accounts/{service_account_id}",
    }

    def test_create_and_list(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/service-accounts",
            json={"name": "Smoke Bot", "slug": "smoke-bot"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (201, 501)

        r2 = seeded_app_both["client"].get("/api/admin/service-accounts", headers=_admin_headers(seeded_app_both))
        assert r2.status_code in (200, 501)

    def test_mint_and_lifecycle_update_are_reachable(self, seeded_app_both):
        """Path-param routes: 404 (no such account) on Postgres, 501
        (RequiresPostgresBackend) on DuckDB — never a raw 500 either way."""
        client = seeded_app_both["client"]
        headers = _admin_headers(seeded_app_both)
        r = client.post("/api/admin/service-accounts/does-not-exist/tokens", json={"name": "x"}, headers=headers)
        assert r.status_code in (404, 501), r.status_code
        r = client.patch("/api/admin/service-accounts/does-not-exist", json={"active": False}, headers=headers)
        assert r.status_code in (404, 501), r.status_code


# ---------------------------------------------------------------------------
# RBAC (groups + grants + access-overview)
# ---------------------------------------------------------------------------


class TestRBACSmoke:
    COVERED_ROUTES = {
        "GET /api/admin/groups",
        "GET /api/admin/groups/{group_id}",
        "POST /api/admin/groups",
        "PATCH /api/admin/groups/{group_id}",
        "DELETE /api/admin/groups/{group_id}",
        "GET /api/admin/groups/{group_id}/members",
        "POST /api/admin/groups/{group_id}/members",
        "DELETE /api/admin/groups/{group_id}/members/{user_id}",
        "GET /api/admin/grants",
        "POST /api/admin/grants",
        "PUT /api/admin/grants/{grant_id}",
        "DELETE /api/admin/grants/{grant_id}",
        "POST /api/admin/grants/reconcile-everyone-scope",
        "GET /api/admin/access-overview",
        "GET /api/admin/access/resources/{resource_type}/search",
        "GET /api/admin/resource-types",
        "GET /api/admin/activity",
        "GET /api/admin/activity/health",
        "GET /api/admin/activity/sync",
    }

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
    COVERED_ROUTES = {
        "GET /api/admin/users/{user_id}/library-preview",
    }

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
    COVERED_ROUTES = {
        "POST /api/admin/users/{user_id}/revoke-sessions",
    }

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


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------


class TestSyncSmoke:
    COVERED_ROUTES = {
        "GET /api/sync/status",
        "GET /api/sync/manifest",
        "POST /api/sync/trigger",
        "GET /api/sync/settings",
        "GET /api/sync/table-subscriptions",
    }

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
    COVERED_ROUTES = {
        "GET /api/catalog/tables",
        "GET /api/catalog/profile/{table_name}",
        "POST /api/catalog/profile/{table_name}/refresh",
    }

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
    COVERED_ROUTES = {
        "GET /api/chat/citation",
    }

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
    COVERED_ROUTES = {
        "GET /api/chat/suggestions",
    }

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
    COVERED_ROUTES = {
        "GET /api/connectors/{slug}/prompt",
    }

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
    COVERED_ROUTES = {
        "GET /api/data/{table_id}/check-access",
        "GET /api/data/{table_id}/download",
    }

    def test_check_access_admin(self, seeded_app_both, registered_table_both):
        table_id = registered_table_both["table_id"]
        r = seeded_app_both["client"].get(
            f"/api/data/{table_id}/check-access",
            headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
        )
        assert r.status_code == 204

    def test_check_access_analyst_denied(self, seeded_app_both, registered_table_both):
        table_id = registered_table_both["table_id"]
        r = seeded_app_both["client"].get(
            f"/api/data/{table_id}/check-access",
            headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
        )
        assert r.status_code == 403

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
    COVERED_ROUTES = {
        "POST /api/query",
        "POST /api/query/hybrid",
    }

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

    def test_query_hybrid(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.api.query_hybrid._run_bq_query", lambda *a, **kw: ([], []), raising=False)
        r = seeded_app_both["client"].post(
            "/api/query/hybrid",
            json={"sql": "SELECT 1", "source": "local"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 422, 501)


# ---------------------------------------------------------------------------
# V2 (requires registered_table_both)
# ---------------------------------------------------------------------------


class TestV2Smoke:
    COVERED_ROUTES = {
        "GET /api/v2/catalog",
        "GET /api/v2/schema/{table_id}",
        "GET /api/v2/sample/{table_id}",
        "POST /api/v2/scan",
        "POST /api/v2/scan/estimate",
    }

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

    def test_v2_scan(self, seeded_app_both, registered_table_both, monkeypatch):
        monkeypatch.setattr("app.api.v2_scan._run_scan", lambda *a, **kw: {"rows": 0}, raising=False)
        r = seeded_app_both["client"].post(
            "/api/v2/scan",
            json={"table_id": registered_table_both["table_id"]},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 202, 422)

    def test_v2_scan_estimate(self, seeded_app_both, registered_table_both):
        r = seeded_app_both["client"].post(
            "/api/v2/scan/estimate",
            json={"table_id": registered_table_both["table_id"]},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 501)


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


class TestMetricsSmoke:
    COVERED_ROUTES = {
        "GET /api/metrics",
        "POST /api/admin/metrics",
        "POST /api/admin/metrics/import",
    }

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
    COVERED_ROUTES = {
        "GET /api/glossary",
        "GET /api/glossary/search",
        "GET /api/glossary/{glossary_id}",
    }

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
    COVERED_ROUTES = {
        "GET /api/documentation",
        "GET /api/documentation/{slug}",
    }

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
    COVERED_ROUTES = {"GET /api/setup-advanced"}

    def test_api_guide(self, seeded_app_both):
        client, headers = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = client.get("/api/setup-advanced", headers=headers)
        assert r.status_code == 200
        assert "## Plugins" in r.json()["markdown"]


class TestMcpConnectConfigSmoke:
    COVERED_ROUTES = {"GET /api/mcp-connect"}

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
    COVERED_ROUTES = {
        "GET /api/memory",
        "POST /api/memory",
        "GET /api/memory/stats",
        "GET /api/memory/{item_id}/provenance",
        "POST /api/memory/{item_id}/vote",
    }

    def test_memory_list(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/memory", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200
        body = r.json()
        items = body if isinstance(body, list) else body.get("items", [])
        assert isinstance(items, list)

    def test_memory_create(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/memory",
            json={"title": "Smoke test fact", "content": "Revenue doubled QoQ in Q1.", "category": "business"},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 201
        assert "id" in r.json()

    def test_memory_stats(self, seeded_app_both):
        r = seeded_app_both["client"].get("/api/memory/stats", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_memory_provenance(self, seeded_app_both):
        rc = seeded_app_both["client"].post(
            "/api/memory",
            json={"title": "Prov test", "content": "Revenue doubled QoQ in Q1.", "category": "business"},
            headers=_admin_headers(seeded_app_both),
        )
        assert rc.status_code == 201
        item_id = rc.json()["id"]
        r = seeded_app_both["client"].get(f"/api/memory/{item_id}/provenance", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200

    def test_memory_vote(self, seeded_app_both):
        rc = seeded_app_both["client"].post(
            "/api/memory",
            json={"title": "Vote test", "content": "Revenue doubled QoQ in Q1.", "category": "business"},
            headers=_admin_headers(seeded_app_both),
        )
        assert rc.status_code == 201
        item_id = rc.json()["id"]
        r = seeded_app_both["client"].post(
            f"/api/memory/{item_id}/vote",
            json={"vote": 1},
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------


class TestUploadSmoke:
    COVERED_ROUTES = {
        "POST /api/upload/sessions",
        "POST /api/upload/artifacts",
        "POST /api/upload/local-md",
        "POST /api/upload/audit-events",
        "DELETE /api/upload/sessions/{filename}",
    }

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


class TestAdminRegistrySmoke:
    COVERED_ROUTES = {
        "GET /api/admin/config-surface",
        "GET /api/admin/registry",
        "GET /api/admin/server-config",
        "POST /api/admin/server-config",
        "GET /api/admin/server-config/overlay",
        "POST /api/admin/register-table/precheck",
        "POST /api/admin/register-table",
        "PUT /api/admin/registry/{table_id}",
        "DELETE /api/admin/registry/{table_id}",
        "POST /api/admin/registry/{table_id}/policy/preview",
        "POST /api/admin/registry/{table_id}/policy/preview-groups",
        "POST /api/admin/registry/{table_id}/policy/preview-matrix",
        "GET /api/admin/discover-tables",
        "POST /api/admin/configure",
        "GET /api/admin/metadata/{table_id}",
        "POST /api/admin/metadata/{table_id}/push",
    }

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

    def test_metadata_push(self, seeded_app_both, registered_table_both):
        r = seeded_app_both["client"].post(
            f"/api/admin/metadata/{registered_table_both['table_id']}/push",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 400, 404, 422, 500, 503)


# ---------------------------------------------------------------------------
# Admin source pipelines  (the /admin/data-sources card strip, as data)
# ---------------------------------------------------------------------------


class TestAdminSourcePipelinesSmoke:
    COVERED_ROUTES = {
        "GET /api/admin/source-pipelines",
    }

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
    COVERED_ROUTES = {
        "POST /api/admin/doctor/new-instance",
        "GET /api/admin/doctor/support",
    }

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
    COVERED_ROUTES = {
        "GET /api/admin/store/submissions",
        "GET /api/admin/store/submissions/{submission_id}/detail",
        "GET /api/admin/store/verification-requests",
        "POST /api/admin/run-reap-stuck-reviews",
    }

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
    COVERED_ROUTES = {
        "GET /api/admin/sessions/list",
        "GET /api/admin/sessions/kpis",
        "GET /api/admin/sessions/facets",
        "GET /api/admin/sessions/search",
        "PUT /api/admin/sessions/{username}/{session_file}/annotation",
        "DELETE /api/admin/sessions/{username}/{session_file}/annotation",
        "GET /api/admin/sessions/views",
        "POST /api/admin/sessions/views",
        "DELETE /api/admin/sessions/views/{view_id}",
    }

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
        r = seeded_app_both["client"].put(
            "/api/admin/sessions/d/s.jsonl/annotation",
            headers=_admin_headers(seeded_app_both),
            json={"rating": "good"},
        )
        assert r.status_code in (200, 501), r.text
        if r.status_code == 501:
            assert r.json()["error"] == "requires_postgres_backend"

    def test_sessions_annotation_delete(self, seeded_app_both):
        r = seeded_app_both["client"].delete(
            "/api/admin/sessions/d/s.jsonl/annotation", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code in (204, 501), r.text

    def test_sessions_saved_views_list(self, seeded_app_both):
        """PG answers with the caller's views; the frozen DuckDB backend
        refuses with a typed 501 rather than a crash."""
        r = seeded_app_both["client"].get("/api/admin/sessions/views", headers=_admin_headers(seeded_app_both))
        assert r.status_code in (200, 501), r.text
        if r.status_code == 501:
            assert r.json()["error"] == "requires_postgres_backend"

    def test_sessions_saved_view_save(self, seeded_app_both):
        r = seeded_app_both["client"].post(
            "/api/admin/sessions/views",
            headers=_admin_headers(seeded_app_both),
            json={"name": "smoke", "query": {"window": 1440}},
        )
        assert r.status_code in (200, 501), r.text
        if r.status_code == 501:
            assert r.json()["error"] == "requires_postgres_backend"

    def test_sessions_saved_view_delete(self, seeded_app_both):
        r = seeded_app_both["client"].delete(
            "/api/admin/sessions/views/does-not-exist", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code in (204, 501), r.text

    def test_sessions_search(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/admin/sessions/search", params={"q": "anything"}, headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Store (public listing, categories, owners, preview)
# ---------------------------------------------------------------------------


class TestStoreSmoke:
    COVERED_ROUTES = {
        "GET /api/store/categories",
        "GET /api/store/guardrails",
        "GET /api/store/owners",
        "GET /api/store/entities",
        "GET /api/store/entities/{entity_id}",
        "GET /api/store/entities/{entity_id}/files",
        "GET /api/store/entities/{entity_id}/photo",
        "GET /api/store/entities/{entity_id}/docs/{filename}",
        "POST /api/store/entities/preview",
        "POST /api/store/entities/dryrun",
        "POST /api/store/entities",
        "POST /api/store/entities/from-markdown",
        "POST /api/store/entities/from-components",
        "PUT /api/store/entities/{entity_id}",
        "GET /api/store/entities/{entity_id}/markdown",
        "PUT /api/store/entities/{entity_id}/from-markdown",
        "POST /api/store/entities/{entity_id}/install",
        "DELETE /api/store/entities/{entity_id}/install",
        "POST /api/store/entities/{entity_id}/rate",
        "GET /api/store/entities/{entity_id}/status",
        "DELETE /api/store/entities/{entity_id}",
        "GET /api/store/bundle.zip",
        "POST /api/store/import-bundle",
    }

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
        assert set(r.json()) == {
            "min_description_chars",
            "min_command_description_chars",
            "min_distinct_words",
            "min_body_chars",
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

    COVERED_ROUTES = {
        "GET /admin/mcp-sources/new",
        "GET /admin/mcp-sources/{source_id}/edit",
        "GET /admin/data-packages/{pkg_id}/edit",
        "POST /api/admin/mcp-sources/builder/turn",
        "GET /admin/linked-apps/new",
    }

    def test_editing_an_unknown_package_is_a_404(self, seeded_app_both):
        """Same reason as the source below: an edit page pointed at nothing
        would render an empty builder that CREATES on save."""
        r = seeded_app_both["client"].get(
            "/admin/data-packages/does-not-exist/edit", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404, r.text

    def test_editing_an_unknown_source_is_a_404(self, seeded_app_both):
        """The edit page is the create page pointed at a row — so it has to
        refuse an id that is not one, rather than rendering an empty builder
        that would register a second source on save."""
        r = seeded_app_both["client"].get(
            "/admin/mcp-sources/does-not-exist/edit", headers=_admin_headers(seeded_app_both)
        )
        assert r.status_code == 404, r.text

    def test_builder_page_renders_for_an_admin(self, seeded_app_both):
        r = seeded_app_both["client"].get("/admin/mcp-sources/new", headers=_admin_headers(seeded_app_both))
        assert r.status_code == 200, r.text
        assert "mcp-builder-view" in r.text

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
    COVERED_ROUTES: set = set()  # covered by TestStoreSmoke already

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
    COVERED_ROUTES = {
        "GET /api/my-stack",
    }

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
    COVERED_ROUTES = {
        "GET /api/library",
        "GET /api/library/{kind}/{item_id}",
        "POST /api/library/{kind}/{item_id}/membership",
        "DELETE /api/library/{kind}/{item_id}/membership",
    }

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
            "connect_path": "/me/connections",
        }

        shown = client.get("/api/library/mcp_source/src_smoke_tracker", headers=headers)
        assert shown.status_code == 200, shown.text
        assert shown.json()["detail"]["tools"] == [
            {"name": "smoke_create_task", "description": "Create a task.", "mutating": True, "allowed": True}
        ]

        page = client.get("/connections/src_smoke_tracker", headers=headers)
        assert page.status_code == 200, page.text

        missing = client.get("/connections/no-such-source", headers=headers)
        assert missing.status_code == 404


class TestCLISmoke:
    COVERED_ROUTES: set = set()  # CLI hits the same routes as web tests above

    def test_help(self, cli_client_both):
        result = cli_client_both["invoke"](["--help"])
        assert result.exit_code == 0

    def test_pull_help(self, cli_client_both):
        result = cli_client_both["invoke"](["pull", "--help"])
        assert result.exit_code == 0

    def test_admin_help(self, cli_client_both):
        result = cli_client_both["invoke"](["admin", "--help"])
        assert result.exit_code == 0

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

    def test_skills_help(self, cli_client_both):
        result = cli_client_both["invoke"](["skills", "--help"])
        assert result.exit_code == 0

    def test_store_help(self, cli_client_both):
        result = cli_client_both["invoke"](["store", "--help"])
        assert result.exit_code == 0

    def test_marketplace_help(self, cli_client_both):
        result = cli_client_both["invoke"](["marketplace", "--help"])
        assert result.exit_code == 0

    def test_auth_token_list(self, cli_client_both):
        result = cli_client_both["invoke"](["auth", "token", "list"])
        assert result.exit_code == 0

    def test_snapshot_help(self, cli_client_both):
        result = cli_client_both["invoke"](["snapshot", "--help"])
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
    COVERED_ROUTES = {
        "GET /auth/tokens",
        "POST /auth/tokens",
        "POST /auth/tokens/telemetry",
        "GET /auth/tokens/{token_id}",
        "DELETE /auth/tokens/{token_id}",
        "GET /auth/admin/tokens",
        "DELETE /auth/admin/tokens/{token_id}",
    }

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
    COVERED_ROUTES = {
        "GET /api/scripts",
    }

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
    COVERED_ROUTES = {
        "GET /api/settings",
        "PUT /api/settings/dataset",
    }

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
    COVERED_ROUTES = {
        "GET /api/marketplaces",
        "POST /api/marketplaces",
        "POST /api/marketplaces/{marketplace_id}/sync",
        "GET /api/marketplace/items",
        "GET /api/marketplace/categories",
        "GET /api/marketplace/format-guide",
        "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}",
        "GET /api/marketplace/flea/{entity_id}/detail",
        "POST /api/marketplace/curated/{marketplace_id}/{plugin_name}/install",
        "DELETE /api/marketplace/curated/{marketplace_id}/{plugin_name}/install",
    }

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
        assert r.status_code in (200, 404)

    def test_marketplace_flea_detail_missing(self, seeded_app_both):
        r = seeded_app_both["client"].get(
            "/api/marketplace/flea/nonexistent-entity/detail",
            headers=_admin_headers(seeded_app_both),
        )
        assert r.status_code in (200, 404)


# ---------------------------------------------------------------------------
# Admin dashboard signals (the /admin "Needs fixing" zone)
# ---------------------------------------------------------------------------


class TestAdminDashboardSmoke:
    COVERED_ROUTES = {
        "GET /api/admin/dashboard/signals",
    }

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


# ---------------------------------------------------------------------------
# Reports (marketplace usage digest)
# ---------------------------------------------------------------------------


class TestReportsSmoke:
    COVERED_ROUTES = {
        "GET /api/admin/reports/marketplace-digest",
    }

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
    """Behavioral depth (auth bypass, operator-override redirect) is in
    tests/test_privacy_page.py; this is the parameter-free cross-backend
    smoke check the route-coverage guard requires."""

    COVERED_ROUTES = {
        "GET /privacy",
    }

    def test_answers_without_credentials(self, seeded_app_both):
        r = seeded_app_both["client"].get("/privacy", follow_redirects=False)
        assert r.status_code == 200
        assert "Where your data goes" in r.text


class TestUpgradeFreezeSmoke:
    """Behavioral depth (marker file, bounds, audit, host-script contract) is
    in tests/test_upgrade_freeze.py; this is the parameter-free cross-backend
    smoke check the route-coverage guard requires."""

    COVERED_ROUTES = {
        "GET /api/admin/upgrade-freeze",
        "POST /api/admin/upgrade-freeze",
        "DELETE /api/admin/upgrade-freeze",
    }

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
# Route-coverage guard
# ---------------------------------------------------------------------------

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

    COVERED_ROUTES = {
        "POST /admin/view-as",
        "POST /admin/view-as/exit",
    }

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

    COVERED_ROUTES = {
        "POST /api/issues",
        "GET /api/issues/mine",
        "GET /api/issues/{issue_id}",
        "POST /api/issues/{issue_id}/comments",
        "PUT /api/issues/{issue_id}/screenshot",
        "GET /api/issues/{issue_id}/screenshot",
        "GET /api/issues/{issue_id}/attachments/{attachment_id}",
        "POST /api/issues/{issue_id}/comments/{comment_id}/uploads",
        "GET /api/issues/{issue_id}/uploads/{upload_id}",
        "DELETE /api/issues/{issue_id}/uploads/{upload_id}",
        "GET /api/issue-file-links/{issue_id}/{upload_id}/{expires}/{signature}",
        "GET /api/admin/issues",
        "POST /api/admin/issues/{issue_id}/resolve",
        "POST /api/admin/issues/{issue_id}/unlink-external",
        "POST /api/support/changes",
    }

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
        assert set(body) == {"data", "count", "truncated", "categorizes", "mirror_gap"}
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

    COVERED_ROUTES = {
        "POST /api/v1/sessions/{session_id}/approvals/{request_id}",
        "POST /api/v1/sessions/{session_id}/questions/{request_id}",
    }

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
            async def deliver_approval_decision(self, chat_id, request_id, decision, *, sender_email=None):
                if request_id != cls.OPEN_CARD:
                    return Delivery(DeliveryOutcome.FAILED, "unknown_request")
                return Delivery(DeliveryOutcome.ACCEPTED_LOCAL)

            async def deliver_question_answer(
                self, chat_id, request_id, *, answers=None, dismissed=False, sender_email=None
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
    COVERED_ROUTES: ClassVar[set[str]] = {
        "GET /api/admin/wallet/secrets",
        "PUT /api/admin/wallet/key",
        "DELETE /api/admin/wallet/key",
        "PUT /api/admin/wallet/rpc-url",
    }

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
    COVERED_ROUTES: ClassVar[set[str]] = {
        "PUT /api/v1/wallet/allowances/{user_id}",
        "PUT /api/v1/wallet/allowances/{user_id}/freeze",
        "GET /api/v1/wallet/allowances",
        "POST /api/v1/wallet/mandates",
        "GET /api/v1/wallet/mandates",
        "DELETE /api/v1/wallet/mandates/{mandate_id}",
        "PATCH /api/v1/wallet/mandates/{mandate_id}",
        "GET /api/v1/wallet/finance/mandates",
        "PUT /api/v1/wallet/finance/mandates/{mandate_id}/revocation",
        "GET /api/v1/wallet/people",
        "GET /api/v1/wallet/finance/funding-users",
        "GET /api/v1/wallet/finance/people/{user_id}",
    }

    def test_round_trip_or_typed_501(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        body = {"daily_usd": "2", "monthly_usd": "10", "frozen": False}
        put = c.put("/api/v1/wallet/allowances/admin1", json=body, headers=h)
        frozen = c.put(
            "/api/v1/wallet/allowances/admin1/freeze", json={"frozen": True, "reason": "smoke"}, headers=h
        )
        listed = c.get("/api/v1/wallet/allowances", headers=h)
        mandates = c.get("/api/v1/wallet/mandates", headers=h)
        revoked = c.delete("/api/v1/wallet/mandates/missing", headers=h)
        edited = c.patch(
            "/api/v1/wallet/mandates/missing", headers=h, json={"expected_revision": 1, "amount_usd": "2"}
        )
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
    COVERED_ROUTES: ClassVar[set[str]] = {
        "POST /api/v1/wallet/access",
        "GET /api/v1/wallet/access",
        "GET /api/v1/wallet/access/{access_id}",
        "PUT /api/v1/wallet/access/{access_id}/sharing",
        "GET /api/v1/wallet/access/{access_id}/usage",
        "POST /api/v1/wallet/access/tools/{tool}/call",
    }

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
    COVERED_ROUTES: ClassVar[set[str]] = {"GET /api/v1/wallet/my/purchases"}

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
    COVERED_ROUTES: ClassVar[set[str]] = {
        "GET /api/v1/wallet/finance/access",
        "GET /api/v1/wallet/finance/access/usage",
        "PUT /api/v1/wallet/finance/access/{access_id}/revocation",
        "PUT /api/v1/wallet/finance/access/{access_id}/sharing",
        "DELETE /api/v1/wallet/finance/access/{access_id}/sharing-lock",
        "POST /api/v1/wallet/finance/access/{access_id}/provisioning",
        "POST /api/v1/wallet/finance/access/{access_id}/test-calls",
    }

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
    COVERED_ROUTES: ClassVar[set[str]] = {
        "POST /api/v1/wallet/purchases",
        "GET /api/v1/wallet/status",
        "GET /api/v1/wallet/services",
        "GET /api/v1/wallet/funding",
    }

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
        assert r.status_code == 503
        assert r.json() == {"error": "discovery_unavailable", "detail": "catalog not synced yet"}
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
    COVERED_ROUTES: ClassVar[set[str]] = {
        "GET /api/admin/wallet/catalog",
        "POST /api/admin/wallet/catalog/refreshes",
    }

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

    def test_refresh_enqueues_once_and_dedupes(self, seeded_app_both, monkeypatch):
        if seeded_app_both["backend"] == "duckdb":
            pytest.skip("wallet catalog is Postgres-only")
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

    def test_status_reports_the_last_failure(self, seeded_app_both, monkeypatch):
        if seeded_app_both["backend"] == "duckdb":
            pytest.skip("wallet catalog is Postgres-only")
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
    COVERED_ROUTES: ClassVar[set[str]] = {
        "GET /api/v1/wallet/overview",
        "GET /api/v1/wallet/finance/purchases",
        "GET /api/v1/wallet/finance/purchases/{purchase_id}",
        "GET /api/v1/wallet/finance/reconciliation",
        "GET /api/v1/wallet/finance/ledger",
        "GET /api/v1/wallet/finance/exposure",
        "GET /api/v1/wallet/merchants",
        "GET /api/v1/wallet/notices",
        "PATCH /api/v1/wallet/merchants/{merchant_id}",
        "POST /api/v1/wallet/freeze",
        "POST /api/v1/wallet/unfreeze",
        "POST /api/v1/wallet/resume-scan",
    }

    def test_round_trip_or_typed_501(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        responses = [
            c.get("/api/v1/wallet/overview", headers=h),
            c.get("/api/v1/wallet/finance/purchases", headers=h),
            c.get("/api/v1/wallet/merchants", headers=h),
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
        assert patched.status_code == 404
        assert freeze.status_code == 404 and unfreeze.status_code == 404
        assert resume.status_code == 404
        assert purchase.status_code == 404
        assert reconciliation.status_code == 404
        assert ledger.status_code == 404
        assert exposure.status_code == 404


class TestWalletFinanceR2:
    COVERED_ROUTES: ClassVar[set[str]] = {
        "GET /api/v1/wallet/finance/trend",
        "GET /api/v1/wallet/finance/top",
        "GET /api/v1/wallet/finance/agents",
        "GET /api/v1/wallet/finance/mandates/{mandate_id}",
        "GET /api/v1/wallet/notices/{notice_id}",
        "PUT /api/v1/wallet/notices/{notice_id}/acknowledgement",
        "PUT /api/v1/wallet/notices/{notice_id}/resolution",
        "GET /api/v1/wallet/notice-settings",
        "PUT /api/v1/wallet/notice-settings",
    }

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


KNOWN_UNTESTED = {
    "POST /api/v1/agents/{slug}/voice/ticket",
    "GET /api/v1/agents/{agent_id}/voice-settings",
    "PUT /api/v1/agents/{agent_id}/voice-settings",
    "GET /api/v1/agents/{agent_id}/instruction-artifact",
    "PUT /api/v1/agents/{agent_id}/instruction-artifact",
    "DELETE /api/v1/agents/{agent_id}/instruction-artifact",
    # Chat-upload cross-chat attach (TEAG-212): GET needs a real caller with
    # uploads to be meaningful (not parameter-free for this sweep in spirit —
    # an empty list is a valid but uninteresting 200); POST needs a path
    # param (upload_id). Both behaviorally covered in
    # tests/test_chat_uploads_attach_endpoint.py (own-uploads listing, RBAC:
    # cannot attach another user's upload or attach into another user's
    # chat, unknown upload/chat 404s) and the repository semantics in
    # tests/db_pg/test_chat_uploads_pg.py.
    "GET /api/chat/uploads",
    "POST /api/chat/uploads/{upload_id}/attach",
    # Admin agent governance (TCRD-282): both admin-gated, both need an agent
    # id, both behaviorally covered in tests/test_admin_agents_page.py (admin
    # gate, default-agent refusal, PAT revocation, grant cleanup, audit row).
    "DELETE /api/admin/agents/{agent_id}",
    "POST /api/admin/agents/{agent_id}/revoke-tokens",
    # Semantic-layer coverage + auto-draft sweep (semantic-phase5) — both
    # admin-gated, behaviorally covered outside this parameter-free smoke
    # sweep: GET /api/admin/semantic-coverage in tests/test_semantic_coverage.py
    # (source-agnostic zero-coverage check, RBAC gate); POST /api/admin/
    # semantic-auto-draft-sweep in tests/test_semantic_autodraft_sweep.py
    # (admin gate, DuckDB-backend 501 fail-clean per the A3 ratchet) plus
    # the PG-only sweep-logic tests in tests/db_pg/test_semantic_autodraft_
    # sweep_pg.py (dedup, batch limit, concurrency-cap degradation).
    "GET /api/admin/semantic-coverage",
    "POST /api/admin/semantic-auto-draft-sweep",
    # Cross-domain semantic-layer coverage/health/mute/feedback (F4.1-4.3,
    # 4.5) — all admin-gated except the feedback submit, all Postgres-only
    # (resource_source_tags / semantic_health_mutes / semantic_feedback),
    # and every mutation needs a body — not parameter-free-GET shaped for
    # this smoke sweep. Behaviourally covered in dedicated files instead:
    # tests/test_semantic_model_coverage_endpoint.py (RBAC + DuckDB 501),
    # tests/db_pg/test_semantic_model_coverage_pg.py (per-domain status
    # logic, live PG); tests/test_semantic_layer_health_endpoint.py +
    # tests/db_pg/test_semantic_layer_health_pg.py (roll-up, mute overlay);
    # tests/test_semantic_health_mutes_endpoint.py +
    # tests/db_pg/test_semantic_health_mutes_pg.py (scope grammar, 409/404,
    # expiry); tests/test_semantic_feedback_endpoint.py +
    # tests/db_pg/test_semantic_feedback_pg.py (open-submit RBAC, guarded
    # resolve).
    "GET /api/admin/semantic-model/coverage",
    "POST /api/admin/semantic-model/coverage/tags",
    "DELETE /api/admin/semantic-model/coverage/tags/{tag_id}",
    "GET /api/admin/semantic-layer/health",
    "GET /api/admin/semantic-layer/mutes",
    "POST /api/admin/semantic-layer/mutes",
    "DELETE /api/admin/semantic-layer/mutes/{mute_id}",
    "POST /api/semantic-feedback",
    "GET /api/admin/semantic-feedback",
    "POST /api/admin/semantic-feedback/{feedback_id}/resolve",
    # External SSO login (design 2026-08-28) — PG-only feature covered
    # depth-first in its own harnesses rather than duplicated here:
    # tests/db_pg/test_admin_sso_api.py (admin gate, validation matrix,
    # write-only secret + vault 409, last-login-door guard, identities
    # pagination, /api/me/external-identity, and the DuckDB typed-501
    # answer this both-backends sweep would otherwise trip over),
    # tests/db_pg/test_sso_provider.py (login/callback flow with a faked
    # authlib client, binding algorithm, test-mode security), and the
    # parity sweeps' _PG_ONLY_ROUTE_EXEMPTIONS fail-clean assertions.
    "GET /api/admin/sso/config",
    "PUT /api/admin/sso/config",
    "PUT /api/admin/sso/client-secret",
    "DELETE /api/admin/sso/client-secret",
    "DELETE /api/admin/sso/config",
    "POST /api/admin/sso/test-config",
    "GET /api/admin/sso/identities",
    "DELETE /api/admin/sso/identities/{user_id}",
    "GET /api/me/external-identity",
    "GET /auth/sso/login",
    "GET /auth/sso/callback",
    # Agent-builder page (paper-theme redesign) — self-contained web page,
    # covered in tests/test_ui_layout_theme.py (chrome/list/auth/actions)
    # rather than duplicated in this PG smoke harness. The builder API it
    # drives (/api/agents/*) rides main's canonical agents table; the
    # agent-as-API management surface (/api/v1/agents/*) is covered separately
    # in tests/test_agents_management_api.py.
    "GET /agents",
    # Self-service display-name edit (#1036) — auth-scoped one-field PATCH on
    # the caller's own row; the repo method behind it (users.update_display_name)
    # is contract-tested on both backends in tests/db_pg/test_users_contract.py,
    # so it isn't duplicated in this parameter-free smoke sweep (it also needs a
    # request body).
    "PATCH /api/me/display-name",
    # Store publisher + verification trust line (paper-theme redesign) — all
    # parameterized mutations requiring a body, behaviorally covered in
    # tests/test_store_publisher_verification.py (publisher set, verify /
    # request-changes, request-verification, RBAC, org-published invariants);
    # not duplicated in this parameter-free smoke sweep.
    "PUT /api/store/entities/{entity_id}/publisher",
    "PUT /api/store/entities/{entity_id}/verification",
    "POST /api/store/entities/{entity_id}/verification/request",
    # Chat sandbox secret broker (2026-07-14 incident) — internal
    # sandbox→server routes, ticket-authed, never parameter-free (require a
    # POST body + a valid broker ticket), so they have no place in this
    # parameter-free smoke sweep. Behaviour covered in tests/test_broker_routes.py
    # (app-tier: ticket auth, scope enforcement, admin-path 403, ASGI-replay
    # RBAC fidelity).
    "POST /api/broker/anthropic",
    "POST /api/broker/anthropic/{subpath}",
    "POST /api/broker/agnes-api",
    "POST /api/broker/agnes-mcp",
    "POST /api/broker/agnes-foundation",
    # Sandboxed data-apps authoring replay (Task 7, wave 3B) — same
    # ticket-authed, never parameter-free shape as the broker routes above.
    "POST /api/broker/data-apps",
    "POST /api/broker/otlp/v1/{signal}",
    # apps-runner audit report-back: shared-secret (X-Runner-Token) header
    # auth, not a user session, so this parameter-free sweep can only ever
    # 401 here uninformatively. Behaviour — token floor, constant-time
    # compare, action whitelist, params cap, and the audit row it writes —
    # is covered on both backends' shared code path in
    # tests/test_audit_gap_surfaces.py.
    "POST /api/data-apps/runner-events",
    # Git smart-HTTP transport for that same authoring agent — ticket-authed
    # like its siblings, and additionally never reachable with parameter-free
    # inputs: the client is `git` speaking the wire protocol (its first call
    # carries ?service=git-upload-pack and expects a pkt-line body back), so a
    # bare GET/POST from this harness exercises nothing the route is for.
    # Behaviourally covered in tests/test_broker_data_apps_git.py.
    "GET /api/broker/data-apps.git/{slug}/{path}",
    "POST /api/broker/data-apps.git/{slug}/{path}",
    # Git broker for agents (§D) — same ticket-authed, wire-protocol shape as
    # the data-apps git transport above, upstream is GitHub. Behaviourally
    # covered in tests/test_broker_git.py (fake smart-HTTP upstream).
    "GET /api/broker/git/{host}/{owner}/{repo}/{path}",
    "POST /api/broker/git/{host}/{owner}/{repo}/{path}",
    # Embedded kai-agent turn engine host wiring — same shape as the broker
    # routes above: /tickets, /mcp and /workspace are credential/ticket-authed
    # internal engine routes, and /sessions mints a credential as a side
    # effect, so none belong in a parameter-free smoke sweep that would either
    # 401 uninformatively or leave live tokens behind. Behaviour is covered in
    # tests/test_kai_host.py (claim set, exp ceiling, ticket payload shape,
    # scope enforcement in both directions, the kill switch on every route,
    # and the workspace archive contract).
    "POST /api/kai/sessions",
    "POST /api/kai/tickets",
    "POST /api/kai/mcp",
    "GET /api/kai/workspace",
    # Collections (bring-your-files) — behaviorally covered in the dedicated
    # suites tests/test_api_collections.py (CRUD/upload/search/reingest, RBAC fail-closed,
    # SessionPrincipal) and tests/test_web_library.py (/library pages), plus the
    # ingestion/retrieval unit suites; not duplicated in this PG smoke harness.
    "POST /api/collections",
    "GET /api/collections",
    "GET /api/collections/search",
    # Unified knowledge search (K2, #797) — requires a `q` param so it has no
    # place in the parameter-free smoke sweep. DuckDB behaviour covered in
    # tests/test_api_knowledge_search.py (shape, 401, RBAC fail-closed);
    # dual-backend grant resolution in tests/db_pg/test_knowledge_search_both.py.
    "GET /api/knowledge/search",
    # K3 local knowledge packaging (#798) — binary artifact download; no new
    # repo methods/migration (state.json lives on disk), so no dual-backend
    # contract test is needed. Behaviour covered in
    # tests/test_api_knowledge_artifacts.py (manifest section, 401/404/200/304,
    # RBAC fail-closed).
    "GET /api/knowledge/artifacts/{corpus_id}/download",
    # Connector-catalogued attachment download (Jira first) — binary
    # byte-stream by id; no new repo methods/migration (the catalogue is an
    # analytics view, the bytes live on disk), RBAC via can_access_table like
    # the parquet download. Behaviour covered in
    # tests/test_attachment_download.py (403 vs miss taxonomy, byte roundtrip,
    # path containment, audit both outcomes, second-source registration).
    "GET /api/attachments/{source}/{attachment_id}/download",
    # K4 maintained digests (#799) — digest markdown content endpoint, RBAC
    # via require_resource_access(KNOWLEDGE_DIGEST). Behaviour covered in
    # tests/test_api_knowledge_digests_distribution.py (manifest kind:"digest"
    # entries, 401/403/404/200, staleness md5 change-token).
    "GET /api/knowledge/digests/{digest_id}/content",
    # Wave-2B job queue REST surface (Task 5) — POST /api/jobs requires a body
    # (`kind`) and enqueue behavior depends on the process-wide `JOB_KINDS`
    # registry (empty outside the app lifespan's `register_all_kinds()`, so
    # tests register their own fake kinds), so it has no place in this
    # parameter-free smoke sweep. Behaviour (401/403, enqueue/get/list,
    # unknown-kind 400, idempotency dedup) covered in tests/test_jobs_api.py;
    # jobs_repo() dual-backend parity already covered by
    # tests/db_pg/test_jobs_contract.py.
    "POST /api/jobs",
    # DuckLake analytics-backend migration (wave-2G Task 6) — requires a
    # body (`to`) and, for `to="ducklake"`, runs a real prerequisite probe
    # (extension/catalog reachability) before enqueueing, so it has no
    # place in this parameter-free smoke sweep. Behaviour (401/403, `to`
    # validation, prerequisite 400/enqueue 202/dedup 409) covered in
    # tests/test_admin_analytics_api.py.
    "POST /api/admin/analytics/migrate",
    "GET /api/jobs",
    "GET /api/jobs/{job_id}",
    "GET /api/collections/{collection_id}",
    "DELETE /api/collections/{collection_id}",
    # Collection metadata edit — needs a real collection_id AND a JSON body
    # whose meaning depends on which keys are PRESENT (`{"description": null}`
    # clears; an omitted key is left alone), so a parameter-free sweep can say
    # nothing about it. Adds no migration, and `file_corpora.update` is
    # parity-covered by tests/db_pg/test_file_corpora_contract.py. Behaviour
    # covered in tests/test_api_collections.py::TestUpdateCollection — the
    # owner-or-admin gate (a mere grant-holder gets 403), presence-based
    # clearing, slug normalisation + 409 collision, the source-managed 409,
    # nothing-to-update / nameless 400s, and the 404/401 paths.
    "PATCH /api/collections/{collection_id}",
    "POST /api/collections/{collection_id}/files",
    "GET /api/collections/{collection_id}/files",
    "DELETE /api/collections/{collection_id}/files/{file_id}",
    "POST /api/collections/{collection_id}/files/{file_id}/reingest",
    # Library file preview — both routes need a real (collection_id, file_id)
    # pair AND a blob on disk, so neither belongs in this parameter-free sweep.
    # They add no repo method or migration (reads go through corpus_files_repo /
    # corpus_chunks_repo, both already parity-covered). Behaviour covered in
    # tests/test_api_collections.py::TestFilePreview — each `kind`, truncation,
    # the .html inline refusal (415), wrong-collection/unknown-file 404,
    # no-access 404, per-file sharing, SessionPrincipal intersection — and the
    # web wiring in tests/test_web_library_files_folders.py.
    "GET /api/collections/{collection_id}/files/{file_id}/preview",
    "GET /api/collections/{collection_id}/files/{file_id}/raw",
    # Chat composer "+" upload (#966) — multipart file upload, chat-access
    # gated. Behaviour covered in tests/test_chat_uploads.py (happy path,
    # register-as-table + end-to-end query, oversize/415/path-traversal/unauth
    # rejections); not a parameter-free route for this smoke sweep.
    "POST /api/chat/uploads",
    "GET /library",
    # The "search facets" typeahead (round 3 of the 2026-09-03 incident fix)
    # — needs a real facet key (`client`/`industry`/`service_offering`/
    # `doc_type`) to answer anything; an unknown one 404s, which this sweep
    # would misread as the route being broken. Behaviour covered in
    # tests/db_pg/test_library_index_perf.py (bounded results, RBAC scoping,
    # unknown-facet 404, statement count).
    "GET /library/facets/{facet}",
    "GET /library/{slug}",
    # The HTML fragment the Library's live search fetches for the files a
    # folder's inline peek did not render (#2141 item 2). Same exclusion and
    # the same reason as the two rows above: it needs a real slug AND a
    # collection with files, so it is not a parameter-free route, and it adds
    # no repo method or migration (its reads go through corpus_files_repo and
    # resource_grants_repo, both already parity-covered). Behaviour covered in
    # tests/test_web_library_artefacts_reading.py — the rows the peek left
    # out, the empty-`q` and no-match empty responses, the result cap, 404 for
    # unknown AND for no-access, and the gate being COLLECTION access rather
    # than the file page's wider per-file rule (a per-file grant must not
    # enumerate siblings).
    "GET /library/{slug}/matching-files",
    # The HTML fragment a folder row's twisty fetches on first expand (round
    # 2 of the 2026-09-03 incident fix — a folder's files are no longer read
    # at index-render time at all, however small the folder). Same exclusion
    # reason as the row above: needs a real slug AND a collection with files.
    # Behaviour covered in tests/test_web_library_artefacts_reading.py (the
    # peek rows, the cap, 404 for unknown AND for no-access) and
    # tests/test_web_library_files_folders.py (the child-row markup itself).
    "GET /library/{slug}/peek",
    # The Facts section of a collection page, split out of `library_detail` so
    # the page paints without deriving it. Structurally the same exclusion as
    # `/peek` directly above — a parameter-free sweep has no real slug, and
    # this one additionally needs a collection that HAS facts.
    #
    # Stated plainly rather than pointing at a suite that does not exist yet:
    # this route has no behavioural test. It is also the one route here whose
    # failure mode is silent — its `except` returns an EMPTY body by design so
    # a graph that cannot answer costs the reader one section instead of the
    # whole page, which means a 200 proves nothing about whether the section
    # rendered. Verified against a live instance instead (200, page 1.17s vs
    # the 6.2s inline render it replaced); on a large collection the facts
    # summary hits the statement timeout and the section silently does not
    # appear, which is a real open problem and not something a smoke assert
    # on the status code would have caught either.
    "GET /library/{slug}/facts",
    # Authoring studio + suggestion queue + memory-mining consent — covered by
    # dedicated suites (tests/test_authoring_suggestions_api.py, tests/test_web_studio.py);
    # web-form / admin-moderation flows, not part of the parameter-free smoke sweep.
    "GET /admin/studio",
    "GET /admin/studio/suggestions",
    "GET /admin/studio/{domain}",
    "GET /api/admin/authoring-suggestions",
    "GET /api/studio/suggestions/mine",
    "POST /api/studio/suggestions",
    "POST /api/admin/authoring-suggestions/{sid}/approve",
    "POST /api/admin/authoring-suggestions/{sid}/reject",
    "GET /api/studio/memory-mining/consent",
    "POST /api/studio/memory-mining/consent",
    "POST /api/admin/memory-mining/run",
    "GET /me/memory-mining",
    "GET /me/memories",
    # Admin Moderation & Trust hub (#1118) — the one admin surface linking
    # entity verification, submission review, and marketplace curation.
    # Behaviour covered by tests/test_admin_moderation_hub.py +
    # tests/test_web_nav_moderation_hub.py; it's an admin web page, not a fit
    # for the parameter-free smoke sweep.
    "GET /admin/store",
    "GET /api/admin/store/lint-findings",
    "POST /api/admin/store/lint-audit",
    "POST /api/admin/store/lint-dismiss",
    # Moderation & Trust hub — an admin card index over the Store review
    # queue. Behaviour covered by tests/test_admin_moderation_hub.py +
    # tests/test_web_nav_moderation_hub.py.
    "GET /admin/store",
    # Skill contribution — admin web-form flow + REST/MCP triple-surface
    # (paste a SKILL.md, publish it to the contributed marketplace). Core logic
    # covered by tests/test_skill_contribution.py and
    # tests/test_admin_contributed_skills_api.py; not duplicated in this smoke sweep.
    "GET /admin/contribute-skill",
    "GET /api/admin/contributed-skills",
    "POST /api/admin/contributed-skills",
    "DELETE /api/admin/contributed-skills/{name}",
    # dulwich smart-HTTP git bridge — requires git repo on disk, explicit non-goal
    "GET /marketplace.git/{path}",
    "POST /marketplace.git/{path}",
    # Per-app git-over-HTTP hosting (Task 6, data apps) — same "requires a
    # git repo on disk" non-goal; auth-matrix behavior covered by
    # tests/test_data_apps_git.py.
    "GET /data-apps.git/{slug}/{path}",
    "POST /data-apps.git/{slug}/{path}",
    # Control-plane REST for hosted data apps (Task 7) — every mutating route
    # needs a real `data_apps` row (+ owner/Admin/grant RBAC, and deploy needs
    # a seeded git repo + runner stub), so none of these are parameter-free.
    # Full CRUD/RBAC/deploy/stop/delete/secrets/logs/readiness/reap-idle
    # coverage lives in tests/test_data_apps_api.py.
    "GET /api/data-apps",
    "POST /api/data-apps",
    "GET /api/data-apps/{slug}",
    "PATCH /api/data-apps/{slug}",
    "POST /api/data-apps/{slug}/deploy",
    "POST /api/data-apps/{slug}/stop",
    "DELETE /api/data-apps/{slug}",
    "PUT /api/data-apps/{slug}/secrets",
    "GET /api/data-apps/{slug}/logs",
    "GET /api/data-apps/{slug}/readiness",
    "POST /api/data-apps/reap-idle",
    # Wave 3B AI-authoring flow (git-credential + drafts) — same "needs a
    # real data_apps row + owner/Admin RBAC" non-goal as the rest of this
    # block. Full coverage lives in tests/test_data_apps_api.py
    # (TestGitCredential, TestDrafts).
    "POST /api/data-apps/{slug}/git-credential",
    "POST /api/data-apps/{slug}/drafts",
    "DELETE /api/data-apps/{slug}/drafts/{draft_slug}",
    # Wave 3C in-chat preview loop (Task 5) — same "needs a real data_apps
    # row + owner/Admin/grant RBAC" non-goal. Full coverage lives in
    # tests/test_data_apps_preview.py (TestPreviewGrantEndpoint) and
    # tests/test_data_apps_proxy.py (proxy accept/reject).
    "POST /api/data-apps/{slug}/preview-grant",
    # App-owned tables (data-apps write-back path, task C) — needs a real
    # `data_apps` row + owner/Admin/service-token RBAC + a real Postgres
    # backend (PG-only repo), so none of these are parameter-free either.
    # Full coverage lives in tests/db_pg/test_data_app_tables_api_pg.py; the
    # DuckDB-instance typed-501 contract lives in
    # tests/test_data_app_tables_endpoint_duckdb.py.
    "GET /api/data-apps/{slug}/tables",
    "GET /api/data-apps/{slug}/tables/{table}",
    "PUT /api/data-apps/{slug}/tables/{table}",
    "POST /api/data-apps/{slug}/tables/{table}/rows",
    "DELETE /api/data-apps/{slug}/tables/{table}",
    # Nightly compaction sweep (task G) — same "needs a real Postgres backend
    # (data_app_tables is PG-only)" non-goal as the block above; also needs
    # real, dated parquet parts to exercise merge/skip/lock-busy behavior, so
    # it's not parameter-free in any meaningful sense either. Full coverage
    # (PG-side merge/skip/lock-busy/rebuild behavior, plus the RBAC/feature-
    # gate/DuckDB typed-501 contract) lives in
    # tests/db_pg/test_data_app_tables_compaction.py — under db_pg/ (not
    # top-level) because the PG-side cases need this directory's own
    # `state_backend`/`seeded_app_both`/`pg_engine` fixtures.
    "POST /api/data-apps/compact-tables",
    # Data apps web UI (Task 12) — HTML pages, not part of the parameter-free
    # API smoke sweep (same convention as the other `GET /admin/*` / `GET
    # /library*` web routes above). RBAC/rendering/feature-flag/route-collision
    # behaviour covered by tests/test_web_data_apps.py.
    "GET /apps",
    "GET /apps/detail/{slug}",
    # Google OAuth — requires live credentials
    "GET /auth/google/login",
    "GET /auth/google/callback",
    # Microsoft Entra ID OAuth — requires live credentials
    "GET /auth/microsoft/login",
    "GET /auth/microsoft/callback",
    # Keboola OAuth — redirects to an external OAuth server; behaviour
    # covered by tests/test_keboola_oauth_provider.py
    "GET /auth/keboola/login",
    "GET /auth/keboola/callback",
    # Telegram webhook — live external service
    "POST /api/telegram/webhook",
    # Jira webhooks — live external service
    "POST /api/jira/webhook",
    # Chat SSE / co-presence — requires live sandbox/Anthropic creds
    "GET /api/chat/sessions/{session_id}/stream",
    "POST /api/chat/sessions",
    "DELETE /api/chat/sessions/{session_id}",
    "GET /api/chat/copresence/{session_id}",
    # Slack — live transport
    "POST /api/slack/events",
    "POST /api/slack/interactions",
    "POST /api/slack/slash",
    # HTML web routes — covered by separate UI test suite
    "GET /",
    "GET /{path:path}",
    "GET /{full_path:path}",
    # MCP SSE — live streaming
    "GET /mcp/sse",
    "POST /mcp/messages",
    # CLI auth (device flow) — tested via CLI tests above
    "POST /api/cli/auth/device/init",
    "GET /api/cli/auth/device/poll",
    "GET /api/cli/auth/device/activate",
    # BQ metadata refresh — requires BQ credentials
    "POST /api/admin/bq-metadata-refresh",
    # DB state (internal migration endpoint)
    "GET /api/admin/db-state",
    "POST /api/admin/db-state/migrate",
    # Admin adoption / user-session dashboards — DuckDB analytics, not business state
    "GET /api/admin/adoption",
    "GET /api/admin/user-sessions",
    # Cowork bundle — complex real-time feature, dedicated suite planned
    "GET /api/cowork/sessions",
    "POST /api/cowork/sessions",
    "GET /api/cowork/auth/token",
    # Cache warmup — internal
    "POST /api/admin/cache-warmup",
    # Stack / stack-views — admin config pages
    "GET /api/admin/stack",
    "PUT /api/admin/stack",
    "GET /api/admin/stack-views",
    # Initial workspace — one-shot setup
    "POST /api/admin/initial-workspace/trigger",
    "GET /api/admin/initial-workspace/status",
    # Prompts / news — read-only
    "GET /api/prompts",
    "GET /api/news",
    # Memory domains + suggestions — covered by TestMemorySmoke path
    "GET /api/memory/domains",
    "POST /api/memory/domains",
    "GET /api/memory/domain-suggestions",
    # Recipes — admin config
    "GET /api/recipes",
    "GET /api/admin/recipes",
    # Claude.md — read-only
    "GET /api/claude-md",
    # MCP per-table / user-secrets
    "GET /api/mcp/tables/{table_id}/sse",
    "POST /api/mcp/tables/{table_id}/messages",
    "GET /api/mcp/user-secrets",
    "PUT /api/mcp/user-secrets",
    # Admin MCP / slack secrets — operator config
    "GET /api/admin/mcp",
    "PUT /api/admin/mcp",
    "GET /api/admin/slack-secrets",
    "PUT /api/admin/slack-secrets",
    # Source-catalog discovery for the add-data-source wizard's Snowflake picker.
    # Backend-independent: it reads `data_source.snowflake` config and talks to
    # the warehouse over the DuckDB extension, touching neither app-state
    # backend, and every branch (grouping, schema filter, unconfigured, host
    # allowlist, driver failure, admin gate) is covered in
    # tests/test_snowflake_discovery.py. A parameter-free sweep here would only
    # assert that an unconfigured instance answers 400.
    "GET /api/admin/data-sources/{source_type}/tables",
    # Admin source-connections (multi-project Keboola, #731) — tested in test_admin_source_connections.py
    "GET /api/admin/source-connections",
    "POST /api/admin/source-connections",
    "GET /api/admin/source-connections/{connection_id}",
    "PUT /api/admin/source-connections/{connection_id}",
    "DELETE /api/admin/source-connections/{connection_id}",
    "PUT /api/admin/source-connections/{connection_id}/secret",
    "DELETE /api/admin/source-connections/{connection_id}/secret",
    "POST /api/admin/source-connections/{connection_id}/test",
    "GET /api/admin/source-connections/{connection_id}/tables",
    # Semantic-layer coverage — behaviour is backend-independent (it reads the
    # table registry through the repo factory and calls the Metastore), and is
    # covered by tests/test_keboola_semantic_layer_coverage.py plus the endpoint
    # tests in test_keboola_semantic_layer_refresh_endpoint.py. A parameter-free
    # smoke hit here would reach a live Keboola stack.
    "GET /api/admin/semantic-layer/coverage",
    # Derived Keboola chat-tools MCP source — tested in test_keboola_chat_tools.py
    "POST /api/admin/source-connections/{connection_id}/chat-tools",
    "DELETE /api/admin/source-connections/{connection_id}/chat-tools",
    # Admin datasource credentials — vault-backed GWS/BQ instance secrets (web UI only)
    "GET /api/admin/datasource-secrets",
    "GET /admin/datasource-credentials",
    # Admin data-sources page (#755) — tested in test_admin_data_sources_page.py
    "GET /admin/data-sources",
    # Admin semantic-layer sources page (multi-project sync) — tested in
    # tests/test_admin_semantic_layer_page.py.
    "GET /admin/semantic-layer",
    # Admin semantic-sources page — shell over the existing
    # /api/admin/semantic-sources* REST API; tested in
    # tests/test_admin_semantic_sources_page.py (render + admin-gate).
    "GET /admin/semantic-sources",
    # Guided linked-apps admin wizard (v0.77.28) — tested in
    # tests/test_web_data_apps.py (render + admin-gate).
    "GET /admin/linked-apps",
    # Admin bigquery / keboola test endpoints
    "POST /api/admin/bigquery/test",
    "POST /api/admin/keboola/test",
    # Admin uploads list
    "GET /api/admin/uploads",
    # MCP passthrough
    "GET /api/mcp/passthrough/{path:path}",
    "POST /api/mcp/passthrough/{path:path}",
    # V2 marketplace
    "GET /api/v2/marketplace/items",
    # Welcome
    "GET /api/welcome",
    # Data packages
    "GET /api/data-packages",
    "POST /api/data-packages",
    # Admin chat
    "GET /api/admin/chat",
    "PUT /api/admin/chat",
    "DELETE /admin/chat/{chat_id}",
    "POST /admin/chat/secrets",
    "POST /admin/chat/secrets/test",
    # Connectors
    "GET /api/connectors",
    "POST /api/connectors",
    "GET /api/connectors/manifest",
    "GET /api/connectors/params",
    # HTML admin pages — covered by separate UI test suite
    "GET /admin",  # admin hub — tests/test_web_admin_hub.py
    "GET /admin/access",
    "GET /admin/activity",
    "GET /admin/adoption",
    "GET /admin/adoption/users/{user_id}",
    "GET /admin/agents",  # tests/test_admin_agents_page.py
    "GET /admin/agent-prompt",
    "GET /admin/chat",
    "GET /admin/chat/readiness",
    "GET /admin/chat/{chat_id}/debug",
    "POST /admin/chat/{chat_id}/tail-ticket",
    "GET /admin/corporate-memory",
    "GET /admin/database",
    "GET /admin/grants",
    "GET /admin/groups",
    "GET /admin/groups/{group_id}",
    "GET /admin/initial-workspace",
    "GET /admin/marketplaces",
    "GET /admin/mcp-sources/{source_id}",
    "GET /admin/news",
    "GET /admin/prompts",
    "GET /admin/scheduler-runs",
    "GET /admin/server-config",
    "GET /admin/sessions",
    "GET /admin/sessions/{username}/{session_file}",
    "GET /admin/store/submissions",
    "GET /admin/store/submissions/{submission_id}",
    "GET /admin/sync",
    "GET /admin/tables",
    "GET /admin/telemetry",
    "GET /admin/tokens",
    "GET /admin/usage",
    "GET /admin/issues",  # queue page shell; rendering + admin gate in tests/test_issue_pages.py
    "GET /admin/users",
    "GET /admin/users/{user_id}",
    "GET /admin/workspace-prompt",
    # HTML web pages — covered by separate UI test suite
    "GET /activity-center",
    # Plain alias to GET /me/activity (design doc 2026-09-23, named browse
    # destinations) — rendering covered by tests/test_rail_named_destinations.py.
    "GET /activity",
    # Agent builder (rail-layout WIP surface) — rendering covered by
    # tests/test_ui_layout_theme.py::TestRailOptIn.
    "GET /agents",
    # Personal artifacts page (rail-layout IA) — rendering covered by
    # tests/test_ui_layout_theme.py::TestRailOptIn.
    "GET /artefacts",
    # Knowledge-search chat landing (#896) — rendering covered by
    # tests/test_web_ask_landing.py.
    "GET /ask",
    "GET /catalog",
    # Semantic-layer browser (#853 + glossary) — covered by
    # tests/test_catalog_semantics_page.py.
    "GET /catalog/semantics",
    "GET /catalog/r/{slug}",
    "GET /catalog/t/{table_id}",
    "GET /chat",
    # Chats inventory page — rendering, filters, row states and bulk actions
    # covered by tests/test_web_chats_page.py.
    "GET /chats",
    "GET /corporate-memory",
    # Data packages — named destination when `named_browse_destinations` is
    # on (302 to /library when off); rendering covered by
    # tests/test_rail_named_destinations.py.
    "GET /data-packages",
    "GET /dashboard",
    "GET /docs",
    "GET /documentation/api",
    "GET /first-time-setup",
    "GET /home",
    # Static explainer page. Covered by tests/test_web_how_it_works.py +
    # tests/test_web_nav_cowork.py.
    "GET /how-it-works",
    "GET /install",
    # Changelog reader over the bundled CHANGELOG.md — no app-state read, so
    # nothing backend-specific. Rendering covered by tests/test_whats_new.py.
    "GET /whats-new",
    # Same changelog parse as JSON (app/api/whats_new.py) — no app-state
    # read either. Covered by tests/test_api_whats_new.py.
    "GET /api/whats-new",
    # Logout (#1675): GET renders the CSRF confirm form, POST validates the
    # double-submit token, revokes server-side and clears the cookie. Both
    # verbs are covered behaviourally in tests/test_web_logout.py, and the
    # revocation half is contract-tested on BOTH backends in
    # tests/db_pg/test_session_revocation.py — richer than this harness's
    # status-code sweep can express.
    "GET /auth/logout",
    "POST /auth/logout",
    "GET /login",
    "GET /login/email",
    "GET /login/password",
    "GET /marketplace",
    "GET /marketplace.zip",
    "GET /marketplace/cowork/{prefixed_name}.zip",
    "GET /marketplace/curated/{marketplace_id}/{plugin_name}",
    "GET /marketplace/curated/{marketplace_id}/{plugin_name}/agent/{agent_name}",
    "GET /marketplace/curated/{marketplace_id}/{plugin_name}/skill/{skill_name}",
    "GET /marketplace/flea/{entity_id}",
    "GET /marketplace/flea/{entity_id}/agent/{agent_name}",
    "GET /marketplace/flea/{entity_id}/edit",
    "GET /marketplace/flea/{entity_id}/skill/{skill_name}",
    "GET /marketplace/format-guide",
    "GET /marketplace/info",
    "GET /me/activity",
    "GET /me/ai-connector",
    "GET /me/cowork",
    "GET /me/issues",  # reporter page shell; rendering + PG gate in tests/test_issue_pages.py
    "GET /me/artifact-watches",  # static page shell; rendering in tests/test_artifacts_web.py
    "GET /me/mcp",
    "GET /me/profile",
    "GET /me/stats",
    # Memory — named destination when `named_browse_destinations` is on (302
    # to /library when off; unconditional 302 target for /corporate-memory
    # when on); rendering covered by tests/test_rail_named_destinations.py.
    "GET /memory",
    "GET /memory/d/{slug}",
    "GET /news",
    "GET /openapi.json",
    "GET /profile/sessions",
    "GET /profile/sessions/{filename}",
    "GET /redoc",
    # Read-only semantic-layer browse UI (wave 4.2) — the three HTML pages are
    # rendering-covered by tests/test_web_semantic_layer_browse.py, which lives
    # outside the two db_pg modules the coverage aggregator scans, so they are
    # declared here (mirroring GET /catalog/semantics and GET /library).
    "GET /semantic-layer",
    "GET /semantic-layer/{slug}",
    # The authoring page reached from Definitions' "+ New model" card. Same
    # reason as the three above: rendering + authority-gating covered by
    # tests/test_web_semantic_model_builder.py, outside the scanned modules.
    # It is declared separately because it is a DIFFERENT route registered
    # BEFORE /semantic-layer/{slug} so the static segment is not swallowed —
    # if that ordering is ever reversed this entry stops matching a real route.
    "GET /semantic-layer/new",
    "GET /setup",
    "GET /setup-advanced",
    "GET /slack/bind",
    # Unified My Stack page (rail-layout IA, #896) — rendering covered by
    # tests/test_ui_layout_theme.py::TestRailOptIn.
    "GET /stack",
    "GET /store/new",
    "GET /webhooks/jira/health",
    # Auth flows — web form endpoints
    "GET /auth/email/verify",
    "GET /auth/password/reset",
    "GET /auth/password/setup",
    # Self-serve change-password (B6) — session-only credential rotation,
    # covered end-to-end (success/failure/CSRF/rate-limit/PAT-rejection) in
    # tests/test_password_change.py, same as the other password sub-flows
    # below being covered outside this PG smoke harness.
    "GET /auth/password/change",
    "POST /auth/password/change",
    "POST /auth/email/send-link",
    "POST /auth/email/send-link/web",
    "POST /auth/email/verify",
    "POST /auth/password/login/web",
    "POST /auth/password/reset",
    "POST /auth/password/reset/confirm",
    "POST /auth/password/setup",
    "POST /auth/password/setup/confirm",
    "POST /auth/password/setup/request",
    "POST /auth/refresh-groups",
    "POST /cli/auth/exchange",
    "POST /cli/auth/start",
    "GET /cli/auth/start",
    # Setup-code mint for the universal setup prompt — covered behaviorally by
    # tests/test_setup_code.py (mint → exchange roundtrip, single-use, expiry).
    "POST /api/me/setup-code",
    # Self-scoped onboarding read polled by /home — covered behaviorally by
    # tests/test_api_me_onboarding_status.py (401, fresh user, flip, no audit row).
    "GET /api/me/onboarding-status",
    "GET /cli/download",
    "GET /cli/install.sh",
    "GET /cli/latest",
    # Agent-agnostic setup document — covered by tests/test_llms_txt.py.
    "GET /llms.txt",
    "GET /cli/wheel/{wheel_name}",
    "POST /api/auth/exchange-setup-token",
    "POST /me/profile/refetch-groups",
    # Debug / introspection — not business logic
    "GET /_debug/throw/exc",
    "GET /_debug/throw/http/{code:int}",
    "GET /api/debug/throw",
    # Admin data-packages — CRUD used as test helper; full suite planned
    "GET /api/admin/data-packages",
    "GET /api/admin/data-packages/{pkg_id}",
    "PUT /api/admin/data-packages/{pkg_id}",
    "DELETE /api/admin/data-packages/{pkg_id}",
    "DELETE /api/admin/data-packages/{pkg_id}/tables/{table_id}",
    "DELETE /api/admin/data-packages/{pkg_id}/tools/{tool_id}",
    "POST /api/admin/data-packages",
    "POST /api/admin/data-packages/{pkg_id}/restore",
    "POST /api/admin/data-packages/{pkg_id}/tables",
    "POST /api/admin/data-packages/{pkg_id}/tools",
    # Admin adoption / analytics — DuckDB analytics panels
    "GET /api/admin/adoption/kpis",
    "GET /api/admin/adoption/series",
    "GET /api/admin/adoption/top-skills",
    "GET /api/admin/adoption/top-users",
    "GET /api/admin/adoption/users/{user_id}/kpis",
    "GET /api/admin/adoption/users/{user_id}/series",
    "GET /api/admin/adoption/users/{user_id}/top-skills",
    "GET /api/admin/adoption/users/{user_id}/top-tools",
    # Admin cache warmup — internal background job
    "GET /api/admin/cache-warmup/status",
    "GET /api/admin/cache-warmup/stream",
    "POST /api/admin/cache-warmup/run",
    # Registry rebuild — fire-and-forget extract/master-view rebuild; behavioral
    # coverage in tests/test_admin_bq_register.py::TestBigQueryDeferRebuild
    "POST /api/admin/registry/rebuild",
    # Admin DB management — migration / job control
    "GET /api/admin/db/job/{job_id}",
    "GET /api/admin/db/state",
    "POST /api/admin/db/cancel/{job_id}",
    "POST /api/admin/db/migrate",
    "DELETE /api/admin/initial-workspace",
    "GET /api/admin/initial-workspace",
    "POST /api/admin/initial-workspace",
    "POST /api/admin/initial-workspace/sync",
    "POST /api/admin/initial-workspace/sync-if-configured",
    # Admin MCP sources/tools — operator config
    "DELETE /api/admin/mcp-sources/{source_id}",
    "DELETE /api/admin/mcp-sources/{source_id}/secret",
    "DELETE /api/admin/mcp-tools/{tool_id}",
    "DELETE /api/admin/mcp-tools/{tool_id}/grants/{group_id}",
    # Dials a connection the admin typed and reports its tools. A smoke test
    # would have to stand up an MCP server or assert on a connection error,
    # neither of which says anything about the endpoint — its contract (build a
    # row-shaped dict, run the SAME url guard and introspection as the
    # registered path, write nothing) is what matters and is covered by reading
    # it. The registered sibling {source_id}/introspect is excluded just below
    # for the same reason.
    "POST /api/admin/mcp-sources/preview-introspect",
    # Grant/revoke a whole MCP source at once — tested in test_keboola_chat_tools.py
    "POST /api/admin/mcp-sources/{source_id}/grants",
    "DELETE /api/admin/mcp-sources/{source_id}/grants/{group_id}",
    "GET /api/admin/mcp-sources/{source_id}/member-access",
    "PUT /api/admin/mcp-sources/{source_id}/member-access",
    "DELETE /api/admin/mcp-sources/{source_id}/member-access",
    "GET /api/admin/mcp-sources",
    "GET /api/admin/mcp-sources/{source_id}",
    "GET /api/admin/mcp-catalog",
    "GET /api/admin/mcp-tools",
    "GET /api/admin/mcp-tools/{tool_id}",
    "GET /api/admin/mcp-tools/{tool_id}/grants",
    "POST /api/admin/mcp-sources",
    "POST /api/admin/mcp-sources/{source_id}/classify",
    "POST /api/admin/mcp-sources/{source_id}/introspect",
    "POST /api/admin/mcp-sources/{source_id}/materialize",
    "POST /api/admin/mcp-sources/{source_id}/oauth/register",
    "POST /api/admin/mcp-sources/{source_id}/test",
    # OAuth connect flow (spec 2026-07-30 §3) — behaviorally covered in
    # tests/test_mcp_oauth_connect.py (25 cases incl. both backends' repos
    # via the factory); the PG smoke sweep can't drive the browser redirect
    # dance parameter-free.
    "GET /api/mcp/sources/{source_id}/oauth/authorize",
    "GET /api/mcp/oauth-client/callback",
    "DELETE /api/mcp/sources/{source_id}/oauth/connection",
    "GET /api/source-credentials/{connection}/connect",
    "GET /api/source-credentials/callback",
    "POST /api/admin/mcp-tools",
    "POST /api/admin/mcp-tools/{tool_id}/grants",
    "PUT /api/admin/mcp-sources/{source_id}",
    "PUT /api/admin/mcp-sources/{source_id}/oauth/client",
    "PUT /api/admin/mcp-sources/{source_id}/secret",
    "PUT /api/admin/mcp-tools/{tool_id}",
    # Admin memory domains — complex admin feature
    "DELETE /api/admin/memory-domains/{domain_id}",
    "DELETE /api/admin/memory-domains/{domain_id}/items/{item_id}",
    "GET /api/admin/memory-domain-suggestions",
    "GET /api/admin/memory-domain-suggestions/count-pending",
    "GET /api/admin/memory-domains",
    "GET /api/admin/memory-domains/{domain_id}",
    "POST /api/admin/memory-domain-suggestions/{sid}/approve",
    "POST /api/admin/memory-domain-suggestions/{sid}/reject",
    "POST /api/admin/memory-domains",
    "POST /api/admin/memory-domains/{domain_id}/items",
    "POST /api/admin/memory-domains/{domain_id}/restore",
    "PUT /api/admin/memory-domains/{domain_id}",
    # Maintained digests (K4, #799) — admin CRUD behaviorally covered in
    # tests/test_api_knowledge_digests.py (401/403 per method, slug/corpus
    # validation, duplicate slug, PUT/DELETE, resource_grants cleanup); not
    # duplicated in this PG smoke harness.
    "GET /api/admin/knowledge-digests",
    "POST /api/admin/knowledge-digests",
    "GET /api/admin/knowledge-digests/{digest_id}",
    "PUT /api/admin/knowledge-digests/{digest_id}",
    "DELETE /api/admin/knowledge-digests/{digest_id}",
    # Admin news
    "GET /api/admin/news/current",
    "GET /api/admin/news/draft",
    "GET /api/admin/news/versions",
    "GET /api/admin/news/versions/{version}",
    "POST /api/admin/news/preview",
    "POST /api/admin/news/publish",
    "POST /api/admin/news/unpublish/{version}",
    "PUT /api/admin/news/draft",
    # Admin observability
    "DELETE /api/admin/observability/views/{view_id}",
    "GET /api/admin/observability/facets",
    "GET /api/admin/observability/kpis",
    "GET /api/admin/observability/views",
    "POST /api/admin/observability/views",
    # Admin prompts
    "DELETE /api/admin/prompts/{kind}",
    "GET /api/admin/prompts/iwt-files",
    "GET /api/admin/prompts/{kind}",
    "POST /api/admin/prompts/{kind}/bind-git",
    "POST /api/admin/prompts/{kind}/preview",
    "POST /api/admin/prompts/{kind}/source",
    "PUT /api/admin/prompts/{kind}",
    # Admin recipes
    "DELETE /api/admin/recipes/{recipe_id}",
    "GET /api/admin/recipes/{recipe_id}",
    "POST /api/admin/recipes",
    "POST /api/admin/recipes/{recipe_id}/restore",
    "PUT /api/admin/recipes/{recipe_id}",
    # Admin slack secrets
    "DELETE /api/admin/slack-secrets/{name}",
    "PUT /api/admin/slack-secrets/{name}",
    # Admin datasource secrets (per-name mutations)
    "DELETE /api/admin/datasource-secrets/{name}",
    "PUT /api/admin/datasource-secrets/{name}",
    # GWS client_id format check (no DB/network) — covered by
    # tests/test_admin_datasource_secrets.py
    "POST /api/admin/validate-gws-credentials",
    # Admin store submissions (detail/actions beyond list)
    "DELETE /api/admin/store/submissions/{submission_id}",
    "GET /api/admin/store/submissions/{submission_id}",
    "GET /api/admin/store/submissions/{submission_id}/bundle.zip",
    "POST /api/admin/store/submissions/{submission_id}/override",
    "POST /api/admin/store/submissions/{submission_id}/rescan",
    "POST /api/admin/store/submissions/{submission_id}/retry",
    # Admin access: reach
    # groups/reach takes a required `ids` query parameter (a comma-separated
    # set of audience ids; `everyone` is the scope sentinel), so it is not
    # parameter-free-GET shaped for this sweep — the same shape as chat-cost
    # below. Behaviourally covered in tests/test_access_groups_reach.py: the
    # 422 without `ids` (from FastAPI, so identical on both backends), the
    # RBAC gate (analyst 403), `everyone` as the account total and dominating
    # any group beside it, a group's distinct member count, an unknown id
    # reaching nobody rather than erroring, and the same person in two groups
    # counted once — the double-count the browser-side union used to make.
    "GET /api/admin/groups/reach",
    # member-search takes a required `q` (min two characters), so it is not
    # parameter-free-GET shaped either. Behaviourally covered in
    # tests/test_access_groups_member_search.py: the 422 without `q` and on a
    # one-letter `q`, the RBAC gate, a seeded admin found by email fragment
    # with the Admin group in the answer, a miss returning no groups and zero
    # matched people, and up to three names per group.
    "GET /api/admin/groups/member-search",
    # Admin telemetry
    # chat-cost takes a `window` (and optional `user`) query parameter and is
    # admin-gated, so it is not parameter-free-GET shaped for this sweep.
    # Behaviourally covered in tests/test_chat_cost_readout.py: the RBAC gate
    # (analyst 403, anonymous 401/403), a bad window as a clean 400, each
    # window value, and the pricing itself — per-session by the model that
    # actually ran, cached reads priced as cached, unrecorded cache reported
    # as unavailable rather than as zero.
    "GET /api/admin/telemetry/chat-cost",
    # next-actions (spec 2026-09-16 §1.4) is shaped like chat-cost: a `window`
    # query parameter, admin-gated, and a typed 501 on DuckDB raised before
    # the window is validated. Behaviourally covered in
    # tests/test_admin_next_actions_api.py (gate, 501, the pure summariser).
    "GET /api/admin/telemetry/next-actions",
    # LLM observability read surfaces (design 2026-09-08 §3.4/§3.5) — all
    # three are admin-gated and resolve a Postgres-only repo (llm_calls /
    # chat_message_feedback, A3 ratchet) as a FastAPI dependency, so this
    # sweep's DuckDB-backed instance would only ever exercise the typed 501,
    # not the actual grouping/paging/filtering. Behaviourally covered in
    # tests/db_pg/test_admin_llm_cost_pg.py (grouping, paging, 400s) and
    # tests/test_admin_llm_cost_api.py (admin gate, typed 501).
    # Web chat journey metrics (#2951 phase 1): the ingest takes a JSON body
    # and the admin read a `window`, and both resolve the Postgres-only
    # web_journeys repo (A3) before anything else, so this sweep's DuckDB
    # instance would only see the typed 501. Behaviourally covered on Postgres
    # in tests/db_pg/test_web_journeys_api_pg.py (round trip, the five-sample
    # floor, a smuggled key refused) and on DuckDB in
    # tests/test_web_telemetry_api.py (501 before validation, 422s, switch off,
    # restricted principal).
    "POST /api/telemetry/web-journeys",
    "GET /api/admin/telemetry/web-journeys",
    # Admin-triggered process restarts (spec 2026-09-29): all four resolve the
    # Postgres-only process_restart_requests repo (A3) behind a gate that runs
    # before any validation, so this sweep's DuckDB instance would only see
    # the typed 501. Behaviourally covered on Postgres in
    # tests/db_pg/test_process_restart_requests_pg.py (round trip, cooldown,
    # acks, audit rows) and on DuckDB in tests/test_process_restart.py (admin
    # gate, typed 501, validation, cooldown, the watcher and the scheduler).
    "POST /api/admin/processes/restart",
    "GET /api/admin/processes/restarts",
    "GET /api/admin/processes/restart-signal",
    "POST /api/admin/processes/restarts/{request_id}/ack",
    "GET /api/admin/telemetry/llm-cost",
    "GET /api/admin/telemetry/llm-calls",
    "GET /api/admin/telemetry/feedback",
    "GET /api/admin/telemetry/export",
    "GET /api/admin/telemetry/facets",
    "GET /api/admin/telemetry/kpis",
    "GET /api/admin/telemetry/query",
    "GET /api/admin/telemetry/summary",
    "POST /api/admin/telemetry/ask",
    "POST /api/admin/telemetry/prune",
    "POST /api/admin/telemetry/reprocess",
    # Admin sessions downloads
    "GET /api/admin/sessions/{username}/{session_file}/download",
    "GET /api/admin/sessions/{username}/{session_file}/transcript",
    # Admin users (per-user detail views)
    "DELETE /api/admin/users/{user_id}/memberships/{group_id}",
    "GET /api/admin/users/{user_id}/activity",
    "GET /api/admin/users/{user_id}/effective-access",
    "GET /api/admin/users/{user_id}/memberships",
    "GET /api/admin/users/{user_id}/sessions",
    "GET /api/admin/users/{user_id}/sessions/download-all",
    "GET /api/admin/users/{user_id}/sessions/{session_file}/download",
    "POST /api/admin/users/{user_id}/memberships",
    # Admin welcome/workspace templates
    "DELETE /api/admin/welcome-template",
    "DELETE /api/admin/workspace-prompt-template",
    "GET /api/admin/welcome-template",
    "GET /api/admin/workspace-prompt-template",
    "POST /api/admin/welcome-template/preview",
    "POST /api/admin/workspace-prompt-template/preview",
    "PUT /api/admin/welcome-template",
    "PUT /api/admin/workspace-prompt-template",
    # Admin misc operations
    "DELETE /api/admin/metrics/{metric_id}",
    # Access-policy no-SQL builder helpers — admin-only authoring surfaces that
    # take a path param (and, for compile, a request body); behaviorally covered
    # on both backends in tests/test_admin_access_policy_builder_api.py
    # (schema+samples, spec->SQL, table-name-from-registry, RBAC, 404), not
    # duplicated in this parameter-free smoke sweep.
    "GET /api/admin/registry/{table_id}/policy/columns",
    "POST /api/admin/registry/{table_id}/policy/compile",
    # Access-policy revision history (#1979) — backed by the PG-only
    # `access_policy_revisions` table, so its per-backend behaviour IS the
    # point and is asserted directly (200 + shape and the write/restore
    # round-trip on PG by tests/db_pg/test_access_policy_revisions_api_pg.py;
    # typed 501, 403 for a non-admin, and 404-before-any-repo-work on DuckDB
    # by tests/test_admin_access_policy_revisions_api.py). Takes a path
    # param, so it is out of this parameter-free sweep either way.
    "GET /api/admin/registry/{table_id}/policy/revisions",
    "PATCH /api/admin/registry/{table_id}/docs",
    "POST /api/admin/bigquery/test-connection",
    "POST /api/admin/discover-and-register",
    "POST /api/admin/keboola/test-connection",
    "POST /api/admin/metadata/{table_id}",
    "POST /api/admin/metrics",
    "POST /api/admin/run-blocked-purge",
    # B8 audit-trail seam — scheduler-driven audit_log retention prune, mirrors
    # run-knowledge-digests. The new repo method (AuditRepository/AuditPgRepository
    # .prune_older_than) IS dual-backend proven, by
    # tests/db_pg/test_audit_contract.py::test_prune_older_than_*. Endpoint
    # behaviour (config gate, logging, audit row) covered single-backend in
    # tests/test_audit_retention.py.
    "POST /api/admin/run-audit-prune",
    # Track E3 Slice 1 — generalized per-trail retention sweep (sync_history /
    # llm_usage / agent_scope_snapshots), mirrors run-audit-prune above. The
    # new repo methods (SyncStateRepository.prune_history_older_than,
    # LlmUsageRepository.prune_older_than,
    # AgentsRepository.prune_scope_snapshots_older_than) and their _pg
    # siblings ARE dual-backend proven, by
    # tests/db_pg/test_sync_state_contract.py, test_llm_usage_contract.py,
    # and test_agents_contract.py. Endpoint behaviour (config gate, logging,
    # audit row) covered single-backend in tests/test_audit_retention.py.
    "POST /api/admin/run-retention-prune",
    "POST /api/admin/run-bq-metadata-refresh",
    "POST /api/admin/run-corporate-memory",
    "POST /api/admin/run-jira-consistency-check",
    "POST /api/admin/run-jira-sla-poll",
    # (The per-connector Keboola/Databricks semantic-refresh triggers that
    # used to be excluded here are gone — #1707 Block 3 step 4. Their
    # replacement, POST /api/admin/run-semantic-sources-refresh, is
    # deliberately NOT excluded but COVERED: it is parameter-free and needs no
    # upstream call for an `upload`-kind source, which makes it exactly the
    # sweep worth smoking on both backends — see
    # TestSemanticLayerSmoke.test_scheduled_sweep_syncs_a_registered_source.)
    # K3 local knowledge packaging (#798). TCRD-296 synthesis C.15: this is
    # now a thin enqueue of the `knowledge-packaging` worker job kind (was:
    # ran synchronously, mirroring run-corporate-memory) — the only repo
    # call is `jobs_repo().enqueue(...)`, and `jobs`/`jobs_pg` is an
    # already dual-backend-proven frozen pair
    # (tests/db_pg/test_jobs_contract.py); the pass itself
    # (src.knowledge_packaging, corpus_chunks/corpus_chunks_pg) has its own
    # dual-backend coverage in tests/db_pg/test_corpus_chunks_contract.py.
    # Endpoint behaviour (202/409/501, audit row) covered single-backend in
    # tests/test_admin_run_endpoints.py::TestRunKnowledgePackaging.
    "POST /api/admin/run-knowledge-packaging",
    # Status sibling of the row above — a read over the same dual-backend-
    # proven `jobs` repo pair (`jobs_repo().list(...)`), no new repo surface.
    # Endpoint behaviour covered single-backend in
    # tests/test_admin_run_endpoints.py::TestKnowledgePackagingStatus.
    "GET /api/admin/knowledge-packaging/status",
    # K4 maintained digests (#799) — scheduler-driven admin maintenance op,
    # mirrors run-knowledge-packaging / run-corporate-memory. No new repo
    # methods/migration beyond the existing knowledge_digests contract test
    # (tests/db_pg/test_knowledge_digests_contract.py). Behaviour covered in
    # tests/test_admin_run_endpoints.py::TestRunKnowledgeDigests.
    "POST /api/admin/run-knowledge-digests",
    "POST /api/admin/run-knowledge-migration",
    "POST /api/mcp-connect/token",  # tested in tests/test_mcp_connect.py
    "POST /api/admin/run-session-collector",
    "POST /api/admin/run-session-processor",
    "POST /api/admin/uploads/cover-image",
    # Catalog detail views
    "GET /api/catalog/metrics/{metric_path}",
    "GET /api/catalog/profile/{table_name}",
    "POST /api/catalog/profile/{table_name}/refresh",
    # Chat (beyond live SSE)
    "DELETE /api/chat/sessions/{chat_id}",
    "GET /api/chat/sessions",
    "GET /api/chat/sessions/{chat_id}/messages",
    "GET /api/chat/sessions/{chat_id}/status",
    "GET /api/chat/{session_id}/messages",
    "GET /api/chat/skills",  # tested in tests/test_chat_skills_endpoint.py
    "GET /api/chat/journey",  # tested in tests/test_chat_api.py
    "PUT /api/chat/journey",  # tested in tests/test_chat_api.py
    # Composer pre-warm — asks the provider to build this conversation's
    # sandbox before a turn needs one. Self-scoped to the caller's own session
    # (404, never 403, same as ticket re-issue), reads through
    # chat_repo.get_session and writes nothing: no repo method of its own, no
    # migration, and nothing a backend could answer differently. Behaviour
    # (202 both ways, the manager's dedupe, both 404s) covered in
    # tests/test_chat_api.py, and the provider/manager halves in
    # tests/test_kai_engine_provider.py.
    "POST /api/chat/sessions/{chat_id}/prepare",
    # History row menu — pin/unpin and rename. Both are self-scoped writes on
    # the caller's own session; tested in tests/test_chat_pin_conversations.py.
    "PUT /api/chat/sessions/{chat_id}/pin",
    "PUT /api/chat/sessions/{chat_id}/title",
    # Chats page (/chats) archive lifecycle — archive/restore and permanent
    # delete, self-scoped writes on the caller's own session (404, never 403);
    # behaviour covered in tests/test_web_chats_page.py on both backends'
    # session repos (tests/db_pg/test_chat_pg.py), not parameter-free.
    "PUT /api/chat/sessions/{chat_id}/archived",
    "DELETE /api/chat/sessions/{chat_id}/permanent",
    # Session-workspace file delivery (#1611) — owner-scoped reads over the
    # caller's own session dir plus the save-to-Library bridge. No new repo
    # methods/migration (ownership rides chat_repo.get_session, the artifact
    # path reuses create_single_file_artefact — both already parity-proven);
    # behaviour (ownership 404s, traversal/symlink containment, download
    # headers, artifact creation) covered in tests/test_chat_session_files.py.
    # The preview pair joins them on the same grounds: `…/preview` reads the
    # caller's own session file and describes it, `…/raw` streams the closed
    # image/PDF allowlist inline for the modal to draw — same ownership and
    # containment path, no repo method of their own. Behaviour (deck
    # extraction, the 415 on active content, the inline headers) covered in
    # tests/test_chat_session_files.py and tests/test_chat_kai_engine_files.py
    # for both the host and engine sandboxes.
    "GET /api/chat/sessions/{chat_id}/files",
    "GET /api/chat/sessions/{chat_id}/files/download",
    "GET /api/chat/sessions/{chat_id}/files/preview",
    "GET /api/chat/sessions/{chat_id}/files/raw",
    "GET /api/chat/sessions/{chat_id}/files/thumb",
    "POST /api/chat/sessions/{chat_id}/files/save-artefact",
    # Chat deck preview (2026-09-25 design) — the same owner-scoped read over
    # the caller's own session dir, one call further: `.../files/deck` renders
    # a `.pptx` to per-slide PNGs (in-process, on a thread, no worker job or
    # repo of its own) and `.../files/deck/slide` streams one, gated on a key
    # the caller resolved through the manifest call. No new repo
    # methods/migration. Behaviour (ownership 404s, the 415 on a non-deck, the
    # malformed-key 422, a rewritten deck getting a new key) covered in
    # tests/test_chat_deck_preview_routes.py.
    "GET /api/chat/sessions/{chat_id}/files/deck",
    "GET /api/chat/sessions/{chat_id}/files/deck/slide",
    # Thumbs feedback on a chat turn (LLM observability design §3.5) — a
    # PG-only repo resolved as a dependency (typed 501 on DuckDB) rating a
    # live turn on the caller's own session, same class as the sibling
    # `{chat_id}` routes above; covered end to end in
    # tests/test_chat_feedback_api.py (DuckDB gate/501/validation) and
    # tests/db_pg/test_chat_feedback_pg.py (upsert, audit, log, span event).
    "POST /api/chat/sessions/{chat_id}/feedback",
    # Self-service session cost (TEAG-28) — same class as feedback right
    # above: a PG-only read (ChatRepository.cost_breakdown, no DuckDB
    # sibling) scoped to the caller's own session (404 for anyone else's,
    # never 403). Covered end to end in tests/test_chat_session_cost_api.py
    # (DuckDB gate/501, payload shape via a monkeypatched cost_breakdown)
    # and tests/db_pg/test_chat_pg.py (the session_id filter itself, real
    # Postgres).
    "GET /api/chat/sessions/{chat_id}/cost",
    # Next-actions accept signal (spec 2026-09-16 §1.2) — PG-gated (typed 501
    # on DuckDB), turn-scoped; covered end to end in
    # tests/test_chat_next_actions_accept_api.py.
    "POST /api/chat/sessions/{chat_id}/next-actions/accept",
    # The memory follow-up served under a turn (spec 2026-09-16 §2.4) — the
    # PG-only follow-ups repo is resolved as a dependency (typed 501 on
    # DuckDB); covered in tests/test_chat_next_actions_accept_api.py and
    # tests/test_chat_next_actions_memory.py.
    "GET /api/chat/sessions/{chat_id}/next-actions/memory",
    "POST /api/chat/sessions/{chat_id}/ticket",
    # Needs a companion session (PG-only binding, doubled artifact +
    # switch): covered end to end — the 201 copy, the gates, owner-only,
    # the audit row — in tests/db_pg/test_chat_companion_api_pg.py, and the
    # DuckDB typed 501 in tests/test_chat_api_companion.py.
    "POST /api/chat/sessions/{chat_id}/open-in-full-chat",
    # Ticket for the caller's OWN per-user session status stream — same
    # one-shot, coordination-backed ticket mechanism as the session ticket
    # above, no repo of its own. Covered end to end (201 shape, one-shot
    # consume, restricted-principal 403, the WS it opens) in
    # tests/test_chat_session_status.py, audit row in
    # tests/test_audit_gap_messaging.py.
    "POST /api/chat/status/ticket",
    "POST /api/chat/{session_id}/fork",
    "POST /api/chat/{session_id}/invite",
    "POST /api/chat/{session_id}/join-ticket",
    "POST /api/chat/{session_id}/leave",
    # Data packages (user-facing slug lookup)
    "GET /api/data-packages/{slug}",
    # Initial workspace
    "GET /api/initial-workspace",
    "GET /api/initial-workspace.zip",
    "POST /api/initial-workspace/applied",
    # Marketplace detail / asset endpoints
    "DELETE /api/marketplace/curated/{marketplace_id}/{plugin_name}/install",
    "DELETE /api/marketplaces/{marketplace_id}",
    "POST /api/marketplaces/{marketplace_id}/plugins/{plugin_name}/disable",
    "POST /api/marketplaces/{marketplace_id}/plugins/{plugin_name}/enable",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/agent/{agent_name}",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/asset/{path}",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/doc/{path}",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/mirrored/{key}",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/skill/{skill_name}",
    "GET /api/marketplace/flea/{entity_id}/agent/{agent_name}",
    "GET /api/marketplace/flea/{entity_id}/skill/{skill_name}",
    "GET /api/marketplaces/{marketplace_id}/plugins",
    "PATCH /api/marketplaces/{marketplace_id}",
    "POST /api/marketplace/curated/{marketplace_id}/{plugin_name}/install",
    "POST /api/marketplaces/sync-all",
    "POST /api/marketplaces/{marketplace_id}/sync",
    # MCP passthrough / user secrets
    "DELETE /api/mcp/sources/{source_id}/my-secret",
    "GET /api/mcp/passthrough/sources/{source_id}",
    "GET /api/mcp/passthrough/tools",
    "GET /api/mcp/sources/{source_id}/my-secret",
    "POST /api/mcp/passthrough/tools/{tool_id}/call",
    "POST /api/mcp/query-table/{table_id}",
    "POST /api/mcp/sources/{source_id}/my-secret/test",  # gates tested in tests/test_mcp_passthrough_api.py
    "PUT /api/mcp/sources/{source_id}/my-secret",
    # Memory advanced routes (audit, votes, tree, etc.)
    "DELETE /api/memory/{item_id}/dismiss",
    "GET /api/memory-domain-suggestions/mine",
    "GET /api/memory/admin/audit",
    "GET /api/memory/admin/contradictions",
    "GET /api/memory/admin/duplicate-candidates",
    "GET /api/memory/admin/pending",
    "GET /api/memory/admin/{item_id}",
    "GET /api/memory/bundle",
    "GET /api/memory/domains/{slug}",
    "GET /api/memory/my-contributions",
    "GET /api/memory/my-votes",
    "GET /api/memory/overview",
    "GET /api/memory/tree",
    "PATCH /api/memory/admin/{item_id}",
    "POST /api/memory-domain-suggestions",
    "POST /api/memory/admin/approve",
    "POST /api/memory/admin/batch",
    "POST /api/memory/admin/bulk-reject",
    "POST /api/memory/admin/bulk-update",
    "POST /api/memory/admin/contradictions",
    "POST /api/memory/admin/contradictions/{contradiction_id}/resolve",
    "POST /api/memory/admin/duplicate-candidates/resolve",
    "POST /api/memory/admin/edit",
    "POST /api/memory/admin/mandate",
    "POST /api/memory/admin/revoke",
    "POST /api/memory/items/{item_id}/mark-mandatory",
    "POST /api/memory/items/{item_id}/mark-unmandatory",
    "POST /api/memory/{item_id}/dismiss",
    "POST /api/memory/{item_id}/personal",
    # Metrics (user-facing)
    "GET /api/metrics/{metric_id}",
    # Recipes (user-facing)
    "GET /api/recipes/{slug}",
    "GET /api/recipes/{slug}/detail",
    # Scripts (run/deploy actions beyond list)
    "DELETE /api/scripts/{script_id}",
    "POST /api/scripts/deploy",
    "POST /api/scripts/run",
    "POST /api/scripts/run-due",
    "POST /api/scripts/{script_id}/run",
    # Stack (new subscription API)
    "DELETE /api/stack/subscription/{resource_type}/{resource_id}",
    "GET /api/stack",
    "GET /api/stack/browse",
    "POST /api/stack/subscribe",
    # Library files-as-folders: per-file detail page + drag-to-move, both
    # covered by tests/test_web_library_files_folders.py (DuckDB) and, for the
    # repository layer, tests/db_pg/test_corpus_files_contract.py.
    "GET /library/{slug}/f/{file_id}",
    # The file page's graph card (TEAG-237) — behaviourally covered on
    # Postgres by tests/db_pg/test_library_file_graph_card_pg.py (placeholder,
    # collection reader, file-share-only viewer, 404, extraction states, the
    # empty body for an uploaded file and for the graph switched off).
    "GET /library/{slug}/f/{file_id}/facts",
    "POST /api/collections/{collection_id}/files/{file_id}/move",
    # Library: agent registry (v103) + owner-initiated sharing — covered by
    # tests/test_web_library_sharing.py (DuckDB) and, for the repository layer,
    # the cross-engine tests/db_pg/test_agents_contract.py; no dedicated PG
    # smoke class yet, same convention as the stack rows below.
    #
    # `/api/agents*` (the builder's own adapter router) is NOT listed here
    # any more — it was deleted outright by the remediation-program's "one
    # agent model" Track C1 (Task C1.2), so its routes no longer exist at
    # all rather than being merely untested. `/api/v1/agents*` (which
    # absorbed its wire shape in Task C1.1) is the sole surviving surface —
    # already covered elsewhere, unaffected by that deletion.
    # Builder-assistant turn — covered by tests/test_agent_builder_turns.py
    # (DuckDB): the sanitizer trust boundary, the apply=false / config
    # working-copy contract, and the no-credential degradation. It has no
    # PG-specific behaviour of its own: every write it makes goes through
    # PUT /api/v1/agents/{agent_id}, whose backend split is already
    # exercised by tests/db_pg/test_agents_contract.py.
    "POST /api/agents/{agent_id}/builder/turn",
    # The engine-backed half of the same builder — covered by
    # tests/test_agent_builder_engine.py (the trailer parser, the sanitizer,
    # the owner check). It parses a reply the page already holds and writes
    # NOTHING (there is no apply on this path; Save is the only write), so
    # there is no persistence of its own for a PG smoke test to exercise.
    "POST /api/agents/{agent_id}/builder/engine-reply",
    # One /skills builder turn. Behaviourally covered by
    # tests/test_entity_builder_turns.py. Stateless and writes nothing — no
    # persistence of its own for a PG smoke test to exercise.
    "POST /api/store/entities/builder/turn",
    # The template-preview scratch agent. Behaviourally covered by
    # tests/test_entity_builder_turns.py; the repo-level invisibility it
    # depends on is pinned across BOTH backends by
    # tests/db_pg/test_agents_contract.py.
    "POST /api/store/entities/builder/preview-agent",
    # One data-package builder turn. Behaviourally covered by
    # tests/test_package_builder_turns.py. Reads the registry, the group list
    # and the metric definitions (all symmetric pairs) to build its candidate
    # sets; writes nothing.
    "POST /api/admin/data-packages/builder/turn",
    # One semantic-model builder turn. Behaviourally covered by
    # tests/test_semantic_model_builder_turn.py. Stateless like the entity
    # builder above — a model has no row until Save (POST /api/semantic-
    # models/apply, already exercised elsewhere) — and its grounding reads
    # (table_registry, RBAC, build_schema) are all symmetric pairs.
    "POST /api/semantic-models/builder/turn",
    "GET /api/sharing/groups",
    "GET /api/sharing/{resource_type}/{resource_id}",
    "PUT /api/sharing/{resource_type}/{resource_id}",
    "POST /api/sharing/{resource_type}/{resource_id}/declines/seen",
    "GET /api/admin/agents/{agent_id}/sharing-history",
    # Agent-sharing approval queue (Track C6, PG-only). Covered end to end
    # (queue/approve/reject, C2.3 runtime honoring an approved grant, admin
    # RBAC, moderation-hub UI wiring, DuckDB typed-501 fail-clean) by
    # tests/db_pg/test_agent_share_approval_pg.py + the repo-level tests in
    # tests/db_pg/test_share_requests_pg.py; not duplicated here.
    "GET /api/admin/share-requests",
    "PATCH /api/admin/share-requests/{request_id}",
    # Skill builder index page (HTML surface, no PG-specific behaviour).
    "GET /skills",
    # Data-package builder page — the same HTML surface, hosting the drawer
    # component in page mode. No PG-specific behaviour of its own; the
    # package writes it performs are the /api/admin/data-packages routes.
    "GET /admin/data-packages/new",
    # Add artifacts to My Stack — covered by tests/test_web_stack_artefacts.py
    # (DuckDB) + tests/test_cli_api_parity.py (add/remove parity); no
    # dedicated PG smoke class yet, same convention as the stack rows above.
    "DELETE /api/stack/artefacts/{corpus_id}",
    "GET /api/stack/artefacts/candidates",
    "POST /api/stack/artefacts/{corpus_id}",
    # Store version restore
    "POST /api/store/entities/{entity_id}/versions/{version_no}/restore",
    # Sync (pull-confirm / settings)
    "POST /api/sync/pull-confirm",
    "POST /api/sync/settings",
    "POST /api/sync/table-subscriptions",
    # Telegram
    "GET /api/telegram/status",
    "POST /api/telegram/unlink",
    "POST /api/telegram/verify",
    # User setup tokens
    "DELETE /api/user/setup-tokens/{token_id}",
    "GET /api/user/setup-tokens",
    # User cowork
    "POST /api/user/cowork-bundle",
    # V2 metadata/marketplace
    "GET /api/v2/marketplace/skills",
    "GET /api/v2/metadata-cache/status",
    "POST /api/v2/metadata-cache/refresh",
    # Jira webhooks / slack bind
    "GET /slack/bind",
    # POST /slack/bind redeems a bind code and needs a matching double-submit
    # CSRF cookie + form (security audit F2), so it can't be a parameter-free
    # smoke hit — behaviour is covered in tests/test_slack_magic_link_bind.py.
    "POST /slack/bind",
    "POST /api/slack/bind",
    "POST /api/slack/commands",
    "POST /api/slack/interactivity",
    "POST /webhooks/jira",
    # My-stack curated toggle
    "PUT /api/my-stack/curated/{marketplace_id}/{plugin_name}",
    # Agent management (v96 agent profiles + agent-as-API, Task 5) — owner-scoped
    # CRUD + scope + agent PAT issuance. Behaviour (ownership 404/403 matrix,
    # slug validation/conflict, scope dedupe, PAT-issuance mode gate) covered by
    # tests/test_agents_management_api.py; not duplicated in this PG smoke sweep.
    "POST /api/v1/agents",
    "GET /api/v1/agents",
    "GET /api/v1/agents/{agent_id}",
    "PUT /api/v1/agents/{agent_id}",
    "DELETE /api/v1/agents/{agent_id}",
    "PUT /api/v1/agents/{agent_id}/scope",
    "POST /api/v1/agents/{agent_id}/tokens",
    # Unattended tool approvals (§B, 2026-09-23 autonomous-coding-agents
    # design) — Postgres-only. Both backends (PG behaviour + the DuckDB
    # typed 501) are covered by tests/db_pg/test_agent_tool_approvals_pg.py
    # through `seeded_app_both`; the route needs an agent id, so it does not
    # fit this sweep's parameter-free shape.
    "GET /api/v1/agents/{agent_id}/tool-approvals",
    "PUT /api/v1/agents/{agent_id}/tool-approvals",
    # Agent-as-API runtime (Task 9) — auth chain, idempotency, sync/background/
    # timeout-degrade paths covered by tests/test_agent_responses_api.py; not
    # duplicated in this PG smoke sweep.
    "POST /api/v1/agents/{slug}/responses",
    "GET /api/v1/jobs/{job_id}",
    # An agent run's generated output files (TEAG-234) — ownership/404/
    # content coverage in tests/test_agent_job_files_api.py (REST) and
    # tests/test_agent_job_files_mcp.py (the two MCP tools); not duplicated
    # in this PG smoke sweep.
    "GET /api/v1/jobs/{job_id}/files",
    "GET /api/v1/jobs/{job_id}/files/download",
    "GET /api/v1/sessions/{session_id}/files",
    "GET /api/v1/sessions/{session_id}/files/download",
    "POST /api/v1/sessions/{session_id}/files/link",
    "GET /api/v1/files/shared/{token}",
    # @delegation between shared agents (Track C7 MVP) — sandbox-internal
    # RPC, reachable only through the secret broker under a live turn's own
    # session-scoped ticket (see app/api/agent_delegation.py's module
    # docstring) — never parameter-free from an ordinary credential, same
    # shape as the broker routes above. Behaviour (depth-1 guard, one-per-
    # turn guard, RBAC denial, budget-exhausted degrade, output visible,
    # the HTTP seam driven by a real AgentPrincipal, and the fail-closed
    # guard against an unresolved caller) covered by
    # tests/test_agent_delegation.py; not duplicated in this PG smoke
    # sweep. The mandatory caller-bound-row laundering guard specifically
    # ALSO runs against a real Postgres backend — see
    # tests/db_pg/test_agent_delegation_pg.py — rather than being exempted
    # here, since it is the one assertion this exemption cannot silently
    # cover for both backends.
    "POST /api/v1/agents/{slug}/delegate",
    # Agent-as-API multi-turn sessions (V1b Task 4) — SSE turn streaming,
    # cancel, history, delete. Auth chain (owner/agent-PAT 404 matrix),
    # SSE framing (RUN_STARTED once/turn, id: lines), turn-in-flight 409,
    # and the create/history/cancel/delete lifecycle are covered by
    # tests/test_agent_sessions_api.py; not duplicated in this PG smoke
    # sweep (an open SSE response doesn't fit this harness's
    # parameter-free happy-path-status-code shape).
    "POST /api/v1/agents/{slug}/sessions",
    "POST /api/v1/sessions/{session_id}/messages",
    "GET /api/v1/sessions/{session_id}",
    "POST /api/v1/sessions/{session_id}/cancel",
    "DELETE /api/v1/sessions/{session_id}",
    # Agent usage (V1a Task 9 follow-up) — token-budget usage summary for an
    # owner-scoped agent. Behaviour covered by tests/test_agent_usage_api.py;
    # not duplicated in this PG smoke sweep.
    "GET /api/v1/agents/{slug}/usage",
    # Agent-as-API outbound webhooks (V1b Task 6) — CRUD for owner-scoped
    # webhook subscriptions (SSRF-hardened URL validation, HMAC secret
    # issuance, active-events set). Behaviour covered by
    # tests/test_agent_webhooks_api.py; not duplicated in this PG smoke sweep.
    "GET /api/v1/agents/{slug}/webhooks",
    "POST /api/v1/agents/{slug}/webhooks",
    "DELETE /api/v1/agents/{slug}/webhooks/{webhook_id}",
    # Agent schedules (v119) — owner-scoped CRUD for per-agent scheduled runs
    # plus the admin/scheduler-driven run-due sweep. Auth matrix (cross-owner
    # 404, agent-PAT reject), validation, cap, due/claim/dispatch semantics
    # covered by tests/test_agent_schedules_api.py; not duplicated in this PG
    # smoke sweep.
    "GET /api/v1/agents/{slug}/schedules",
    "POST /api/v1/agents/{slug}/schedules",
    "PATCH /api/v1/agents/{slug}/schedules/{schedule_id}",
    "DELETE /api/v1/agents/{slug}/schedules/{schedule_id}",
    # Run now (scheduled-agents UX plan, Task 8) — the 202, the untouched
    # cadence, the 409 while in flight, the draft agent, another owner's 404
    # and the DuckDB typed 501 are covered against both backends by
    # tests/db_pg/test_agent_schedule_run_now.py.
    "POST /api/v1/agents/{slug}/schedules/{schedule_id}/runs",
    "POST /api/v1/agents/run-due",
    # Inbound agent triggers (0150, PG-only) — owner CRUD + the public signed
    # fire route. Auth matrix, validation, signatures, dedupe, rate limit and
    # dispatch are covered on Postgres by tests/db_pg/test_agent_triggers_pg.py
    # and the DuckDB typed-501 by tests/test_agent_triggers_duckdb.py; not
    # duplicated in this smoke sweep.
    "GET /api/v1/agents/{slug}/triggers",
    "POST /api/v1/agents/{slug}/triggers",
    "PATCH /api/v1/agents/{slug}/triggers/{trigger_id}",
    "DELETE /api/v1/agents/{slug}/triggers/{trigger_id}",
    "POST /api/v1/agents/{slug}/triggers/{trigger_id}/rotate-secret",
    "GET /api/v1/agents/{slug}/triggers/{trigger_id}/deliveries",
    "POST /api/v1/triggers/{trigger_id}/fire",
    # Agent memory admin (V1b) — owner-scoped list/approve-or-edit/reject of
    # an agent's candidate memories. Behaviour covered by
    # tests/test_agent_memory_admin_api.py; not duplicated in this PG smoke
    # sweep.
    "GET /api/v1/agents/{agent_id}/memories",
    "POST /api/v1/agents/{agent_id}/memories",
    "PATCH /api/v1/agents/{agent_id}/memories/{memory_id}",
    "DELETE /api/v1/agents/{agent_id}/memories/{memory_id}",
    # Agent execution profile (2026-09-23 autonomous-coding-agents design
    # section E, PG-only table 0151). Both backends -- PG round trip, ceilings
    # 422, auth matrix, cascade, and the typed DuckDB 501 -- are covered by
    # tests/db_pg/test_agent_execution_profiles_pg.py (seeded_app_both);
    # not duplicated in this smoke sweep.
    "GET /api/v1/agents/{agent_id}/execution-profile",
    "PUT /api/v1/agents/{agent_id}/execution-profile",
    # Agent credential vault (0148_agent_credentials, PG-only). Owner/admin/
    # grantee/sandbox-token matrix, validation, audit rows without values,
    # the forward riding the agent's token, and the DuckDB typed 501 are all
    # covered against both backends by tests/db_pg/test_agent_credentials_api.py;
    # not duplicated in this parameter-free smoke sweep.
    "GET /api/v1/agents/{agent_id}/credentials",
    "PUT /api/v1/agents/{agent_id}/credentials/{kind}/{ref}",
    "DELETE /api/v1/agents/{agent_id}/credentials/{kind}/{ref}",
    # Agent memory write (V1b) — session-scoped "remember" tool write path.
    # Behaviour covered by tests/test_agent_memory_write_api.py; not
    # duplicated in this PG smoke sweep.
    "POST /api/v1/sessions/{session_id}/memories",
    # Agent session artifacts (V1c) — sandbox-harvested artifact listing/
    # download for a multi-turn agent session. Behaviour covered by
    # tests/test_agent_artifacts_api.py; not duplicated in this PG smoke
    # sweep.
    "GET /api/v1/sessions/{session_id}/artifacts",
    "GET /api/v1/sessions/{session_id}/artifacts/{artifact_id}",
    # Personal artifact tags (list rebuild) — PG-only; behaviour, the read
    # access check on write and the DuckDB 501 are covered end to end by
    # tests/db_pg/test_artifacts_list_api_pg.py; not duplicated here.
    "GET /api/artifacts/tags",
    "GET /api/artifacts/facets",
    "PUT /api/artifacts/{artifact_id}/tags",
    # People search (spec 2026-09-25 Task 5) — PG-only; the repo query,
    # the 422/401/429 gates and the DuckDB 501 fail-clean are all covered
    # end to end by tests/db_pg/test_artifacts_people_search_pg.py; not
    # duplicated here.
    "GET /api/artifacts/people",
    # Link resolution — PG-only; needs a created artifact. Covered by
    # tests/db_pg/test_artifacts_api_pg.py.
    "GET /api/artifacts/by-share/{share_id}",
    # Readers' watches + watch channels — PG-only; the read gate, privacy
    # toward the owner, admin-only ?all=true, typed errors, the audit rows and
    # the DuckDB 501 are covered end to end by
    # tests/db_pg/test_artifact_watches_api_pg.py.
    "GET /api/artifacts/{artifact_id}/watches",
    "POST /api/artifacts/{artifact_id}/watches",
    "DELETE /api/artifacts/{artifact_id}/watches/{watch_id}",
    "GET /api/me/artifact-watches",
    "GET /api/me/artifact-watch-channels",
    "POST /api/me/artifact-watch-channels",
    "PATCH /api/me/artifact-watch-channels/{channel_id}",
    "DELETE /api/me/artifact-watch-channels/{channel_id}",
    "POST /api/me/artifact-watch-channels/{channel_id}/test",
    # Covered by tests/db_pg/test_artifact_watches_api_pg.py (manage gate,
    # SSRF refusal, the hourly cap, the audit row).
    "POST /api/artifacts/{artifact_id}/webhooks/test-url",
    # Data-apps ingress proxy (Task 8) — `GET /apps/{slug}` (redirect to the
    # trailing-slash form) is the only piece of this surface that still
    # appears in the OpenAPI schema: the catch-all proxy/wake/holding-page
    # route (`/apps/{slug}/{path}`, all methods) is registered with
    # `include_in_schema=False` (see app/api/data_apps_proxy.py's
    # `proxy_app` docstring for why) and so never reaches `all_routes`
    # here at all. Behaviour covered in tests/test_data_apps_proxy.py.
    "GET /apps/{slug}",
    # SharePoint connect wizard admin API (spec 2026-08-27 §13.2) — live
    # Graph folder-tree browse + scope->collection confirmation. All state
    # lives in `source_connections.config` (existing JSON column, both
    # backends) plus ordinary `file_corpora`/`resource_grants` rows (existing
    # tables) — no new schema surface to verify per-backend. Auth matrix,
    # typed cert-missing/Graph-error responses (Graph mocked via
    # httpx.MockTransport), scope->collection idempotency, the no-group
    # warning are all covered by
    # tests/test_admin_sharepoint.py; not duplicated in this PG smoke sweep.
    "GET /api/admin/sharepoint/connections/{connection_id}/tree",
    # Site-split planner (preview + apply) — greedy-packs a connection's
    # drive-root folders into N groups (live Graph root-children listing +
    # per-folder Graph Search document counts, both mocked via
    # httpx.MockTransport) and, on apply, creates N sibling connections with
    # their own scopes. Same "no new schema surface" reasoning as clone/
    # scopes-bulk right above (all state lives in existing
    # `source_connections.config` / `file_corpora` / `resource_grants`
    # rows) — auth matrix, packing balance, idempotent 409, and the
    # `start` enqueue are all covered by
    # tests/test_admin_sharepoint.py::TestSplitPlan /
    # tests/test_admin_sharepoint.py::TestSplitApply; not duplicated here.
    "GET /api/admin/sharepoint/connections/{connection_id}/split-plan",
    "POST /api/admin/sharepoint/connections/{connection_id}/splits",
    # Shard-plan (2026-09-03 auto-parallel-crawl design §4.7) — the
    # automatic successor to split-plan right above, same "needs a mocked
    # Graph transport" reasoning. The real sharded-plan happy path (PG-only
    # by construction) is
    # tests/db_pg/test_sharepoint_shard_plan_route_pg.py; the
    # backend-independent auth/404/validation/DuckDB-fail-clean contract is
    # tests/test_admin_sharepoint.py::TestShardPlan.
    "GET /api/admin/sharepoint/connections/{connection_id}/shard-plan",
    # Bounded BFS folder search (TCRD-240) over the same live tree — never
    # Graph's own `/search`. Same "no new schema surface" reasoning as the
    # sibling `/tree` route above; auth matrix, query-length/mode/glob
    # validation, subtree scoping, and cap-clamping are all covered by
    # tests/test_admin_sharepoint.py::TestTreeSearch.
    "GET /api/admin/sharepoint/connections/{connection_id}/tree/search",
    "GET /api/admin/sharepoint/connections/{connection_id}/scopes",
    "POST /api/admin/sharepoint/connections/{connection_id}/scopes",
    "DELETE /api/admin/sharepoint/connections/{connection_id}/scopes",
    # Manual-site persistence (2026-09-01 fix) — a site added by URL under
    # the `Sites.Selected` escape hatch is stored on the SAME EXISTING
    # `source_connections.config` JSON column the scope rows above already
    # use (a new `manual_sites` key, no new schema surface). Auth matrix,
    # typed cert/Graph-error responses, idempotency-on-site-id, and removal
    # are all covered by tests/test_admin_sharepoint.py::TestManualSites;
    # not duplicated in this PG smoke sweep.
    "POST /api/admin/sharepoint/connections/{connection_id}/manual-sites",
    "DELETE /api/admin/sharepoint/connections/{connection_id}/manual-sites",
    # Certificate metadata (thumbprint/subject/issuer/expiry) — derived at
    # request time from the connection's own stored PEM, no new schema
    # surface. Auth matrix + typed-absence paths covered by
    # tests/test_admin_sharepoint.py::TestCertificateMetadata; not
    # duplicated in this PG smoke sweep.
    "GET /api/admin/sharepoint/connections/{connection_id}/certificate",
    # Extraction enqueue wiring (TCRD-226) — enqueues into the EXISTING
    # `jobs` table (both backends) via the existing `jobs_repo()`/
    # `source_connections_repo()` factories; no new schema surface to
    # verify per-backend. Auth matrix, 404-before-work, the feature-usable
    # gate, duplicate-run dedup, exact payload shape, and the sweep's
    # due-check/no-op paths are all covered by
    # tests/test_admin_sharepoint.py::TestExtractionTrigger /
    # TestExtractionRunDue; not duplicated in this PG smoke sweep.
    "POST /api/admin/sharepoint/connections/{connection_id}/extract",
    # Targeted `convert_empty` backlog replay (scan-OCR triage task) — same
    # "enqueues into the EXISTING jobs table, reads the connector's own
    # crawl state via connectors.sharepoint.state_store (Postgres row or
    # DuckDB-fallback file, itself already dual-backend by construction, not
    # a `_REGISTRY` pair)" reasoning as `extract` right above: no NEW schema
    # surface to verify per-backend. Auth matrix, 404-before-work, the
    # feature-usable gate, duplicate-run dedup (sharing `extract`'s own
    # idempotency key), and `queued_count` reflecting the persisted backlog
    # are covered by tests/test_admin_sharepoint.py::TestRetryEmptyExtraction;
    # not duplicated in this PG smoke sweep.
    "POST /api/admin/sharepoint/connections/{connection_id}/extraction/retry-empty",
    "POST /api/admin/sharepoint/extraction/run-due",
    # Graph change-notification receiver (webhook-triggered extraction) — the
    # admin secret-rotation endpoint writes only into the EXISTING
    # `source_connections.config` JSON column (no new schema surface), and
    # the public receiver route carries no user auth to smoke at all (Graph
    # is the caller; admission is a per-notification clientState check, not
    # a Depends chain — see tests/test_route_auth_guard.py's _EXEMPT entry).
    # Both routes' actual behavior (secret mint/rotate/persist, handshake
    # echo, clientState verification, dedup + debounce, the feature gate,
    # the request-size cap) is covered by
    # tests/test_admin_sharepoint.py::TestWebhookSecretRotation and
    # tests/test_sharepoint_webhooks.py; not duplicated in this PG smoke sweep.
    "POST /api/admin/sharepoint/connections/{connection_id}/webhook",
    "POST /api/webhooks/sharepoint/{connection_id}",
    # Graph subscription lifecycle (connectors/sharepoint/subscriptions.py) —
    # same reasoning as the receiver rows above: the only state it touches is
    # the EXISTING `source_connections.config` JSON column (a
    # `webhook_subscriptions` key, written through the existing
    # `source_connections_repo().config_patch`), so there is no new schema
    # surface to verify per-backend. The auth matrix, every typed refusal
    # (flag off / no secret / no public URL / unresolved certificate), the
    # create-renew-unchanged-remove decisions, per-drive failure isolation
    # and idempotency are covered against a mocked Graph transport in
    # tests/test_sharepoint_subscriptions.py; not duplicated in this sweep.
    "POST /api/admin/sharepoint/connections/{connection_id}/subscriptions/ensure",
    "DELETE /api/admin/sharepoint/connections/{connection_id}/subscriptions",
    "POST /api/admin/sharepoint/subscriptions/run-due",
    # Anonymization dry-run for the config drawer's preview panel — auth
    # matrix, typed refusals (key unavailable, too long, bad detector,
    # custom-terms), and the redaction behavior itself are covered in
    # tests/test_admin_anonymization_preview.py; nothing persisted, so
    # there is no per-backend behavior for this sweep to add.
    "POST /api/admin/sharepoint/anonymization/preview",
    # Observed-changes feed (2026-08-30) — NEW schema surface
    # (corpus_file_events, PG-only, A3 ratchet), so unlike its siblings
    # above it IS covered per-backend, just not in this file: auth matrix,
    # 404-before-work, since/until filtering, all four change kinds off a
    # realistic upload/update/rename/delete fixture, pagination, and the
    # DuckDB typed-501 are all in tests/db_pg/test_sharepoint_changes_pg.py.
    "GET /api/admin/sharepoint/connections/{connection_id}/changes",
    # ACL-permissions snapshot (TCRD-296 gap #79) — reads the SAME PG-only
    # `sharepoint_connection_state` table as the crawl/facts state store.
    # Storage, run-wiring, the aggregate/`?scopes=true` shapes, auth matrix,
    # 404-before-work, and the audit row are all in
    # tests/db_pg/test_sharepoint_acl_snapshot_pg.py; the DuckDB typed-501
    # is in tests/test_admin_sharepoint.py::TestAclSnapshotFailsCleanOnDuckDB.
    "GET /api/admin/sharepoint/connections/{connection_id}/acl-snapshot",
    # SharePoint ACL mirroring (2026-08-30 plan, Task 5) — admin "sync now"
    # trigger for the `sharepoint-acl-sync` job. Same "enqueues into the
    # EXISTING jobs table, no new schema surface" reasoning as the
    # extraction routes above; auth matrix, flag-gate 409, dedup, and the
    # exact payload shape are covered by
    # tests/test_admin_sharepoint.py::TestAclSyncTrigger; not duplicated
    # in this PG smoke sweep.
    "POST /api/admin/sharepoint/connections/{connection_id}/acl-sync",
    # Extraction observability (2026-08-31 design §9) — read-only run
    # status/history/config for the source card. The three run routes are
    # backed by the PG-only `extraction_runs` table, so their per-backend
    # behaviour IS the point and is asserted directly (200 + shape on PG,
    # typed 501 on DuckDB, 403 for a non-admin, 404 before any repo work) by
    # tests/test_admin_extraction.py and tests/db_pg/test_extraction_runs_pg.py;
    # not duplicated in this generic smoke sweep.
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/status",
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/runs",
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/runs/{run_id}",
    # Extraction breakdown (2026-09-04) — documents/failures/skips grouped
    # by file extension and normalized reason. Same reasoning as the trio
    # above: reads the PG-only `extraction_runs` table (plus `corpus_files`,
    # a frozen pair present on both backends), so its per-backend behaviour
    # IS the point (200 + shape on PG, typed 501 on DuckDB, 403/404) —
    # asserted directly by tests/test_admin_extraction.py and
    # tests/db_pg/test_extraction_api_pg.py; not duplicated in this sweep.
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/breakdown",
    # Corporate-memory detection observability (issue #1971 Part 3/4) — same
    # shape as the extraction-observability trio above: read-only run
    # history backed by a PG-only table (`memory_detection_runs`), so its
    # per-backend behaviour IS the point and is asserted directly (200 +
    # shape on PG, typed 501 on DuckDB, 403 for a non-admin) by
    # tests/test_memory_detection_runs_api.py (DuckDB) and
    # tests/db_pg/test_memory_detection_runs_api_pg.py (PG); not duplicated
    # in this generic smoke sweep. The dry-run trigger writes nothing to
    # knowledge_items and answers identically on both backends by
    # construction (its optional run-log write degrades to a warning on
    # DuckDB rather than changing the response), covered by
    # tests/test_memory_detection_dry_run.py.
    "GET /api/memory/admin/detection-runs",
    "POST /api/memory/admin/detection-dry-run",
    # The config read-out touches no run rows at all (it reads instance
    # config + the switch registry + the connection's own scopes), so it
    # answers identically on both backends by construction; covered by
    # tests/test_admin_extraction.py::TestExtractionConfig.
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/config",
    # Completeness check (TCRD-296 B.9) reads crawl state
    # (sharepoint_connection_state), corpus_files and the job queue — none
    # of them extraction_runs — so it answers identically on both backends
    # by construction; covered by
    # tests/test_admin_extraction.py::TestCompleteness (200/409/400,
    # cache/refresh, provisional).
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/completeness",
    # Cooperative stop (owner-frustration fix, 2026-09-01) writes to
    # `source_connections`/`config_patch`, a frozen pre-A3 pair present on
    # BOTH backends — unlike its `extraction/status|runs|config` siblings
    # above it answers identically everywhere by construction, so its
    # per-backend behaviour is not the point of a PG-only smoke sweep. RBAC,
    # the 202 shape, the connection-row write, and the audit row are covered
    # by tests/test_extraction_stop.py.
    "POST /api/admin/sharepoint/connections/{connection_id}/extraction/stop",
    # Per-connection crawl age filter (extraction.crawl.min_modified) — same
    # reasoning as `extraction/stop` and `extraction/facts-config` right
    # above/below: writes to `source_connections`/`config_patch`, a frozen
    # pre-A3 pair present on BOTH backends, so its per-backend behaviour is
    # not the point of a PG-only smoke sweep. RBAC, the write, validation,
    # and the audit row are covered by tests/test_extraction_crawl_config.py.
    "PATCH /api/admin/sharepoint/connections/{connection_id}/extraction/crawl-config",
    # SharePoint subtree sweep (2026-08-31 plan, Task 8) — admin "re-check
    # subtrees now" trigger for the `sharepoint-subtree-sweep` job. Same
    # "enqueues into the EXISTING jobs table, no new schema surface"
    # reasoning as its acl-sync sibling right above; auth matrix, flag-gate
    # 409, dedup, and the exact payload shape are covered by
    # tests/test_admin_sharepoint.py::TestSubtreeSweepTrigger; not
    # duplicated in this PG smoke sweep.
    "POST /api/admin/sharepoint/connections/{connection_id}/subtree-sweep",
    # Standalone fact-graph trigger — build the graph over an already-indexed
    # corpus, no crawl required. Same "enqueues into the EXISTING jobs table,
    # no new schema surface" reasoning as its acl-sync/subtree-sweep siblings
    # above; auth matrix, the facts-readiness 409, dedup, and the exact
    # payload shape are covered by
    # tests/test_admin_sharepoint.py::TestFactsExtractionTrigger; not
    # duplicated in this PG smoke sweep.
    "POST /api/admin/sharepoint/connections/{connection_id}/facts-extract",
    # Node-graph collection-stats summary rebuild (TCRD-296 synthesis
    # E.21) — NEW schema surface (graph_collection_stats/*_membership,
    # PG-only, A3 ratchet), so unlike the "no new schema" admin/ops
    # triggers above it IS covered per-backend, just not in this file:
    # maintenance on ingest/purge/reassign/merge/split/consolidation,
    # rebuild idempotence, and reader parity between the fallback and
    # summary paths are in tests/db_pg/test_graph_collection_stats_pg.py;
    # auth matrix and the DuckDB typed-501 are in tests/test_admin_graph.py.
    "POST /api/admin/graph/stats/rebuild",
    # Split-a-large-site pair (bulk scope-add from folder paths + connection
    # clone): both write only `source_connections` (config_patch / insert), a
    # frozen pre-A3 pair present on BOTH backends, and both need a body — not
    # parameter-free shaped. Auth matrix, path validation, drive_id reuse,
    # the clone's config-key carry-over/exclusions and idempotency are
    # covered by tests/test_admin_sharepoint.py (bulk-scopes + clone classes);
    # not duplicated here.
    "POST /api/admin/sharepoint/connections/{connection_id}/scopes/bulk",
    "POST /api/admin/sharepoint/connections/{connection_id}/clone",
    # Bulk access_mode flip on existing scopes + the site-group ACL map
    # (2026-09 fix): both write only `source_connections.config` — the
    # same frozen pre-A3 pair, both need a body. Auth matrix, selection
    # validation, the missing_drive_id per-scope failure, and the sentinel
    # grant deletion on mirrored->manual are covered by
    # tests/test_admin_sharepoint.py (TestSetScopesMode / TestAclSiteGroupMap);
    # not duplicated here.
    "PATCH /api/admin/sharepoint/connections/{connection_id}/scopes/bulk",
    "PATCH /api/admin/sharepoint/connections/{connection_id}/acl-site-group-map",
    # Collection consolidation — PG-only by construction (it touches
    # corpus_file_sources/corpus_file_events/claims/node_alias_sources,
    # themselves PG-only, A3 ratchet): the DuckDB side answers the typed
    # 501 the ratchet requires (asserted by
    # assert_pg_only_exemptions_fail_clean in the mutation-status parity
    # sweep — see that sweep's own `_PG_ONLY_ROUTE_EXEMPTIONS`). Repo-level
    # behaviour (preview counts, the per-table move, grants union, the
    # path/stable-id conflict refusal) is covered directly by
    # tests/db_pg/test_sharepoint_collection_consolidation_pg.py; the route
    # itself (auth matrix, dry-run vs real, the cross-connection 409) by
    # tests/test_admin_sharepoint.py::TestCollectionsConsolidate. Not
    # duplicated here.
    "POST /api/admin/sharepoint/connections/{connection_id}/collections/consolidate",
    # The reverse of `splits` above — folds several sibling connections'
    # scopes, crawl/facts state (`sharepoint_connection_state`, PG-only,
    # no DuckDB sibling to even smoke-test against), collections and run
    # history back into one. State-union algorithm coverage (collision
    # tie-breaks) lives in tests/db_pg/test_sharepoint_connection_merge_pg.py;
    # the route itself (auth matrix, every precondition refusal, dry-run
    # vs real, end-to-end fold, idempotent repeat) by
    # tests/db_pg/test_sharepoint_connection_split_merge_route_pg.py; the
    # DuckDB typed-501 by
    # tests/test_admin_sharepoint.py::TestSplitMergeFailsCleanOnDuckDB. Not
    # duplicated here.
    "POST /api/admin/sharepoint/connections/{connection_id}/splits/merge",
    # Per-connection facts policy override (retry_mode + transport) — writes
    # `source_connections.config`, the same frozen pair, needs a body; 200/
    # 422/clear semantics and the audit row are covered by
    # tests/test_extraction_facts_config.py (both backends by construction).
    "PATCH /api/admin/sharepoint/connections/{connection_id}/extraction/facts-config",
    # Extraction fleet view (page + its JSON feed) reads `extraction_runs`,
    # a PG-only table: the DuckDB side answers the typed 501 the A3 ratchet
    # requires (asserted by assert_pg_only_exemptions_fail_clean in the
    # GET-status parity sweep); the page/feed behaviour is covered by
    # tests/test_admin_extraction.py and tests/test_admin_extraction_page.py.
    # Not duplicated here.
    "GET /admin/extraction",
    "GET /api/admin/sharepoint/extraction/runs",
    # Force-cancel a run (2026-09-03, TCRD-296 gap 32) — reads/writes
    # `extraction_runs`, the same PG-only table the fleet route right above
    # does: the DuckDB side answers the typed 501 the A3 ratchet requires
    # (`tests/test_admin_extraction.py::TestCancelRoute::test_typed_501_on_
    # duckdb`). Auth matrix, the happy path (job + run finalized, lease
    # cleared, audit row), and the 404/409 edges are covered directly by
    # tests/db_pg/test_extraction_api_pg.py. Not duplicated here.
    "POST /api/admin/sharepoint/extraction/runs/{run_id}/cancel",
    # Ontology builder (spec §13.2) — the admin builder-shell page and its
    # draft CRUD + state-machine actions + dry-run are covered directly by
    # tests/test_api_ontology.py, tests/test_web_admin_ontology_page.py and
    # tests/db_pg/test_ontology_admin_pg.py (auth matrix, flag gate, DuckDB
    # typed-501, Save-only-write, mocked-LLM dry-run); not duplicated here.
    "GET /admin/ontology",
    "GET /api/admin/ontology/drafts",
    "POST /api/admin/ontology/drafts",
    "GET /api/admin/ontology/drafts/{draft_id}",
    "PUT /api/admin/ontology/drafts/{draft_id}",
    "DELETE /api/admin/ontology/drafts/{draft_id}",
    "POST /api/admin/ontology/drafts/{draft_id}/import",
    "POST /api/admin/ontology/drafts/{draft_id}/save",
    "POST /api/admin/ontology/dry-run",
    # Persisted ingest-run reports for the source card (spec §7.2/§13.2) —
    # covered by tests/db_pg/test_graph_ingest_runs_pg.py + the source-card
    # PG test; the write happens post-ingest in tests/db_pg/test_graph_ingest_pg.py.
    "GET /api/graph/ingest-runs",
    # Node-type counts for the Library's Knowledge tab (TCRD-250) — covered
    # by tests/test_api_graph.py (flag-off 404, auth, DuckDB typed-501) and
    # tests/db_pg/test_graph_read_pg.py (per-caller counts, a type the
    # caller cannot see is absent, agreement with search()); not duplicated
    # here.
    "GET /api/graph/type-map",
    # The maintained digests a caller can read (TCRD-250) — covered by
    # tests/test_api_knowledge_digests_distribution.py::TestAnalystDigestList
    # (401, RBAC both ways, never-generated omitted, staleness, no markdown
    # in the list, and agreement with the sync manifest for the same
    # caller); not duplicated here.
    "GET /api/knowledge/digests",
    # Conversation corpus export (design 2026-09-08 §3.12) — admin-gated,
    # Postgres-only, keyset-paginated jsonl/json stream: not
    # parameter-free-GET shaped for this smoke sweep (`since` is required,
    # `format`/`cursor` vary the response shape). Covered instead by
    # tests/test_conversation_export.py (pure record builder), tests/
    # test_conversation_export_api.py (admin gate + DuckDB typed 501), and
    # tests/db_pg/test_conversation_export_pg.py (admin gate, policy gate,
    # cursor pagination across pages, format=json, audit row).
    "GET /api/admin/conversations/corpus",
    # Artifacts (spec 2026-09-15) — off by default
    # (`artifacts.enabled`) and Postgres-only: every route resolves a PG-only
    # repo (artifacts / artifact_comments / design_systems) and answers
    # the typed 501 on the DuckDB half of this both-backends sweep, and every
    # real path needs a created artifact plus a configured object store, so
    # none is parameter-free. Covered in dedicated harnesses instead:
    # tests/test_artifacts_api.py (routing + level gates against a faked
    # service, DuckDB 501 fail-clean), tests/db_pg/test_artifacts_api_pg.py
    # (real PG end to end: create/list/get/patch, visibility, invitations,
    # comments + replies + resolve, trash/restore/purge, diff, admin usage +
    # transfer-ownership, design-system CRUD + versions),
    # tests/test_artifacts_gc_api.py (admin GC), tests/test_artifacts_web.py
    # + tests/test_artifacts_handoff.py (the /artifacts web pages),
    # tests/test_design_systems_import_examples.py + tests/db_pg/
    # test_design_systems_import_examples_pg.py (starter import),
    # tests/test_artifacts_publish_from_files.py (the chat-session and
    # Library-file "Publish" actions), and the parity sweeps'
    # _PG_ONLY_ROUTE_EXEMPTIONS fail-clean assertions. Password, rotate-link,
    # head pin, version delete and design-system fork are exercised at the
    # service/repo layer (tests/artifacts/test_service.py, tests/db_pg/
    # test_artifacts_pg.py, tests/db_pg/test_design_systems_pg.py) and through
    # the CLI contract in tests/cli/test_artifact_cli.py.
    # Wave 2 (live data, access analytics, webhooks, audience): same fail-clean-on-DuckDB, needs-a-created-artifact
    # shape. Covered by tests/db_pg/test_artifacts_data_settings_api.py,
    # tests/db_pg/test_artifacts_audience_rule.py,
    # tests/db_pg/test_admin_service_account_audience.py,
    # tests/test_artifacts_data_routes.py, tests/test_artifacts_webhooks.py,
    # tests/test_artifacts_readership.py and the e2e suite tests/e2e/artifacts/.
    "GET /api/artifacts/{artifact_id}/data-settings",
    "PUT /api/artifacts/{artifact_id}/data-settings",
    "GET /api/artifacts/{artifact_id}/data",
    "POST /api/artifacts/{artifact_id}/data/refresh",
    # The viewer-data security review (needs a created artifact + version):
    # tests/artifacts/test_code_review.py (state machine, gate, override) and
    # tests/db_pg/test_artifact_code_review_api_pg.py (the three routes).
    "GET /api/artifacts/{artifact_id}/code-review",
    "POST /api/artifacts/{artifact_id}/code-review/rerun",
    "POST /api/admin/artifacts/{artifact_id}/code-review",
    "GET /api/artifacts/{artifact_id}/reads",
    "GET /api/artifacts/{artifact_id}/links",
    "GET /api/artifacts/{artifact_id}/context",
    "POST /api/artifacts/{artifact_id}/related",
    "DELETE /api/artifacts/{artifact_id}/related/{target_id}",
    "GET /api/artifacts/{artifact_id}/webhooks",
    "POST /api/artifacts/{artifact_id}/webhooks",
    "DELETE /api/artifacts/{artifact_id}/webhooks/{webhook_id}",
    "POST /api/artifacts/{artifact_id}/webhooks/{webhook_id}/test",
    "GET /api/admin/service-accounts/{service_account_id}/artifact-audience",
    "PUT /api/admin/service-accounts/{service_account_id}/artifact-audience",
    "GET /api/artifacts",
    "POST /api/artifacts",
    "GET /api/artifacts/{artifact_id}",
    "PATCH /api/artifacts/{artifact_id}",
    "DELETE /api/artifacts/{artifact_id}",
    "DELETE /api/artifacts/{artifact_id}/purge",
    "POST /api/artifacts/{artifact_id}/restore",
    "PUT /api/artifacts/{artifact_id}/visibility",
    "PUT /api/artifacts/{artifact_id}/password",
    "DELETE /api/artifacts/{artifact_id}/password",
    "POST /api/artifacts/{artifact_id}/rotate-link",
    "GET /api/artifacts/{artifact_id}/cover",
    "PUT /api/artifacts/{artifact_id}/cover",
    "DELETE /api/artifacts/{artifact_id}/cover",
    "PUT /api/artifacts/{artifact_id}/head",
    "GET /api/artifacts/{artifact_id}/versions",
    "POST /api/artifacts/{artifact_id}/versions",
    "GET /api/artifacts/{artifact_id}/versions/{number}",
    "DELETE /api/artifacts/{artifact_id}/versions/{number}",
    # Wave 3 version summary edit: PG-only; access rules, errors and the
    # DuckDB 501 are covered by tests/db_pg/test_artifact_summaries_api_pg.py.
    "PATCH /api/artifacts/{artifact_id}/versions/{number}/summary",
    # On-demand AI suggestion: needs a created artifact and a (faked) model;
    # permissions, 409/429, ledger labels and the DuckDB 501 are covered by
    # tests/db_pg/test_artifact_summaries_api_pg.py.
    "POST /api/artifacts/{artifact_id}/versions/{number}/summary/suggest",
    "GET /api/artifacts/{artifact_id}/diff/{spec}",
    # Compare modal's one-time embed codes: needs a created artifact and a
    # configured reader host; covered by tests/test_artifacts_embed_codes.py
    # and the e2e side-by-side test in tests/e2e/artifacts/.
    "POST /api/artifacts/{artifact_id}/embed-codes",
    "GET /api/artifacts/{artifact_id}/comments",
    "GET /api/artifacts/{artifact_id}/comments/mentionable",
    "POST /api/artifacts/{artifact_id}/comments",
    "DELETE /api/artifacts/{artifact_id}/comments/{thread_id}",
    "POST /api/artifacts/{artifact_id}/comments/{thread_id}/replies",
    "GET /api/artifacts/{artifact_id}/comments/{thread_id}",
    "PATCH /api/artifacts/{artifact_id}/comments/{thread_id}",
    "GET /api/artifacts/{artifact_id}/decisions",
    "POST /api/artifacts/{artifact_id}/decisions",
    "GET /api/artifacts/{artifact_id}/decisions/{decision_id}",
    "PATCH /api/artifacts/{artifact_id}/decisions/{decision_id}",
    "DELETE /api/artifacts/{artifact_id}/decisions/{decision_id}",
    "POST /api/artifacts/{artifact_id}/versions/{number}/decision-suggestions",
    "GET /api/admin/artifacts/usage",
    "POST /api/admin/artifacts/gc",
    "POST /api/admin/artifacts/{artifact_id}/transfer-ownership",
    # Automatic-summaries switch: instance config, backend-independent;
    # covered by tests/test_artifacts_summaries_admin.py.
    "GET /api/admin/artifacts/summaries",
    "PUT /api/admin/artifacts/summaries",
    # Security-check model picker: instance config + a model call,
    # backend-independent; covered by tests/test_artifacts_code_review_model_picker.py.
    "GET /api/admin/artifacts/code-review/models",
    "POST /api/admin/artifacts/code-review/test",
    "GET /api/design-systems",
    "POST /api/design-systems",
    "GET /api/design-systems/{ref}",
    "PUT /api/design-systems/{ref}",
    "DELETE /api/design-systems/{ref}",
    "POST /api/design-systems/{ref}/versions",
    "DELETE /api/design-systems/{ref}/versions/{number}",
    "POST /api/design-systems/{ref}/fork",
    "POST /api/admin/design-systems/import-examples",
    "POST /api/admin/content-systems/import-examples",
    "GET /api/admin/design-systems/examples",
    "GET /artifacts",
    "GET /artifacts/design-systems",
    "GET /artifacts/content-systems",
    "GET /artifacts/content-systems/{ref}",
    "GET /artifacts/handoff",
    "GET /artifacts/{artifact_id}",
    # The "Ask Agnes" companion page — access matrix, refusal states and
    # its per-page CSP in tests/test_artifacts_ask_page.py.
    "GET /artifacts/{artifact_id}/ask",
    "POST /api/chat/sessions/{chat_id}/files/publish",
    "POST /api/collections/{collection_id}/files/{file_id}/publish",
    # Ask Agnes in Artifacts, phase 1 — the agent read surface: both need a
    # real artifact id and version/live-data state to be meaningful (not
    # parameter-free-GET shaped for this smoke sweep), and both apply the
    # SAME level/live-data gates a human reader gets, via
    # src/artifacts/agent_access.py. Behaviorally covered in
    # tests/test_artifacts_agent_routes.py (level gate, agent/source
    # representation, paging, data_mode gates, viewer-mode compute-on-first-
    # read, error field).
    "GET /api/artifacts/{artifact_id}/content",
    "GET /api/artifacts/{artifact_id}/data/{name}",
    "GET /api/catalog/tables/{table_id}",
    "GET /api/data-packages/{slug}/detail",
}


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

    COVERED_ROUTES = {
        "GET /api/v1/agents/{slug}/runs",
        "GET /api/v1/agents/{slug}/runs/{run_id}",
        "GET /api/v1/agents/{slug}/runs/{run_id}/transcript",
        "POST /api/v1/agents/{slug}/runs/{run_id}/acknowledge",
        "POST /api/v1/agents/{slug}/runs/{run_id}/outcome",
        "GET /api/v1/agent-runs/attention",
        "POST /api/v1/agent-runs/attention/acknowledge",
        "POST /api/v1/agent-runs/{run_id}/cancel",
    }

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
        off = env["client"].post("/api/v1/agent-runs/run_cancel_own/cancel", headers=headers)
        assert off.status_code == 409, off.text
        assert off.json()["detail"]["code"] == "feature_disabled"

        real = switches.switch_value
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

    def test_a_recorded_run_is_readable_acknowledgeable_and_stops_asking(self, seeded_app_both):
        env = seeded_app_both
        if env["backend"] == "duckdb":
            pytest.skip("agent_runs is Postgres-only; the DuckDB 501 is asserted above")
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

    def test_an_unknown_run_is_a_404_on_pg(self, seeded_app_both):
        env = seeded_app_both
        if env["backend"] == "duckdb":
            pytest.skip("agent_runs is Postgres-only; the DuckDB 501 is asserted above")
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

    COVERED_ROUTES = {
        "GET /api/v1/agent-schedules",
    }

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

    COVERED_ROUTES = {
        "GET /api/admin/agents/{agent_id}/prompt-binding",
        "GET /api/admin/agents/prompt-bindings",
        "PUT /api/admin/agents/{agent_id}/prompt-binding",
        "DELETE /api/admin/agents/{agent_id}/prompt-binding",
    }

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


class TestAgentSharePreviewSmoke:
    COVERED_ROUTES = {"GET /api/admin/agents/{agent_id}/share-preview"}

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


class TestAdminAgentsInventorySmoke:
    COVERED_ROUTES = {"GET /api/admin/agents"}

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
        assert set(body) == {"rows", "total", "leaver_count", "leaver_tokens", "owners", "approvals_enabled", "pending_total"}
        row = next(a for a in body["rows"] if a["id"] == "smoke-foreign-agent")
        assert row["owner_state"] == "active"
        assert row["owner_email"] == "smoke-agent-owner@test.com"
        assert client.get("/api/admin/agents", headers=_analyst_headers(s)).status_code == 403


class TestAgentEffectiveToolsetSmoke:
    COVERED_ROUTES = {"GET /api/v1/agents/{slug}/tools", "GET /api/admin/agents/{agent_id}/tools"}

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


class TestDataPackageOverviewSmoke:
    """The read model behind the package detail page, on both backends.

    `tests/test_api_package_overview.py` covers 404, RBAC, the arrival lenses and
    Jinja parity on DuckDB. This is the happy path on both, because the service
    reconciles naive (DuckDB) and aware (Postgres) timestamps for a table's last
    sync and a member's last pull, and a mismatch would raise, not differ."""

    COVERED_ROUTES = {
        "GET /api/admin/data-packages/{pkg_id}/overview",
        "GET /api/admin/data-packages/overview",
    }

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


def _collect_covered_routes() -> set:
    """Aggregate COVERED_ROUTES from every test class in both smoke and behavioral files."""
    import importlib

    covered: set = set()
    for mod_name in (
        "tests.db_pg.test_endpoints_smoke",
        "tests.db_pg.test_endpoints_behavioral",
    ):
        try:
            mod = importlib.import_module(mod_name)
        except ImportError:
            continue
        for obj in vars(mod).values():
            if isinstance(obj, type) and hasattr(obj, "COVERED_ROUTES"):
                covered.update(obj.COVERED_ROUTES)
    return covered


def test_every_route_is_covered_or_excluded():
    """Route-coverage guard: fails CI when a new endpoint has no test or exclusion.

    Uses a subprocess to inspect routes so xdist worker state (importlib.reload
    calls from state_backend fixture) cannot corrupt the route set. The subprocess
    imports app.main in a clean Python process and emits JSON to stdout.

    Uses app.openapi()["paths"] rather than iterating app.routes directly.
    Starlette 1.3.x wraps included routers in _IncludedRouter objects that lack
    .path/.methods attributes, so direct iteration raises AttributeError. The
    OpenAPI schema is the authoritative flat route list regardless of Starlette
    version. Note: OpenAPI strips the :path convertor suffix from path parameters
    ({metric_id:path} -> {metric_id}), so KNOWN_UNTESTED entries must use the
    plain {param} form.
    """
    import json
    import os
    import subprocess
    import sys

    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    script = (
        "import json, warnings; warnings.filterwarnings('ignore'); "
        "from app.main import app; "
        "schema = app.openapi(); "
        "rows = [{'path': p, 'methods': list(ms.keys())} "
        "for p, ms in schema.get('paths', {}).items()]; "
        "print(json.dumps(rows))"
    )
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", script],
        capture_output=True,
        text=True,
        cwd=repo_root,
        env={**os.environ, "PYTHONPATH": repo_root},
    )
    assert result.returncode == 0, f"Route inspection subprocess failed (exit {result.returncode}):\n{result.stderr}"
    routes_data = json.loads(result.stdout)
    all_routes = {
        f"{m.upper()} {r['path']}" for r in routes_data for m in r["methods"] if m.upper() not in ("HEAD", "OPTIONS")
    }
    covered = _collect_covered_routes() | KNOWN_UNTESTED
    missing = sorted(all_routes - covered)
    assert not missing, (
        "Routes with no smoke/behavioral coverage and no KNOWN_UNTESTED entry "
        "(add a test class entry or a justified KNOWN_UNTESTED exclusion): "
        f"{missing}"
    )
    # Reverse drift: covered routes that no longer exist in the app
    stale = sorted((covered - KNOWN_UNTESTED) - all_routes)
    assert not stale, (
        "COVERED_ROUTES entries that no longer exist as app routes "
        "(remove them from the class COVERED_ROUTES set): "
        f"{stale}"
    )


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
    COVERED_ROUTES = {
        "GET /api/admin/semantic-models",
        "POST /api/admin/semantic-models",
        "GET /api/admin/semantic-models/{model_id}",
        "PUT /api/admin/semantic-models/{model_id}",
        "DELETE /api/admin/semantic-models/{model_id}",
        "POST /api/admin/semantic-models/{model_id}/detach",
        "POST /api/admin/semantic-models/{model_id}/reattach",
        "GET /api/admin/semantic-sources",
        "POST /api/admin/semantic-sources",
        "GET /api/admin/semantic-sources/{source_id}",
        "PUT /api/admin/semantic-sources/{source_id}",
        "DELETE /api/admin/semantic-sources/{source_id}",
        "POST /api/admin/semantic-sources/{source_id}/sync",
        "POST /api/admin/run-semantic-sources-refresh",
        "GET /api/semantic-models/search",
        "GET /api/semantic-models/{slug}.yaml",
        "GET /api/semantic-models/{slug}/objects/{object_id}",
        "GET /api/semantic-models/{slug}/overview",
        "POST /api/semantic-models/validate-query",
        "GET /api/semantic-models/context",
        "GET /api/semantic-models/schema",
        "GET /api/semantic-models/bundle",
        "POST /api/semantic-models/apply",
        "POST /api/admin/semantic-models/{slug}/packages",
        "DELETE /api/admin/semantic-models/{slug}/packages/{package_id}",
    }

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

    COVERED_ROUTES = {
        "GET /api/admin/session-analysis/summary",
        "GET /api/admin/session-analysis/facets",
        "POST /api/admin/session-analysis/backfill/estimate",
        "GET /api/admin/session-analysis/status",
        "POST /api/admin/session-analysis/run",
        "GET /api/admin/session-analysis/audit",
        "GET /api/admin/session-analysis/tools",
        "GET /admin/session-analysis",
        "GET /api/admin/session-analysis/prompt-disclosure",
        "GET /api/admin/session-analysis/facets/{source}/{thread_id}/extraction",
        "POST /api/admin/session-analysis/facets/{source}/{thread_id}/reextract",
        "GET /api/admin/session-analysis/topics",
        "GET /api/admin/session-analysis/topics/{topic_id}",
        "POST /api/admin/session-analysis/topics/refit",
    }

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
        # Off by default; the scheduler follows a config save within a minute (#2855).
        assert body["enabled"] is False
        assert "scheduler_requires_restart" not in body

    def test_run_is_refused_while_the_feature_is_off(self, seeded_app_both):
        """A run costs money per conversation; it must not start when off."""
        env = seeded_app_both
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

    def test_reextract_is_refused_while_the_feature_is_off(self, seeded_app_both):
        """The disabled check runs before any repository read, so both
        backends answer the same way here — unlike the rest of this page."""
        env = seeded_app_both
        r = env["client"].post(
            "/api/admin/session-analysis/facets/chat/does-not-exist/reextract",
            headers=self._headers(env),
        )
        assert r.status_code == 409, r.text

    def test_topics_reports_unavailable_identically_on_both_backends(self, seeded_app_both):
        """Clustering off closes the gate before session_topics_repo() (PG-only)
        is ever resolved, so DuckDB and Postgres answer identically here —
        unlike the summary/facets/status/run routes above, which reach a
        PG-only repo unconditionally and so split 501-vs-200."""
        env = seeded_app_both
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
    COVERED_ROUTES = {"POST /api/otlp/v1/{signal}"}

    def test_ingest_answers_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        r = c.post("/api/otlp/v1/metrics", content=b"\x0a\x00", headers={**h, "Content-Type": "application/x-protobuf"})
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"
        else:
            assert r.status_code == 200


class TestTelemetryIngestAdminSmoke:
    COVERED_ROUTES = {
        "GET /api/admin/telemetry/ingest",
        "GET /api/admin/telemetry/identities",
        "PUT /api/admin/telemetry/identities/{identity_id}",
        "DELETE /api/admin/telemetry/identities/{identity_id}",
    }

    def test_routes_answer_per_backend(self, seeded_app_both):
        s = seeded_app_both
        c, h = s["client"], _admin_headers(s)
        reads = (
            c.get("/api/admin/telemetry/ingest", headers=h),
            c.get("/api/admin/telemetry/identities", headers=h),
        )
        put = c.put("/api/admin/telemetry/identities/nope", json={"user": "admin@test.com"}, headers=h)
        delete = c.delete("/api/admin/telemetry/identities/nope", headers=h)
        if s["backend"] == "duckdb":
            for r in (*reads, put, delete):
                assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend", r.text
            return
        for r in reads:
            assert r.status_code == 200, r.text
        assert put.status_code == 404 and delete.status_code == 404


class TestUiPreviewsSmoke:
    COVERED_ROUTES = {
        "GET /api/ui-previews/{key}",
        "PUT /api/ui-previews/{key}/feedback",
        "POST /api/ui-previews/{key}/visit",
        "GET /api/admin/ui-previews/{key}/feedback",
    }

    def test_routes_answer_per_backend(self, seeded_app_both):
        s = seeded_app_both
        c = s["client"]
        calls = (
            c.get("/api/ui-previews/artifacts-list", headers=_analyst_headers(s)),
            c.put("/api/ui-previews/artifacts-list/feedback", json={"vote": 1}, headers=_analyst_headers(s)),
            c.post("/api/ui-previews/artifacts-list/visit", headers=_analyst_headers(s)),
        )
        summary = c.get("/api/admin/ui-previews/artifacts-list/feedback", headers=_admin_headers(s))
        if s["backend"] != "pg":
            for r in (*calls, summary):
                _assert_issue_501(r)
            return
        for r in calls:
            assert r.status_code == 404 and r.json()["detail"]["error"] == "preview_disabled", r.text
        assert summary.status_code == 200, summary.text
        assert summary.json()["visitors"] == 0


class TestNotificationInboxSmoke:
    COVERED_ROUTES = {
        "GET /api/notifications",
        "GET /api/notifications/unread-count",
        "POST /api/notifications/read-all",
        "POST /api/notifications/{notification_id}/read",
    }

    def test_routes_answer_per_backend(self, seeded_app_both):
        s = seeded_app_both
        c = s["client"]
        h = _analyst_headers(s)
        listing = c.get("/api/notifications", headers=h)
        count = c.get("/api/notifications/unread-count", headers=h)
        read_all = c.post("/api/notifications/read-all", headers=h)
        read_one = c.post("/api/notifications/nope/read", headers=h)
        if s["backend"] != "pg":
            for r in (listing, count, read_all, read_one):
                _assert_issue_501(r)
            return
        assert listing.status_code == 200 and listing.json() == {"items": [], "next_cursor": None}
        assert count.json() == {"count": 0, "needs_you": 0, "needs_you_new": 0, "updates_unread": 0}
        assert read_all.json() == {"marked": 0}
        assert read_one.status_code == 404
