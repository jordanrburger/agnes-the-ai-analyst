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
from app.chat.approval_level import NOTIFICATION_DECIDABLE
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
    from src.push import inbox_signal

    monkeypatch.setattr(inbox_signal, "_waiting", set())
    monkeypatch.setattr(inbox_signal, "_start_timer", lambda mode: None)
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
    assert off.status_code == 503
    assert off.json() == {"error": "push_not_enabled", "request_id": off.headers["x-request-id"]}

    overlay["push"]["apns"]["enabled"] = True
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()
    assert _register(client, pat, "11" * 32).status_code == 200
    no_production_key = _register(client, pat, "11" * 32, "production")
    assert no_production_key.status_code == 503
    assert no_production_key.json() == {
        "error": "push_not_enabled",
        "request_id": no_production_key.headers["x-request-id"],
    }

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


def _queue_row(queue: str = "source_gaps") -> None:
    from src.repositories import notifications_inbox_repo

    notifications_inbox_repo().upsert_rolling(
        user_id="analyst1",
        rearm=True,
        kind="admin_queue",
        title="T",
        event_key=f"admin_queue:{queue}",
        target_type=queue,
        target_id=queue,
    )


@pytest.mark.parametrize(
    "event_key, target_type, target_id, rolled",
    [
        ("admin_queue:source_gaps", "source_gaps", "source_gaps", True),
        ("admin_queue:issue_reports", "admin_queue", "issue_reports", True),
        ("admin_queue:issue_reports:r1", "issue_reports", "r1", False),
        ("admin_queue:x", None, None, False),
    ],
)
def test_the_roll_up_rule_is_the_same_in_python_and_in_sql(pg_only, event_key, target_type, target_id, rolled):
    from src.db_pg import get_engine
    from src.inbox_roll_up import is_roll_up, roll_up_sql

    _inbox_item(event_key, kind="admin_queue", target_type=target_type, target_id=target_id)
    with get_engine().connect() as conn:
        in_sql = conn.execute(sa.text(f"SELECT {roll_up_sql()} FROM notifications")).scalar()
    assert in_sql is rolled and is_roll_up(_notification(event_key)) is rolled


