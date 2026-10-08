"""``POST /api/admin/artifacts/gc`` (Task 8, spec §6, §18).

A thin enqueue: three ``artifacts-*`` job kinds, admin-gated, self-gated
on ``artifacts.enabled``. Backend-agnostic (``jobs_repo()`` is a frozen
dual-backend pair, A3), so this exercises the default ``seeded_app`` fixture
(DuckDB) — no Postgres bootstrap needed for the route itself.
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable_artifacts(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {
            "enabled": True,
            "host": "hub.agnes.example.com",
            "external_access": "allow",
            "default_visibility": "instance",
            "reader_menu_default": True,
            "upload_grace_seconds": 900,
        },
    )


class TestTriggerArtifactsGc:
    def test_admin_enqueues_the_gc_jobs(self, seeded_app, monkeypatch):
        _enable_artifacts(monkeypatch)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post("/api/admin/artifacts/gc", headers=_auth(token))

        assert resp.status_code == 202
        body = resp.json()
        assert body["status"] == "queued"
        assert set(body["jobs"]) == {
            "artifacts-blob-delete",
            "artifacts-reserved-expire",
            "artifacts-reconcile",
            "artifacts-index",
        }
        assert all(isinstance(job_id, str) and job_id for job_id in body["jobs"].values())

    def test_non_admin_blocked(self, seeded_app, monkeypatch):
        _enable_artifacts(monkeypatch)
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]

        resp = c.post("/api/admin/artifacts/gc", headers=_auth(token))

        assert resp.status_code == 403

    def test_unauth_blocked(self, seeded_app, monkeypatch):
        _enable_artifacts(monkeypatch)
        c = seeded_app["client"]

        resp = c.post("/api/admin/artifacts/gc")

        assert resp.status_code == 401

    def test_skips_when_artifacts_disabled(self, seeded_app, monkeypatch):
        monkeypatch.setattr(
            "app.instance_config.artifacts_config",
            lambda: {"enabled": False, "host": ""},
        )
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post("/api/admin/artifacts/gc", headers=_auth(token))

        assert resp.status_code == 202
        assert resp.json() == {"status": "skipped", "reason": "artifacts_disabled"}

    def test_repeated_calls_same_day_dedupe(self, seeded_app, monkeypatch):
        """Idempotency-keyed per kind+day: a second trigger the same day
        returns the SAME job ids rather than piling up duplicate sweeps."""
        _enable_artifacts(monkeypatch)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        first = c.post("/api/admin/artifacts/gc", headers=_auth(token)).json()
        second = c.post("/api/admin/artifacts/gc", headers=_auth(token)).json()

        assert first["jobs"] == second["jobs"]
