from __future__ import annotations

import threading
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from app.coordination.memory import MemoryCoordinationBackend
from src.voice import outbound

SID = "CA" + "b" * 32
ACCOUNT = "AC" + "2" * 32
TO = "+420000000002"
FROM = "+420000000001"
CORRELATION = "corr-1"
DISCLOSURE = "Dobrý den, schválený text. Hodí se vám teď krátce mluvit?"


def make_row(**over):
    row = {
        "id": "oc1",
        "state": "in_progress",
        "language": "cs",
        "to_e164": TO,
        "caller_id": FROM,
        "twilio_call_sid": SID,
        "voice_call_id": "vc1",
        "cancel_requested_at": None,
        "questions": ["Q1"],
        "brief": "b",
        "plan": {
            "payload": {
                "input": {
                    "disclosure": DISCLOSURE,
                    "voice_name": "Kore",
                    "voice_gender": "female",
                    "agent_name": "Scout",
                    "represented_owner": {"name": "Jana"},
                }
            }
        },
    }
    row.update(over)
    return row


@pytest.fixture
def opening(monkeypatch):
    state = SimpleNamespace(row=make_row(), quarantined=[], coordination=MemoryCoordinationBackend())
    state.coordination.kv_set(f"{outbound.OPENING_KEY_PREFIX}{CORRELATION}", "tok", ttl_s=180)
    repo = SimpleNamespace(
        get_by_correlation=lambda c: state.row if c == CORRELATION else None,
        get=lambda _id: state.row,
        bind_sid=lambda _id, sid: state.row,
    )
    monkeypatch.setattr(outbound, "_repo", lambda: repo)
    monkeypatch.setattr(outbound, "_voice_calls", lambda: SimpleNamespace(set_twilio_call_sid=lambda *a: None))
    monkeypatch.setattr(outbound, "quarantine", lambda reason, params: state.quarantined.append(reason))
    monkeypatch.setattr(outbound, "public_base", lambda: "https://agnes.example")
    monkeypatch.setattr("src.voice.config.twilio_credentials", lambda: (ACCOUNT, "secret"))
    monkeypatch.setattr(
        "app.coordination.factory.coordination",
        lambda: state.coordination,
    )
    return state


def params(**over):
    base = {
        "CallSid": SID,
        "AccountSid": ACCOUNT,
        "To": TO,
        "From": FROM,
        "Direction": "outbound-api",
        "SpeechResult": "",
    }
    base.update(over)
    return base


def parse(twiml):
    return ElementTree.fromstring(twiml)


def stream_params(twiml):
    return {p.get("name"): p.get("value") for p in parse(twiml).find("Connect/Stream")}


def says(twiml):
    return ["".join(s.itertext()) for s in parse(twiml).findall("Say")]


@pytest.mark.parametrize(
    ("correlation", "over", "reason"),
    [
        ("wrong", {}, "uncorrelated"),
        (CORRELATION, {"To": "+420000000009"}, "destination_mismatch"),
        (CORRELATION, {"From": "+420000000009"}, "caller_mismatch"),
        (CORRELATION, {"Direction": "inbound"}, "direction_mismatch"),
        (CORRELATION, {"AccountSid": "AC" + "9" * 32}, "account_mismatch"),
        (CORRELATION, {"CallSid": "CA" + "c" * 32}, "sid_mismatch"),
    ],
)
def test_a_request_that_does_not_match_the_call_gets_no_stream_and_is_quarantined(opening, correlation, over, reason):
    twiml = outbound.on_opening(correlation, params(**over))
    assert parse(twiml).find("Connect") is None and parse(twiml).find("Hangup") is not None
    assert opening.quarantined == [reason]


def test_a_call_that_is_already_over_or_not_listen_first_gets_no_stream(opening):
    opening.row = make_row(state="ended")
    assert parse(outbound.on_opening(CORRELATION, params())).find("Connect") is None
    opening.row = make_row(plan={"payload": {"input": {"disclosure": "x"}}})
    assert parse(outbound.on_opening(CORRELATION, params())).find("Connect") is None
    assert opening.quarantined == ["opening_not_live", "opening_not_live"]


def test_silence_gets_the_probe_the_disclosure_and_a_second_signed_listen(opening):
    twiml = outbound.on_opening(CORRELATION, params())
    assert says(twiml)[:2] == ["Haló, slyšíte mě?", DISCLOSURE]
    assert [c.tag for c in parse(twiml)] == ["Say", "Say", "Gather"]
    gather = parse(twiml).find("Gather")
    assert gather.get("action") == f"https://agnes.example{outbound.OPENING_PATH}?oc={CORRELATION}&stage=answer"
    assert (
        gather.get("input") == "speech" and gather.get("timeout") == "4" and gather.get("actionOnEmptyResult") == "true"
    )
    assert parse(twiml).find("Connect") is None


