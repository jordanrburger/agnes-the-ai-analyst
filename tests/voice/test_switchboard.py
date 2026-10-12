from __future__ import annotations

import contextlib
import html
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.voice.twilio import compute_signature
from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)

INCOMING = "/api/voice/twilio/incoming"
BASE = "http://testserver"
ACCOUNT_SID = "AC" + "1" * 32
AUTH_TOKEN = "twilio-auth-token"
SWITCHBOARD = "+420228800000"
AGENT_NUMBER = "+420228811810"
CALLER = "+420600000001"
STRANGER = "+420600000999"


class _Vault:
    def get(self, name):
        return {
            "voice/gemini_api_key": "g-key",
            "voice/twilio_account_sid": ACCOUNT_SID,
            "voice/twilio_auth_token": AUTH_TOKEN,
        }.get(name)


def _sid() -> str:
    return "CA" + uuid.uuid4().hex


def form(call_sid: str, **overrides: str) -> dict[str, str]:
    params = {
        "CallSid": call_sid,
        "AccountSid": ACCOUNT_SID,
        "From": CALLER,
        "To": SWITCHBOARD,
        "CallStatus": "in-progress",
        "Direction": "inbound",
    }
    params.update(overrides)
    return params


def _voice_on(agent_id: str, *, number: str | None = None, require_pin: bool = False, enabled: bool = True) -> None:
    from src.repositories import agent_voice_extensions_repo, agent_voice_settings_repo

    if enabled:
        agent_voice_extensions_repo().ensure(agent_id)
    agent_voice_settings_repo().upsert(
        agent_id,
        enabled=enabled,
        voice_name=None,
        language_hint="auto",
        twilio_number=number,
        updated_by="analyst1",
        require_pin=require_pin,
    )


def _extension(agent_id: str) -> int:
    from src.repositories import agent_voice_extensions_repo

    value = agent_voice_extensions_repo().get(agent_id)
    assert value is not None
    return value


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):  # noqa: F811
    if state_backend != "pg":
        pytest.skip("Voice calls are Postgres-only")
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.voice import config as voice_config_module

    for key in ("AGNES_BASE_URL", "SERVER_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        voice_config_module,
        "get_value",
        lambda *keys, default=None: True if keys == ("voice", "enabled") else default,
    )
    monkeypatch.setattr(voice_config_module, "system_secrets_repo", lambda: _Vault())
    monkeypatch.setattr(
        "src.voice.switchboard.get_value",
        lambda *keys, default=None: SWITCHBOARD if keys == ("voice", "switchboard_number") else default,
    )
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    with contextlib.suppress(Exception):
        user_group_members_repo().add_member("analyst1", everyone, source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    agents_repo().create(id="agent-ceo", owner_user_id="analyst1", name="CEO", slug="ceo", system_prompt="Be brief.")
    _voice_on("agent-ceo", number=AGENT_NUMBER)
    return seeded_app_both


@pytest.fixture
def registered(env, pg_engine):  # noqa: F811
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO user_phone_numbers (id, user_id, e164, verified_at) VALUES (:id, :u, :e, :t)"),
            {"id": uuid.uuid4().hex, "u": "analyst1", "e": CALLER, "t": datetime.now(UTC)},
        )
    return CALLER


@pytest.fixture
def signed(env):
    client = env["client"]

    def post(url: str, params: dict[str, str]):
        path = url.removeprefix(BASE)
        signature = compute_signature(f"{BASE}{path}", params, AUTH_TOKEN)
        return client.post(path, data=params, headers={"X-Twilio-Signature": signature})

    return post


def _action(twiml: str) -> str:
    match = re.search(r'<Gather [^>]*action="([^"]+)"', twiml)
    assert match, twiml
    return html.unescape(match.group(1))


def _gather(twiml: str) -> str:
    match = re.search(r"<Gather [^>]*>(.*?)</Gather>", twiml)
    assert match, twiml
    return match.group(1)


def _said(twiml: str) -> str:
    return " ".join(re.findall(r"<Say [^>]*>(.*?)</Say>", twiml))


def _dial(signed, call_sid: str, **overrides: str) -> str:
    r = signed(INCOMING, form(call_sid, **overrides))
    assert r.status_code == 200, r.text
    return r.text