def test_a_single_request_in_an_admin_queue_still_alerts_every_phone(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(client, pat, "11" * 32)
    _register_structured(client, pat, "22" * 32, alert_level="needs_you")
    _inbox_item(
        "admin_queue:data_requests:r1", kind="admin_queue", target_type="data_requests", target_id="r1", reopen=True
    )
    _drain()
    deliveries = _inbox_deliveries()
    assert len(deliveries) == 2
    for delivery in deliveries:
        assert _run(delivery)["status"] == "sent"
    body = json.loads(apns_calls.calls[0].content)
    assert body["aps"]["category"] == "AGNES_NEEDS_YOU" and body["aps"]["interruption-level"] == "active"
    assert body["aps"]["sound"] == "default" and body["aps"]["badge"] == 0

    from app.notifications import resolve_notifications

    resolve_notifications("admin_queue:data_requests:r1", "Done")
    _inbox_item(
        "admin_queue:data_requests:r1", kind="admin_queue", target_type="data_requests", target_id="r1", reopen=True
    )
    assert _drain()["queued"] == 2


def test_an_admin_queue_roll_up_is_a_silent_update_at_most_once_a_day(pg_only, store_key, apns_calls):
    from src.repositories import notifications_inbox_repo

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    phone = _register_structured(client, pat, "11" * 32).json()
    _register_structured(client, pat, "22" * 32, alert_level="needs_you")
    _queue_row()
    _drain()
    [delivery] = _inbox_deliveries()
    assert delivery["device_id"] == phone["id"]
    assert _run(delivery)["status"] == "sent"
    body = json.loads(apns_calls.calls[0].content)
    assert body["aps"]["category"] == "AGNES_UPDATE" and body["aps"]["interruption-level"] == "passive"
    assert "sound" not in body["aps"] and body["aps"]["badge"] == 0 and body["agnes_badge"] == 0

    def returns() -> int:
        notifications_inbox_repo().mark_read("analyst1", _notification("admin_queue:source_gaps")["id"])
        _queue_row()
        return _drain()["queued"]

    assert returns() == 0
    _queue_row("another_queue")
    assert _drain()["queued"] == 1
    _sql("UPDATE push_deliveries SET created_at = now() - interval '25 hours', sent_at = now() - interval '25 hours'")
    assert returns() == 1


def test_an_opened_inbox_push_is_counted_and_a_retract_never_is(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(client, pat)
    _inbox_overlay(inbox_burst_limit=1)
    notification_id = _inbox_item()
    _inbox_item("second")
    _drain()
    for delivery in [d for d in _deliveries() if d["status"] == "queued"]:
        assert _run(delivery)["status"] == "sent"
        shown = json.loads(apns_calls.calls[-1].content)["delivery_id"]
        assert shown == delivery["id"]
        opened = client.post("/api/v1/me/push-deliveries/opened", json={"delivery_id": shown}, headers=_bearer(pat))
        assert opened.status_code == 204
    client.post(f"/api/notifications/{notification_id}/read", headers=_bearer(pat))
    _drain()
    [retract] = _inbox_deliveries("retract")
    assert _run(retract)["status"] == "sent"
    refused = client.post(
        "/api/v1/me/push-deliveries/opened", json={"delivery_id": retract["id"]}, headers=_bearer(pat)
    )
    assert refused.status_code == 404
    report = client.get("/api/admin/cards/report", headers=_bearer(pg_only["admin_token"])).json()
    assert report["pushes"] == [
        {"kind": "inbox", "sent": 1, "opened": 1},
        {"kind": "inbox_summary", "sent": 1, "opened": 1},
    ]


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


ROW_TEXT = "private-row-text"


def _register_structured(client, pat: str, token: str = TOKEN_A, **extra):
    return client.put(
        "/api/v1/me/push-devices",
        json={"device_token": token, "environment": "sandbox", "capabilities": ["structured_v1", "later_v9"], **extra},
        headers=_bearer(pat),
    )


def _inbox_item(
    key: str = "inbox:1", kind: str = "agent_question", user_id: str = "analyst1", reopen: bool = False, **target
) -> str:
    from app.notifications import record_in_inbox

    record_in_inbox(
        user_id,
        {"kind": kind, "title": f"{ROW_TEXT} title", "body": f"{ROW_TEXT} body", "event_key": key, **target},
        reopen=reopen,
    )
    return _notification(key)["id"]


def _notification(key: str) -> dict:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        row = conn.execute(sa.text("SELECT * FROM notifications WHERE event_key = :k"), {"k": key}).one()
    return dict(row._mapping)


def _drain() -> dict:
    from src.push.inbox import run_inbox_drain

    return run_inbox_drain({})


def _inbox_deliveries(kind: str = "inbox") -> list[dict]:
    return [d for d in _deliveries() if d["kind"] == kind]


def _inbox_overlay(**push) -> None:
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    path = _state_dir() / "instance.yaml"
    overlay = yaml.safe_load(path.read_text())
    for key, value in push.items():
        if key == "enabled":
            overlay["push"]["apns"]["enabled"] = value
        else:
            overlay["push"][key] = value
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()


def test_an_inbox_item_is_pushed_once_with_fixed_text_only(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    registered = _register_structured(client, pat).json()
    assert registered["capabilities"] == ["structured_v1"] and registered["alert_level"] == "everything"
    notification_id = _inbox_item()
    _inbox_item("inbox:other", user_id="admin1")

    assert _drain()["queued"] == 1
    assert _drain()["claimed"] == 0
    [delivery] = _inbox_deliveries()
    assert delivery["session_id"] is None and delivery["event_key"] == f"inbox:{notification_id}:1"
    assert _run(delivery)["status"] == "sent"
    request = apns_calls.calls[0]
    assert request.headers["apns-push-type"] == "alert"
    assert request.headers["apns-collapse-id"] == apns.collapse_id_for("inbox", notification_id)
    assert ROW_TEXT not in request.content.decode()
    body = json.loads(request.content)
    aps = body["aps"]
    assert aps["alert"] == {
        "title": "Agents",
        "subtitle": "Needs your answer",
        "body": "Open Agnes to see what is waiting for you.",
    }
    assert aps["category"] == "AGNES_NEEDS_YOU" and aps["interruption-level"] == "active"
    assert aps["sound"] == "default" and aps["mutable-content"] == 1 and aps["badge"] == 1
    assert aps["thread-id"].startswith(f"{registered['id']}:1:")
    assert body["kind"] == "inbox" and body["notification_id"] == notification_id
    assert body["notification_generation"] == 1
    assert body["delivery_id"] == delivery["id"] and body["registration_id"] == registered["id"]
    assert body["registration_generation"] == 1 and "session_id" not in body and "deadline" not in body

    _inbox_item("inbox:update", kind="artifact_mention")
    _drain()
    update = next(d for d in _inbox_deliveries() if d["status"] == "queued")
    assert _run(update)["status"] == "sent"
    aps = json.loads(apns_calls.calls[1].content)["aps"]
    assert aps["category"] == "AGNES_UPDATE" and aps["interruption-level"] == "passive" and "sound" not in aps


def test_a_rolled_back_notification_is_never_pushed(pg_only, store_key):
    from src.db_pg import get_engine
    from src.repositories import notifications_inbox_repo

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    with pytest.raises(RuntimeError):
        with get_engine().begin() as conn:
            notifications_inbox_repo().add_on(
                conn, user_id="analyst1", kind="agent_question", title="T", event_key="rolled-back"
            )
            raise RuntimeError("the work failed")
    assert _drain()["claimed"] == 0
    assert _deliveries() == []


def test_concurrent_drains_make_one_delivery_per_phone(pg_only, store_key):
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    for number in range(5):
        _inbox_item(f"many:{number}")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: _drain(), range(4)))
    assert sum(r["queued"] for r in results) == 5
    assert len(_inbox_deliveries()) == 5


def test_a_crash_after_the_drain_committed_is_recovered_by_the_stranded_check(pg_only, store_key, monkeypatch):
    from src.push import inbox
    from src.push.service import reconcile_stranded

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    _inbox_item()

    def crash(_armed):
        raise RuntimeError("worker died")

    with monkeypatch.context() as patched:
        patched.setattr(inbox, "_queue", crash)
        with pytest.raises(RuntimeError):
            _drain()
    assert _notification("inbox:1")["push_state"] == "done" and len(_inbox_deliveries()) == 1
    _sql("UPDATE push_deliveries SET updated_at = now() - interval '5 minutes'")
    assert reconcile_stranded() == 1


def test_a_drain_that_fails_before_its_commit_keeps_the_notification_pending(pg_only, store_key, monkeypatch):
    from src.repositories.push_deliveries_pg import PushDeliveriesPgRepository

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    _inbox_item()

    def fail(*_args, **_kwargs):
        raise RuntimeError("ledger unavailable")

    with monkeypatch.context() as patched:
        patched.setattr(PushDeliveriesPgRepository, "enqueue_on", fail)
        with pytest.raises(RuntimeError):
            _drain()
    assert _notification("inbox:1")["push_state"] == "pending"
    assert _drain()["queued"] == 1


def test_a_reopened_item_alerts_again_and_an_update_of_an_unread_one_does_not(pg_only, store_key, apns_calls):
    from app.notifications import resolve_notifications

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    notification_id = _inbox_item(reopen=True)
    _drain()
    [first] = _inbox_deliveries()

    _inbox_item(reopen=True)
    assert _drain()["claimed"] == 0

    resolve_notifications("inbox:1", "Done")
    _inbox_item(reopen=True)
    assert _drain()["queued"] == 1
    second = next(d for d in _inbox_deliveries() if d["id"] != first["id"])
    assert second["event_key"] == f"inbox:{notification_id}:2"
    assert _run(first) == {"status": "suppressed_resolved", "reason": "superseded"}
    assert _run(second)["status"] == "sent"
    assert len(apns_calls.calls) == 1


def test_switching_push_on_does_not_flood_and_a_stale_backlog_is_not_pushed(pg_only, store_key):
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    _inbox_overlay(enabled=False)
    for number in range(3):
        _inbox_item(f"off:{number}")
    assert _drain() == {"status": "off", "suppressed": 3}
    _inbox_overlay(enabled=True, inbox_max_age_minutes=10)
    assert _drain()["claimed"] == 0

    _inbox_item("old")
    _sql("UPDATE notifications SET created_at = now() - interval '11 minutes' WHERE event_key = 'old'")
    assert _drain()["queued"] == 0
    assert _notification("old")["push_state"] == "done" and _deliveries() == []


def test_an_item_that_is_not_shown_yet_waits_and_a_handled_one_is_dropped(pg_only, store_key):
    from app.notifications import resolve_notifications
    from src.repositories import notifications_inbox_repo

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    notifications_inbox_repo().add(
        user_id="analyst1",
        kind="agent_question",
        title="T",
        event_key="later",
        visible_after=datetime.now(UTC) + timedelta(hours=1),
    )
    _inbox_item("handled")
    resolve_notifications("handled", "Done")
    assert _drain()["queued"] == 0
    assert _notification("later")["push_state"] == "pending"
    assert _notification("handled")["push_state"] == "done"


@pytest.mark.parametrize(
    "kind", ["chat_approval", "chat_question", "computer_hand_request", "agent_schedule_attention"]
)
def test_kinds_with_their_own_push_or_no_inbox_row_are_never_drained(pg_only, kind):
    _inbox_item(kind=kind)
    row = _notification("inbox:1")
    assert row["push_state"] is None and row["push_generation"] == 0


def test_the_drain_takes_bounded_batches_and_asks_for_the_rest(pg_only, store_key, monkeypatch):
    from src.push import inbox

    asked: list[bool] = []
    monkeypatch.setattr(inbox, "DRAIN_BATCH", 2)
    monkeypatch.setattr(inbox, "MAX_DRAIN_BATCHES", 2)
    monkeypatch.setattr(inbox, "enqueue_drain", lambda mode: asked.append(True))
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    for number in range(5):
        _inbox_item(f"burst:{number}")
    assert _drain()["claimed"] == 4 and asked == [True]
    assert _drain()["claimed"] == 1 and asked == [True]


def test_each_phone_gets_only_what_it_asked_for_and_can_show(pg_only, store_key, apns_calls):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    everything = _register_structured(client, pat, "11" * 32).json()
    quiet = _register_structured(client, pat, "22" * 32, alert_level="needs_you").json()
    _register(client, pat, "33" * 32)
    listed = {d["id"]: d for d in client.get("/api/v1/me/push-devices", headers=_bearer(pat)).json()["devices"]}
    assert listed[quiet["id"]]["alert_level"] == "needs_you"
    assert _register_structured(client, pat, "22" * 32).json()["alert_level"] == "needs_you"

    _inbox_item("update", kind="artifact_mention")
    _drain()
    assert [d["device_id"] for d in _inbox_deliveries()] == [everything["id"]]
    _inbox_item("todo")
    _drain()
    todo = [d for d in _inbox_deliveries() if d["notification_id"] == _notification("todo")["id"]]
    assert {d["device_id"] for d in todo} == {everything["id"], quiet["id"]}

    assert _register_structured(client, pat, "11" * 32, alert_level="needs_you").status_code == 200
    update = next(d for d in _inbox_deliveries() if d["notification_id"] == _notification("update")["id"])
    assert _run(update) == {"status": "suppressed_preference", "reason": "needs_you_only"}
    assert _register(client, pat, "22" * 32).json()["capabilities"] == []
    to_quiet = next(d for d in todo if d["device_id"] == quiet["id"])
    assert _run(to_quiet) == {"status": "suppressed_preference", "reason": "no_capability"}

    session = _session_for("analyst@test.com")
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1"))
    answer = next(d for d in _deliveries() if d["kind"] == "answer" and d["device_id"] == everything["id"])
    assert _run(answer) == {"status": "suppressed_preference", "reason": "needs_you_only"}
    assert apns_calls.calls == []


def _artifact(owner: str = "analyst1", title: str = "Q3 plan") -> str:
    from src.repositories import artifacts_repo

    return artifacts_repo().create(
        owner_user_id=owner, title=title, visibility="private", instance_audience="shared", reader_menu=False
    )["id"]


def test_an_artifact_title_is_shown_only_while_the_person_can_open_it(pg_only, store_key, apns_calls):
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    artifact_id = _artifact()
    _inbox_item("share", kind="artifact_share", target_type="artifact", target_id=artifact_id)
    _drain()
    [delivery] = _inbox_deliveries()
    assert _run(delivery)["status"] == "sent"
    assert json.loads(apns_calls.calls[0].content)["aps"]["alert"] == {
        "title": "Artifacts",
        "subtitle": "Shared with you",
        "body": "Q3 plan",
    }

    _inbox_item("share:2", kind="artifact_share", target_type="artifact", target_id=artifact_id)
    _inbox_item("consent", kind="workflow_consent", target_type="artifact", target_id=artifact_id)
    _drain()
    waiting = {d["notification_id"]: d for d in _inbox_deliveries() if d["status"] == "queued"}
    _sql("UPDATE artifacts SET owner_user_id = 'admin1' WHERE id = :id", id=artifact_id)
    refused = waiting[_notification("share:2")["id"]]
    assert _run(refused) == {"status": "stale", "reason": "no_target_access"}
    assert _run(waiting[_notification("consent")["id"]])["status"] == "sent"
    last = apns_calls.calls[-1].content.decode()
    assert "Q3 plan" not in last and ROW_TEXT not in last
    assert json.loads(last)["aps"]["alert"]["body"] == "Open Agnes to read it."


@pytest.mark.parametrize("gone", ["deleted", "read", "resolved", "expired"])
def test_an_item_that_went_away_after_the_drain_is_not_sent(pg_only, store_key, apns_calls, gone):
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    notification_id = _inbox_item()
    _drain()
    statement = {
        "deleted": "DELETE FROM notifications WHERE id = :id",
        "read": "UPDATE notifications SET read_at = now() WHERE id = :id",
        "resolved": "UPDATE notifications SET resolved_at = now() WHERE id = :id",
        "expired": "UPDATE notifications SET expires_at = now() - interval '1 second' WHERE id = :id",
    }[gone]
    _sql(statement, id=notification_id)
    assert _run(_inbox_deliveries()[0])["status"] == "suppressed_resolved"
    assert apns_calls.calls == []


def test_only_a_sent_inbox_alert_is_retracted_and_only_while_the_item_is_closed(pg_only, store_key, apns_calls):
    from app.notifications import resolve_notifications

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    registered = _register_structured(client, pat).json()
    sent_id = _inbox_item("sent", reopen=True)
    unsent_id = _inbox_item("unsent")
    _drain()
    by_item = {d["notification_id"]: d for d in _inbox_deliveries()}
    assert _run(by_item[sent_id])["status"] == "sent"
    assert client.post(f"/api/notifications/{sent_id}/read", headers=_bearer(pat)).status_code == 200
    assert client.post(f"/api/notifications/{unsent_id}/read", headers=_bearer(pat)).status_code == 200
    assert _drain()["retracted"] == 1
    assert _drain()["retracted"] == 0
    [retract] = _inbox_deliveries("retract")
    assert _run(retract)["status"] == "sent"
    request = apns_calls.calls[-1]
    assert request.headers["apns-push-type"] == "background" and request.headers["apns-priority"] == "5"
    assert json.loads(request.content) == {
        "aps": {"content-available": 1},
        "agnes_kind": "retract",
        "kind": "retract",
        "notification_id": sent_id,
        "notification_generation": 1,
        "registration_id": registered["id"],
        "registration_generation": 1,
    }

    resolve_notifications("sent", "Done")
    _inbox_item("sent", reopen=True)
    _drain()
    again = next(d for d in _inbox_deliveries() if d["event_key"] == f"inbox:{sent_id}:2")
    assert _run(again)["status"] == "sent"
    resolve_notifications("sent", "Done")
    assert _drain()["retracted"] == 1
    second = next(d for d in _inbox_deliveries("retract") if d["generation"] == 2)
    _inbox_item("sent", reopen=True)
    assert _run(second) == {"status": "suppressed_resolved", "reason": "open_again"}


def test_a_notification_row_is_not_locked_while_apns_is_called(pg_only, store_key, monkeypatch):
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    notification_id = _inbox_item()
    _drain()

    def handler(request: httpx.Request) -> httpx.Response:
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            conn.execute(
                sa.text("SELECT 1 FROM notifications WHERE id = :id FOR UPDATE NOWAIT"), {"id": notification_id}
            )
        return httpx.Response(200, headers={"apns-id": str(uuid.uuid4())})

    monkeypatch.setattr(apns, "_gateway", apns.ApnsGateway(transport=httpx.MockTransport(handler)))
    assert _run(_inbox_deliveries()[0])["status"] == "sent"


def test_a_capable_phone_gets_the_chat_alert_in_three_lines_with_the_cards_fixed_deadline(
    pg_only, store_key, apns_calls
):
    from app.chat.card_inbox import card_event_key
    from src.repositories import chat_session_repo, notifications_inbox_repo

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(client, pat)
    session = _session_for("analyst@test.com")
    chat_session_repo().set_title(session, "Q3 revenue report")
    deadline = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=10)
    notifications_inbox_repo().add(
        user_id="analyst1",
        kind="chat_approval",
        title="T",
        event_key=card_event_key(session, "approval", "appr-1"),
        expires_at=deadline,
    )
    enqueue("analyst1", PushIntent(KIND_APPROVAL, session, "appr-1", 120))
    assert _run(_one_delivery())["status"] == "sent"
    body = json.loads(apns_calls.calls[0].content)
    assert body["aps"]["alert"] == {
        "title": "Agnes",
        "subtitle": "Needs your approval",
        "body": "Q3 revenue report",
    }
    assert body["aps"]["category"] == "AGNES_NEEDS_YOU" and body["aps"]["relevance-score"] == 1.0
    assert body["deadline"] == int(deadline.timestamp())
    key = card_event_key(session, "approval", "appr-1")
    assert body["notification_id"] == _notification(key)["id"]
    assert body["session_id"] == body["chat_id"] == session and body["request_id"] == "appr-1"
    assert body["aps"]["thread-id"] == f"{session}:appr-1" and body["aps"]["sound"] == "default"

    chat_session_repo().mark_repository_touched([session])
    enqueue("analyst1", PushIntent(KIND_ANSWER, session, "turn-1"))
    answer = next(d for d in _deliveries() if d["kind"] == "answer")
    assert _run(answer)["status"] == "sent"
    content = apns_calls.calls[1].content.decode()
    assert "Q3 revenue report" not in content
    assert json.loads(content)["aps"]["alert"] == {
        "title": "Agnes",
        "subtitle": "Answered",
        "body": "Open the conversation to read it.",
    }


