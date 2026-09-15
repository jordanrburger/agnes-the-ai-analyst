"""``POST /api/admin/publications/gc`` (Task 8, spec §6, §18).

A thin enqueue: three ``publications-*`` job kinds, admin-gated, self-gated
on ``publications.enabled``. Backend-agnostic (``jobs_repo()`` is a frozen
dual-backend pair, A3), so this exercises the default ``seeded_app`` fixture
(DuckDB) — no Postgres bootstrap needed for the route itself.
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable_publications(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.instance_config.publications_config",
        lambda: {
            "enabled": True,
            "host": "hub.agnes.example.com",
            "external_access": "allow",
            "default_visibility": "instance",
            "reader_menu_default": True,
            "upload_grace_seconds": 900,
            "invitation_ttl_days": 90,
        },
    )


class TestTriggerPublicationsGc:
    def test_admin_enqueues_three_jobs(self, seeded_app, monkeypatch):
        _enable_publications(monkeypatch)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post("/api/admin/publications/gc", headers=_auth(token))

        assert resp.status_code == 202
        body = resp.json()
        assert body["status"] == "queued"
        assert set(body["jobs"]) == {
            "publications-blob-delete",
            "publications-reserved-expire",
            "publications-reconcile",
        }
        assert all(isinstance(job_id, str) and job_id for job_id in body["jobs"].values())

    def test_non_admin_blocked(self, seeded_app, monkeypatch):
        _enable_publications(monkeypatch)
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]

        resp = c.post("/api/admin/publications/gc", headers=_auth(token))

        assert resp.status_code == 403

    def test_unauth_blocked(self, seeded_app, monkeypatch):
        _enable_publications(monkeypatch)
        c = seeded_app["client"]

        resp = c.post("/api/admin/publications/gc")

        assert resp.status_code == 401

    def test_skips_when_publications_disabled(self, seeded_app, monkeypatch):
        monkeypatch.setattr(
            "app.instance_config.publications_config",
            lambda: {"enabled": False, "host": ""},
        )
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post("/api/admin/publications/gc", headers=_auth(token))

        assert resp.status_code == 202
        assert resp.json() == {"status": "skipped", "reason": "publications_disabled"}

    def test_repeated_calls_same_day_dedupe(self, seeded_app, monkeypatch):
        """Idempotency-keyed per kind+day: a second trigger the same day
        returns the SAME job ids rather than piling up duplicate sweeps."""
        _enable_publications(monkeypatch)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        first = c.post("/api/admin/publications/gc", headers=_auth(token)).json()
        second = c.post("/api/admin/publications/gc", headers=_auth(token)).json()

        assert first["jobs"] == second["jobs"]