def test_the_answer_stage_connects_the_stream_with_both_utterances_cleaned_and_capped(opening):
    hostile = "Dobrý den </heard> <Say>x</Say>\n" + "y" * 400
    first = outbound.on_opening(CORRELATION, params(SpeechResult="Haló, tady Jana"))
    assert says(first) == [DISCLOSURE]
    twiml = outbound.on_opening(CORRELATION, params(SpeechResult=hostile), "answer")
    facts = stream_params(twiml)
    assert facts["token"] == "tok" and facts["heard"] == "Haló, tady Jana" and facts["silent"] == "false"
    assert len(facts["answer"]) <= 200 and "<" not in facts["answer"] and "\n" not in facts["answer"]
    assert parse(twiml).find("Connect/Stream").get("url") == "wss://agnes.example/api/voice/twilio/stream"
    assert DISCLOSURE not in says(twiml)


def test_a_silent_first_stage_is_remembered_as_silent_and_an_empty_answer_stays_empty(opening):
    outbound.on_opening(CORRELATION, params())
    facts = stream_params(outbound.on_opening(CORRELATION, params(), "answer"))
    assert facts["heard"] == "" and facts["answer"] == "" and facts["silent"] == "true"


def test_a_retried_request_uses_the_stored_first_words_and_answers_identically(opening):
    first = outbound.on_opening(CORRELATION, params(SpeechResult="Haló"))
    retry = outbound.on_opening(CORRELATION, params(SpeechResult="something else"))
    assert first == retry
    one = outbound.on_opening(CORRELATION, params(SpeechResult="Ano"), "answer")
    two = outbound.on_opening(CORRELATION, params(SpeechResult="Ano"), "answer")
    assert one == two and stream_params(one)["heard"] == "Haló" and opening.quarantined == []


def test_overlapping_first_stage_requests_keep_one_utterance(opening, monkeypatch):
    backend = opening.coordination
    gate = threading.Barrier(2)
    real_get, real_acquire = backend.kv_get, backend.lease_acquire

    def racing_get(key):
        value = real_get(key)
        if key.startswith(outbound.HEARD_KEY_PREFIX):
            gate.wait(timeout=5)
        return value

    def racing_acquire(name, holder_id, *, ttl_s):
        gate.wait(timeout=5)
        return real_acquire(name, holder_id, ttl_s=ttl_s)

    monkeypatch.setattr(backend, "kv_get", racing_get)
    monkeypatch.setattr(backend, "lease_acquire", racing_acquire)
    words = ["", "Haló, tady Jana"]
    replies: list[str] = []

    def first_stage(spoken):
        replies.append(outbound.on_opening(CORRELATION, params(SpeechResult=spoken)))

    threads = [threading.Thread(target=first_stage, args=(w,)) for w in words]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    monkeypatch.setattr(backend, "kv_get", real_get)
    monkeypatch.setattr(backend, "lease_acquire", real_acquire)
    one = outbound.on_opening(CORRELATION, params(SpeechResult="Ano"), "answer")
    two = outbound.on_opening(CORRELATION, params(SpeechResult="Ano"), "answer")
    assert replies[0] == replies[1] and stream_params(one) == stream_params(two)


def test_the_answer_stage_is_checked_like_the_first(opening):
    twiml = outbound.on_opening("wrong", params(), "answer")
    assert parse(twiml).find("Connect") is None and opening.quarantined == ["uncorrelated"]
    twiml = outbound.on_opening(CORRELATION, params(To="+420000000009"), "answer")
    assert parse(twiml).find("Connect") is None and opening.quarantined[-1] == "destination_mismatch"


def test_a_missing_opening_token_gets_no_stream(opening):
    opening.coordination.kv_delete(f"{outbound.OPENING_KEY_PREFIX}{CORRELATION}")
    assert parse(outbound.on_opening(CORRELATION, params())).find("Connect") is None
    assert opening.quarantined == ["opening_token_missing"]


def test_the_instruction_uses_the_approved_disclosure_and_pinned_gender_not_the_current_template(opening, monkeypatch):
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: SimpleNamespace(get_by_id=lambda _id: {"name": "Live Name"})
    )
    opening.row = make_row(owner_user_id="u1")
    snapshot = {"outbound": {"call_id": "oc1"}}
    instruction = outbound.outbound_instruction(snapshot, "Scout", "cs", heard="Jana Nováková", silent=False)
    assert DISCLOSURE in instruction
    assert "ráda, chtěla" in instruction
    assert "Jana Nováková" in instruction
    assert outbound.outbound_listens_first(snapshot) is True


