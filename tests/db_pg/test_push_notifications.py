from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import jwt
import pytest
import sqlalchemy as sa
import yaml
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.auth.jwt import create_access_token
from app.chat.push_notify import ChatPushNotifier
from app.chat.types import SessionState, Surface
from src.push import apns, presence
from src.push.delivery import run_push_deliver
from src.push.service import KIND_ANSWER, KIND_APPROVAL, PushIntent, card_resolved, enqueue

pytestmark = pytest.mark.integration

TOKEN_A = "ab" * 32
TOKEN_B = "cd" * 32
TOPIC = "com.example.push"
TEAM = "TEAM123456"
KEY_ID = "KEYID12345"


def _pem() -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


@pytest.fixture
def push_env(seeded_app_both, monkeypatch):
    from app.instance_config import reset_cache
    from app.secrets import _state_dir
    from app.secrets_vault import _reset_ephemeral_key_for_tests

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    overlay = {
        "push": {
            "registrations_per_hour": 1000,
            "apns": {
                "enabled": True,
                "team_id": TEAM,
                "topic": TOPIC,
                "sandbox_key_id": KEY_ID,
                "production_key_id": KEY_ID,
            },
        }
    }
    path = _state_dir() / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()
    try:
        yield seeded_app_both
    finally:
        reset_cache()
        _reset_ephemeral_key_for_tests()


@pytest.fixture
def pg_only(push_env):
    if push_env["backend"] != "pg":
        pytest.skip("push notifications are Postgres-only")
    return push_env


@pytest.fixture
def store_key():
    from src.repositories import system_secrets_repo

    pem = _pem()
    system_secrets_repo().upsert("push/apns/sandbox/signing_key", pem)
    return pem


@pytest.fixture
def apns_calls(monkeypatch):
    calls: list[httpx.Request] = []
    responses: list[httpx.Response] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if responses:
            return responses.pop(0)
        return httpx.Response(200, headers={"apns-id": str(uuid.uuid4())})

    monkeypatch.setattr(apns, "_gateway", apns.ApnsGateway(transport=httpx.MockTransport(handler)))
    calls_with_responses = SimpleNamespace(calls=calls, responses=responses)
    return calls_with_responses


def _mint_pat(user_id: str, email: str, *, typ: str = "pat", extra: dict | None = None) -> tuple[str, str]:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=user_id, email=email, token_id=token_id, typ=typ, omit_exp=True, extra_claims=extra
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="push-test",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id[:8],
        surface="all",
    )
    return token, token_id


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _register(client, pat: str, token: str = TOKEN_A, environment: str = "sandbox"):
    return client.put(
        "/api/v1/me/push-devices", json={"device_token": token, "environment": environment}, headers=_bearer(pat)
    )


def _session_for(email: str) -> str:
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email=email, surface=Surface.WEB).id


def _deliveries() -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT * FROM push_deliveries ORDER BY created_at, id")).fetchall()
    return [dict(r._mapping) for r in rows]


def _device(device_id: str) -> dict:
    from src.repositories import push_devices_repo

    return push_devices_repo().get(device_id)


def _one_delivery() -> dict:
    rows = _deliveries()
    assert len(rows) == 1, rows
    return rows[0]


def _run(delivery: dict):
    return run_push_deliver({"delivery_id": delivery["id"], "arm_generation": delivery["arm_generation"]})


def _db_ms() -> int:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return int(conn.execute(sa.text("SELECT floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint")).scalar())


def _sql(statement: str, **params) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text(statement), params)


def test_only_a_users_own_pat_registers_a_device_and_only_the_owner_removes_it(pg_only, store_key):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    other_pat, _ = _mint_pat("admin1", "admin@test.com")
    agent_pat, _ = _mint_pat("analyst1", "analyst@test.com", typ="agent_pat", extra={"agent_id": "no-such-agent"})

    assert _register(client, pg_only["analyst_token"]).status_code == 403
    assert _register(client, agent_pat).status_code in (401, 403)
    chat_credential = create_access_token(
        "analyst1", "analyst@test.com", extra_claims={"scope": "chat", "chat_session_id": "chat_x"}
    )
    assert _register(client, chat_credential).status_code in (401, 403)
    assert (
        client.put(
            "/api/v1/me/push-devices", json={"device_token": "not-hex", "environment": "sandbox"}, headers=_bearer(pat)
        ).status_code
        == 422
    )

    first = _register(client, pat)
    assert first.status_code == 200, first.text
    assert _register(client, pat).json() == first.json()
    for malformed in ("ab" * 31, "abc" + "d" * 62, "ab" * 101):
        assert _register(client, pat, malformed).status_code == 422
    assert _register(client, pat, TOKEN_A.upper()).json() == first.json()
    listed = client.get("/api/v1/me/push-devices", headers=_bearer(pat)).json()["devices"]
    assert [d["id"] for d in listed] == [first.json()["id"]]
    assert first.json()["registration_generation"] == 1
    assert listed[0]["registration_generation"] == 1
    assert TOKEN_A not in json.dumps(listed)

    device_id = first.json()["id"]
    assert client.delete(f"/api/v1/me/push-devices/{device_id}", headers=_bearer(other_pat)).status_code == 404
    assert client.delete(f"/api/v1/me/push-devices/{device_id}", headers=_bearer(pat)).status_code == 204
    assert client.get("/api/v1/me/push-devices", headers=_bearer(pat)).json() == {"devices": []}


