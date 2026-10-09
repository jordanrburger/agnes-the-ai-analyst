from __future__ import annotations

import asyncio
import base64
import contextlib
import re
import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from starlette.websockets import WebSocketDisconnect

from src.voice.provider import AudioOut, OutputTranscript, TurnComplete
from src.voice.twilio import compute_signature
from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)
from tests.voice.fake_provider import FakeVoiceProvider

INCOMING = "/api/voice/twilio/incoming"
STATUS = "/api/voice/twilio/status"
STREAM = "/api/voice/twilio/stream"
BASE = "http://testserver"
ACCOUNT_SID = "AC" + "1" * 32
AUTH_TOKEN = "twilio-auth-token"
CALL_SID = "CA" + "a" * 32
AGENT_NUMBER = "+420228811810"
CALLER_NUMBER = "+420600000001"


class _Vault:
    def get(self, name):
        return {
            "voice/gemini_api_key": "g-key",
            "voice/twilio_account_sid": ACCOUNT_SID,
            "voice/twilio_auth_token": AUTH_TOKEN,
        }.get(name)


async def _hold(session):
    await asyncio.Event().wait()


def form(**overrides: str) -> dict[str, str]:
    params = {
        "CallSid": CALL_SID,
        "AccountSid": ACCOUNT_SID,
        "From": CALLER_NUMBER,
        "To": AGENT_NUMBER,
        "CallStatus": "ringing",
        "Direction": "inbound",
    }
    params.update(overrides)
    return params


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):  # noqa: F811
    if state_backend != "pg":
        pytest.skip("Voice calls are Postgres-only")
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agent_voice_settings_repo,
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )
    from src.voice import config as voice_config_module

    for key in ("AGNES_BASE_URL", "SERVER_URL"):
        monkeypatch.delenv(key, raising=False)
    section = {"enabled": True}
    monkeypatch.setattr(
        voice_config_module,
        "get_value",
        lambda *keys, default=None: section.get(keys[1], default) if keys[0] == "voice" else default,
    )
    monkeypatch.setattr(voice_config_module, "system_secrets_repo", lambda: _Vault())
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    with contextlib.suppress(Exception):
        user_group_members_repo().add_member("analyst1", everyone, source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    agents_repo().create(id="agent-ceo", owner_user_id="analyst1", name="CEO", slug="ceo", system_prompt="Be brief.")
    agent_voice_settings_repo().upsert(
        "agent-ceo",
        enabled=True,
        voice_name=None,
        language_hint="auto",
        twilio_number=AGENT_NUMBER,
        updated_by="analyst1",
    )
    return seeded_app_both["client"]


@pytest.fixture
def signed(env):
    def post(path: str, params: dict[str, str]):
        signature = compute_signature(f"{BASE}{path}", params, AUTH_TOKEN)
        return env.post(path, data=params, headers={"X-Twilio-Signature": signature})

    return post


@pytest.fixture
def registered_number(env, pg_engine):  # noqa: F811
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO user_phone_numbers (id, user_id, e164, verified_at) VALUES (:id, :u, :e, :t)"),
            {"id": uuid.uuid4().hex, "u": "analyst1", "e": CALLER_NUMBER, "t": datetime.now(UTC)},
        )
    return CALLER_NUMBER


@pytest.fixture
def fake_provider(monkeypatch):
    provider = FakeVoiceProvider([_hold])
    monkeypatch.setattr("app.api.voice_twilio.make_provider", lambda: provider)
    return provider


@pytest.fixture
def hangups(monkeypatch):
    calls: list[str] = []

    def fake_hangup(call_sid: str) -> bool:
        calls.append(call_sid)
        return True

    monkeypatch.setattr("src.voice.twilio_transport.hangup_call", fake_hangup)
    return calls


def _row(sid: str = CALL_SID) -> dict | None:
    from src.repositories import voice_calls_repo

    return voice_calls_repo().get_by_call_sid(sid)


def count_calls(pg_engine, sid: str) -> int:  # noqa: F811
    with pg_engine.connect() as conn:
        return conn.execute(sa.text("SELECT count(*) FROM voice_calls WHERE twilio_call_sid = :s"), {"s": sid}).scalar()


def _token(twiml: str) -> str:
    match = re.search(r'<Parameter name="token" value="([^"]+)"/>', twiml)
    assert match, twiml
    return match.group(1)


def _stream_headers(signature: str | None = None) -> dict[str, str]:
    return {"X-Twilio-Signature": signature or compute_signature(f"ws://testserver{STREAM}", {}, AUTH_TOKEN)}