def test_the_chat_payload_of_an_older_app_is_unchanged_to_the_byte():
    payload = apns.build_payload(
        title="Agnes",
        body="Needs your approval \u00b7 Q3",
        thread_id="chat_1:appr-1",
        session_id="chat_1",
        kind="approval",
        registration_id="dev-1",
        registration_generation=2,
        request_id="appr-1",
        badge=3,
        badge_as_of=1700000000000,
        delivery_id="del-1",
    )
    assert json.dumps(payload, separators=(",", ":")) == (
        '{"aps":{"alert":{"title":"Agnes","body":"Needs your approval \\u00b7 Q3"},"sound":"default",'
        '"thread-id":"chat_1:appr-1","mutable-content":1,"badge":3},"session_id":"chat_1","kind":"approval",'
        '"registration_id":"dev-1","registration_generation":2,"delivery_id":"del-1","agnes_badge":3,"agnes_badge_as_of":1700000000000,'
        '"request_id":"appr-1","chat_id":"chat_1"}'
    )


def _every_kind() -> list[str]:
    from app.notifications import _REASONS, NEEDS_YOU_KINDS
    from src.push.inbox_phrases import PHRASES

    return sorted({*_REASONS, *NEEDS_YOU_KINDS, *PHRASES, "wallet.low_balance", "a_kind_added_later"})