def test_a_replaced_token_cannot_remove_the_registration_a_newer_login_made(pg_only, store_key):
    client = pg_only["client"]
    old_pat, _ = _mint_pat("analyst1", "analyst@test.com")
    new_pat, _ = _mint_pat("analyst1", "analyst@test.com")
    device_id = _register(client, old_pat).json()["id"]
    assert _register(client, new_pat).json()["id"] == device_id

    assert client.delete(f"/api/v1/me/push-devices/{device_id}", headers=_bearer(old_pat)).status_code == 404
    listed = client.get("/api/v1/me/push-devices", headers=_bearer(new_pat)).json()["devices"]
    assert [d["id"] for d in listed] == [device_id]

    assert client.delete(f"/api/v1/me/push-devices/{device_id}", headers=_bearer(new_pat)).status_code == 204

    again = _register(client, old_pat).json()
    generation = again["registration_generation"]
    other_pat, _ = _mint_pat("analyst1", "analyst@test.com")
    url = f"/api/v1/me/push-devices/{again['id']}"
    assert (
        client.delete(url, params={"registration_generation": generation + 1}, headers=_bearer(other_pat)).status_code
        == 404
    )
    assert (
        client.delete(url, params={"registration_generation": generation}, headers=_bearer(other_pat)).status_code
        == 204
    )


def test_registration_is_capped_and_refused_while_push_is_not_ready(pg_only, store_key):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    path = _state_dir() / "instance.yaml"
    overlay = yaml.safe_load(path.read_text())
    overlay["push"]["max_devices_per_user"] = 2
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()
    assert _register(client, pat, "11" * 32).status_code == 200
    assert _register(client, pat, "22" * 32).status_code == 200
    capped = _register(client, pat, "33" * 32)
    assert capped.status_code == 409 and capped.json() == {"error": "push_device_limit"}

    overlay["push"]["apns"]["enabled"] = False
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()
    off = _register(client, pat, "11" * 32)
    assert off.status_code == 503 and off.json() == {"error": "push_not_enabled"}

    overlay["push"]["apns"]["enabled"] = True
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()
    assert _register(client, pat, "11" * 32).status_code == 200
    no_production_key = _register(client, pat, "11" * 32, "production")
    assert no_production_key.status_code == 503 and no_production_key.json() == {"error": "push_not_enabled"}

    overlay["push"]["apns"]["sandbox_key_id"] = ""
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()
    assert _register(client, pat, "11" * 32).status_code == 503


def test_rebinding_a_token_to_another_account_bumps_the_generation_and_strands_queued_alerts(
    pg_only, store_key, apns_calls
):
    client = pg_only["client"]
    pat_a, _ = _mint_pat("analyst1", "analyst@test.com")
    pat_b, _ = _mint_pat("admin1", "admin@test.com")
    device_id = _register(client, pat_a).json()["id"]
    assert _device(device_id)["binding_generation"] == 1

    session = _session_for("analyst@test.com")
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1")) == 1

    assert _register(client, pat_b).json()["id"] == device_id
    rebound = _device(device_id)
    assert rebound["binding_generation"] == 2 and rebound["user_id"] == "admin1"

    result = _run(_one_delivery())
    assert result["status"] == "stale"
    assert apns_calls.calls == []
    assert client.get("/api/v1/me/push-devices", headers=_bearer(pat_a)).json() == {"devices": []}


def test_a_revoked_pat_disables_its_devices_and_the_send_time_check_refuses_without_the_hook(
    pg_only, store_key, apns_calls
):
    client = pg_only["client"]
    pat, jti = _mint_pat("analyst1", "analyst@test.com")
    device_id = _register(client, pat).json()["id"]
    assert client.delete(f"/auth/tokens/{jti}", headers=_bearer(pat)).status_code == 204
    assert _device(device_id)["disabled_reason"] == "token_revoked"

    pat2, jti2 = _mint_pat("analyst1", "analyst@test.com")
    other_device = _register(client, pat2, TOKEN_B).json()["id"]
    session = _session_for("analyst@test.com")
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-9")) == 1
    from src.repositories import access_token_repo

    access_token_repo().revoke(jti2)
    result = _run(_one_delivery())
    assert result == {"status": "stale", "reason": "token_invalid"}
    assert apns_calls.calls == []
    assert _device(other_device)["disabled_at"] is not None


