from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from google.auth.exceptions import DefaultCredentialsError, RefreshError, TransportError

from scripts.dev.directory_mocks.state import Mock
from scripts.dev.directory_mocks.transport import mock_client
from src.directory.sync import GOOGLE_GROUP_SCOPE, MISSING_SCOPE, OKTA_ROLE, SIGNING_PERMISSION
from tests._fake_graph import CLIENT_ID, TENANT_ID, FakeGraph
from tests._fake_okta import FakeOkta

from ._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

OKTA_HOST = "lumen.okta.example"
OKTA_CLIENT_ID = "0oaLumen"
GOOGLE_SA = "agnes@lumen-labs.iam.gserviceaccount.example"
alice = {"id": "u-alice", "email": "alice@example.com"}
bob = {"id": "u-bob", "email": "bob@example.com"}
carol = {"id": "u-carol", "email": "carol@example.com"}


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


class FakeGoogle:
    def __init__(self) -> None:
        self.users = {
            user["email"]: {"id": f"g-{user['id']}", "primaryEmail": user["email"]} for user in (alice, bob, carol)
        }
        self.get_user_calls: list[str] = []
        self.fail_with: Exception | None = None
        self.closed = False

    def get_user(self, user_key: str, projection: str = "full", timeout: float | None = None) -> dict:
        from app.auth.group_sources.google_client import GoogleNotFound

        self.get_user_calls.append(user_key)
        if self.fail_with is not None:
            raise self.fail_with
        if user_key not in self.users:
            raise GoogleNotFound(user_key)
        return self.users[user_key]

    def close(self) -> None:
        self.closed = True


def _settings(
    tmp_path, *, sync=True, okta_mode="user", sources=None, entra=True, auth=None, people=True, google_switch=True
) -> None:
    from app import instance_config

    directory: dict = {"sync": {"enabled": sync}}
    if sources:
        directory["sources"] = sources
    settings: dict = {
        "features": {"people": people, "google_group_source": google_switch},
        "directory": directory,
        "group_sources": {
            "entra": {"enabled": entra, "tenant_id": TENANT_ID, "client_id": CLIENT_ID},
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
    if auth:
        settings["auth"] = auth
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump(settings))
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
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)
    from app.auth import group_resync, group_sync
    from app.auth.directory_sync import person
    from app.auth.group_sources import entra, entra_config, google_people, okta, okta_config, okta_keys
    from app.auth.group_sources.entra_client import GraphClient
    from app.auth.group_sources.okta_client import OktaClient
    from src.repositories import google_group_sync_state_repo, system_secrets_repo, users_repo

    group_resync._reset_for_tests()
    person._reset_for_tests()
    google_people.reset_clients()
    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _settings(tmp_path)
    pem = okta_keys.generate_signing_key()
    system_secrets_repo().upsert(okta_config.VAULT_KEY, pem)
    fake = _fake_okta(okta_keys.public_jwk(pem))
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))
    graph = FakeGraph()
    graph.add_user("oid-alice", alice["email"])
    graph.set_groups("oid-alice", [("g-finance", "finance@example.com", "Finance")])
    system_secrets_repo().upsert(entra_config.VAULT_KEY, graph.client_secret)
    entra.set_client_factory(lambda tenant, client, secret: GraphClient(tenant, client, secret, http=graph.client()))
    google = FakeGoogle()
    monkeypatch.setattr(google_people, "_build_client", lambda subject, key, base_url, credentials=None: google)
    monkeypatch.setattr(group_sync, "directory_credentials", lambda subject, sa, key, scope: FakeCredentials("t"))
    monkeypatch.setattr(group_sync, "build_directory_service", lambda subject, sa, key: object())
    monkeypatch.setattr(group_sync, "list_directory_groups", lambda service, email: ["agnes-team@example.com"])
    for user in (alice, bob, carol):
        users_repo().create(id=user["id"], email=user["email"], name=user["email"].split("@")[0].title())
        google_group_sync_state_repo().mark_google_sign_in(user["id"])
    yield SimpleNamespace(
        engine=pg_engine,
        tmp_path=tmp_path,
        okta=fake,
        graph=graph,
        google=google,
        client=client,
        auth={"Authorization": f"Bearer {token}"},
    )
    person._reset_for_tests()
    okta.set_client_factory(None)
    entra.set_client_factory(None)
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


