from __future__ import annotations

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.voice.test_enrolment import (  # noqa: F401
    _client_for,
    _pg_engine_session,
    _pg_url,
    _spoken,
    engine,
    pg_backend,
    pg_engine,
    pg_engine_at_head,
    twilio_capture,
)


@pytest.fixture
def users(engine):  # noqa: F811
    from src.repositories import users_repo

    for uid in ("u1", "u2"):
        if users_repo().get_by_id(uid) is None:
            users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
    return engine


def _prefs_client(user: dict) -> TestClient:
    from app.api import me_preferences

    app = FastAPI()
    app.include_router(me_preferences.router)
    app.dependency_overrides[me_preferences.current_user] = lambda: user
    return TestClient(app)


def test_repo_round_trips_and_clears(users):
    from src.repositories import user_preferences_repo

    repo = user_preferences_repo()
    assert repo.get_language("u1") is None
    assert repo.set_language("u1", "cs") == "cs"
    assert repo.get_language("u1") == "cs"
    assert repo.set_language("u1", None) is None
    assert repo.get_language("u1") is None
    with pytest.raises(ValueError):
        repo.set_language("u1", "de")


def test_api_reads_and_writes_only_the_callers_own_language(users):
    mine = _prefs_client({"id": "u1", "email": "u1@example.com"})
    theirs = _prefs_client({"id": "u2", "email": "u2@example.com"})
    assert mine.get("/api/me/preferences/language").json() == {"language": None}
    put = mine.put("/api/me/preferences/language", json={"language": "cs"})
    assert put.status_code == 200 and put.json() == {"language": "cs"}
    assert mine.get("/api/me/preferences/language").json() == {"language": "cs"}
    assert theirs.get("/api/me/preferences/language").json() == {"language": None}
    assert mine.put("/api/me/preferences/language", json={"language": "de"}).status_code == 422
    assert mine.put("/api/me/preferences/language", json={"language": None}).json() == {"language": None}
    assert mine.get("/api/me/preferences/language").json() == {"language": None}


def test_deleting_a_user_removes_their_preference(users):
    from src.repositories import user_preferences_repo, users_repo

    user_preferences_repo().set_language("u1", "cs")
    user_preferences_repo().set_language("u2", "en")
    users_repo().delete("u1")
    assert user_preferences_repo().get_language("u1") is None
    assert user_preferences_repo().get_language("u2") == "en"


def test_czech_enrolment_twiml_reads_code_slowly_three_times():
    from src.voice.twilio import twiml_enrolment_code

    twiml = twiml_enrolment_code("Example & Co", "482917", "cs")
    assert twiml.startswith('<?xml version="1.0" encoding="UTF-8"?><Response><Pause length="1"/><Say ')
    assert 'voice="Google.cs-CZ-Wavenet-B"' in twiml and 'language="cs-CZ"' in twiml
    assert '<prosody rate="70%">' in twiml and twiml.endswith("<Hangup/></Response>")
    assert twiml.count('4<break time="600ms"/>8<break time="600ms"/>2<break time="600ms"/>9') == 3
    assert twiml.count('<break time="1500ms"/>') == 3
    spoken = _spoken(twiml)
    assert spoken.startswith(
        "Dobrý den, tady systém umělé inteligence Example &amp; Co. "
        "Požádali jste o propojení svého telefonního čísla s Example &amp; Co. "
        "Zadejte prosím na stránce těchto šest číslic:"
    )
    assert "Ještě jednou:" in spoken and "A naposledy:" in spoken
    assert spoken.count("4 8 2 9 1 7") == 3 and spoken.endswith("Na shledanou.")


def test_english_enrolment_twiml_keeps_polly_joanna():
    from src.voice.twilio import twiml_enrolment_code

    twiml = twiml_enrolment_code("Agnes", "123456", "en")
    assert 'voice="Polly.Joanna-Neural"' in twiml and 'language="en-US"' in twiml
    assert twiml == twiml_enrolment_code("Agnes", "123456")


def test_enrolment_call_speaks_the_callers_preferred_language(monkeypatch, users, twilio_capture):  # noqa: F811
    from src.repositories import user_preferences_repo

    monkeypatch.setattr("app.instance_config.get_value", lambda *a, default=None, **k: default)
    monkeypatch.delenv("AGNES_INSTANCE_BRAND_SHORT", raising=False)
    monkeypatch.delenv("AGNES_INSTANCE_BRAND", raising=False)
    user_preferences_repo().set_language("u1", "cs")
    client = _client_for({"id": "u1", "email": "u1@example.com"})
    assert client.post("/api/me/phone-numbers", json={"number": "+420600000005"}).status_code == 202
    assert 'language="cs-CZ"' in twilio_capture.twiml
    assert "Dobrý den, tady systém umělé inteligence Agnes." in twilio_capture.twiml
    other = _client_for({"id": "u2", "email": "u2@example.com"})
    assert other.post("/api/me/phone-numbers", json={"number": "+420600000006"}).status_code == 202
    assert 'language="en-US"' in twilio_capture.twiml
    assert re.search(r"Hello, this is the Agnes AI system\.", twilio_capture.twiml)


@pytest.mark.parametrize(
    ("hint", "preferred", "lang", "number", "expected"),
    [
        ("en", "cs", "cs-CZ", "+420600000001", "en"),
        ("cs", "en", "en-US", None, "cs"),
        ("auto", "en", "cs-CZ", "+420600000001", "en"),
        (None, "cs", "en-US", "+14155550100", "cs"),
        ("auto", None, "cs-CZ", None, "cs"),
        ("auto", None, None, "+420600000001", "cs"),
        ("auto", None, None, "+14155550100", "en"),
    ],
)
def test_call_language_precedence(hint, preferred, lang, number, expected):
    from src.voice.lifecycle import call_language

    assert call_language(hint, lang, number, preferred=preferred) == expected