def _press(signed, twiml: str, call_sid: str, digits: str, **overrides: str):
    r = signed(_action(twiml), form(call_sid, Digits=digits, **overrides))
    assert r.status_code == 200, r.text
    return r.text


def _row(call_sid: str) -> dict | None:
    from src.repositories import voice_calls_repo

    return voice_calls_repo().get_by_call_sid(call_sid)


def test_extensions_are_unique_permanent_and_in_range(env):
    from src.repositories import agent_voice_extensions_repo, agents_repo

    repo = agent_voice_extensions_repo()
    seen = set()
    for n in range(30):
        agent_id = f"agent-{n}"
        agents_repo().create(id=agent_id, owner_user_id="analyst1", name=f"A{n}", slug=f"a{n}", system_prompt="x")
        first = repo.ensure(agent_id)
        assert 1000 <= first <= 9999
        assert repo.ensure(agent_id) == first
        seen.add(first)
    assert len(seen) == 30
    agents_repo().soft_delete("agent-0")
    tombstone = repo.get("agent-0")
    assert repo.agent_for(tombstone) == "agent-0"


def test_exhausted_extensions_raise_and_the_last_free_one_is_found(env, pg_engine):  # noqa: F811
    from src.repositories import agent_voice_extensions_repo
    from src.repositories.agent_voice_extensions_pg import ExtensionsExhausted

    ceo = _extension("agent-ceo")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_voice_extensions (extension, agent_id) "
                "SELECT g, 'filler-' || g FROM generate_series(1000, 9999) AS g WHERE g NOT IN (:ceo, 4242)"
            ),
            {"ceo": ceo},
        )
    repo = agent_voice_extensions_repo()
    assert repo.ensure("agent-last") == 4242
    with pytest.raises(ExtensionsExhausted):
        repo.ensure("agent-too-many")


def test_voice_settings_show_extension_and_keep_it_across_disable(env):
    client = env["client"]
    headers = {"Authorization": f"Bearer {env['analyst_token']}"}
    from src.repositories import agents_repo

    agents_repo().create(id="agent-new", owner_user_id="analyst1", name="New", slug="new", system_prompt="x")
    path = "/api/v1/agents/agent-new/voice-settings"
    before = client.get(path, headers=headers).json()
    assert before["extension"] is None and before["dial_string"] is None
    on = client.put(path, json={"enabled": True, "require_pin": True}, headers=headers)
    assert on.status_code == 200, on.text
    body = on.json()
    extension = body["extension"]
    assert 1000 <= extension <= 9999
    assert body["switchboard_number"] == SWITCHBOARD
    assert body["dial_string"] == f"{SWITCHBOARD},,{extension}"
    assert body["require_pin"] is True
    off = client.put(path, json={"enabled": False}, headers=headers).json()
    assert off["extension"] == extension and off["require_pin"] is True
    again = client.put(path, json={"enabled": True, "require_pin": False}, headers=headers).json()
    assert again["extension"] == extension and again["require_pin"] is False


def test_switchboard_asks_for_the_code_at_once_inside_a_four_digit_gather(signed, registered):
    twiml = _dial(signed, _sid())
    assert '<Gather input="dtmf"' in twiml and 'numDigits="4"' in twiml and 'timeout="7"' in twiml
    assert "Zadejte prosím čtyřmístný kód agenta." in _gather(twiml)
    assert twiml.index("<Gather") < twiml.index("<Say")
    assert "/api/voice/twilio/extension?" in _action(twiml)
    assert "<Stream" not in twiml


def test_unregistered_caller_hears_the_registration_hint(signed, env):
    twiml = _dial(signed, _sid(), From=STRANGER)
    assert "<Gather" not in twiml and "<Hangup/>" in twiml
    assert "není zaregistrované" in twiml


def test_valid_extension_connects_like_a_dedicated_number(signed, registered, pg_engine):  # noqa: F811
    sid = _sid()
    gather = _dial(signed, sid)
    twiml = _press(signed, gather, sid, str(_extension("agent-ceo")))
    assert "<Stream" in twiml
    row = _row(sid)
    assert (row["state"], row["agent_id"], row["caller_user_id"]) == ("ringing", "agent-ceo", "analyst1")
    retry = _press(signed, gather, sid, str(_extension("agent-ceo")))
    assert "<Stream" in retry
    with pg_engine.connect() as conn:
        count = conn.execute(sa.text("SELECT count(*) FROM voice_calls WHERE twilio_call_sid = :s"), {"s": sid})
        assert count.scalar() == 1