def test_every_known_kind_has_its_own_lock_screen_phrase():
    from app.notifications import _REASONS, NEEDS_YOU_KINDS
    from src.push.inbox_phrases import GENERIC, PHRASES, phrase_for

    assert set(_REASONS) | set(NEEDS_YOU_KINDS) <= set(PHRASES)
    assert phrase_for("a_kind_added_later") is GENERIC


@pytest.mark.parametrize("kind", _every_kind())
def test_no_kind_puts_the_rows_own_text_on_the_lock_screen(kind):
    from src.push.inbox_projection import project

    row = {
        "id": "n1",
        "kind": kind,
        "title": ROW_TEXT,
        "body": ROW_TEXT,
        "url": f"/x/{ROW_TEXT}",
        "target_type": ROW_TEXT,
        "target_id": ROW_TEXT,
        "event_key": ROW_TEXT,
    }
    shown = project(row, {"id": "u1", "name": ROW_TEXT, "email": ROW_TEXT})
    assert shown is not None
    assert ROW_TEXT not in json.dumps([shown.title, shown.subtitle, shown.body, shown.area])
    assert shown.title and shown.subtitle and shown.body


def test_inbox_changes_ask_for_one_drain_and_only_while_push_is_on(pg_only, monkeypatch):
    from src.push import inbox_signal

    started: list[bool] = []
    monkeypatch.setattr(inbox_signal, "_start_timer", lambda mode: started.append(mode))
    _inbox_item("one")
    _inbox_item("two")
    assert started == ["pending"]
    inbox_signal._fire("pending")
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM jobs WHERE kind = 'push-inbox-drain'")).scalar() == 1
    _inbox_overlay(enabled=False)
    _inbox_item("three")
    assert started == ["pending"]


def test_a_drain_is_asked_for_only_after_the_callers_transaction_commits(pg_only, monkeypatch):
    from src.db_pg import get_engine
    from src.push import inbox_signal
    from src.repositories import notifications_inbox_repo

    started: list[str] = []
    monkeypatch.setattr(inbox_signal, "_start_timer", lambda mode: started.append(mode))
    repo = notifications_inbox_repo()
    with pytest.raises(RuntimeError):
        with get_engine().begin() as conn:
            repo.add_on(conn, user_id="analyst1", kind="agent_question", title="T", event_key="lost")
            raise RuntimeError
    assert started == []
    with get_engine().begin() as conn:
        repo.add_on(conn, user_id="analyst1", kind="agent_question", title="T", event_key="kept")
        assert started == []
    assert started == ["pending"]
    repo.resolve("kept", "Done")
    assert started == ["pending", "closed"]


def _change_while_waiting_for_the_phone(monkeypatch, *statements: tuple[str, dict]) -> None:
    from contextlib import contextmanager

    from src.repositories.push_deliveries_pg import PushDeliveriesPgRepository

    real = PushDeliveriesPgRepository.send_scope

    @contextmanager
    def delayed(self, delivery_id, **kwargs):
        with real(self, delivery_id, **kwargs) as scope:
            for statement, params in statements:
                _sql(statement, **params)
            yield scope

    monkeypatch.setattr(PushDeliveriesPgRepository, "send_scope", delayed)


