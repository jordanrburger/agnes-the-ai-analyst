"""Structured per-branch outcome logging for the marketplace/Cowork handlers.

Production had zero application-level evidence about why a marketplace/Cowork
request produced no file (uvicorn.access is WARNING outside debug mode, and
the failure branches logged nothing). These tests pin one structured log
record per return branch in ``app/marketplace_server/router.py``.
"""

from __future__ import annotations

import json
import logging
import zipfile
import io
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _read_zip(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


@pytest.fixture
def logging_env(e2e_env, shared_app):
    """One granted plugin ('mkt/demo') + one ungranted user, wired for both
    /marketplace.zip and /marketplace/cowork/{name}.zip."""
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.users import UserRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_curated_subscriptions import (
        UserCuratedSubscriptionsRepository,
    )

    data_dir = e2e_env["data_dir"]
    d = data_dir / "marketplaces" / "mkt" / "plugins" / "demo"
    (d / ".claude-plugin").mkdir(parents=True)
    (d / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "demo", "version": "1.0.0"}), encoding="utf-8"
    )
    (d / "CLAUDE.md").write_text("ctx", encoding="utf-8")

    conn = get_system_db()
    try:
        t = datetime.now(timezone.utc)
        conn.execute(
            "INSERT INTO marketplace_registry (id, name, url, registered_at) VALUES (?,?,?,?)",
            ["mkt", "Market", "https://example.test/m.git", t],
        )
        raw = {"name": "demo", "version": "1.0.0", "description": "demo plugin"}
        conn.execute(
            "INSERT INTO marketplace_plugins (marketplace_id, name, version, raw, updated_at) VALUES (?,?,?,?,?)",
            ["mkt", "demo", "1.0.0", json.dumps(raw), t],
        )

        users = UserRepository(conn)
        users.create(id="admin1", email="admin@test.local", name="Admin")
        users.create(id="nope1", email="nope@test.local", name="Nope")

        ug = UserGroupsRepository(conn)
        ug.ensure_system("Admin", "system")
        ug.ensure_system("Everyone", "system")
        admin_gid = conn.execute("SELECT id FROM user_groups WHERE name='Admin'").fetchone()[0]

        ugm = UserGroupMembersRepository(conn)
        ugm.add_member("admin1", admin_gid, source="system_seed")

        rg = ResourceGrantsRepository(conn)
        rg.create(group_id=admin_gid, resource_type="marketplace_plugin", resource_id="mkt/demo")

        subs = UserCuratedSubscriptionsRepository(conn)
        subs.subscribe("admin1", "mkt", "demo")
    finally:
        conn.close()

    # The Cowork zip cache is process-wide and outlives a test, so a plugin
    # built by an earlier test would make the next one a cache hit.
    from app.marketplace_server import cowork_packager

    cowork_packager.invalidate_cache()

    return {
        "client": TestClient(shared_app),
        "admin_token": create_access_token("admin1", "admin@test.local"),
        "nope_token": create_access_token("nope1", "nope@test.local"),
    }


class TestMarketplaceZipLogging:
    def test_success_logs_bytes_and_build_ms(self, logging_env, caplog):
        c = logging_env["client"]
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            resp = c.get("/marketplace.zip", headers=_auth(logging_env["admin_token"]))
        assert resp.status_code == 200
        records = [r for r in caplog.records if r.name == "app.marketplace_server.router"]
        assert records, "no log record emitted for a successful /marketplace.zip"
        rec = records[-1]
        assert getattr(rec, "status", None) == 200
        assert getattr(rec, "user_id", None) == "admin1"
        assert isinstance(getattr(rec, "build_ms", None), (int, float))
        assert isinstance(getattr(rec, "bytes", None), int)
        assert getattr(rec, "bytes") == len(resp.content)

    def test_304_logs_status_not_as_failure(self, logging_env, caplog):
        c = logging_env["client"]
        headers = _auth(logging_env["admin_token"])
        first = c.get("/marketplace.zip", headers=headers)
        etag = first.headers["etag"].strip('"')
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            second = c.get(
                "/marketplace.zip",
                headers={**headers, "If-None-Match": f'"{etag}"'},
            )
        assert second.status_code == 304
        records = [r for r in caplog.records if r.name == "app.marketplace_server.router"]
        assert records
        rec = records[-1]
        assert getattr(rec, "status", None) == 304


