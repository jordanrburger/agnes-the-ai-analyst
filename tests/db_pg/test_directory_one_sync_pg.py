from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml
from cryptography.fernet import Fernet
from google.auth.exceptions import DefaultCredentialsError, RefreshError, TransportError

from scripts.dev.directory_mocks.state import Mock
from scripts.dev.directory_mocks.transport import mock_client
from src.directory.sync import MISSING_SCOPE
from tests._fake_okta import FakeOkta

from ._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

OKTA_HOST = "lumen.okta.example"
OKTA_CLIENT_ID = "0oaLumen"
GOOGLE_SA = "agnes@lumen-labs.iam.gserviceaccount.example"
alice = {"id": "u-alice", "email": "alice@example.com"}


IAM_REFUSAL = "Error calling the IAM signBlob API: {}".format(
    json.dumps({"error": {"code": 403, "message": "Permission denied.", "status": "PERMISSION_DENIED"}}).encode()
)


class FakeCredentials:
    service_account_email = GOOGLE_SA

    def __init__(self, token: str, refusal: Exception | None = None) -> None:
        self.token = token
        self.valid = refusal is None
        self.refusal = refusal

    def refresh(self, request) -> None:
        if self.refusal is not None:
            raise self.refusal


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
                    "google": {"enabled": True, "subject": "admin@lumen-labs.example", "sa_email": GOOGLE_SA},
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
    from app.auth.group_sources import google_people, okta, okta_config, okta_keys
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
    google_people.reset_clients()
    group_resync._reset_for_tests()


def _refresh(user: dict, source: str) -> str:
    from app.auth import group_resync

    return group_resync.resync_user(user["id"], user["email"], min_age_seconds=0, trigger="freshness", source=source)


def _okta_key() -> str:
    from app.auth.group_sources import okta_config

    key = okta_config.signing_key_pem()
    assert key
    return key


def _sync_emails(source: str) -> set[str]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT email FROM directory_sync_rows WHERE source = :s"), {"s": source}).all()
    return {row[0] for row in rows}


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


def test_okta_group_mode_lists_everyone_with_users_read_on_its_own_token(one_sync):
    from app.auth.directory_sync import sweep
    from src.repositories import directory_repo

    _settings(one_sync.tmp_path, okta_mode="group")
    tally = sweep.sweep_provider("okta")
    assert (tally["read"], tally["full"], tally["failed"]) == (3, True, 0)
    assert {"okta.users.read"} in one_sync.okta.token_scopes.values()
    assert directory_repo().sync_header("sync:okta")["missing_scope"] is None


def test_okta_group_mode_without_users_read_lists_only_the_mirrored_groups(one_sync):
    from app.auth.directory_sync import sweep
    from src.repositories import directory_repo

    _settings(one_sync.tmp_path, okta_mode="group")
    one_sync.okta.granted_scopes = {"okta.groups.read"}
    tally = sweep.sweep_provider("okta")
    assert (tally["read"], tally["full"], tally["gone"], tally["failed"]) == (2, False, 0, 0)
    assert directory_repo().sync_header("sync:okta")["missing_scope"] == "okta.users.read"
    assert _sync_emails("sync:okta") == {"alice@example.com", "bob@example.com"}


def _google_world(monkeypatch) -> None:
    from app.auth.directory_sync import sweep
    from app.auth.group_sources import google_people
    from app.auth.group_sources.google_client import GoogleDirectoryClient

    mock = Mock(control_secret="x")
    mock.tokens["google"].add("keyless-token")
    http = mock_client(mock)
    monkeypatch.setattr(
        google_people,
        "_build_client",
        lambda subject, key, base_url, credentials=None: GoogleDirectoryClient(
            subject, key, http=http, base_url=base_url, credentials=credentials
        ),
    )
    monkeypatch.setattr(sweep, "SLEEP", lambda seconds: pytest.fail(f"retried after {seconds}s"))
    google_people.reset_clients()


def test_google_keyless_listing_reads_everyone_with_the_group_sync_credentials(one_sync, monkeypatch):
    from app.auth import group_sync
    from app.auth.directory_sync import sweep

    _google_world(monkeypatch)
    asked = []
    monkeypatch.setattr(
        group_sync,
        "directory_credentials",
        lambda subject, sa, key, scope: asked.append(scope) or FakeCredentials("keyless-token"),
    )
    tally = sweep.sweep_provider("google")
    assert (tally["failed"], tally["read"]) == (0, 65)
    assert (sweep.sweep_provider("google")["read"], asked) == (65, [MISSING_SCOPE["google"]])


@pytest.mark.parametrize(
    ("refusal", "code", "named", "missing"),
    [
        (
            RefreshError("unauthorized_client: Client is unauthorized to retrieve access tokens"),
            "scope_not_granted",
            ("unauthorized_client",),
            MISSING_SCOPE["google"],
        ),
        (RefreshError("invalid_grant: Invalid JWT Signature."), "token_rejected", ("invalid_grant",), None),
        (
            TransportError(IAM_REFUSAL),
            "signing_not_granted",
            ("Service Account Token Creator", GOOGLE_SA, "IAM → Service accounts → the account → Permissions"),
            None,
        ),
    ],
)
def test_a_refused_keyless_google_token_is_named_and_not_retried(one_sync, monkeypatch, refusal, code, named, missing):
    from app.auth import group_sync
    from app.auth.directory_sync import sweep
    from src.repositories import directory_repo

    _google_world(monkeypatch)
    monkeypatch.setattr(
        group_sync, "directory_credentials", lambda subject, sa, key, scope: FakeCredentials("t", refusal)
    )
    assert sweep.sweep_provider("google")["failed"] == 1
    header = directory_repo().sync_header("sync:google")
    assert (header["last_error"], header["missing_scope"]) == (code, missing)
    assert all(part in header["last_error_detail"] for part in named)


def test_keyless_google_is_not_configured_without_credentials_or_with_a_custom_address(one_sync, monkeypatch):
    from app.auth import group_sync
    from app.auth.directory_sync import sweep
    from src.repositories import directory_repo

    _google_world(monkeypatch)
    asked = []

    def no_credentials(subject, sa, key, scope):
        asked.append(scope)
        raise DefaultCredentialsError("Could not automatically determine credentials.")

    monkeypatch.setattr(group_sync, "directory_credentials", no_credentials)
    first = sweep.sweep_provider("google")
    assert (first["failed"], len(asked), directory_repo().sync_header("sync:google")["last_error"]) == (
        1,
        1,
        "not_configured",
    )
    assert "determine credentials" in first["message"]
    _settings(
        one_sync.tmp_path,
        sources={"google": {"kind": "idp:google", "base_url": "https://mocks.lumen-labs.example/google"}},
    )
    second = sweep.sweep_provider("google")
    assert (second["failed"], len(asked), directory_repo().sync_header("sync:google")["last_error"]) == (
        1,
        1,
        "not_configured",
    )
    assert "service-account key" in second["message"]