@pytest.mark.parametrize("change", ["reopened", "read", "expired"])
def test_the_item_is_checked_again_once_the_phone_is_locked(pg_only, store_key, apns_calls, monkeypatch, change):
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    notification_id = _inbox_item()
    _drain()
    statement, expected = {
        "reopened": ("UPDATE notifications SET push_generation = 2 WHERE id = :item", "superseded"),
        "read": ("UPDATE notifications SET read_at = now() WHERE id = :item", "not_waiting"),
        "expired": ("UPDATE notifications SET expires_at = now() WHERE id = :item", "not_waiting"),
    }[change]
    _change_while_waiting_for_the_phone(monkeypatch, (statement, {"item": notification_id}))
    assert _run(_inbox_deliveries()[0])["reason"] == expected
    assert apns_calls.calls == []


def test_an_expiry_reminder_queued_before_artifact_status_was_turned_off_is_not_sent(pg_only, store_key, apns_calls):
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    _inbox_item("expiry", kind="artifact_expiry", target_type="artifact", target_id=_artifact())
    _drain()
    [delivery] = _inbox_deliveries()
    path = _state_dir() / "instance.yaml"
    overlay = yaml.safe_load(path.read_text())
    overlay.setdefault("features", {})["artifact_status"] = False
    path.write_text(yaml.safe_dump(overlay))
    reset_cache()

    assert _run(delivery)["reason"] == "not_waiting"
    assert apns_calls.calls == []


@pytest.mark.parametrize("change", ["access", "token"])
def test_a_render_that_waited_for_the_phone_is_thrown_away_and_access_checked_again(
    pg_only, store_key, apns_calls, monkeypatch, change
):
    from src.push import delivery as sender

    pat, jti = _mint_pat("analyst1", "analyst@test.com")
    device_id = _register_structured(pg_only["client"], pat).json()["id"]
    artifact_id = _artifact()
    _inbox_item("share", kind="artifact_share", target_type="artifact", target_id=artifact_id)
    _drain()
    statement, params, expected = {
        "access": (
            "UPDATE artifacts SET owner_user_id = 'admin1' WHERE id = :id",
            {"id": artifact_id},
            "no_target_access",
        ),
        "token": ("UPDATE personal_access_tokens SET revoked_at = now() WHERE id = :id", {"id": jti}, "token_invalid"),
    }[change]
    monkeypatch.setattr(sender, "RENDER_FRESH_S", 0.0)
    _change_while_waiting_for_the_phone(monkeypatch, (statement, params))
    [waiting] = _inbox_deliveries()
    assert _run(waiting) == {"status": "stale", "reason": expected}
    assert apns_calls.calls == []
    assert (_device(device_id)["disabled_at"] is not None) is (change == "token")


def test_a_phone_that_stays_busy_gets_the_push_on_the_last_try(pg_only, store_key, apns_calls, monkeypatch):
    from src.push import delivery as sender

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    _inbox_item()
    _drain()
    monkeypatch.setattr(sender, "RENDER_FRESH_S", -1.0)
    assert _run(_inbox_deliveries()[0])["status"] == "sent"
    [delivery] = _inbox_deliveries()
    assert delivery["attempts"] == 1 and len(apns_calls.calls) == 1


def test_a_slow_preparation_with_a_free_phone_sends_on_the_first_try(pg_only, store_key, apns_calls, monkeypatch):
    from src.push import delivery as sender

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    _inbox_item()
    _drain()
    clock = {"now": 0.0}
    prepared: list[bool] = []
    real = sender._prepare

    def slow(*args):
        clock["now"] += 60.0
        prepared.append(True)
        return real(*args)

    monkeypatch.setattr(sender, "time", SimpleNamespace(monotonic=lambda: clock["now"]))
    monkeypatch.setattr(sender, "_prepare", slow)
    assert _run(_inbox_deliveries()[0])["status"] == "sent"
    assert prepared == [True] and len(apns_calls.calls) == 1


def test_no_second_connection_is_taken_while_a_send_holds_one(pg_only, store_key, apns_calls, monkeypatch):
    import threading
    from contextlib import contextmanager

    from src.db_pg import get_engine
    from src.repositories.push_deliveries_pg import PushDeliveriesPgRepository

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(client, pat)
    _inbox_overlay(inbox_burst_limit=1)
    item = _inbox_item("share", kind="artifact_share", target_type="artifact", target_id=_artifact())
    _inbox_item("second", kind="artifact_mention")
    enqueue("analyst1", PushIntent(KIND_APPROVAL, _session_for("analyst@test.com"), "appr-1", 300))
    _drain()
    real = PushDeliveriesPgRepository.send_scope
    holding = {"on": False, "extra": 0, "scopes": 0}

    @contextmanager
    def held(self, delivery_id, **kwargs):
        with real(self, delivery_id, **kwargs) as scope:
            holding["on"] = True
            holding["scopes"] += 1
            try:
                yield scope
            finally:
                holding["on"] = False

    def checked_out(*_args):
        if holding["on"] and threading.get_ident() == caller:
            holding["extra"] += 1

    monkeypatch.setattr(PushDeliveriesPgRepository, "send_scope", held)
    engine = get_engine()
    caller = threading.get_ident()
    sa.event.listen(engine, "checkout", checked_out)
    try:
        for delivery in [d for d in _deliveries() if d["status"] == "queued"]:
            assert _run(delivery)["status"] == "sent"
        client.post(f"/api/notifications/{item}/read", headers=_bearer(pat))
        _drain()
        [retract] = _inbox_deliveries("retract")
        assert _run(retract)["status"] == "sent"
        assert len(_inbox_deliveries("inbox_summary")) == 1
    finally:
        sa.event.remove(engine, "checkout", checked_out)
    assert holding["scopes"] >= 4 and holding["extra"] == 0


def test_a_retract_never_goes_out_for_an_item_reopened_while_it_waited(pg_only, store_key, apns_calls, monkeypatch):
    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(client, pat)
    notification_id = _inbox_item()
    _drain()
    assert _run(_inbox_deliveries()[0])["status"] == "sent"
    client.post(f"/api/notifications/{notification_id}/read", headers=_bearer(pat))
    assert _drain()["retracted"] == 1
    with monkeypatch.context() as patched:
        _change_while_waiting_for_the_phone(
            patched, ("UPDATE notifications SET read_at = NULL WHERE id = :id", {"id": notification_id})
        )
        [retract] = _inbox_deliveries("retract")
        assert _run(retract) == {"status": "suppressed_resolved", "reason": "open_again"}
    assert len(apns_calls.calls) == 1

    client.post(f"/api/notifications/{notification_id}/read", headers=_bearer(pat))
    assert _drain()["retracted"] == 1
    [again] = _inbox_deliveries("retract")
    assert again["arm_generation"] == 1
    assert _run(again)["status"] == "sent"
    assert json.loads(apns_calls.calls[1].content)["notification_generation"] == 1