def _visible(email: str) -> dict:
    from src.db_pg import get_engine

    query = sa.text("SELECT * FROM user_org_attributes WHERE email = :e")
    with get_engine().connect() as conn:
        row = conn.execute(query, {"e": email}).mappings().first()
    assert row is not None
    return dict(row)


def _person_status(email: str) -> str:
    from src.db_pg import get_engine

    query = sa.text("SELECT status FROM directory_people WHERE lower(primary_email) = :e")
    with get_engine().connect() as conn:
        return conn.execute(query, {"e": email}).scalar_one()


def _groups(user_id: str, source: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return {
        row["name"]
        for row in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if row.get("source") == source
    }


def _okta_calls_of_one_first_refresh(world) -> list[str]:
    from app.auth.group_sources import okta
    from src.repositories import group_sync_state_repo

    group_sync_state_repo().unlink(alice["id"], "okta_sync")
    okta.reset_clients()
    world.okta.calls.clear()
    world.okta.token_scopes.clear()
    assert _refresh(alice, "okta_sync") == "applied"
    return list(world.okta.calls)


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
    permission.note_person_error("okta", "network", "connect timeout")
    assert directory_repo().sync_header("sync:okta")["person_error_at"] == header["person_error_at"]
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
            SIGNING_PERMISSION,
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
        "keyless_custom_address",
    )
    assert "service-account key" in second["message"]
    people = _sync_row(one_sync, "google")["people"]
    assert people["summary"].startswith("The last company-wide read failed. A custom address for Google needs a stored")
    assert people["provider_message"] is None


def test_an_okta_refresh_writes_the_profile_with_no_extra_request(one_sync):
    from app.auth.directory_sync import person
    from src.repositories import directory_repo

    one_sync.okta.users["00u1"]["profile"].update(title="Analyst", department="Finance")
    _settings(one_sync.tmp_path, sync=False)
    calls_off = _okta_calls_of_one_first_refresh(one_sync)
    _settings(one_sync.tmp_path, sync=True)
    calls_on = _okta_calls_of_one_first_refresh(one_sync)
    assert calls_on == calls_off
    assert all(scopes == {"okta.users.read"} for scopes in one_sync.okta.token_scopes.values())
    assert person.flush()
    assert (_visible("alice@example.com")["title"], _visible("alice@example.com")["unit"]) == ("Analyst", "Finance")
    assert directory_repo().sync_header("sync:okta")["last_sweep_at"] is None
    assert _sync_row(one_sync, "okta")["last_run_at"] is None


def test_an_okta_user_gone_or_suspended_writes_nothing_to_the_directory(one_sync):
    from app.auth.directory_sync import person

    one_sync.okta.users["00u1"]["status"] = "SUSPENDED"
    assert _refresh(alice, "okta_sync") == "user_gone"
    assert person.flush() and _sync_emails("sync:okta") == set()
    one_sync.okta.users["00u1"]["status"] = "ACTIVE"
    assert _refresh(alice, "okta_sync") == "applied"
    assert person.flush() and _sync_emails("sync:okta") == {"alice@example.com"}


def test_okta_group_mode_profile_comes_from_the_group_read_and_never_clears_a_missing_users_read(one_sync):
    from app.auth.directory_sync import permission, person
    from src.repositories import directory_repo

    _settings(one_sync.tmp_path, okta_mode="group")
    permission.note_missing_permission("okta", "okta.users.read")
    assert _refresh(alice, "okta_sync") == "applied" and person.flush()
    assert "alice@example.com" in _sync_emails("sync:okta")
    assert directory_repo().sync_header("sync:okta")["missing_scope"] == "okta.users.read"