def test_silence_gets_one_prompt_then_goodbye(signed, registered):
    sid = _sid()
    first = _dial(signed, sid)
    prompted = _press(signed, first, sid, "")
    assert "Zadejte prosím čtyřmístný kód agenta." in _gather(prompted)
    assert 'voice="Google.cs-CZ-Wavenet-B"' in prompted and '<prosody rate="90%">' in prompted
    ended = _press(signed, prompted, sid, "")
    assert "<Gather" not in ended and "<Hangup/>" in ended and "Na shledanou" in ended


def test_english_caller_hears_the_english_prompt(signed, env, pg_engine):  # noqa: F811
    foreign = "+14155550100"
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO user_phone_numbers (id, user_id, e164, verified_at) VALUES (:id, :u, :e, :t)"),
            {"id": uuid.uuid4().hex, "u": "analyst1", "e": foreign, "t": datetime.now(UTC)},
        )
    sid = _sid()
    prompted = _press(signed, _dial(signed, sid, From=foreign), sid, "", From=foreign)
    assert "Please enter the agent's four-digit code." in prompted
    assert 'voice="Polly.Joanna-Neural"' in prompted and '<prosody rate="90%">' in prompted


def test_unknown_disabled_and_inaccessible_agents_sound_the_same(signed, registered):
    from src.repositories import agents_repo

    agents_repo().create(id="agent-off", owner_user_id="analyst1", name="Off", slug="off", system_prompt="x")
    _voice_on("agent-off")
    _voice_on("agent-off", enabled=False)
    agents_repo().create(id="agent-other", owner_user_id="admin1", name="Other", slug="other", system_prompt="x")
    _voice_on("agent-other")
    used = {_extension(a) for a in ("agent-ceo", "agent-off", "agent-other")}
    unknown = next(str(n) for n in range(1000, 10000) if n not in used)
    answers = []
    for digits in (unknown, str(_extension("agent-off")), str(_extension("agent-other")), "12"):
        sid = _sid()
        answers.append(_press(signed, _dial(signed, sid), sid, digits))
        assert _row(sid) is None
    assert all(_said(a) == _said(answers[0]) for a in answers)
    assert "Agent s tímto kódem nebyl nalezen." in _said(answers[0])


def test_three_wrong_codes_end_the_call_and_a_retry_counts_once(signed, registered, pg_engine):  # noqa: F811
    sid = _sid()
    twiml = _dial(signed, sid)
    first_wrong = _press(signed, twiml, sid, "0000")
    _press(signed, twiml, sid, "0000")
    with pg_engine.connect() as conn:
        counted = conn.execute(sa.text("SELECT count(*) FROM voice_dtmf_failures WHERE call_sid = :s"), {"s": sid})
        assert counted.scalar() == 1
    second_wrong = _press(signed, first_wrong, sid, "0001")
    assert "<Gather" in second_wrong
    ended = _press(signed, second_wrong, sid, "0002")
    assert "<Gather" not in ended and "<Hangup/>" in ended
    assert "Příliš mnoho neplatných pokusů" in ended


def test_rolling_caller_limit_stops_the_switchboard(signed, registered, pg_engine):  # noqa: F811
    now = datetime.now(UTC)
    with pg_engine.begin() as conn:
        for n in range(10):
            conn.execute(
                sa.text(
                    "INSERT INTO voice_dtmf_failures (call_sid, kind, seq, caller_number, created_at) "
                    "VALUES (:s, 'extension', 1, :c, :t)"
                ),
                {"s": f"old-{n}", "c": CALLER, "t": now - timedelta(minutes=5)},
            )
    twiml = _dial(signed, _sid())
    assert "<Gather" not in twiml and "Příliš mnoho neplatných pokusů" in twiml