def _needs_you_item(user_id: str, event_key: str) -> None:
    from app.notifications import record_in_inbox

    record_in_inbox(user_id, {"kind": "agent_question", "title": "Waiting on you", "event_key": event_key})


def test_request_shape_and_payload_carry_no_message_content(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    device_id = _register(client, pat).json()["id"]
    session = _session_for("analyst@test.com")
    _needs_you_item("analyst1", "badge:1")
    _needs_you_item("analyst1", "badge:2")
    _needs_you_item("admin1", "badge:3")
    needs_you_new = client.get("/api/notifications/unread-count", headers=_bearer(pat)).json()["needs_you_new"]
    assert needs_you_new == 2
    assert enqueue("analyst1", PushIntent(KIND_APPROVAL, session, "appr-1", 120)) == 1
    before = _db_ms()
    assert _run(_one_delivery())["status"] == "sent"
    after = _db_ms()

    request = apns_calls.calls[0]
    assert request.url.host == "api.sandbox.push.apple.com"
    assert request.url.path == f"/3/device/{TOKEN_A}"
    assert request.headers["apns-topic"] == TOPIC
    assert request.headers["apns-push-type"] == "alert"
    assert request.headers["apns-collapse-id"].startswith("card-")
    assert int(request.headers["apns-expiration"]) > int(datetime.now(UTC).timestamp())
    scheme, _, provider_token = request.headers["authorization"].partition(" ")
    assert scheme == "bearer"
    header = jwt.get_unverified_header(provider_token)
    assert header["alg"] == "ES256" and header["kid"] == KEY_ID
    public = serialization.load_pem_private_key(store_key.encode(), None).public_key()
    assert jwt.decode(provider_token, public, algorithms=["ES256"])["iss"] == TEAM

    body = json.loads(request.content)
    assert body["aps"]["alert"]["body"] == "Needs your approval"
    assert body["aps"]["thread-id"] == f"{session}:appr-1"
    assert body["request_id"] == "appr-1" and body["chat_id"] == session
    assert body["session_id"] == session and body["kind"] == "approval" and body["registration_id"] == device_id
    assert body["registration_generation"] == 1 and body["delivery_id"] == _one_delivery()["id"]
    assert set(body["aps"]["alert"]) == {"title", "body"}
    assert body["aps"]["badge"] == needs_you_new and body["aps"]["mutable-content"] == 1
    as_of = body["agnes_badge_as_of"]
    assert body["agnes_badge"] == needs_you_new and isinstance(as_of, int) and before <= as_of <= after


def test_the_alert_body_names_the_conversation_when_it_has_a_title(pg_only, store_key, apns_calls):
    from src.repositories import chat_session_repo

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    titled = _session_for("analyst@test.com")
    long_title = "  Q3   revenue\nreport " + " ".join(["quarterly"] * 12)
    chat_session_repo().set_title(titled, long_title)
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, titled, "turn-1")) == 1
    assert _run(_one_delivery())["status"] == "sent"
    body = json.loads(apns_calls.calls[0].content)
    prefix = "Answered \u00b7 "
    text = body["aps"]["alert"]["body"]
    assert text.startswith(prefix + "Q3 revenue report quarterly") and text.endswith("quarterly\u2026")
    assert len(text) - len(prefix) <= 80

    untitled = _session_for("analyst@test.com")
    chat_session_repo().set_title(untitled, "Untitled chat")
    assert enqueue("analyst1", PushIntent(KIND_APPROVAL, untitled, "appr-1", 120)) == 1
    pending = [d for d in _deliveries() if d["session_id"] == untitled]
    assert _run(pending[0])["status"] == "sent"
    body = json.loads(apns_calls.calls[1].content)
    assert body["aps"]["alert"]["body"] == "Needs your approval"

    unclippable = _session_for("analyst@test.com")
    chat_session_repo().set_title(unclippable, "\u0301" * 100)
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, unclippable, "turn-2")) == 1
    pending = [d for d in _deliveries() if d["session_id"] == unclippable]
    assert _run(pending[0])["status"] == "sent"
    body = json.loads(apns_calls.calls[2].content)
    assert body["aps"]["alert"]["body"] == "Answered"

    repository_marked = _session_for("analyst@test.com")
    chat_session_repo().set_title(repository_marked, "Private repository plan")
    chat_session_repo().mark_repository_touched([repository_marked])
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, repository_marked, "turn-3")) == 1
    pending = [d for d in _deliveries() if d["session_id"] == repository_marked]
    assert _run(pending[0])["status"] == "sent"
    body = json.loads(apns_calls.calls[3].content)
    assert body["aps"]["alert"]["body"] == "Answered"