class TestCoworkZipLogging:
    def test_plugin_not_found_logs_grant_set_size(self, logging_env, caplog):
        c = logging_env["client"]
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            resp = c.get(
                "/marketplace/cowork/mkt-nonexistent.zip",
                headers=_auth(logging_env["admin_token"]),
            )
        assert resp.status_code == 404
        records = [r for r in caplog.records if r.name == "app.marketplace_server.router"]
        assert records
        rec = records[-1]
        assert getattr(rec, "status", None) == 404
        assert getattr(rec, "user_id", None) == "admin1"
        # admin1 has exactly one grant ('mkt/demo') in this fixture.
        assert getattr(rec, "plugin_count", None) == 1

    def test_plugin_not_found_for_user_without_grants(self, logging_env, caplog):
        c = logging_env["client"]
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            resp = c.get(
                "/marketplace/cowork/mkt-demo.zip",
                headers=_auth(logging_env["nope_token"]),
            )
        assert resp.status_code == 404
        records = [r for r in caplog.records if r.name == "app.marketplace_server.router"]
        assert records
        rec = records[-1]
        assert getattr(rec, "plugin_count", None) == 0

    def test_cowork_zip_error_logs_which_cap_exceeded(self, logging_env, caplog, monkeypatch):
        from app.marketplace_server import cowork_packager

        def _boom(plugin):
            raise cowork_packager.CoworkZipError("plugin exceeds Cowork's 5000-file cap (6000 files)")

        monkeypatch.setattr(cowork_packager, "get_cowork_zip_with_stats", _boom)

        c = logging_env["client"]
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            resp = c.get(
                "/marketplace/cowork/mkt-demo.zip",
                headers=_auth(logging_env["admin_token"]),
            )
        assert resp.status_code == 422
        records = [r for r in caplog.records if r.name == "app.marketplace_server.router"]
        assert records
        rec = records[-1]
        assert getattr(rec, "status", None) == 422
        assert "5000-file cap" in getattr(rec, "reason", "")

    def test_success_logs_cache_hit_and_bytes(self, logging_env, caplog):
        c = logging_env["client"]
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            resp = c.get(
                "/marketplace/cowork/mkt-demo.zip",
                headers=_auth(logging_env["admin_token"]),
            )
        assert resp.status_code == 200
        records = [r for r in caplog.records if r.name == "app.marketplace_server.router"]
        assert records
        rec = records[-1]
        assert getattr(rec, "status", None) == 200
        assert getattr(rec, "prefixed_name", None) == "mkt-demo"
        assert getattr(rec, "bytes", None) == len(resp.content)
        assert isinstance(getattr(rec, "build_ms", None), (int, float))
        assert getattr(rec, "cache_hit", None) is False

    def test_304_logs_status(self, logging_env, caplog):
        c = logging_env["client"]
        headers = _auth(logging_env["admin_token"])
        first = c.get("/marketplace/cowork/mkt-demo.zip", headers=headers)
        etag = first.headers["etag"].strip('"')
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            second = c.get(
                "/marketplace/cowork/mkt-demo.zip",
                headers={**headers, "If-None-Match": f'"{etag}"'},
            )
        assert second.status_code == 304
        records = [r for r in caplog.records if r.name == "app.marketplace_server.router"]
        assert records
        rec = records[-1]
        assert getattr(rec, "status", None) == 304


class TestSlowBuildWarning:
    def test_slow_cowork_build_logs_warning(self, logging_env, caplog, monkeypatch):
        import time as _time

        from app.marketplace_server import cowork_packager
        from app.marketplace_server import router as router_mod

        real = cowork_packager.get_cowork_zip_with_stats

        def _slow(plugin):
            _time.sleep(0.01)
            return real(plugin)

        monkeypatch.setattr(cowork_packager, "get_cowork_zip_with_stats", _slow)
        # 0 s threshold: any measurable build is "slow", so the test pins the
        # branch rather than a wall-clock duration.
        monkeypatch.setattr(router_mod, "SLOW_BUILD_THRESHOLD_SECONDS", 0.0)

        c = logging_env["client"]
        with caplog.at_level(logging.WARNING, logger="app.marketplace_server.router"):
            resp = c.get(
                "/marketplace/cowork/mkt-demo.zip",
                headers=_auth(logging_env["admin_token"]),
            )
        assert resp.status_code == 200
        warnings = [
            r
            for r in caplog.records
            if r.name == "app.marketplace_server.router" and r.levelno == logging.WARNING
        ]
        assert warnings, "no WARNING logged for a slow Cowork build"
        rec = warnings[-1]
        assert getattr(rec, "cache_hit", None) is False
        assert getattr(rec, "build_ms", 0) > 0