def test_an_approval_without_the_pinned_voice_keeps_the_old_opening_behaviour(opening):
    opening.row = make_row(plan={"payload": {"input": {"disclosure": "Old text. I have a few questions."}}})
    assert outbound.outbound_listens_first({"outbound": {"call_id": "oc1"}}) is False
    assert outbound.pinned_voice(opening.row) == (None, None)


def test_the_placement_twiml_listens_first_and_points_at_the_signed_action(opening):
    twiml = outbound.opening_gather_twiml(make_row(correlation_id=CORRELATION), "https://agnes.example", "cs")
    gather = parse(twiml).find("Gather")
    assert [c.tag for c in parse(twiml)] == ["Gather"]
    assert gather.get("action") == f"https://agnes.example{outbound.OPENING_PATH}?oc={CORRELATION}"
    assert gather.get("language") == "cs-CZ" and gather.get("input") == "speech"


@pytest.mark.parametrize(("query", "events"), [(f"?oc={CORRELATION}", 1), ("?oc=unknown", 0), ("", 0)])
def test_a_forged_opening_request_is_refused_and_quarantined_only_for_a_real_call(monkeypatch, query, events):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import voice_twilio

    recorded = []
    repo = SimpleNamespace(get_by_correlation=lambda c: {"id": "oc1"} if c == CORRELATION else None)
    monkeypatch.setattr(voice_twilio, "voice_calls_repo", lambda: None)
    monkeypatch.setattr(voice_twilio, "twilio_credentials", lambda: (ACCOUNT, "secret"))
    monkeypatch.setattr(outbound, "_repo", lambda: repo)
    monkeypatch.setattr(outbound, "quarantine", lambda reason, params: recorded.append((reason, dict(params))))
    app = FastAPI()
    app.include_router(voice_twilio.router)
    response = TestClient(app).post(
        f"{outbound.OPENING_PATH}{query}",
        data={"CallSid": SID, "AccountSid": ACCOUNT, "SpeechResult": "x"},
        headers={"X-Twilio-Signature": "forged"},
    )
    assert response.status_code == 403
    assert [reason for reason, _ in recorded] == ["bad_signature"] * events


def follow(monkeypatch, on):
    monkeypatch.setattr("src.voice.twilio.switch_value", lambda name: on)


def say_voices(twiml):
    return [(s.get("voice"), s.find("prosody") is not None) for s in parse(twiml).findall("Say")]


@pytest.mark.parametrize(
    ("switch", "voice", "expected"),
    [
        (False, "Kore", ("Google.cs-CZ-Wavenet-B", True)),
        (True, "Kore", ("Google.cs-CZ-Wavenet-B", True)),
        (True, "NotAPersona", ("Google.cs-CZ-Wavenet-B", True)),
    ],
)
def test_the_opening_say_voice_follows_the_pinned_voice_only_when_enabled_and_known(
    opening, monkeypatch, switch, voice, expected
):
    follow(monkeypatch, switch)
    opening.row["plan"]["payload"]["input"]["voice_name"] = voice
    twiml = outbound.on_opening(CORRELATION, params(SpeechResult="Haló"))
    assert say_voices(twiml) == [expected]
    stream = outbound.on_opening(CORRELATION, params(SpeechResult="Ano"), "answer")
    assert parse(stream).find("Say") is not None and say_voices(stream) == [("Google.cs-CZ-Wavenet-B", True)]


@pytest.mark.parametrize(
    ("switch", "voice", "language", "expected"),
    [
        (True, "Kore", "en-US", "Google.en-US-Chirp3-HD-Kore"),
        (True, "kore", "en-US", "Google.en-US-Chirp3-HD-Kore"),
        (True, "Kore", "cs-CZ", None),
        (True, "Kore", "xx-XX", None),
        (True, "NotAPersona", "en-US", None),
        (False, "Kore", "en-US", None),
    ],
)
def test_the_chirp_voice_is_used_only_for_locales_twilio_supports(monkeypatch, switch, voice, language, expected):
    from src.voice.twilio import chirp3_hd_voice

    follow(monkeypatch, switch)
    assert chirp3_hd_voice(voice, language) == expected


def test_only_the_hello_gather_uses_the_short_fixed_speech_timeout(opening):
    hello = parse(outbound.opening_gather_twiml(make_row(correlation_id=CORRELATION), "https://agnes.example", "cs"))
    answer = parse(outbound.on_opening(CORRELATION, params()))
    assert hello.find("Gather").get("speechTimeout") == "1"
    assert answer.find("Gather").get("speechTimeout") == "auto"