def _start(ws, token: str) -> None:
    ws.send_json({"event": "connected", "protocol": "Call", "version": "1.0.0"})
    ws.send_json(
        {
            "event": "start",
            "streamSid": "MZ1",
            "start": {
                "streamSid": "MZ1",
                "callSid": CALL_SID,
                "accountSid": ACCOUNT_SID,
                "customParameters": {"token": token},
                "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000, "channels": 1},
            },
        }
    )


def run_stream_call(client, token: str) -> list[dict]:
    seen: list[dict] = []
    with client.websocket_connect(STREAM, headers=_stream_headers()) as ws:
        _start(ws, token)
        for _ in range(10):
            ws.send_json(
                {"event": "media", "streamSid": "MZ1", "media": {"payload": base64.b64encode(b"\xff" * 160).decode()}}
            )
        while True:
            message = ws.receive_json()
            seen.append(message)
            if message.get("event") == "mark":
                break
        ws.send_json({"event": "mark", "streamSid": "MZ1", "mark": {"name": message["mark"]["name"]}})
        ws.send_json({"event": "stop", "streamSid": "MZ1", "stop": {"callSid": CALL_SID}})
        with contextlib.suppress(WebSocketDisconnect):
            while True:
                ws.receive_json()
    return seen


def test_forged_signature_creates_nothing(env):
    r = env.post(INCOMING, data=form(), headers={"X-Twilio-Signature": "bad"})
    assert r.status_code == 403
    assert _row() is None


def test_wrong_account_refused(signed):
    assert signed(INCOMING, form(AccountSid="AC" + "2" * 32)).status_code == 403
    assert _row() is None


def test_unregistered_number_rejected_with_hint(signed):
    r = signed(INCOMING, form(From="+420600000999"))
    assert r.status_code == 200
    assert "<Say" in r.text and "<Hangup/>" in r.text and 'language="cs-CZ"' in r.text
    assert 'voice="Google.cs-CZ-Wavenet-B"' in r.text and '<prosody rate="90%">' in r.text
    assert "<Stream" not in r.text
    row = _row()
    assert (row["state"], row["end_reason"], row["caller_number"]) == (
        "rejected",
        "unregistered_number",
        "+420600000999",
    )
    assert row["caller_user_id"] is None


def test_unregistered_foreign_number_hears_english(signed):
    r = signed(INCOMING, form(From="+14155550100"))
    assert 'language="en-US"' in r.text and "registered" in r.text


def test_unknown_dialled_number_stores_nothing(signed, registered_number):
    r = signed(INCOMING, form(To="+420111111111"))
    assert "<Hangup/>" in r.text and "<Stream" not in r.text
    assert _row() is None


def test_registered_caller_gets_stream_and_retry_is_deduplicated(signed, registered_number, pg_engine):  # noqa: F811
    a = signed(INCOMING, form())
    b = signed(INCOMING, form())
    assert "<Stream" in a.text and "<Stream" in b.text
    assert 'url="ws://testserver/api/voice/twilio/stream"' in a.text
    assert _token(a.text) != _token(b.text)
    assert count_calls(pg_engine, CALL_SID) == 1
    row = _row()
    assert (row["state"], row["channel"], row["caller_user_id"]) == ("ringing", "phone", "analyst1")


def test_verified_caller_without_agent_access_refused(signed, registered_number):
    from src.repositories import agent_voice_settings_repo, agents_repo

    other_number = "+420228811811"
    agents_repo().create(id="agent-other", owner_user_id="admin1", name="Other", slug="other", system_prompt="x")
    agent_voice_settings_repo().upsert(
        "agent-other",
        enabled=True,
        voice_name=None,
        language_hint="auto",
        twilio_number=other_number,
        updated_by="admin1",
    )
    r = signed(INCOMING, form(To=other_number))
    assert "K tomuto agentovi nemáte přístup" in r.text and "<Stream" not in r.text
    row = _row()
    assert (row["state"], row["end_reason"], row["agent_id"]) == ("rejected", "agent_not_accessible", "agent-other")


def test_failed_caller_id_attestation_rejected(signed, registered_number):
    r = signed(INCOMING, form(StirVerstat="TN-Validation-Failed-A"))
    assert "<Hangup/>" in r.text and "<Stream" not in r.text
    row = _row()
    assert (row["state"], row["end_reason"]) == ("rejected", "caller_id_failed")