def test_an_agent_that_no_longer_resolves_keeps_the_conversation_title(pg_only, store_key, apns_calls):
    from src.repositories import chat_session_repo

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    chat_session_repo().set_title(session, "Q3 revenue report")
    _sql("UPDATE chat_sessions SET agent_id = :agent WHERE id = :id", agent="agent-gone", id=session)
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1")) == 1
    assert _run(_one_delivery())["status"] == "sent"
    alert = json.loads(apns_calls.calls[0].content)["aps"]["alert"]
    assert alert == {"title": "Agnes", "body": "Answered \u00b7 Q3 revenue report"}


def test_a_failed_badge_count_still_delivers_the_alert_without_a_badge(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1")) == 1
    _sql("ALTER TABLE notification_inbox_seen RENAME TO notification_inbox_seen_hidden")
    try:
        assert _run(_one_delivery())["status"] == "sent"
    finally:
        _sql("ALTER TABLE notification_inbox_seen_hidden RENAME TO notification_inbox_seen")
    body = json.loads(apns_calls.calls[0].content)
    assert "badge" not in body["aps"] and body["aps"]["alert"]["body"] == "Answered"
    assert "agnes_badge" not in body and "agnes_badge_as_of" not in body


def test_a_duplicate_event_sends_once_and_answers_in_one_session_coalesce(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1")) == 1
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1")) == 0
    assert enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-2")) == 1

    first, second = _deliveries()
    assert _run(first)["status"] == "sent"
    assert _run(first)["status"] == "skipped"
    assert _run(second)["status"] == "coalesced"
    assert len(apns_calls.calls) == 1


def test_concurrent_workers_on_one_delivery_send_exactly_once(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1"))
    delivery = _one_delivery()
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: _run(delivery), range(6)))
    assert len(apns_calls.calls) == 1
    assert [r["status"] for r in results].count("sent") == 1


def test_presence_suppresses_and_a_later_departure_re_arms_a_card(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    intent = PushIntent(KIND_APPROVAL, session, "appr-7", 300)
    assert enqueue("analyst1", intent) == 1
    presence.mark_present(session, "Analyst@Test.com")
    assert _run(_one_delivery())["status"] == "suppressed_present"
    assert apns_calls.calls == []

    presence.clear_present(session, "analyst@test.com")
    assert enqueue("analyst1", intent) == 1
    assert _run(_one_delivery())["status"] == "sent"
    assert enqueue("analyst1", intent) == 0


def test_a_resolved_card_is_not_pushed(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    assert enqueue("analyst1", PushIntent(KIND_APPROVAL, session, "appr-3", 300)) == 1
    presence.resolve_card(session, "appr-3")
    assert _run(_one_delivery())["status"] == "suppressed_resolved"
    assert apns_calls.calls == []


def test_a_card_resolved_after_its_push_was_sent_gets_a_silent_retract_even_while_the_person_is_present(
    pg_only, store_key, apns_calls
):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    device_id = _register(client, pat).json()["id"]
    session = _session_for("analyst@test.com")
    assert card_resolved(session, "appr-0") == 0
    assert enqueue("analyst1", PushIntent(KIND_APPROVAL, session, "appr-1", 300)) == 1
    assert _run(_one_delivery())["status"] == "sent"
    alert = json.loads(apns_calls.calls[0].content)
    assert alert["request_id"] == "appr-1"
    assert enqueue("analyst1", PushIntent(KIND_APPROVAL, session, "appr-9", 300)) == 1
    assert _run([d for d in _deliveries() if d["target_id"] == "appr-9"][0])["status"] == "sent"
    other = apns_calls.calls[1]
    assert other.headers["apns-collapse-id"] != apns_calls.calls[0].headers["apns-collapse-id"]
    assert json.loads(other.content)["aps"]["thread-id"] != alert["aps"]["thread-id"]

    presence.mark_present(session, "analyst@test.com")
    assert card_resolved(session, "appr-1") == 1
    assert card_resolved(session, "appr-1") == 0
    retract = [d for d in _deliveries() if d["kind"] == "retract"]
    assert len(retract) == 1
    assert _run(retract[0])["status"] == "sent"

    request = apns_calls.calls[2]
    assert request.headers["apns-push-type"] == "background"
    assert request.headers["apns-priority"] == "5"
    assert "apns-collapse-id" not in request.headers
    body = json.loads(request.content)
    assert body["aps"] == {"content-available": 1, "thread-id": alert["aps"]["thread-id"]}
    assert body["agnes_kind"] == "retract" and body["request_id"] == "appr-1" and body["chat_id"] == session
    assert body["registration_id"] == device_id
    assert "agnes_badge" not in body and "agnes_badge_as_of" not in body


def test_no_retract_is_queued_or_sent_while_push_notifications_are_switched_off(pg_only, store_key, apns_calls):
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    assert enqueue("analyst1", PushIntent(KIND_APPROVAL, session, "appr-5", 300)) == 1
    assert _run(_one_delivery())["status"] == "sent"
    path = _state_dir() / "instance.yaml"
    overlay = yaml.safe_load(path.read_text())
    overlay["push"]["apns"]["enabled"] = False
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()
    assert card_resolved(session, "appr-5") == 0
    assert [d for d in _deliveries() if d["kind"] == "retract"] == []
    overlay["push"]["apns"]["enabled"] = True
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()
    assert card_resolved(session, "appr-5") == 1
    retract = [d for d in _deliveries() if d["kind"] == "retract"]
    overlay["push"]["apns"]["enabled"] = False
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()
    assert _run(retract[0])["status"] == "unavailable"
    assert len(apns_calls.calls) == 1


def test_archiving_a_chat_queues_a_retract_for_the_alert_of_its_open_card(pg_only, store_key, tmp_path):
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager, LiveSession
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager
    from src.duckdb_conn import _open_duckdb
    from tests.chat_fakes import FakeHandle, FakeProvider

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    repo = ChatRepository(_open_duckdb(":memory:"))
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("d")
    workdir = WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    manager = ChatManager(
        provider=FakeProvider(),
        workdir_mgr=workdir,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )

    async def run() -> str:
        session = await manager.create_session(user_email="analyst@test.com", surface=Surface.WEB)
        assert enqueue("analyst1", PushIntent(KIND_APPROVAL, session.id, "appr-1", 300)) == 1
        _sql("UPDATE push_deliveries SET status = 'sent', sent_at = now() WHERE target_id = 'appr-1'")
        live = LiveSession(
            chat_id=session.id,
            user_email="analyst@test.com",
            state=SessionState.ACTIVE,
            handle=FakeHandle(),
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            surface=Surface.WEB.value,
            sinks=[],
        )
        live.pending_approvals["appr-1"] = {"type": "approval_request", "request_id": "appr-1"}
        manager._live[session.id] = live
        await manager.kill(session.id, reason="archived")
        await asyncio.gather(*manager._push._tasks)
        return session.id

    session_id = asyncio.run(run())
    retract = [d for d in _deliveries() if d["kind"] == "retract"]
    assert [(d["session_id"], d["target_id"]) for d in retract] == [(session_id, "appr-1")]
    assert not presence.is_card_pending(session_id, "appr-1")


def test_a_card_resolved_while_its_push_is_in_flight_is_retracted_once_the_send_lands(pg_only, store_key, monkeypatch):
    calls: list[httpx.Request] = []
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    resolved_mid_send: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            resolved_mid_send.append(card_resolved(session, "appr-2"))
        return httpx.Response(200, headers={"apns-id": str(uuid.uuid4())})

    monkeypatch.setattr(apns, "_gateway", apns.ApnsGateway(transport=httpx.MockTransport(handler)))
    assert enqueue("analyst1", PushIntent(KIND_APPROVAL, session, "appr-2", 300)) == 1
    assert _run(_one_delivery())["status"] == "sent"
    assert resolved_mid_send == [0]
    retract = [d for d in _deliveries() if d["kind"] == "retract"]
    assert len(retract) == 1
    assert _run(retract[0])["status"] == "sent"
    assert json.loads(calls[1].content)["agnes_kind"] == "retract"


@pytest.mark.parametrize("offset, disabled", [(timedelta(hours=-1), False), (timedelta(minutes=5), True)])
def test_a_410_disables_the_binding_only_when_newer_than_the_registration(
    pg_only, store_key, apns_calls, offset, disabled
):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    device_id = _register(client, pat).json()["id"]
    session = _session_for("analyst@test.com")
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1"))
    stamp = int((datetime.now(UTC) + offset).timestamp() * 1000)
    apns_calls.responses.append(httpx.Response(410, json={"reason": "Unregistered", "timestamp": stamp}))
    assert _run(_one_delivery())["status"] == "failed"
    assert (_device(device_id)["disabled_at"] is not None) is disabled


def test_a_server_error_retries_later_but_an_expired_card_is_dropped(pg_only, store_key, apns_calls):
    from app.worker.registry import Deferred

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1"))
    apns_calls.responses.append(httpx.Response(503, json={"reason": "ServiceUnavailable"}))
    retry = _run(_one_delivery())
    assert isinstance(retry, Deferred)
    assert retry.run_after > datetime.now(UTC) + timedelta(minutes=14)

    enqueue("analyst1", PushIntent(KIND_APPROVAL, session, "appr-5", 60))
    card = next(d for d in _deliveries() if d["kind"] == "approval")
    apns_calls.responses.append(httpx.Response(503, json={"reason": "ServiceUnavailable"}))
    assert _run(card) == {"status": "expired"}


def test_the_answered_hook_fires_for_a_completed_turn_and_not_for_cancelled_failed_or_budget_turns(
    pg_only, store_key, apns_calls
):
    from app.chat.manager import ChatManager

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    manager = ChatManager.__new__(ChatManager)
    manager._push = ChatPushNotifier()

    def live_for(session: str, outcome: str) -> SimpleNamespace:
        return SimpleNamespace(
            chat_id=session,
            user_email="analyst@test.com",
            surface=Surface.WEB.value,
            sinks=[],
            channel_seat=False,
            turn_outcome=outcome,
            turn_last_assistant=None,
            turn_sender_email=None,
            turn_opened_at=None,
            turn_first_token_ms=None,
            turn_error_kind=None,
        )

    async def run() -> None:
        for outcome in ("cancelled", "error", "budget"):
            manager._record_answer_ended(live_for(_session_for("analyst@test.com"), outcome), f"turn-{outcome}")
        completed_session = _session_for("analyst@test.com")
        manager._record_answer_ended(live_for(completed_session, "completed"), "turn-ok")
        await asyncio.gather(*manager._push._tasks)

    asyncio.run(run())
    rows = _deliveries()
    assert [r["event_key"] for r in rows] == ["answer:turn-ok"]


def test_an_interactive_attachment_of_the_recipient_skips_the_enqueue(pg_only, store_key):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    notifier = ChatPushNotifier()
    session = _session_for("analyst@test.com")
    attached = SimpleNamespace(participant_email="Analyst@test.com", sink=SimpleNamespace(supports_approvals=True))
    watching = SimpleNamespace(participant_email="analyst@test.com", sink=SimpleNamespace(supports_approvals=False))

    def live_with(*sinks) -> SimpleNamespace:
        return SimpleNamespace(
            chat_id=session,
            surface="web",
            sinks=list(sinks),
            channel_seat=False,
            pending_approvals={},
            pending_questions={},
        )

    async def run() -> None:
        notifier.answer_completed(live_with(attached), "turn-1", "analyst@test.com")
        await asyncio.gather(*notifier._tasks)
        assert _deliveries() == []
        notifier.answer_completed(live_with(watching), "turn-1", "analyst@test.com")
        await asyncio.gather(*notifier._tasks)

    asyncio.run(run())
    assert [r["event_key"] for r in _deliveries()] == ["answer:turn-1"]


def test_only_the_registered_phone_marks_its_own_notification_opened_once(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    other_pat, _ = _mint_pat("analyst1", "analyst@test.com")
    admin_pat, _ = _mint_pat("admin1", "admin@test.com")
    _register(client, pat)
    enqueue("analyst1", PushIntent(KIND_APPROVAL, _session_for("analyst@test.com"), "appr-1", 120))
    delivery = _one_delivery()

    def opened(token: str, delivery_id: str = delivery["id"]) -> int:
        return client.post(
            "/api/v1/me/push-deliveries/opened", json={"delivery_id": delivery_id}, headers=_bearer(token)
        ).status_code

    assert opened(pat) == 404, "a notification that was never sent cannot be opened"
    assert _run(delivery)["status"] == "sent"
    assert [opened(other_pat), opened(admin_pat), opened(pat, "no-such")] == [404, 404, 404]
    assert opened(pg_only["analyst_token"]) == 403
    assert _one_delivery()["first_opened_at"] is None
    assert opened(pat) == 204
    first = _one_delivery()["first_opened_at"]
    assert first is not None and opened(pat) == 204
    assert _one_delivery()["first_opened_at"] == first
    _register(client, admin_pat)
    assert [opened(pat), opened(admin_pat)] == [404, 404]


def test_push_signing_keys_are_write_only_validated_and_admin_only(push_env):
    client = push_env["client"]
    admin = _bearer(push_env["admin_token"])
    analyst = _bearer(push_env["analyst_token"])
    pem = _pem()
    assert client.put("/api/admin/push-secrets/sandbox", json={"value": pem}, headers=analyst).status_code == 403
    assert client.put("/api/admin/push-secrets/sandbox", json={"value": "not a key"}, headers=admin).status_code == 400
    assert client.put("/api/admin/push-secrets/staging", json={"value": pem}, headers=admin).status_code == 400
    assert client.put("/api/admin/push-secrets/sandbox", json={"value": pem}, headers=admin).status_code == 200
    status = client.get("/api/admin/push-secrets", headers=admin)
    assert {r["environment"]: r["has_value"] for r in status.json()["secrets"]} == {
        "sandbox": True,
        "production": False,
    }
    assert pem.splitlines()[1] not in status.text
    assert client.delete("/api/admin/push-secrets/sandbox", headers=admin).status_code == 204


def test_push_devices_answer_a_typed_501_on_the_duckdb_backend(push_env):
    if push_env["backend"] == "pg":
        pytest.skip("covered by the Postgres tests")
    response = push_env["client"].get("/api/v1/me/push-devices", headers=_bearer(push_env["analyst_token"]))
    assert response.status_code == 501 and response.json()["error"] == "requires_postgres_backend"


def test_a_stale_sending_row_is_resent_but_one_held_by_a_live_worker_is_not(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1"))
    delivery = _one_delivery()

    _sql("UPDATE push_deliveries SET status = 'sending', claimed_at = :t", t=datetime.now(UTC))
    assert _run(delivery) == {"status": "skipped", "reason": "not_pending"}
    assert apns_calls.calls == []

    _sql("UPDATE push_deliveries SET claimed_at = :t", t=datetime.now(UTC) - timedelta(minutes=10))
    assert _run(delivery)["status"] == "sent"
    assert len(apns_calls.calls) == 1


def test_reopening_a_suppressed_card_gets_its_own_job_and_the_old_job_stands_down(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    intent = PushIntent(KIND_APPROVAL, session, "appr-8", 300)
    assert enqueue("analyst1", intent) == 1
    first_run = _one_delivery()
    presence.mark_present(session, "analyst@test.com")
    assert _run(first_run)["status"] == "suppressed_present"
    presence.clear_present(session, "analyst@test.com")

    assert enqueue("analyst1", intent) == 1
    reopened = _one_delivery()
    assert reopened["arm_generation"] == 1
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        keys = sorted(
            conn.execute(sa.text("SELECT idempotency_key FROM jobs WHERE kind = 'push-deliver'")).scalars().all()
        )
    assert keys == [f"push-deliver:{reopened['id']}:0", f"push-deliver:{reopened['id']}:1"]

    assert _run(first_run) == {"status": "skipped", "reason": "superseded"}
    assert apns_calls.calls == []
    assert _run(reopened)["status"] == "sent"


def test_claiming_after_a_rebind_marks_the_delivery_stale_and_sends_nothing(pg_only, store_key, apns_calls):
    from src.repositories import push_deliveries_repo

    client = pg_only["client"]
    pat_a, _ = _mint_pat("analyst1", "analyst@test.com")
    pat_b, _ = _mint_pat("admin1", "admin@test.com")
    _register(client, pat_a)
    session = _session_for("analyst@test.com")
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1"))
    delivery = _one_delivery()
    _register(client, pat_b)

    with push_deliveries_repo().send_scope(delivery["id"], arm_generation=0, coalesce_seconds=30) as scope:
        assert scope.outcome == "stale" and scope.device is None
    assert _one_delivery()["status"] == "stale"
    assert apns_calls.calls == []


def test_a_rebind_attempted_during_an_in_flight_send_waits_and_the_send_goes_to_the_original_binding(
    pg_only, store_key, monkeypatch
):
    import threading

    from src.repositories import push_devices_repo

    client = pg_only["client"]
    pat_a, _ = _mint_pat("analyst1", "analyst@test.com")
    pat_b, jti_b = _mint_pat("admin1", "admin@test.com")
    device_id = _register(client, pat_a).json()["id"]
    session = _session_for("analyst@test.com")
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1"))
    delivery = _one_delivery()
    observed: dict = {}

    def rebind() -> None:
        push_devices_repo().register(
            user_id="admin1", token_jti=jti_b, topic=TOPIC, environment="sandbox", device_token=TOKEN_A, max_active=10
        )

    rebinder = threading.Thread(target=rebind)

    def handler(request: httpx.Request) -> httpx.Response:
        rebinder.start()
        rebinder.join(1.0)
        observed["blocked"] = rebinder.is_alive()
        observed["generation"] = json.loads(request.content)["registration_generation"]
        return httpx.Response(200, headers={"apns-id": str(uuid.uuid4())})

    monkeypatch.setattr(apns, "_gateway", apns.ApnsGateway(transport=httpx.MockTransport(handler)))
    assert _run(delivery)["status"] == "sent"
    rebinder.join(10)
    assert observed == {"blocked": True, "generation": 1}
    assert _device(device_id)["binding_generation"] == 2
    assert _one_delivery()["status"] == "sent"


def test_a_takeover_issues_a_new_claim_token_and_the_old_workers_settle_is_a_no_op(pg_only, store_key, apns_calls):
    from src.repositories import push_deliveries_repo

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1"))
    delivery = _one_delivery()
    _sql(
        "UPDATE push_deliveries SET status = 'sending', claim_token = 'old-worker', claimed_at = :t",
        t=datetime.now(UTC) - timedelta(minutes=10),
    )
    repo = push_deliveries_repo()
    with repo.send_scope(delivery["id"], arm_generation=0, coalesce_seconds=30) as scope:
        assert scope.outcome == "claimed"
        new_token = scope.claim_token
    assert new_token != "old-worker"

    repo.settle(delivery["id"], "sent", claim_token="old-worker")
    current = _one_delivery()
    assert current["status"] == "sending" and current["claim_token"] == new_token
    repo.settle(delivery["id"], "sent", claim_token=new_token)
    assert _one_delivery()["status"] == "sent"


def test_a_stuck_apns_call_is_cut_off_at_the_total_deadline(monkeypatch):
    import threading

    release = threading.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        release.wait(10)
        return httpx.Response(200)

    monkeypatch.setattr(apns, "TOTAL_TIMEOUT_S", 0.2)
    gateway = apns.ApnsGateway(transport=httpx.MockTransport(handler))
    credentials = apns.ApnsCredentials("sandbox", TEAM, KEY_ID, _pem())
    request = apns.ApnsRequest(TOKEN_A, TOPIC, {"aps": {}}, "card-x", 0)
    try:
        response = gateway.send(credentials, request)
    finally:
        release.set()
    assert response.status == 0 and response.reason == "transport_DeadlineExceeded"


def test_a_resolved_card_cannot_be_resurrected_by_a_late_enqueue(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    presence.resolve_card(session, "appr-4")
    assert enqueue("analyst1", PushIntent(KIND_APPROVAL, session, "appr-4", 300)) == 0
    assert _deliveries() == []
    assert not presence.is_card_pending(session, "appr-4")


def test_maintenance_prunes_old_ledger_rows_and_requeues_stranded_deliveries(pg_only, store_key, apns_calls):
    from src.push.maintenance import run_push_maintenance

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register(client, pat)
    session = _session_for("analyst@test.com")
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-old"))
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-stranded"))
    old, stranded = _deliveries()
    _sql(
        "UPDATE push_deliveries SET status = 'sent', created_at = :t WHERE id = :id",
        t=datetime(2020, 1, 1, tzinfo=UTC),
        id=old["id"],
    )
    _sql("DELETE FROM jobs WHERE kind = 'push-deliver'")
    _sql(
        "UPDATE push_deliveries SET updated_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(minutes=5),
        id=stranded["id"],
    )

    result = run_push_maintenance({})
    assert result == {"status": "ok", "pruned": 1, "requeued": 1}
    assert [d["event_key"] for d in _deliveries()] == ["answer:turn-stranded"]
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        keys = conn.execute(sa.text("SELECT idempotency_key FROM jobs WHERE kind = 'push-deliver'")).scalars().all()
    assert keys == [f"push-deliver:{stranded['id']}:0"]
    assert run_push_maintenance({})["requeued"] == 0


def test_the_presence_loop_keeps_refreshing_after_one_failed_refresh(monkeypatch):
    notifier = ChatPushNotifier()
    monkeypatch.setattr(presence, "PRESENCE_REFRESH_S", 0.01)
    monkeypatch.setattr("app.chat.push_notify.apns_enabled", lambda: True)
    real_mark = presence.mark_present
    state = {"calls": 0, "marks": 0}
    attached = SimpleNamespace(participant_email="analyst@test.com", sink=SimpleNamespace(supports_approvals=True))
    live = SimpleNamespace(chat_id="chat_presence", sinks=[attached], channel_seat=False, state=SessionState.ACTIVE)

    async def refreshed_after_a_failure() -> bool:
        loop = asyncio.get_running_loop()
        recovered = asyncio.Event()

        def flaky(chat_id: str, email: str) -> None:
            state["calls"] += 1
            if state["calls"] == 2:
                raise RuntimeError("store unavailable")
            real_mark(chat_id, email)
            state["marks"] += 1
            if state["marks"] >= 3:
                loop.call_soon_threadsafe(recovered.set)

        monkeypatch.setattr(presence, "mark_present", flaky)
        await notifier.sync_presence(live)
        await asyncio.wait_for(recovered.wait(), 10)
        return not notifier._presence_loops["chat_presence"].done()

    assert asyncio.run(refreshed_after_a_failure())
    assert presence.is_present("chat_presence", "analyst@test.com")