def test_expired_routing_phase_says_goodbye(signed, registered):
    sid = _sid()
    action = _action(_dial(signed, sid))
    stale = int((datetime.now(UTC) - timedelta(minutes=10)).timestamp())
    expired = re.sub(r"t=\d+", f"t={stale}", action)
    r = signed(expired, form(sid, Digits=str(_extension("agent-ceo"))))
    assert "<Stream" not in r.text and "<Hangup/>" in r.text
    assert _row(sid) is None


def test_forged_extension_callback_is_refused(signed, registered, env):
    sid = _sid()
    action = _action(_dial(signed, sid))
    r = env["client"].post(
        action[len(BASE) :], data=form(sid, Digits=str(_extension("agent-ceo"))), headers={"X-Twilio-Signature": "x"}
    )
    assert r.status_code == 403
    assert _row(sid) is None


def test_pin_hashing_and_verification():
    from src.voice.switchboard import PinInvalid, hash_pin, verify_pin

    hashed = hash_pin("4826")
    assert hashed.startswith("$argon2") and "4826" not in hashed
    assert verify_pin(hashed, "4826")
    assert not verify_pin(hashed, "4827")
    assert not verify_pin(hashed, "48a6")
    assert not verify_pin("not-a-hash", "4826")
    for bad in ("123", "1234567", "12a4", ""):
        with pytest.raises(PinInvalid):
            hash_pin(bad)


def _set_pin(pin: str) -> None:
    from src.repositories import user_phone_pins_repo
    from src.voice.switchboard import hash_pin

    user_phone_pins_repo().set("analyst1", hash_pin(pin))


@pytest.fixture
def locked_agent(registered):
    from src.repositories import agents_repo

    agents_repo().create(id="agent-safe", owner_user_id="analyst1", name="Safe", slug="safe", system_prompt="x")
    _voice_on("agent-safe", number="+420228811899", require_pin=True)
    return "agent-safe"


def test_locked_agent_without_pin_tells_the_caller_to_set_one(signed, locked_agent):
    sid = _sid()
    twiml = _dial(signed, sid, To="+420228811899")
    assert "<Gather" not in twiml and "vyžaduje osobní PIN" in twiml
    assert _row(sid)["end_reason"] == "pin_not_set"


def test_locked_agent_asks_for_the_pin_at_once_then_connects_on_the_right_pin(signed, locked_agent):
    _set_pin("4826")
    sid = _sid()
    gather = _dial(signed, sid, To="+420228811899")
    assert "Zadejte svůj osobní PIN a mřížku." in _gather(gather)
    assert 'finishOnKey="#"' in gather and "numDigits" not in gather
    assert "/api/voice/twilio/pin?" in _action(gather)
    prompted = _press(signed, gather, sid, "", To="+420228811899")
    assert "Zadejte svůj osobní PIN a mřížku." in _gather(prompted)
    assert 'voice="Google.cs-CZ-Wavenet-B"' in prompted
    connected = _press(signed, prompted, sid, "4826", To="+420228811899")
    assert "<Stream" in connected
    assert _row(sid)["agent_id"] == "agent-safe"


def test_switchboard_routes_to_a_locked_agent_through_the_pin(signed, locked_agent):
    _set_pin("4826")
    sid = _sid()
    pin_gather = _press(signed, _dial(signed, sid), sid, str(_extension("agent-safe")))
    assert "/api/voice/twilio/pin?" in _action(pin_gather)
    assert "<Stream" in _press(signed, pin_gather, sid, "4826")


def test_three_wrong_pins_end_the_call(signed, locked_agent):
    _set_pin("4826")
    sid = _sid()
    twiml = _dial(signed, sid, To="+420228811899")
    for wrong in ("1111", "2222"):
        twiml = _press(signed, twiml, sid, wrong, To="+420228811899")
        assert "PIN není správný." in _gather(twiml)
    ended = _press(signed, twiml, sid, "3333", To="+420228811899")
    assert "<Gather" not in ended and "Příliš mnoho chybných PINů" in ended
    assert _row(sid)["end_reason"] == "pin_failed"