def test_group_mode_cache_read_before_sync_was_on_is_read_again_for_profiles(one_sync):
    from app.auth.directory_sync import person

    _settings(one_sync.tmp_path, okta_mode="group", sync=False)
    _refresh(alice, "okta_sync")
    _settings(one_sync.tmp_path, okta_mode="group", sync=True)
    assert _refresh(alice, "okta_sync") == "applied" and person.flush()
    assert "alice@example.com" in _sync_emails("sync:okta")


def test_a_profile_handed_over_after_sync_was_turned_off_writes_nothing(one_sync):
    from app.auth.directory_sync import person
    from src.directory.sync import ListedUser

    def read():
        _settings(one_sync.tmp_path, sync=False)
        return ListedUser(external_id="00u9", email="late@example.com")

    assert person.hand_over("okta", read) and person.flush()
    assert "late@example.com" not in _sync_emails("sync:okta")


def test_a_full_queue_drops_the_profile_and_never_holds_up_groups(one_sync, monkeypatch, caplog):
    from app.auth.directory_sync import person

    monkeypatch.setattr(person, "MAX_PENDING", 0)
    caplog.set_level("INFO", logger=person.logger.name)
    assert _refresh(alice, "okta_sync") == "applied" and _refresh(bob, "okta_sync") == "applied"
    assert "okta:00g1" in _groups(alice["id"], "okta_sync")
    assert person.flush() and _sync_emails("sync:okta") == set()
    assert len([r for r in caplog.records if r.name == person.logger.name and r.levelname == "INFO"]) == 1


def test_entra_reads_the_profile_on_the_same_call_only_while_sync_is_on(one_sync):
    from app.auth.directory_sync import person

    _settings(one_sync.tmp_path, sync=False)
    _refresh(alice, "microsoft_sync")
    one_sync.graph.queries.clear()
    _refresh(alice, "microsoft_sync")
    user_reads = [q for p, q in one_sync.graph.queries if p == "/v1.0/users/oid-alice"]
    assert user_reads and all(
        q.get("$select") == "id,userPrincipalName,mail,accountEnabled" and "$expand" not in q for q in user_reads
    )
    one_sync.graph.queries.clear()
    _settings(one_sync.tmp_path, sync=True)
    _refresh(alice, "microsoft_sync")
    wide = [q for p, q in one_sync.graph.queries if p == "/v1.0/users/oid-alice"]
    assert len(wide) == len(user_reads) and all("$expand" in q for q in wide)
    assert person.flush() and "alice@example.com" in _sync_emails("sync:entra")


def test_entra_groups_apply_when_the_wider_read_is_refused(one_sync):
    from app.auth.directory_sync import person
    from src.repositories import directory_repo

    from app.auth.directory_sync import permission

    permission.note_person_error("entra", "network", "connect timeout")
    one_sync.graph.refuse_expand = True
    assert _refresh(alice, "microsoft_sync") == "applied"
    assert _groups(alice["id"], "microsoft_sync")
    assert person.flush()
    header = directory_repo().sync_header("sync:entra")
    assert (header["person_error"], header["missing_scope"]) == ("permission_missing", "User.Read.All")
    assert _audit_actions(one_sync.engine) == {"directory.permission_missing": 1}
    people = _sync_row(one_sync, "entra")["people"]
    assert people["state"] == "missing_permission" and people["provider_message"] != "connect timeout"


def test_a_malformed_wide_entra_record_still_applies_the_groups(one_sync, monkeypatch):
    from app.auth.directory_sync import person
    from app.auth.group_sources.entra_client import GraphClient
    from src.entra_identity import entra_group_name
    from src.repositories import directory_repo

    _settings(one_sync.tmp_path, sync=False)
    assert _refresh(alice, "microsoft_sync") == "applied"
    _settings(one_sync.tmp_path, sync=True)
    monkeypatch.setattr(GraphClient, "get_listing_record", lambda self, object_id: {"displayName": "Alice"})
    one_sync.graph.set_groups("oid-alice", [("g-sales", "sales@example.com", "Sales")])
    assert _refresh(alice, "microsoft_sync") == "applied"
    assert _groups(alice["id"], "microsoft_sync") == {entra_group_name("g-sales")}
    assert person.flush()
    assert directory_repo().sync_header("sync:entra")["person_error"] == "bad_response"


