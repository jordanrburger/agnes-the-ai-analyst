from __future__ import annotations

import re
import urllib.parse
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.voice.lifecycle import chat_session_id_for
from tests.db_pg._schema_replay import migrate_to_head
from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def engine(pg_engine, monkeypatch):  # noqa: F811
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories._pg_engine", lambda: pg_engine)
    from src.repositories import users_repo

    for user_id in ("u1", "u2"):
        if users_repo().get_by_id(user_id) is None:
            users_repo().create(id=user_id, email=f"{user_id}@example.com", name=user_id)
    return pg_engine


class _Capture:
    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    @property
    def to(self) -> str:
        return self.calls[-1]["To"]

    @property
    def twiml(self) -> str:
        return self.calls[-1]["Twiml"]

    def handler(self, request: httpx.Request) -> httpx.Response:
        form = dict(urllib.parse.parse_qsl(request.content.decode()))
        self.calls.append(form)
        return httpx.Response(201, json={"sid": "CA" + "0" * 32})


@pytest.fixture
def twilio_capture(engine, monkeypatch):
    from src.voice import enrolment
    from src.voice.config import VoiceConfig, VoiceCredentials
    from src.voice.twilio import TwilioClient

    capture = _Capture()
    cfg = VoiceConfig(
        enabled=True,
        provider="gemini",
        model="m",
        api_version="v1alpha",
        max_concurrent_calls=20,
        agent_max_concurrent_calls=10,
        max_call_minutes=20,
        agent_monthly_minutes=600,
        user_daily_minutes=60,
        default_voice="Kore",
        enrolment_from_number="+420228811810",
        connect_timeout_s=5,
        drain_timeout_s=120,
    )
    creds = VoiceCredentials(gemini_api_key="k", twilio_account_sid="AC1", twilio_auth_token="t")
    monkeypatch.setattr(enrolment, "require_voice_ready", lambda *, phone=False: (cfg, creds))
    monkeypatch.setattr(
        enrolment,
        "TwilioClient",
        lambda sid, token: TwilioClient(sid, token, transport=httpx.MockTransport(capture.handler)),
    )
    return capture


def _client_for(user: dict) -> TestClient:
    from app.api import me_phone_numbers

    app = FastAPI()
    app.include_router(me_phone_numbers.router)
    app.dependency_overrides[me_phone_numbers.current_user] = lambda: user
    app.dependency_overrides[me_phone_numbers.session_user] = lambda: user
    return TestClient(app)


@pytest.fixture
def client(engine):
    return _client_for({"id": "u1", "email": "u1@example.com"})


@pytest.fixture
def other_client(engine):
    return _client_for({"id": "u2", "email": "u2@example.com"})


def _spoken(twiml: str) -> str:
    return " ".join(re.sub(r"<[^>]*>", " ", twiml).split())


def digits_from(twiml: str) -> str:
    return re.sub(r"\D", "", re.search(r"page:((?:\s*\d){6})", _spoken(twiml)).group(1))


def test_enrolment_twiml_reads_code_slowly_three_times_in_english(monkeypatch):
    from src.voice.enrolment import _enrolment_twiml

    monkeypatch.setenv("AGNES_INSTANCE_BRAND_SHORT", "Example & Co")
    twiml = _enrolment_twiml("482917")
    assert twiml.startswith('<?xml version="1.0" encoding="UTF-8"?><Response><Pause length="1"/><Say ')
    assert 'language="en-US"' in twiml and '<prosody rate="70%">' in twiml and twiml.endswith("<Hangup/></Response>")
    assert "the Example &amp; Co AI system" in twiml and "Agnes" not in twiml
    assert twiml.count('4<break time="600ms"/>8<break time="600ms"/>2<break time="600ms"/>9') == 3
    assert twiml.count('<break time="1500ms"/>') == 3
    spoken = _spoken(twiml)
    assert spoken.count("4 8 2 9 1 7") == 3 and spoken.endswith("Goodbye.")
    assert digits_from(twiml) == "482917"


def test_enrolment_twiml_defaults_to_agnes_brand_and_english_for_any_country(monkeypatch, twilio_capture, client):
    monkeypatch.delenv("AGNES_INSTANCE_BRAND_SHORT", raising=False)
    monkeypatch.delenv("AGNES_INSTANCE_BRAND", raising=False)
    monkeypatch.setattr("app.instance_config.get_value", lambda *a, default=None, **k: default)
    assert client.post("/api/me/phone-numbers", json={"number": "+420600000005"}).status_code == 202
    assert "Hello, this is the Agnes AI system." in twilio_capture.twiml
    assert 'language="en-US"' in twilio_capture.twiml and "cs-CZ" not in twilio_capture.twiml


def test_enrolment_calls_number_and_verifies(client, twilio_capture):
    r = client.post("/api/me/phone-numbers", json={"number": "+420 600 000 001"})
    code = digits_from(twilio_capture.twiml)
    assert twilio_capture.to == "+420600000001" and r.status_code == 202 and "code" not in r.json()
    bad = "000000" if code != "000000" else "111111"
    wrong = client.post(f"/api/me/phone-numbers/{r.json()['challenge_id']}/verify", json={"code": bad})
    assert wrong.status_code == 400 and wrong.json()["attempts_left"] == 4
    ok = client.post(f"/api/me/phone-numbers/{r.json()['challenge_id']}/verify", json={"code": code})
    assert ok.status_code == 200 and ok.json()["e164"] == "+420600000001"
    assert [n["e164"] for n in client.get("/api/me/phone-numbers").json()["numbers"]] == ["+420600000001"]


def test_fourth_enrolment_call_in_a_day_refused(client, twilio_capture):
    for i in range(3):
        assert client.post("/api/me/phone-numbers", json={"number": f"+42060000001{i}"}).status_code == 202
    r = client.post("/api/me/phone-numbers", json={"number": "+420600000019"})
    assert r.status_code == 429 and r.json()["error"] == "enrolment_rate_limited"
    assert len(twilio_capture.calls) == 3


def test_number_verified_by_other_user_is_refused(client, other_client, twilio_capture):
    r = other_client.post("/api/me/phone-numbers", json={"number": "+420600000002"})
    code = digits_from(twilio_capture.twiml)
    assert (
        other_client.post(f"/api/me/phone-numbers/{r.json()['challenge_id']}/verify", json={"code": code}).status_code
        == 200
    )
    taken = client.post("/api/me/phone-numbers", json={"number": "+420600000002"})
    assert taken.status_code == 409 and taken.json()["error"] == "number_taken"
    assert len(twilio_capture.calls) == 1


@pytest.fixture
def phone_call_with_session(engine):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, voice_calls_repo

    call_id = str(uuid.uuid4())
    voice_calls_repo().record_rejected(
        call_id=call_id,
        agent_id="agent-1",
        caller_user_id="u1",
        channel="phone",
        reason="test",
        twilio_call_sid="CA" + "1" * 32,
        caller_number="+420600000001",
    )
    chat_session_repo().create_session(
        user_email="u1@example.com", surface=Surface.WEB, session_id=chat_session_id_for(call_id)
    )
    return call_id


def test_report_deletes_session_of_own_call_only(client, other_client, phone_call_with_session):
    from src.repositories import chat_session_repo, voice_calls_repo

    assert other_client.post(f"/api/me/phone-calls/{phone_call_with_session}/report").status_code == 404
    assert client.post(f"/api/me/phone-calls/{phone_call_with_session}/report").status_code == 200
    assert chat_session_repo().get_session(chat_session_id_for(phone_call_with_session)) is None
    assert voice_calls_repo().get(phone_call_with_session)["reported_at"] is not None