def test_an_item_closed_weeks_after_its_alert_is_retracted_and_one_in_flight_waits(pg_only, store_key, apns_calls):
    from app.notifications import resolve_notifications

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    old, flying = _inbox_item("old"), _inbox_item("flying")
    _drain()
    by_item = {d["notification_id"]: d for d in _inbox_deliveries()}
    assert _run(by_item[old])["status"] == "sent"
    _sql("UPDATE push_deliveries SET sent_at = now() - interval '25 days' WHERE notification_id = :id", id=old)
    resolve_notifications("old", "Done")
    _sql("UPDATE push_deliveries SET status = 'sending', claimed_at = now() WHERE notification_id = :id", id=flying)
    resolve_notifications("flying", "Done")
    assert _drain()["retracted"] == 1
    _sql("UPDATE push_deliveries SET status = 'sent', sent_at = now() WHERE notification_id = :id", id=flying)
    _sql("UPDATE push_inbox_closures SET not_before = now() - interval '1 second'")
    assert _drain()["retracted"] == 1
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM push_inbox_closures")).scalar() == 0


def test_a_publish_signal_does_not_sweep_closed_items_and_unpushed_ones_leave_no_trace(pg_only, store_key):
    from app.notifications import resolve_notifications
    from src.db_pg import get_engine
    from src.push.inbox import run_inbox_drain

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    _inbox_item("sent")
    _drain()
    _sql("UPDATE push_deliveries SET status = 'sent', sent_at = now()")
    resolve_notifications("sent", "Done")
    _inbox_item("never", user_id="admin1")
    resolve_notifications("never", "Done")
    with get_engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM push_inbox_closures")).scalar() == 1
    assert run_inbox_drain({"only": "pending"})["retracted"] == 0
    assert run_inbox_drain({"only": "closed"})["retracted"] == 1


def test_a_burst_sends_five_and_one_summary(pg_only, store_key, apns_calls):
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    registered = _register_structured(pg_only["client"], pat).json()
    for number in range(6):
        _inbox_item(f"update:{number}", kind="artifact_mention")
    _inbox_item("todo")
    assert _drain()["summaries"] == 1
    assert _drain()["summaries"] == 0
    rows = _inbox_deliveries()
    assert sorted(d["status"] for d in rows) == ["queued"] * 5 + ["suppressed_burst"] * 2
    todo = _notification("todo")["id"]
    assert next(d for d in rows if d["notification_id"] == todo)["status"] == "queued"
    for delivery in [d for d in rows if d["status"] == "queued"]:
        assert _run(delivery)["status"] == "sent"
    _inbox_item("late:1")
    _drain()
    [summary] = _inbox_deliveries("inbox_summary")
    assert _run(summary)["status"] == "sent"
    body = json.loads(apns_calls.calls[-1].content)
    assert body["aps"]["alert"] == {
        "title": "Agnes",
        "subtitle": "Several things need you",
        "body": "3 new notifications",
    }
    assert body["kind"] == "inbox_summary" and "notification_id" not in body
    assert body["aps"]["category"] == "AGNES_UPDATE" and body["registration_id"] == registered["id"]
    assert len(apns_calls.calls) == 6
    assert apns_calls.calls[-1].headers["apns-collapse-id"] == apns.collapse_id_for("summary", registered["id"])
    assert {d["summarized"] for d in _inbox_deliveries() if d["status"] == "suppressed_burst"} == {True}
    assert _drain()["summaries"] == 0

    _sql("UPDATE push_deliveries SET sent_at = now() - interval '2 minutes' WHERE kind = 'inbox'")
    _inbox_item("after")
    _drain()
    after = next(d for d in _inbox_deliveries() if d["notification_id"] == _notification("after")["id"])
    assert after["status"] == "queued"


def test_a_burst_found_only_at_send_time_is_summed_up_by_the_sweep(pg_only, store_key, apns_calls):
    _inbox_overlay(inbox_burst_limit=1)
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    _inbox_item("one", kind="artifact_mention")
    _drain()
    _sql("UPDATE push_deliveries SET created_at = now() - interval '2 minutes'")
    _inbox_item("two", kind="artifact_mention")
    _drain()
    first, second = sorted(_inbox_deliveries(), key=lambda d: d["created_at"])
    assert _run(first)["status"] == "sent"
    assert _run(second) == {"status": "suppressed_burst", "reason": "burst"}
    assert _drain()["summaries"] == 1
    [summary] = _inbox_deliveries("inbox_summary")
    assert _run(summary)["status"] == "sent"
    assert json.loads(apns_calls.calls[1].content)["aps"]["alert"]["body"] == "1 new notification"
    assert json.loads(apns_calls.calls[1].content)["aps"]["interruption-level"] == "passive"


def test_a_suppressed_item_outlives_a_late_or_concurrent_summary_until_one_counts_it(
    pg_only, store_key, apns_calls, monkeypatch
):
    from src.repositories.push_deliveries_pg import SendScope

    _inbox_overlay(inbox_burst_limit=1)
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    _inbox_item("first", kind="artifact_mention")
    _inbox_item("second", kind="artifact_mention")
    assert _drain()["summaries"] == 1
    _sql("UPDATE push_deliveries SET created_at = now() - interval '2 hours', updated_at = now() - interval '2 hours'")
    real = SendScope.open_burst

    def count_then_a_drain_commits(self, kinds):
        counted = real(self, kinds)
        _sql(
            "INSERT INTO push_deliveries (id, event_key, kind, user_id, device_id, binding_generation, status, "
            "notification_id, generation, expires_at, summarized) "
            "SELECT 'concurrent', 'inbox:concurrent', 'inbox', user_id, device_id, binding_generation, "
            "'suppressed_burst', notification_id, generation, expires_at, false FROM push_deliveries "
            "WHERE status = 'suppressed_burst' LIMIT 1"
        )
        return counted

    [summary] = _inbox_deliveries("inbox_summary")
    with monkeypatch.context() as patched:
        patched.setattr(SendScope, "open_burst", count_then_a_drain_commits)
        assert _run(summary)["status"] == "sent"
    assert json.loads(apns_calls.calls[0].content)["aps"]["alert"]["body"] == "1 new notification"
    assert _drain()["summaries"] == 1
    newer = next(d for d in _inbox_deliveries("inbox_summary") if d["status"] == "queued")
    _sql("UPDATE notifications SET read_at = now() WHERE event_key IN ('first', 'second')")
    assert _run(newer) == {"status": "suppressed_resolved", "reason": "nothing_waiting"}
    assert _drain()["summaries"] == 0


def test_an_alert_many_reopenings_ago_is_still_retracted(pg_only, store_key):
    from app.notifications import resolve_notifications

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    notification_id = _inbox_item()
    _drain()
    _sql("UPDATE push_deliveries SET status = 'sent', sent_at = now()")
    _sql("UPDATE notifications SET push_generation = 60 WHERE id = :id", id=notification_id)
    resolve_notifications("inbox:1", "Done")
    assert _drain()["retracted"] == 1
    [retract] = _inbox_deliveries("retract")
    assert retract["generation"] == 1


