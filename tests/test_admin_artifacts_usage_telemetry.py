"""``/api/admin/artifacts/usage-telemetry/*`` — vault headers (write-only),
"Send test" and the delivery-health status (design 2026-09-26 §2, Task 4).

Headers endpoints need no Postgres (``system_secrets_repo()`` is a
dual-backend vault, same as ``/api/admin/slack-secrets``). The test and
status endpoints resolve ``artifacts_repo()`` (Postgres-only, A3 ratchet) —
exercised here with the DuckDB fail-clean 501 contract (no override) AND
with ``artifacts_repo`` dependency-overridden to an in-memory fake for the
success paths, same technique ``tests/test_artifacts_api.py`` documents.
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.api.artifacts_usage_telemetry_admin import _repo
from app.secrets_vault import _reset_ephemeral_key_for_tests


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class _FakeArtifactsRepo:
    def __init__(self) -> None:
        self.backlog = {"count": 0, "oldest_pending_at": None}
        self.state = {
            "last_success_at": None,
            "last_error": None,
            "paused": False,
            "consecutive_exhausted_batches": 0,
            "rejected_records": 0,
        }
        self.counters: dict[tuple[str, str], int] = {}

    class _FakeConn:
        pass

    class _FakeTxn:
        def __enter__(self_inner):
            return _FakeArtifactsRepo._FakeConn()

        def __exit__(self_inner, *exc):
            return False

    class _FakeEngine:
        def begin(self):
            return _FakeArtifactsRepo._FakeTxn()

    @property
    def engine(self):
        return self._FakeEngine()

    def bump_counter(self, conn, scope, key, bucket):
        k = (scope, key, bucket)
        self.counters[k] = self.counters.get(k, 0) + 1
        return self.counters[k]

    def usage_events_backlog(self):
        return dict(self.backlog)

    def usage_telemetry_state(self):
        return dict(self.state)

    def record_usage_telemetry_rejected(self, *, count, error):
        self.state["rejected_records"] = self.state.get("rejected_records", 0) + count
        self.state["last_error"] = error
        return dict(self.state)

    def set_usage_telemetry_state(self, **fields):
        clear_error = fields.pop("clear_error", False)
        if clear_error:
            self.state["last_error"] = None
        for k, v in fields.items():
            if v is not None:
                self.state[k] = v
        return dict(self.state)


@pytest.fixture
def fake_repo(seeded_app):
    repo = _FakeArtifactsRepo()
    app = seeded_app["client"].app
    app.dependency_overrides[_repo] = lambda: repo
    yield repo
    app.dependency_overrides.pop(_repo, None)


# ---------------------------------------------------------------------------
# Vault headers
# ---------------------------------------------------------------------------


def test_get_headers_requires_admin(seeded_app):
    r = seeded_app["client"].get(
        "/api/admin/artifacts/usage-telemetry/headers", headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 403


def test_headers_absent_by_default(seeded_app):
    r = seeded_app["client"].get(
        "/api/admin/artifacts/usage-telemetry/headers", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"has_value": False}


def test_set_headers_rejects_empty(seeded_app):
    r = seeded_app["client"].put(
        "/api/admin/artifacts/usage-telemetry/headers",
        headers=_auth(seeded_app["admin_token"]),
        json={"value": ""},
    )
    assert r.status_code == 400


def test_set_headers_rejects_crlf_without_echoing_value(seeded_app):
    r = seeded_app["client"].put(
        "/api/admin/artifacts/usage-telemetry/headers",
        headers=_auth(seeded_app["admin_token"]),
        json={"value": "Authorization=super-secret-token%0D%0AX-Evil:%201"},
    )
    assert r.status_code == 422, r.text
    assert "super-secret-token" not in r.text
    assert "X-Evil" not in r.text
    assert r.json()["detail"] == "invalid auth header in vault"


def test_set_headers_rejects_crlf_writes_nothing(seeded_app):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    client.put(
        "/api/admin/artifacts/usage-telemetry/headers",
        headers=admin,
        json={"value": "Authorization=secret%0D%0AX-Evil:%201"},
    )
    r = client.get("/api/admin/artifacts/usage-telemetry/headers", headers=admin)
    assert r.json() == {"has_value": False}


def test_set_headers_rejects_non_token_key(seeded_app):
    r = seeded_app["client"].put(
        "/api/admin/artifacts/usage-telemetry/headers",
        headers=_auth(seeded_app["admin_token"]),
        json={"value": "bad key=value"},
    )
    assert r.status_code == 422, r.text


def test_set_then_status_reports_presence_never_value(seeded_app):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    r = client.put(
        "/api/admin/artifacts/usage-telemetry/headers", headers=admin, json={"value": "Authorization=Bearer tok"}
    )
    assert r.status_code == 204, r.text

    r = client.get("/api/admin/artifacts/usage-telemetry/headers", headers=admin)
    assert r.status_code == 200
    assert r.json() == {"has_value": True}
    assert "tok" not in r.text
    assert "Authorization" not in r.text


def test_delete_clears(seeded_app):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    client.put("/api/admin/artifacts/usage-telemetry/headers", headers=admin, json={"value": "k=v"})
    r = client.delete("/api/admin/artifacts/usage-telemetry/headers", headers=admin)
    assert r.status_code == 204
    r = client.get("/api/admin/artifacts/usage-telemetry/headers", headers=admin)
    assert r.json() == {"has_value": False}


def test_set_headers_writes_an_audit_row_with_no_value_in_params(seeded_app):
    from src.repositories import audit_repo

    admin = _auth(seeded_app["admin_token"])
    seeded_app["client"].put(
        "/api/admin/artifacts/usage-telemetry/headers", headers=admin, json={"value": "k=super-secret-value"}
    )
    rows, _ = audit_repo().query(action="artifact.usage_telemetry.headers.set", limit=20)
    assert rows
    assert "super-secret-value" not in str(rows[0].get("params") or {})


# ---------------------------------------------------------------------------
# DuckDB fail-clean contract — no override, hits the REAL PG-only repos
# ---------------------------------------------------------------------------


def test_status_is_typed_501_on_duckdb_backend(seeded_app):
    r = seeded_app["client"].get(
        "/api/admin/artifacts/usage-telemetry/status", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"


def test_test_endpoint_is_typed_501_on_duckdb_backend(seeded_app):
    r = seeded_app["client"].post("/api/admin/artifacts/usage-telemetry/test", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"


# ---------------------------------------------------------------------------
# Status — fake repo
# ---------------------------------------------------------------------------


def test_status_requires_admin(seeded_app, fake_repo):
    r = seeded_app["client"].get(
        "/api/admin/artifacts/usage-telemetry/status", headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 403


def test_status_shape_when_disabled_and_empty(seeded_app, fake_repo, monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"usage_telemetry": {"enabled": False, "endpoint": ""}},
    )
    r = seeded_app["client"].get(
        "/api/admin/artifacts/usage-telemetry/status", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is False
    assert body["endpoint_host"] is None
    assert body["headers_set"] is False
    assert body["backlog"] == 0
    assert body["oldest_pending_at"] is None
    assert body["last_success_at"] is None
    assert body["last_error"] is None
    assert body["paused"] is False


def test_status_reports_endpoint_host_backlog_and_state(seeded_app, fake_repo, monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"usage_telemetry": {"enabled": True, "endpoint": "https://collector.example.com/v1/logs"}},
    )
    fake_repo.backlog = {"count": 3, "oldest_pending_at": "2026-09-26T10:00:00+00:00"}
    fake_repo.state = {
        "last_success_at": "2026-09-25T00:00:00+00:00",
        "last_error": "connection refused",
        "paused": True,
        "consecutive_exhausted_batches": 5,
    }
    r = seeded_app["client"].get(
        "/api/admin/artifacts/usage-telemetry/status", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is True
    assert body["endpoint_host"] == "collector.example.com"
    assert body["backlog"] == 3
    assert body["oldest_pending_at"] == "2026-09-26T10:00:00Z"
    assert body["last_error"] == "connection refused"
    assert body["paused"] is True


def test_status_reports_cumulative_rejected_records(seeded_app, fake_repo, monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"usage_telemetry": {"enabled": True, "endpoint": "https://collector.example.com/v1/logs"}},
    )
    fake_repo.state["rejected_records"] = 7
    r = seeded_app["client"].get(
        "/api/admin/artifacts/usage-telemetry/status", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 200, r.text
    assert r.json()["rejected_records"] == 7


# ---------------------------------------------------------------------------
# Send test — fake repo + fake sender
# ---------------------------------------------------------------------------


def test_test_requires_admin(seeded_app, fake_repo):
    r = seeded_app["client"].post(
        "/api/admin/artifacts/usage-telemetry/test", headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 403


def test_test_success_clears_error_and_unpauses(seeded_app, fake_repo, monkeypatch):
    fake_repo.state["last_error"] = "old error"
    fake_repo.state["paused"] = True
    monkeypatch.setattr(
        "src.artifacts.usage_telemetry.send_batch",
        lambda payload: {"status_code": 202, "ok": True, "error": None, "duration_ms": 12},
    )
    r = seeded_app["client"].post("/api/admin/artifacts/usage-telemetry/test", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"status_code": 202, "ok": True, "error": None, "duration_ms": 12}
    assert fake_repo.state["last_error"] is None
    assert fake_repo.state["paused"] is False
    assert fake_repo.state["last_success_at"] is not None


def test_test_partial_success_is_a_failed_test_that_does_not_unpause(seeded_app, fake_repo, monkeypatch):
    """Devin 4113370425: a test whose only record the collector rejected
    did not pass — ok=false with the collector's reason, and a paused flush
    stays paused."""
    fake_repo.state["paused"] = True
    monkeypatch.setattr(
        "src.artifacts.usage_telemetry.send_batch",
        lambda payload: {
            "status_code": 200,
            "ok": True,
            "error": None,
            "duration_ms": 3,
            "rejected_records": 1,
            "rejection_error": "the collector rejected 1 record(s): bad attr",
        },
    )
    r = seeded_app["client"].post("/api/admin/artifacts/usage-telemetry/test", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["status_code"] == 200
    assert body["error"] == "the collector rejected 1 record(s): bad attr"
    assert fake_repo.state["rejected_records"] == 1
    assert fake_repo.state["last_error"] == "the collector rejected 1 record(s): bad attr"
    assert fake_repo.state["paused"] is True
    assert fake_repo.state["last_success_at"] is None


def test_test_failure_records_error_without_raising(seeded_app, fake_repo, monkeypatch):
    monkeypatch.setattr(
        "src.artifacts.usage_telemetry.send_batch",
        lambda payload: {"status_code": None, "ok": False, "error": "connection refused", "duration_ms": 5},
    )
    r = seeded_app["client"].post("/api/admin/artifacts/usage-telemetry/test", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["error"] == "connection refused"
    assert fake_repo.state["last_error"] == "connection refused"


def test_test_never_leaks_a_bad_vault_header_end_to_end(seeded_app, fake_repo, monkeypatch):
    """A row written directly against the vault (bypassing the PUT
    endpoint's validation) must still not leak through ``/test`` — the
    real ``send_batch``/``_post_otlp`` path, not a mocked one."""
    from src.repositories import system_secrets_repo

    system_secrets_repo().upsert(
        "artifacts/usage_telemetry_headers", "Authorization=super-secret-token%0D%0AX-Evil:%201"
    )
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"usage_telemetry": {"endpoint": "https://collector.example.com/v1/logs"}},
    )
    r = seeded_app["client"].post("/api/admin/artifacts/usage-telemetry/test", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["error"] == "invalid auth header in vault"
    assert "super-secret-token" not in r.text
    assert "X-Evil" not in r.text
    assert fake_repo.state["last_error"] == "invalid auth header in vault"


def test_test_rate_limited_after_cap(seeded_app, fake_repo, monkeypatch):
    monkeypatch.setattr(
        "src.artifacts.usage_telemetry.send_batch",
        lambda payload: {"status_code": 202, "ok": True, "error": None, "duration_ms": 1},
    )
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    for _ in range(20):
        r = client.post("/api/admin/artifacts/usage-telemetry/test", headers=admin)
        assert r.status_code == 200, r.text
    r = client.post("/api/admin/artifacts/usage-telemetry/test", headers=admin)
    assert r.status_code == 429


def test_test_writes_an_audit_row(seeded_app, fake_repo, monkeypatch):
    from src.repositories import audit_repo

    monkeypatch.setattr(
        "src.artifacts.usage_telemetry.send_batch",
        lambda payload: {"status_code": 202, "ok": True, "error": None, "duration_ms": 1},
    )
    seeded_app["client"].post("/api/admin/artifacts/usage-telemetry/test", headers=_auth(seeded_app["admin_token"]))
    rows, _ = audit_repo().query(action="artifact.usage_telemetry.test", limit=20)
    assert rows


def test_data_approvals_are_typed_501_on_duckdb_backend(seeded_app, monkeypatch):
    monkeypatch.setattr("src.artifacts.audience.data_approvals_enabled", lambda: True)
    admin = _auth(seeded_app["admin_token"])
    body = {"artifact_id": "a", "user_ids": ["u"], "expected_tables": "x"}
    for r in (
        seeded_app["client"].get("/api/admin/artifact-data-approvals", headers=admin),
        seeded_app["client"].post("/api/admin/artifact-data-approvals", json=body, headers=admin),
        seeded_app["client"].post("/api/admin/artifact-data-approvals/a/revoke", json={}, headers=admin),
    ):
        assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"