def test_ten_wrong_pins_a_day_lock_until_the_pin_is_reset(signed, locked_agent, pg_engine):  # noqa: F811
    from src.repositories import user_phone_pins_repo

    _set_pin("4826")
    now = datetime.now(UTC)
    with pg_engine.begin() as conn:
        for n in range(9):
            conn.execute(
                sa.text(
                    "INSERT INTO voice_dtmf_failures (call_sid, kind, seq, user_id, created_at) "
                    "VALUES (:s, 'pin', 1, 'analyst1', :t)"
                ),
                {"s": f"old-{n}", "t": now + timedelta(seconds=1)},
            )
    sid = _sid()
    locked = _press(signed, _dial(signed, sid, To="+420228811899"), sid, "1111", To="+420228811899")
    assert "zablokovaný" in locked and "<Gather" not in locked
    assert user_phone_pins_repo().get("analyst1")["locked_at"] is not None
    retry_sid = _sid()
    refused = _dial(signed, retry_sid, To="+420228811899")
    assert "zablokovaný" in refused and _row(retry_sid)["end_reason"] == "pin_locked"
    _set_pin("5937")
    assert user_phone_pins_repo().get("analyst1")["locked_at"] is None
    fresh = _sid()
    assert "<Stream" in _press(signed, _dial(signed, fresh, To="+420228811899"), fresh, "5937", To="+420228811899")


def test_unlocked_agent_needs_no_pin(signed, registered):
    _set_pin("4826")
    twiml = _dial(signed, _sid(), To=AGENT_NUMBER)
    assert "<Stream" in twiml and "<Gather" not in twiml


def _put_voice(env, agent_id: str, **body):
    from src.repositories import agents_repo

    agents_repo().create(id=agent_id, owner_user_id="analyst1", name=agent_id, slug=agent_id, system_prompt="x")
    headers = {"Authorization": f"Bearer {env['analyst_token']}"}
    return env["client"].put(f"/api/v1/agents/{agent_id}/voice-settings", json=body, headers=headers)


def test_a_save_rejected_for_a_taken_number_allocates_no_extension(env):
    from src.repositories import agent_voice_extensions_repo

    r = _put_voice(env, "agent-dup", enabled=True, twilio_number=AGENT_NUMBER)
    assert r.status_code == 409 and r.json()["detail"]["error"] == "twilio_number_taken"
    assert agent_voice_extensions_repo().get("agent-dup") is None


def test_an_agent_cannot_take_the_switchboard_number(env):
    from src.repositories import agent_voice_extensions_repo, agent_voice_settings_repo

    r = _put_voice(env, "agent-sb", enabled=True, twilio_number=SWITCHBOARD)
    assert r.status_code == 409 and r.json()["detail"]["error"] == "twilio_number_is_switchboard"
    assert agent_voice_extensions_repo().get("agent-sb") is None
    assert agent_voice_settings_repo().get("agent-sb")["twilio_number"] is None


def test_the_switchboard_cannot_take_an_agent_number(env):
    headers = {"Authorization": f"Bearer {env['admin_token']}"}
    r = env["client"].post(
        "/api/admin/server-config",
        json={"sections": {"voice": {"switchboard_number": AGENT_NUMBER}}},
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert "switchboard_number" in r.text


def test_an_agent_number_that_equals_the_switchboard_still_reaches_the_agent(signed, registered, monkeypatch):
    monkeypatch.setattr(
        "src.voice.switchboard.get_value",
        lambda *keys, default=None: AGENT_NUMBER if keys == ("voice", "switchboard_number") else default,
    )
    sid = _sid()
    twiml = _dial(signed, sid, To=AGENT_NUMBER)
    assert "<Stream" in twiml
    assert _row(sid)["agent_id"] == "agent-ceo"


def test_a_pending_valid_code_is_refused_once_the_caller_limit_is_reached(signed, registered, pg_engine):  # noqa: F811
    sid = _sid()
    gather = _dial(signed, sid)
    now = datetime.now(UTC)
    with pg_engine.begin() as conn:
        for n in range(10):
            conn.execute(
                sa.text(
                    "INSERT INTO voice_dtmf_failures (call_sid, kind, seq, caller_number, created_at) "
                    "VALUES (:s, 'extension', 1, :c, :t)"
                ),
                {"s": f"other-{n}", "c": CALLER, "t": now - timedelta(minutes=1)},
            )
    twiml = _press(signed, gather, sid, str(_extension("agent-ceo")))
    assert "<Stream" not in twiml and "Příliš mnoho neplatných pokusů" in twiml
    assert _row(sid) is None