def test_inbox_jobs_run_after_chat_jobs_and_updates_expire_sooner(pg_only, store_key):
    from src.db_pg import get_engine

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    deadline = datetime.now(UTC) + timedelta(hours=1)
    _inbox_item("todo")
    _inbox_item("update", kind="artifact_mention")
    _inbox_item("bounded")
    _sql("UPDATE notifications SET expires_at = :t WHERE event_key = 'bounded'", t=deadline)
    _drain()
    enqueue("analyst1", PushIntent(KIND_ANSWER, _session_for("analyst@test.com"), "turn-1"))
    by_item = {d["notification_id"]: d for d in _deliveries()}
    now = datetime.now(UTC)
    hours = {
        key: (by_item[_notification(key)["id"]]["expires_at"] - now).total_seconds() / 3600
        for key in ("todo", "update", "bounded")
    }
    assert 23 < hours["todo"] <= 24 and 3 < hours["update"] <= 4 and hours["bounded"] <= 1
    with get_engine().connect() as conn:
        priorities = dict(
            conn.execute(
                sa.text(
                    "SELECT d.kind, max(j.priority) FROM jobs j JOIN push_deliveries d "
                    "ON j.idempotency_key = 'push-deliver:' || d.id || ':' || d.arm_generation GROUP BY d.kind"
                )
            ).all()
        )
    assert priorities["answer"] > priorities["inbox"]


def test_a_bulk_write_marks_only_people_with_a_phone_that_can_show_it(pg_only, store_key):
    from src.db_pg import get_engine
    from src.repositories import notifications_inbox_repo

    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(pg_only["client"], pat)
    notifications_inbox_repo().upsert_rolling_many(
        user_ids=["analyst1", "admin1"], kind="admin_queue", title="T", event_key="bulk"
    )
    with get_engine().connect() as conn:
        rows = dict(
            conn.execute(sa.text("SELECT user_id, push_state FROM notifications WHERE event_key = 'bulk'")).all()
        )
    assert rows == {"analyst1": "pending", "admin1": None}


@pytest.mark.parametrize("large", [False, True])
def test_the_indexes_are_built_at_startup_only_on_small_tables(monkeypatch, caplog, large):
    import importlib

    migration = importlib.import_module("migrations.versions.0642_inbox_push")
    built: list[str] = []
    monkeypatch.setattr(migration, "op", SimpleNamespace(create_index=lambda name, *_a, **_k: built.append(name)))
    with caplog.at_level("WARNING"):
        migration.build_indexes({index[0] for index in migration._INDEXES} if large else set())
    assert built == ([] if large else [index[0] for index in migration._INDEXES])
    assert all((migration.concurrent_build_sql(*index) in caplog.text) is large for index in migration._INDEXES)


DECIDING_PHONE = ["structured_v1", "approval_actions_v1"]
LEAKY_REASON = "Uses hunter2 and sk-live-abcdef123456 to do it."


def _approval(request_id: str, tool: str, arguments: dict, **extra) -> dict:
    return {
        "type": "approval_request",
        "request_id": request_id,
        "tool": tool,
        "command": f"{tool}({json.dumps(arguments)})",
        "arguments": arguments,
        "reason": LEAKY_REASON,
        "timeout_seconds": 300,
        **extra,
    }


def _safe_approval() -> dict:
    return _approval(
        "appr-safe",
        "mcp__agnes__remember",
        {"content": "Q3 plan is due Friday"},
        preview={"kind": "action", "headline": "Remember hunter2"},
    )


def _mail_approval() -> dict:
    return _approval("appr-mail", "mcp__outlook__send_mail", {"to": "someone@example.com"})


def _public_approval() -> dict:
    return _approval("appr-public", "mcp__agnes__artifact_create", {"title": "Q3", "visibility": "public"})


def _card_live(session: str, *frames: dict) -> SimpleNamespace:
    return SimpleNamespace(
        chat_id=session,
        surface="web",
        sinks=[],
        channel_seat=False,
        pending_approvals={f["request_id"]: f for f in frames if f["type"] == "approval_request"},
        pending_questions={f["request_id"]: f for f in frames if f["type"] == "question_request"},
    )


def _raise_cards(live: SimpleNamespace, *frames: dict) -> None:
    notifier = ChatPushNotifier()

    async def run() -> None:
        for frame in frames:
            await notifier.classify_card(live, frame)
            notifier.card_pending(live, frame, "analyst@test.com")
        await asyncio.gather(*notifier._tasks)

    asyncio.run(run())


def _replay(live: SimpleNamespace) -> None:
    notifier = ChatPushNotifier()

    async def run() -> None:
        notifier.cards_if_recipient_absent(live, "analyst@test.com")
        await asyncio.gather(*notifier._tasks)

    asyncio.run(run())


def _sent_by_phone(calls: list[httpx.Request]) -> dict[tuple[str, str], dict]:
    sent = {}
    for call in calls:
        body = json.loads(call.content)
        sent[(call.url.path.rsplit("/", 1)[-1], body["request_id"])] = body
    return sent


def test_only_an_allowlisted_reversible_agnes_action_can_be_decided_from_the_notification(pg_only, monkeypatch):
    from app import switches
    from app.chat import approval_level

    original = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: False if name == approval_level.SWITCH else original(name)
    )
    assert approval_level.enabled() is False
    decidable = approval_level.decidable_from_notification
    assert decidable(_safe_approval()) is True
    assert decidable(_approval("appr-read", "mcp__agnes__notification_mark_read", {"id": "n1"})) is True
    refused = [
        _mail_approval(),
        _public_approval(),
        _approval("appr-private", "mcp__agnes__artifact_create", {"title": "Q3", "visibility": "private"}),
        _approval("appr-files", "mcp__files__Write", {"file_path": "a", "content": "x"}),
        _approval("appr-patch", "mcp__files__apply_patch", {"patch": "x"}),
        _approval("appr-wallet", "mcp__agnes__wallet_paid_fetch", {"url": "https://example.com"}),
        _approval("appr-gmail", "mcp__agnes__gmail.send_message", {"to": "a@example.com"}),
        _approval("appr-agent", "mcp__agnes__agent_update", {"agent": "x"}),
        _approval("appr-team-note", "mcp__agnes__remember", {"content": "x", "scope": "team"}),
        _approval("appr-shell", "Bash", {"command": "agnes admin user delete x"}),
        _approval("appr-rm", "Bash", {"command": "rm -rf /tmp/x"}),
        _approval("appr-write", "Write", {"file_path": "a.txt", "content": "x"}),
        _approval("appr-unknown", "mcp__agnes__a_tool_added_later", {}),
        {"type": "question_request", "request_id": "q-1"},
        {**_safe_approval(), "arguments": None, "command": "remember(cut"},
        {**_safe_approval(), "tool": ""},
    ]
    assert [frame["request_id"] for frame in refused if decidable(frame)] == []

    def broken(*_args, **_kwargs):
        raise RuntimeError("classifier down")

    monkeypatch.setattr(approval_level, "is_critical", broken)
    assert decidable(_safe_approval()) is False


