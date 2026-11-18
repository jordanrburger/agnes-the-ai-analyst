from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml
from cryptography.fernet import Fernet

from tests._fake_okta import FakeOkta

from ._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

OKTA_HOST = "lumen.okta.example"
OKTA_CLIENT_ID = "0oaLumen"
alice = {"id": "u-alice", "email": "alice@example.com"}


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
                    "okta": {
                        "enabled": True,
                        "domain": OKTA_HOST,
                        "client_id": OKTA_CLIENT_ID,
                        "membership_mode": okta_mode,
                        "group_prefix": "agnes-",
                    },
                    "google": {"enabled": True, "subject": "admin@lumen-labs.example"},
                },
            }
        )
    )
    instance_config._instance_config = None


def _fake_okta(public_jwk: dict) -> FakeOkta:
    fake = FakeOkta(domain=OKTA_HOST, client_id=OKTA_CLIENT_ID, public_jwk=public_jwk)
    for okta_id, login in (("00u1", "alice@example.com"), ("00u2", "bob@example.com"), ("00u3", "carol@example.com")):
        fake.add_user(okta_id, login)
    fake.group_names = {"00g1": "agnes-finance", "00g2": "other"}
    fake.group_members = {"00g1": ["00u1", "00u2"], "00g2": ["00u3"]}
    for group_id, members in fake.group_members.items():
        for okta_id in members:
            fake.set_groups(okta_id, [(group_id, fake.group_names[group_id], "OKTA_GROUP")])
    return fake


@pytest.fixture
def one_sync(tmp_path, monkeypatch, pg_engine):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    from app.auth import group_resync
    from app.auth.group_sources import okta, okta_config, okta_keys
    from app.auth.group_sources.okta_client import OktaClient
    from src.repositories import google_group_sync_state_repo, system_secrets_repo, users_repo

    group_resync._reset_for_tests()
    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _settings(tmp_path)
    pem = okta_keys.generate_signing_key()
    system_secrets_repo().upsert(okta_config.VAULT_KEY, pem)
    fake = _fake_okta(okta_keys.public_jwk(pem))
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))
    users_repo().create(id=alice["id"], email=alice["email"], name="Alice")
    google_group_sync_state_repo().mark_google_sign_in(alice["id"])
    yield SimpleNamespace(engine=pg_engine, tmp_path=tmp_path, okta=fake)
    okta.set_client_factory(None)
    group_resync._reset_for_tests()


def _refresh(user: dict, source: str) -> str:
    from app.auth import group_resync

    return group_resync.resync_user(user["id"], user["email"], min_age_seconds=0, trigger="freshness", source=source)


def _okta_key() -> str:
    from app.auth.group_sources import okta_config

    key = okta_config.signing_key_pem()
    assert key
    return key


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
    assert _audit_actions(one_sync.engine) == {"directory.permission_missing": 1, "directory.permission_granted": 1}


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


def test_the_pass_and_group_sync_share_one_okta_client_and_token(one_sync):
    from app.auth.directory_sync import sweep
    from app.auth.group_sources import okta, okta_config

    assert _refresh(alice, "okta_sync") == "applied"
    tally = sweep.sweep_provider("okta")
    assert (tally["read"], tally["failed"]) == (3, 0)
    assert _refresh(alice, "okta_sync") == "applied"
    assert one_sync.okta.calls.count("POST /oauth2/v1/token") <= 2
    assert okta.directory_client(okta_config.load(), _okta_key()) is okta._client(okta_config.load(), _okta_key())


def test_a_pass_between_two_group_mode_refreshes_keeps_the_group_client_and_its_membership_cache(one_sync):
    from app.auth.directory_sync import sweep
    from app.auth.group_sources import okta, okta_config

    _settings(one_sync.tmp_path, okta_mode="group")
    assert _refresh(alice, "okta_sync") == "applied"
    assert sweep.sweep_provider("okta")["failed"] == 0
    assert _refresh(alice, "okta_sync") == "applied"
    assert one_sync.okta.calls.count("GET /api/v1/groups/00g1/users") == 1
    assert okta.directory_client(okta_config.load(), _okta_key()) is not okta._client(okta_config.load(), _okta_key())


def test_a_cached_okta_directory_client_is_handed_out_while_its_token_request_is_in_flight(one_sync):
    import threading

    from app.auth.group_sources import okta, okta_config

    _settings(one_sync.tmp_path, okta_mode="group")
    cfg = okta_config.load()
    client = okta.directory_client(cfg, _okta_key())
    handed: list = []
    with client._lock:
        worker = threading.Thread(target=lambda: handed.append(okta.directory_client(cfg, _okta_key())), daemon=True)
        worker.start()
        worker.join(timeout=5)
        assert handed == [client]
