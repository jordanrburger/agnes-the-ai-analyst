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


_LOGGER = "app.marketplace_server.router"


def _outcomes(caplog, message: str):
    """The outcome records for one branch.

    Filtered by message, not just by logger: the handlers promise exactly ONE
    outcome record per return branch, and ``records[-1]`` would accept a
    duplicate (or an unrelated later record that happens to carry matching
    fields) without noticing.
    """
    return [r for r in caplog.records if r.name == _LOGGER and r.getMessage() == message]


def _one(caplog, message: str):
    recs = _outcomes(caplog, message)
    assert len(recs) == 1, f"expected exactly one {message!r} record, got {len(recs)}"
    return recs[0]


class TestMarketplaceZipLogging:
    def test_success_logs_bytes_and_build_ms(self, logging_env, caplog):
        c = logging_env["client"]
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            resp = c.get("/marketplace.zip", headers=_auth(logging_env["admin_token"]))
        assert resp.status_code == 200
        rec = _one(caplog, "marketplace_zip served")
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
        caplog.clear()  # drop the priming request's own outcome record
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            second = c.get(
                "/marketplace.zip",
                headers={**headers, "If-None-Match": f'"{etag}"'},
            )
        assert second.status_code == 304
        rec = _one(caplog, "marketplace_zip not modified")
        assert getattr(rec, "status", None) == 304
        # A revalidation must not also emit the "served" record.
        assert not _outcomes(caplog, "marketplace_zip served")


class TestCoworkZipLogging:
    def test_plugin_not_found_logs_grant_set_size(self, logging_env, caplog):
        c = logging_env["client"]
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            resp = c.get(
                "/marketplace/cowork/mkt-nonexistent.zip",
                headers=_auth(logging_env["admin_token"]),
            )
        assert resp.status_code == 404
        rec = _one(caplog, "cowork_plugin_zip not found")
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
        rec = _one(caplog, "cowork_plugin_zip not found")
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
        rec = _one(caplog, "cowork_plugin_zip build rejected")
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
        rec = _one(caplog, "cowork_plugin_zip served")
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
        caplog.clear()  # drop the priming request's own outcome record
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            second = c.get(
                "/marketplace/cowork/mkt-demo.zip",
                headers={**headers, "If-None-Match": f'"{etag}"'},
            )
        assert second.status_code == 304
        rec = _one(caplog, "cowork_plugin_zip not modified")
        assert getattr(rec, "status", None) == 304
        assert not _outcomes(caplog, "cowork_plugin_zip served")


class TestSlowBuildWarning:
    def test_slow_cowork_build_logs_warning(self, logging_env, caplog, monkeypatch):
        from types import SimpleNamespace

        from app.marketplace_server import cowork_packager
        from app.marketplace_server import router as router_mod

        real = cowork_packager.get_cowork_zip_with_stats
        clock = [1000.0]

        def _slow(plugin):
            clock[0] += router_mod.SLOW_BUILD_THRESHOLD_SECONDS + 1.0
            return real(plugin)

        monkeypatch.setattr(cowork_packager, "get_cowork_zip_with_stats", _slow)
        monkeypatch.setattr(router_mod, "time", SimpleNamespace(monotonic=lambda: clock[0]))

        c = logging_env["client"]
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            resp = c.get(
                "/marketplace/cowork/mkt-demo.zip",
                headers=_auth(logging_env["admin_token"]),
            )
        assert resp.status_code == 200
        rec = _one(caplog, "cowork_plugin_zip slow build")
        assert rec.levelno == logging.WARNING
        assert getattr(rec, "cache_hit", None) is False
        assert getattr(rec, "build_ms", 0) == (router_mod.SLOW_BUILD_THRESHOLD_SECONDS + 1.0) * 1000
        # The warning is additional to — not instead of — the outcome record.
        assert _one(caplog, "cowork_plugin_zip served").levelno == logging.INFO


class TestMarketplaceInfoLogging:
    def test_info_logs_outcome_record(self, logging_env, caplog):
        c = logging_env["client"]
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            resp = c.get("/marketplace/info", headers=_auth(logging_env["admin_token"]))
        assert resp.status_code == 200
        rec = _one(caplog, "marketplace_info served")
        assert getattr(rec, "status", None) == 200
        assert getattr(rec, "user_id", None) == "admin1"
        assert isinstance(getattr(rec, "build_ms", None), (int, float))
        assert getattr(rec, "plugin_count", None) == resp.json()["plugin_count"]


class TestSafeLogName:
    """The only point where a raw, unvalidated path param enters a log line."""

    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("mkt-demo", "mkt-demo"),
            ("mkt\rdemo", "mktdemo"),
            ("mkt\ndemo", "mktdemo"),
            ("mkt\tdemo", "mktdemo"),
            ("mkt\x00demo", "mktdemo"),
            ("mkt\x1bdemo", "mktdemo"),
            # A forged second log line must not survive sanitization.
            ('a\r\n{"severity": "ERROR"}', 'a{"severity": "ERROR"}'),
        ],
    )
    def test_control_characters_are_stripped(self, raw, expected):
        from app.marketplace_server.router import _safe_log_name

        assert _safe_log_name(raw) == expected

    def test_length_is_bounded(self):
        from app.marketplace_server.router import _MAX_LOGGED_NAME_CHARS, _safe_log_name

        out = _safe_log_name("x" * (_MAX_LOGGED_NAME_CHARS + 500))
        assert len(out) == _MAX_LOGGED_NAME_CHARS


class TestCacheHitReporting:
    def test_second_request_is_logged_as_a_cache_hit(self, logging_env, caplog):
        """A regression here would silently label every cached download a
        fresh build, which is exactly the number an operator would trust."""
        c = logging_env["client"]
        headers = _auth(logging_env["admin_token"])
        with caplog.at_level(logging.INFO, logger="app.marketplace_server.router"):
            first = c.get("/marketplace/cowork/mkt-demo.zip", headers=headers)
            assert first.status_code == 200
            assert _one(caplog, "cowork_plugin_zip served").cache_hit is False
            caplog.clear()
            second = c.get("/marketplace/cowork/mkt-demo.zip", headers=headers)
        assert second.status_code == 200
        assert second.content == first.content
        assert _one(caplog, "cowork_plugin_zip served").cache_hit is True