def test_the_owner_check_is_skipped_only_for_allowlisted_or_declared_read_only_first_party_tools(monkeypatch):
    from mcp.server.mcpserver import MCPServer

    from app.chat import approval_level
    from src.mcp_tooling import TOOL_ANNOTATIONS, progressive_tool

    monkeypatch.setattr("src.mcp_tooling.TOOL_ANNOTATIONS", dict(TOOL_ANNOTATIONS))

    async def owner_check_probe_reader() -> dict:
        """Read something."""
        return {}

    progressive_tool(MCPServer("owner-check"), {})(read_only=True)(owner_check_probe_reader)

    cases = [
        (_approval("appr-gmail", "mcp__gmail__send_message", {"to": "someone@example.com"}), True, False),
        (_public_approval(), True, False),
        (_approval("appr-pwd", "Bash", {"command": "pwd"}), True, False),
        (_approval("appr-rm", "Bash", {"command": "rm report.csv"}), True, False),
        (_approval("appr-write", "Write", {"file_path": "a.txt", "content": "x"}), True, False),
        (_mail_approval(), True, False),
        (_approval("appr-relayed", "mcp__agnes__gmail.list_labels", {}), True, False),
        (_approval("appr-app-delete", "mcp__agnes__data_app_delete", {"app": "x"}), True, False),
        (
            _approval("appr-webhook", "mcp__agnes__artifact_webhook_test", {"artifact_id": "a", "webhook_id": "w"}),
            True,
            False,
        ),
        (_approval("appr-paid", "mcp__agnes__wallet_paid_fetch", {"url": "https://example.com"}), True, False),
        (_approval("appr-unknown", "mcp__agnes__a_tool_added_later", {"x": 1}), True, False),
        (_approval("appr-reader", "mcp__agnes__owner_check_probe_reader", {}), False, False),
        (_approval("appr-unfollow", "mcp__agnes__artifact_follow_remove", {"artifact_id": "a"}), False, True),
        (_safe_approval(), False, True),
    ]
    frames = [frame for frame, _owner, _decidable in cases]
    notifier = ChatPushNotifier()
    live = SimpleNamespace(chat_id="s-owner")

    async def run() -> None:
        for frame in frames:
            await notifier.classify_card(live, frame)

    asyncio.run(run())
    assert {f["request_id"]: f["owner_check"] for f in frames} == {f["request_id"]: o for f, o, _ in cases}
    assert {f["request_id"]: f["decidable"] for f in frames} == {f["request_id"]: d for f, _, d in cases}

    def broken(*_args, **_kwargs):
        raise RuntimeError("classifier down")

    monkeypatch.setattr(approval_level, "is_critical", broken)
    failed = _approval("appr-pwd-2", "Bash", {"command": "pwd"})
    asyncio.run(notifier.classify_card(live, failed))
    assert failed["owner_check"] is True
    assert failed["decidable"] is False


def test_a_phone_that_can_decide_gets_approve_and_deny_only_for_an_allowlisted_approval(pg_only, store_key, apns_calls):
    from src.repositories import chat_session_repo

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(client, pat, capabilities=DECIDING_PHONE)
    _register_structured(client, pat, TOKEN_B)
    session = _session_for("analyst@test.com")
    chat_session_repo().set_title(session, "Q3 revenue report")
    shell = _approval("appr-shell", "Bash", {"command": "rm -rf /tmp/x"})
    question = {"type": "question_request", "request_id": "q-1", "timeout_seconds": 300}
    frames = (_safe_approval(), _mail_approval(), _public_approval(), shell, question)
    live = _card_live(session, *frames)
    _raise_cards(live, *frames)
    assert [frame.get("decidable") for frame in frames] == [True, False, False, False, None]
    for row in _deliveries():
        assert _run(row)["status"] == "sent"
    sent = _sent_by_phone(apns_calls.calls)

    safe = sent[(TOKEN_A, "appr-safe")]
    assert safe["aps"]["category"] == "AGNES_APPROVAL" and safe["actions"] == "decide"
    assert safe["aps"]["alert"]["body"] == NOTIFICATION_DECIDABLE["remember"][0]
    for request_id in ("appr-mail", "appr-public", "appr-shell", "q-1"):
        other = sent[(TOKEN_A, request_id)]
        assert other["aps"]["category"] == "AGNES_NEEDS_YOU" and "actions" not in other
    assert sent[(TOKEN_A, "q-1")]["aps"]["alert"]["body"] == "Q3 revenue report"
    for request_id in ("appr-safe", "appr-mail", "appr-public", "appr-shell", "q-1"):
        older = sent[(TOKEN_B, request_id)]
        assert older["aps"]["category"] == "AGNES_NEEDS_YOU" and "actions" not in older
        assert older["aps"]["alert"]["body"] == "Q3 revenue report"
    pushed = json.dumps([json.loads(call.content) for call in apns_calls.calls])
    assert "hunter2" not in pushed and "sk-live-abcdef123456" not in pushed


def test_a_parked_card_restored_after_a_restart_keeps_its_approve_actions(pg_only, store_key, apns_calls):
    from src.repositories import chat_card_facts_repo

    client = pg_only["client"]
    pat, _ = _mint_pat("analyst1", "analyst@test.com")
    _register_structured(client, pat, capabilities=DECIDING_PHONE)
    session = _session_for("analyst@test.com")
    frame = _safe_approval()
    live = _card_live(session, frame)
    _raise_cards(live, frame)
    frame.pop("arguments")
    presence.mark_present(session, "analyst@test.com")
    assert _run(_one_delivery())["status"] == "suppressed_present"
    chat_card_facts_repo().record_parked(session_id=session, request_id="appr-safe", frame=frame)

    (restored,) = chat_card_facts_repo().parked_cards(session)
    after_restart = _card_live(session)
    after_restart.pending_approvals["appr-safe"] = {**restored, "durable": True, "parked": True}
    presence.clear_present(session, "analyst@test.com")
    _replay(after_restart)
    row = _one_delivery()
    assert row["decide"] is True and row["arm_generation"] == 1
    assert _run(row)["status"] == "sent"
    body = json.loads(apns_calls.calls[0].content)
    assert body["aps"]["category"] == "AGNES_APPROVAL" and body["actions"] == "decide"
    assert body["aps"]["alert"]["body"] == NOTIFICATION_DECIDABLE["remember"][0]


def test_the_notification_body_carries_no_agent_written_text():
    from app.chat.push_notify import approval_summary

    frames = [
        _approval("a-1", "mcp__agnes__webhook_call", {"url": "x"}, preview={"headline": "hunter2"}),
        _approval("a-2", "mcp__outlook__send_mail", {"body": "hunter2"}),
        _approval("a-3", "mcp__agnes__artifact_create", {"title": "Set password to hunter2", "visibility": "public"}),
        _approval("a-4", "mcp__agnes__remember", {"content": "sk-live-abcdef123456"}),
    ]
    for frame in frames:
        summary = approval_summary(frame) or ""
        assert summary and len(summary) <= 120
        assert "hunter2" not in summary and "password" not in summary and "sk-live-abcdef123456" not in summary