def test_google_reads_the_profile_with_one_users_get_and_never_with_sync_off(one_sync):
    from app.auth.directory_sync import person

    _settings(one_sync.tmp_path, sync=False)
    _refresh(alice, "google_sync")
    assert person.flush() and one_sync.google.get_user_calls == []
    _settings(one_sync.tmp_path, sync=True)
    _refresh(alice, "google_sync")
    assert person.flush() and one_sync.google.get_user_calls == ["alice@example.com"]


def test_a_refused_google_profile_read_leaves_groups_applied_and_is_recorded_once(one_sync, caplog):
    from app.auth.directory_sync import person
    from app.auth.group_sources.google_client import GoogleUnavailable
    from src.repositories import directory_repo

    one_sync.google.fail_with = GoogleUnavailable("scope_not_granted")
    for user in (alice, bob, carol):
        assert _refresh(user, "google_sync") == "applied"
    assert person.flush()
    assert directory_repo().sync_header("sync:google")["missing_scope"] == MISSING_SCOPE["google"]
    assert _audit_actions(one_sync.engine)["directory.permission_missing"] == 1
    assert (
        len([r for r in caplog.records if r.name == "app.auth.directory_sync.permission" and r.levelname == "WARNING"])
        == 1
    )


def test_a_suspended_google_user_read_with_group_sync_is_not_a_departure(one_sync):
    from app.auth.directory_sync import person

    one_sync.google.users["alice@example.com"]["suspended"] = True
    _refresh(alice, "google_sync")
    assert person.flush()
    assert "alice@example.com" in _sync_emails("sync:google")
    assert _person_status("alice@example.com") == "active"


def test_a_failed_directory_write_is_recorded_and_groups_still_apply(one_sync, monkeypatch):
    from app.auth.directory_sync import person, sweep
    from src.repositories import directory_repo

    def refused(provider, listed, **kwargs):
        raise RuntimeError("directory write refused")

    monkeypatch.setattr(sweep, "write_one", refused)
    assert _refresh(alice, "google_sync") == "applied"
    assert _groups(alice["id"], "google_sync")
    assert person.flush()
    assert directory_repo().sync_header("sync:google")["person_error"] == "write_failed"
    assert _sync_row(one_sync, "google")["people"]["summary"] == (
        "A profile read with a group refresh could not be saved to the directory. The server log has the details."
    )


def _sync_row(world, provider: str) -> dict:
    reply = world.client.get("/api/admin/directory/sync", headers=world.auth)
    assert reply.status_code == 200, reply.text
    return next(row for row in reply.json()["providers"] if row["provider"] == provider)