def test_stream_handshake_and_token_rules(env, signed, registered_number, fake_provider, hangups):
    fake_provider.script = [AudioOut(b"\x10\x00" * 12000), OutputTranscript("Hi, this is CEO."), TurnComplete(), _hold]
    token = _token(signed(INCOMING, form()).text)
    with pytest.raises(WebSocketDisconnect) as forged, env.websocket_connect(STREAM, headers=_stream_headers("bad")):
        pass
    assert forged.value.code == 4403
    seen = run_stream_call(env, token)
    events = [m.get("event") for m in seen]
    assert "media" in events and events[-1] == "mark"
    assert all(m.get("streamSid") == "MZ1" for m in seen)
    assert fake_provider.sent_audio
    row = _row()
    assert (row["state"], row["end_reason"]) == ("ended", "hangup")
    assert hangups == []
    with (
        pytest.raises(WebSocketDisconnect) as reused,
        env.websocket_connect(STREAM, headers=_stream_headers()) as ws,
    ):
        _start(ws, token)
        ws.receive_json()
    assert reused.value.code == 4401
    assert len(fake_provider.connect_configs) == 1


def test_access_lost_before_stream_start_refused(env, signed, registered_number, fake_provider, hangups):
    from src.repositories import agents_repo

    token = _token(signed(INCOMING, form()).text)
    agents_repo().soft_delete("agent-ceo")
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        env.websocket_connect(STREAM, headers=_stream_headers()) as ws,
    ):
        _start(ws, token)
        ws.receive_json()
    assert refused.value.code == 4403
    row = _row()
    assert (row["state"], row["end_reason"]) == ("failed", "agent_not_accessible")
    assert fake_provider.connect_configs == []


def test_gateway_end_hangs_up_at_twilio(env, signed, registered_number, fake_provider, hangups, monkeypatch):
    from src.voice.session import VoiceSession

    monkeypatch.setattr(VoiceSession, "GOODBYE_TIMEOUT_S", 0.1)
    monkeypatch.setattr(VoiceSession, "PLAYBACK_DRAIN_S", 0.1)
    monkeypatch.setattr(VoiceSession, "TICK_S", 0.05)
    offset = {"s": 0.0}

    def jumping_clock() -> float:
        offset["s"] += 1000.0
        return offset["s"]

    monkeypatch.setattr("src.voice.session.call_clock", jumping_clock)
    token = _token(signed(INCOMING, form()).text)
    with env.websocket_connect(STREAM, headers=_stream_headers()) as ws:
        _start(ws, token)
        with contextlib.suppress(WebSocketDisconnect):
            while True:
                ws.receive_json()
    row = _row()
    assert (row["state"], row["end_reason"]) == ("ended", "allowance_exhausted")
    assert hangups == [CALL_SID]


def test_status_completed_finalizes_and_records_minutes(signed, registered_number):
    signed(INCOMING, form())
    r = signed(STATUS, form(CallStatus="completed", CallDuration="61"))
    assert r.status_code == 204
    row = _row()
    assert row["state"] == "ended" and row["end_reason"] == "twilio_completed" and row["twilio_minutes"] == 2
    again = signed(STATUS, form(CallStatus="completed", CallDuration="61"))
    assert again.status_code == 204 and _row()["end_reason"] == "twilio_completed"


def test_status_with_forged_signature_changes_nothing(env, signed, registered_number):
    signed(INCOMING, form())
    params = form(CallStatus="completed", CallDuration="61")
    r = env.post(STATUS, data=params, headers={"X-Twilio-Signature": "bad"})
    assert r.status_code == 403
    assert _row()["state"] == "ringing"


def test_status_for_call_held_elsewhere_stops_the_remote_session(signed, registered_number, monkeypatch):
    from src.voice.session import VoiceSession, voice_registry

    signed(INCOMING, form())
    session = VoiceSession(_row(), object(), FakeVoiceProvider([_hold]), process_id="other-gateway:1")
    session._lease_token = session._acquire_lease()
    assert session._lease_token is not None
    assert session not in voice_registry().active()
    r = signed(STATUS, form(CallStatus="completed", CallDuration="61"))
    assert r.status_code == 204
    assert _row()["state"] in ("ringing", "connected")
    monkeypatch.setattr("src.voice.session.LEASE_RENEW_SECONDS", 0)
    asyncio.run(asyncio.wait_for(session._keep_lease(), timeout=5))
    assert session.outcome == ("ended", "twilio_completed")
