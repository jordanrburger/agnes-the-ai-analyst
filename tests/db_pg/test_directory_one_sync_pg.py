from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
import yaml

from ._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

OKTA_HOST = "lumen.okta.example"


def _settings(tmp_path, *, sync=True, okta_mode="user", sources=None) -> None:
    from app import instance_config

    directory: dict = {"sync": {"enabled": sync}}
    if sources:
        directory["sources"] = sources
    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump(
            {
                "features": {"people": True, "google_group_source": True},
                "directory": directory,
                "group_sources": {
                    "entra": {"enabled": True, "tenant_id": "t", "client_id": "c"},
                    "okta": {"enabled": True, "domain": OKTA_HOST, "client_id": "0oaLumen", "mode": okta_mode},
                    "google": {"enabled": True, "subject": "admin@lumen-labs.example"},
                },
            }
        )
    )
    instance_config._instance_config = None


@pytest.fixture
def one_sync(tmp_path, monkeypatch, pg_engine):
    from app.auth import group_resync

    group_resync._reset_for_tests()
    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _settings(tmp_path)
    yield pg_engine
    group_resync._reset_for_tests()


def _audit_actions(engine) -> dict[str, int]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT action, count(*) FROM audit_log WHERE action LIKE 'directory.permission_%' GROUP BY action")
        ).all()
    return {action: count for action, count in rows}


def test_a_missing_permission_is_stored_and_audited_once_per_provider_and_cleared_by_a_good_read(one_sync):
    from app.auth.directory_sync import permission
    from src.directory.sync import MISSING_SCOPE
    from src.repositories import directory_repo

    for _ in range(3):
        permission.note_missing_permission("google", MISSING_SCOPE["google"])
    assert directory_repo().sync_header("sync:google")["missing_scope"] == MISSING_SCOPE["google"]
    permission.note_missing_permission("google", None)
    permission.note_missing_permission("google", None)
    assert directory_repo().sync_header("sync:google")["missing_scope"] is None
    assert _audit_actions(one_sync) == {"directory.permission_missing": 1, "directory.permission_granted": 1}


def test_a_profile_read_error_never_moves_the_company_wide_clock(one_sync):
    from app.auth.directory_sync import permission, sweep
    from src.repositories import directory_repo

    permission.note_person_error("okta", "network", "connect timeout")
    header = directory_repo().sync_header("sync:okta")
    assert (header["person_error"], header["person_error_detail"]) == ("network", "connect timeout")
    assert header["last_error_at"] is None and header["last_sweep_at"] is None
    assert sweep.due("okta", header, datetime.now(UTC)) is True
    permission.note_person_error("okta", None)
    assert directory_repo().sync_header("sync:okta")["person_error"] is None


def test_a_failed_pass_and_a_finished_pass_keep_the_permission_record_in_step(one_sync):
    from app.auth.directory_sync import sweep
    from src.directory.sync import ListingError
    from src.repositories import directory_repo

    sweep._record_error("okta", ListingError("scope_not_granted", "okta.users.read", "no scope"))
    header = directory_repo().sync_header("sync:okta")
    assert (header["last_error"], header["missing_scope"]) == ("scope_not_granted", "okta.users.read")
    assert header["last_error_at"] is not None
    sweep._record_error("okta", ListingError("network", None, "down"))
    assert directory_repo().sync_header("sync:okta")["missing_scope"] == "okta.users.read"