def _store_google_key() -> dict:
    from app.auth.group_sources import google_config
    from src.repositories import system_secrets_repo

    pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        .decode()
    )
    key = {
        "type": "service_account",
        "client_email": "keyed@lumen-labs.iam.gserviceaccount.example",
        "client_id": "104242424242424242424",
        "private_key": pem,
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    system_secrets_repo().upsert(google_config.VAULT_KEY, json.dumps(key))
    return key


def _drop_google_key() -> None:
    from app.auth.group_sources import google_config
    from src.repositories import system_secrets_repo

    system_secrets_repo().delete(google_config.VAULT_KEY)


def test_okta_group_mode_without_users_read_reports_people_partial(one_sync):
    from app.auth.directory_sync import sweep

    _settings(one_sync.tmp_path, okta_mode="group")
    one_sync.okta.granted_scopes = {"okta.groups.read"}
    sweep.sweep_provider("okta")
    okta_row = _sync_row(one_sync, "okta")
    assert okta_row["people"]["state"] == "partial"
    assert okta_row["people"]["missing_permission"] == "okta.users.read"
    assert okta_row["groups"]["state"] == "ok"


def test_entra_with_delegated_sign_in_only_reports_people_not_configured(one_sync):
    _settings(one_sync.tmp_path, entra=False, auth={"sso": {"group_sync_enabled": True}})
    entra_row = _sync_row(one_sync, "entra")
    assert entra_row["people"]["state"] == "not_configured"
    assert (
        entra_row["people"]["summary"]
        == "Not configured: add the Entra Group Source app credentials with User.Read.All."
    )
    assert entra_row["groups"]["state"] == "ok"
    assert entra_row["groups"]["summary"].startswith("Read at sign-in: each person's Entra groups are refreshed")


def test_the_group_source_page_reports_groups_and_people(one_sync):
    report = one_sync.client.get("/api/admin/group-sources/okta", headers=one_sync.auth).json()["sync_report"]
    assert (report["groups"]["state"], report["people"]["state"]) == ("ok", "ok")
    _settings(one_sync.tmp_path, sync=False)
    report = one_sync.client.get("/api/admin/group-sources/okta", headers=one_sync.auth).json()["sync_report"]
    assert report["people"]["state"] == "off"
    _settings(one_sync.tmp_path, sync=False, people=False)
    report = one_sync.client.get("/api/admin/group-sources/okta", headers=one_sync.auth).json()["sync_report"]
    assert (report["groups"]["state"], report["people"]) == ("ok", None)


def test_google_missing_permission_names_the_service_account_and_where_its_client_id_is(one_sync):
    from app.auth.directory_sync import permission

    permission.note_missing_permission("google", MISSING_SCOPE["google"])
    key = _store_google_key()
    keyed = _sync_row(one_sync, "google")["people"]["where_to_grant"]
    assert key["client_id"] in keyed and key["client_email"] in keyed
    _drop_google_key()
    keyless = _sync_row(one_sync, "google")["people"]["where_to_grant"]
    assert '"OAuth 2 Client ID"' in keyless and GOOGLE_SA in keyless


def test_a_refused_google_signing_is_a_missing_permission_in_the_report_and_the_run(one_sync, monkeypatch):
    from app.auth import group_sync
    from app.auth.directory_sync.resync import run_now
    from src.directory.sync import signing_permission

    _google_world(monkeypatch)
    monkeypatch.setattr(
        group_sync,
        "directory_credentials",
        lambda subject, sa, key, scope: FakeCredentials("t", TransportError(IAM_REFUSAL)),
    )
    granted = signing_permission(GOOGLE_SA)
    run = run_now("google")["providers"][0]
    assert run["message"] == f"1 could not be read until {granted.name} is granted: {granted.where_to_grant}."
    assert _audit_actions(one_sync.engine) == {"directory.permission_missing": 1}
    people = _sync_row(one_sync, "google")["people"]
    assert (people["state"], people["missing_permission"], people["where_to_grant"]) == (
        "missing_permission",
        "Service Account Token Creator on the service account itself",
        granted.where_to_grant,
    )
    assert GOOGLE_SA in granted.where_to_grant and GOOGLE_SA in people["provider_message"]


def test_a_google_people_refusal_after_the_token_was_issued_never_asks_for_the_granted_scope(one_sync):
    from app.auth.directory_sync import permission, sweep
    from src.directory.sync import ListingError
    from src.repositories import directory_repo

    permission.note_missing_permission("google", MISSING_SCOPE["google"])
    sweep._record_error("google", ListingError("forbidden", None, "Not Authorized to access this resource/api"))
    assert directory_repo().sync_header("sync:google")["missing_scope"] is None
    assert _audit_actions(one_sync.engine) == {"directory.permission_missing": 1, "directory.permission_granted": 1}
    people = _sync_row(one_sync, "google")["people"]
    assert (people["state"], people["missing_permission"]) == ("error", None)
    assert "Grant" not in people["summary"] and MISSING_SCOPE["google"] not in people["summary"]
    assert "Workspace admin role that may read users" in people["summary"]
    sweep._record_error("google", ListingError("unauthorized", None, "Invalid Credentials"))
    assert "rejected the access token" in _sync_row(one_sync, "google")["people"]["summary"]
    sweep._record_error("okta", ListingError("error"))
    assert _sync_row(one_sync, "okta")["people"]["summary"] == (
        "The last company-wide read failed. Agnes hit an unexpected error while reading people; "
        "the server log has the details."
    )


def test_a_google_group_refresh_refused_for_signing_shows_groups_missing_the_signing_permission(one_sync, monkeypatch):
    from app.auth import group_sync
    from src.directory.sync import signing_permission
    from src.repositories import google_group_sync_state_repo

    def refused(service, email):
        raise TransportError(IAM_REFUSAL)

    monkeypatch.setattr(group_sync, "list_directory_groups", refused)
    assert _refresh(alice, "google_sync") == "soft_failed"
    assert google_group_sync_state_repo().get(alice["id"])["last_outcome"] == "unavailable:signing_not_granted"
    groups = _sync_row(one_sync, "google")["groups"]
    granted = signing_permission(GOOGLE_SA)
    assert (groups["state"], groups["missing_permission"], groups["where_to_grant"]) == (
        "missing_permission",
        granted.name,
        granted.where_to_grant,
    )


def test_okta_group_mode_names_the_admin_role_once_okta_users_read_is_granted(one_sync):
    from app.auth.directory_sync import sweep
    from src.repositories import directory_repo

    _settings(one_sync.tmp_path, okta_mode="group")
    one_sync.okta.granted_scopes = {"okta.groups.read"}
    sweep.sweep_provider("okta")
    assert directory_repo().sync_header("sync:okta")["missing_scope"] == "okta.users.read"
    one_sync.okta.granted_scopes = {"okta.users.read", "okta.groups.read"}
    one_sync.okta.forbid_user_listing = True
    tally = sweep.sweep_provider("okta")
    assert (tally["read"], tally["full"], tally["failed"]) == (2, False, 0)
    people = _sync_row(one_sync, "okta")["people"]
    assert (people["state"], people["missing_permission"]) == ("partial", OKTA_ROLE)
    assert "Admin roles" in people["where_to_grant"] and "okta.users.read" not in people["where_to_grant"]
    assert _audit_actions(one_sync.engine) == {"directory.permission_missing": 2, "directory.permission_granted": 1}


def test_okta_group_mode_refused_group_listing_is_not_a_scope_to_grant(one_sync):
    _settings(one_sync.tmp_path, okta_mode="group")
    one_sync.okta.forbid_listing = True
    assert _refresh(alice, "okta_sync") == "unavailable"
    groups = _sync_row(one_sync, "okta")["groups"]
    assert (groups["state"], groups["missing_permission"]) == ("error", None)
    assert "Read-only Administrator role" in groups["summary"] and "allow okta.groups.read" not in groups["summary"]


def test_okta_user_mode_without_users_read_says_group_sync_stops_too(one_sync):
    from app.auth.directory_sync import sweep

    one_sync.okta.granted_scopes = {"okta.groups.read"}
    sweep.sweep_provider("okta")
    people = _sync_row(one_sync, "okta")["people"]
    assert people["state"] == "missing_permission"
    assert "group memberships from Okta stop refreshing too" in people["summary"]
    assert "keep working" not in people["summary"].replace("Imports keep working", "")
    assert people["without_it"].endswith("group memberships from Okta are not refreshed either")
    assert "mirrored" not in people["without_it"]


def test_okta_group_mode_never_writes_a_cached_profile_over_a_newer_pass(one_sync):
    from app.auth.directory_sync import person, sweep
    from src.directory.sync import ListedUser
    from src.repositories import group_sync_state_repo

    _settings(one_sync.tmp_path, okta_mode="group")
    one_sync.okta.users["00u1"]["profile"]["title"] = "Old title"
    assert _refresh(alice, "okta_sync") == "applied" and person.flush()
    assert _visible("alice@example.com")["title"] == "Old title"
    one_sync.okta.users["00u1"]["profile"]["title"] = "New title"
    before_pass = group_sync_state_repo().db_now()
    assert sweep.sweep_provider("okta")["failed"] == 0
    assert _visible("alice@example.com")["title"] == "New title"
    assert _refresh(alice, "okta_sync") == "applied" and person.flush()
    assert _visible("alice@example.com")["title"] == "New title"
    late = ListedUser(
        external_id="00u1", email="alice@example.com", present=frozenset({"email", "title"}), title="Old title"
    )
    assert person.hand_over("okta", lambda: late, read_at=before_pass) and person.flush()
    assert _visible("alice@example.com")["title"] == "New title"


def test_okta_group_mode_writes_the_cached_profile_of_the_next_member_of_a_group(one_sync):
    from app.auth.directory_sync import person

    _settings(one_sync.tmp_path, okta_mode="group")
    assert _refresh(alice, "okta_sync") == "applied" and person.flush()
    assert _refresh(bob, "okta_sync") == "applied" and person.flush()
    assert {"alice@example.com", "bob@example.com"} <= _sync_emails("sync:okta")


def test_google_groups_part_skips_per_user_outcomes_and_names_what_google_refused(one_sync):
    from src.repositories import google_group_sync_state_repo

    repo = google_group_sync_state_repo()
    repo.record(bob["id"], "unavailable:user_not_found", applied=False)
    repo.record(carol["id"], "soft_failed", applied=False)
    assert _sync_row(one_sync, "google")["groups"]["state"] == "ok"
    repo.record(alice["id"], "unavailable:delegation_denied", applied=False)
    groups = _sync_row(one_sync, "google")["groups"]
    assert (groups["state"], groups["missing_permission"]) == ("missing_permission", GOOGLE_GROUP_SCOPE)
    assert GOOGLE_SA in groups["where_to_grant"]
    repo.record(alice["id"], "unavailable:permission_missing", applied=False)
    groups = _sync_row(one_sync, "google")["groups"]
    assert groups["missing_permission"] == "read access to groups for admin@lumen-labs.example"
    assert "scope" not in groups["where_to_grant"] and "Admin SDK API" in groups["where_to_grant"]


def test_environment_configured_google_groups_are_not_reported_as_not_set_up(one_sync, monkeypatch):
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_SUBJECT", "admin@lumen-labs.example")
    _settings(one_sync.tmp_path, google_switch=False)
    assert _sync_row(one_sync, "google")["groups"]["state"] == "ok"


def test_a_good_pass_clears_a_stale_profile_read_error(one_sync):
    from app.auth.directory_sync import permission, sweep
    from src.repositories import directory_repo

    permission.note_person_error("okta", "network", "connect timeout")
    assert sweep.sweep_provider("okta")["failed"] == 0
    assert directory_repo().sync_header("sync:okta")["person_error"] is None


def test_okta_group_mode_with_a_custom_address_never_reads_the_groups_on_the_public_domain(one_sync, monkeypatch):
    from app.auth.directory_sync import permission
    from app.auth.group_sources import okta, okta_config, okta_people
    from app.auth.group_sources.okta_client import OktaUnavailable
    from src.directory.sync import ListingError

    _settings(
        one_sync.tmp_path,
        okta_mode="group",
        sources={"okta": {"kind": "idp:okta", "base_url": "https://okta.proxy.lumen-labs.example"}},
    )
    monkeypatch.setattr(okta, "mirrored_people", lambda cfg, key: pytest.fail("read the groups on the public domain"))
    with pytest.raises(ListingError) as refused:
        okta_people._refused_listing(okta_config.load(), _okta_key(), OktaUnavailable("scope_not_granted"))
    assert (refused.value.code, refused.value.missing_scope) == ("scope_not_granted", "okta.users.read")
    permission.note_missing_permission("okta", refused.value.missing_scope)
    people = _sync_row(one_sync, "okta")["people"]
    assert people["state"] == "missing_permission" and "mirrored" not in people["summary"]


def test_entra_people_say_group_sync_stops_too_only_when_the_group_refresh_was_refused(one_sync):
    from app.auth.directory_sync import permission
    from src.repositories import group_sync_state_repo

    permission.note_missing_permission("entra", "User.Read.All")
    people = _sync_row(one_sync, "entra")["people"]
    assert "Groups and imports keep working." in people["summary"]
    group_sync_state_repo().record(alice["id"], "microsoft_sync", "unavailable:permission_missing", applied=False)
    people = _sync_row(one_sync, "entra")["people"]
    assert "group memberships from Entra stop refreshing too" in people["summary"]
    assert people["without_it"].endswith("group memberships from Entra are not refreshed either")


def test_okta_group_mode_with_no_admin_role_says_nobody_is_read(one_sync):
    from app.auth.directory_sync import sweep

    _settings(one_sync.tmp_path, okta_mode="group")
    one_sync.okta.has_admin_role = False
    tally = sweep.sweep_provider("okta")
    assert (tally["read"], tally["failed"], tally["missing_scope"]) == (0, 1, OKTA_ROLE)
    people = _sync_row(one_sync, "okta")["people"]
    assert (people["state"], people["missing_permission"]) == ("missing_permission", OKTA_ROLE)
    assert "nobody is read from Okta" in people["summary"] and "keep working" not in people["summary"].replace(
        "Imports keep working", ""
    )
    assert "mirrored" not in people["without_it"]


def test_an_okta_token_refusal_never_counts_as_the_scope_granted(one_sync):
    from app.auth.directory_sync import permission, sweep
    from src.directory.sync import ListingError
    from src.repositories import directory_repo

    permission.note_missing_permission("okta", "okta.users.read")
    sweep._record_error("okta", ListingError("unauthorized", None, "access_denied"))
    assert directory_repo().sync_header("sync:okta")["missing_scope"] == "okta.users.read"
    assert _audit_actions(one_sync.engine) == {"directory.permission_missing": 1}


def test_a_rate_limited_google_group_refresh_is_not_a_missing_permission(one_sync, monkeypatch):
    from googleapiclient.errors import HttpError

    from app.auth import group_sync

    body = {"error": {"code": 403, "message": "Rate Limit Exceeded", "errors": [{"reason": "rateLimitExceeded"}]}}

    def limited(service, email):
        raise HttpError(SimpleNamespace(status=403, reason="Forbidden"), json.dumps(body).encode())

    monkeypatch.setattr(group_sync, "list_directory_groups", limited)
    _refresh(alice, "google_sync")
    groups = _sync_row(one_sync, "google")["groups"]
    assert (groups["state"], groups["missing_permission"]) == ("error", None)


def test_a_permission_replaced_without_proof_names_what_it_replaced(one_sync):
    from app.auth.directory_sync import permission
    from src.directory.sync import ListingError

    permission.note_missing_permission("google", MISSING_SCOPE["google"])
    permission.note_refusal("google", ListingError("signing_not_granted", SIGNING_PERMISSION))
    assert _audit_actions(one_sync.engine) == {"directory.permission_missing": 2}
    with one_sync.engine.connect() as conn:
        params = conn.execute(
            sa.text(
                "SELECT params FROM audit_log WHERE action = 'directory.permission_missing' "
                "AND CAST(params AS text) LIKE '%replaces%'"
            )
        ).scalar_one()
    replaced = params if isinstance(params, dict) else json.loads(params)
    assert (replaced["permission"], replaced["replaces"]) == (SIGNING_PERMISSION, MISSING_SCOPE["google"])


def test_no_profile_is_queued_after_shutdown(one_sync):
    from app.auth.directory_sync import person

    person.shutdown()
    assert person.hand_over("okta", lambda: None) is False
