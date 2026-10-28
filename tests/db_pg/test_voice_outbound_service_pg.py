from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.voice.twilio import TwilioRefused, TwilioUncertain
from tests.db_pg.test_workflows_pg import (  # noqa: F401
    OWNER,
    _activate,
    _artifacts_env,
    _running_run,
    _save,
    svc,
)

pytestmark = pytest.mark.pg_only

SID = "CA" + "a" * 32
NUMBER = "+420600111222"
CALLER_ID = "+420228811810"


class _Vault:
    def get(self, name):
        return {
            "voice/gemini_api_key": "g-key",
            "voice/twilio_account_sid": "AC" + "1" * 32,
            "voice/twilio_auth_token": "t-token",
        }.get(name)


class FakeTwilio:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self.hung: list[str] = []
        self.on_create = None
        self.raises: Exception | None = None
        self.info: dict = {"CallStatus": "completed", "CallDuration": "42", "Price": "-0.0130", "PriceUnit": "USD"}

    def create_call(self, **kwargs):
        self.created.append(kwargs)
        if self.on_create:
            self.on_create()
        if self.raises:
            raise self.raises
        return SID

    def hangup(self, sid):
        self.hung.append(sid)
        return True

    def get_call(self, sid):
        return self.info


@pytest.fixture
def env(svc, monkeypatch):  # noqa: F811
    from src.repositories import agent_voice_settings_repo, agents_repo
    from src.voice import config as voice_config_module
    from src.voice import outbound
    from src.workflows.engine.coordinator import Coordinator

    section = {"enabled": True, "enrolment_from_number": CALLER_ID}
    monkeypatch.setattr(
        voice_config_module,
        "get_value",
        lambda *keys, default=None: section.get(keys[1], default) if keys[0] == "voice" and len(keys) == 2 else default,
    )
    monkeypatch.setattr(voice_config_module, "system_secrets_repo", lambda: _Vault())
    agents_repo().create(id="agent-phone", owner_user_id=OWNER, name="Scout", slug="scout", system_prompt="x")
    agent_voice_settings_repo().upsert(
        "agent-phone", enabled=True, voice_name=None, language_hint="auto", twilio_number=None, updated_by=OWNER
    )
    fake = FakeTwilio()
    monkeypatch.setattr(outbound, "_twilio", lambda credentials: fake)
    monkeypatch.setattr(outbound, "_client", lambda: fake)
    monkeypatch.setattr(outbound, "agent_problem", lambda owner, agent: None)
    kicks: list[str] = []
    monkeypatch.setattr("src.workflows.engine.jobs.kick_run", lambda root: kicks.append(root))
    run = _running_run(_activate(_save(svc)))
    budget = Coordinator().budget_port(run)
    return {"run": run, "twilio": fake, "budget": budget, "kicks": kicks}


def request(env, key="key1", **over):
    from src.voice.outbound import PlacementRequest

    run = env["run"]
    values = {
        "root_run_id": run["root_run_id"],
        "run_id": run["id"],
        "step_run_id": f"step-{key}",
        "invocation_id": f"inv-{key}",
        "invocation_key": key,
        "owner_user_id": OWNER,
        "agent_id": "agent-phone",
        "to_e164": NUMBER,
        "brief": "Ask about the branch opening hours.",
        "questions": ["When do you open?"],
        "language": "en",
        "payload_digest": "sha256:abc",
        "plan": {"payload": {}},
        "remaining_workflow_s": 3600,
        "affordable_s": None,
    }
    values.update(over)
    return PlacementRequest(**values)


def reservation_states(env) -> list[str]:
    from src.repositories import workflow_engine_repo

    repo = workflow_engine_repo()
    return [repo.reservation_state(r) for r in env["budget"].opened]


def status(correlation, **over):
    params = {"CallSid": SID, "To": NUMBER, "CallStatus": "ringing", "AccountSid": "AC" + "1" * 32}
    params.update(over)
    return correlation, params


def test_budget_is_reserved_before_the_dial_and_the_call_is_placed_once(env):
    from src.repositories import voice_outbound_calls_repo
    from src.voice.outbound import place

    seen: list[list[str]] = []
    env["twilio"].on_create = lambda: seen.append(list(reservation_states(env)))
    row = place(request(env), env["budget"])
    assert seen == [["reserved"]]
    assert row["state"] == "queued" and row["twilio_call_sid"] == SID
    sent = env["twilio"].created[0]
    assert sent["to"] == NUMBER and sent["from_"] == CALLER_ID
    assert sent["timeout_s"] == 30 and sent["time_limit_s"] > 0
    assert f"?oc={row['correlation_id']}" in sent["status_callback"]
    again = place(request(env), env["budget"])
    assert again["id"] == row["id"] and len(env["twilio"].created) == 1
    assert voice_outbound_calls_repo().get(row["id"])["reservation_id"]


def test_lost_response_is_placement_unknown_and_never_redialled_and_a_callback_binds_the_sid(env):
    from src.voice.outbound import on_status, place

    env["twilio"].raises = TwilioUncertain("lost")
    row = place(request(env), env["budget"])
    assert row["state"] == "placement_unknown" and row["twilio_call_sid"] is None
    env["twilio"].raises = None
    again = place(request(env), env["budget"])
    assert again["state"] == "placement_unknown" and len(env["twilio"].created) == 1
    assert on_status(*status(row["correlation_id"])) == "advanced"
    from src.repositories import voice_outbound_calls_repo

    bound = voice_outbound_calls_repo().get(row["id"])
    assert bound["twilio_call_sid"] == SID and bound["state"] == "ringing"


def test_uncorrelated_wrong_destination_and_foreign_sid_callbacks_are_quarantined(env):
    from src.repositories import voice_outbound_calls_repo
    from src.voice.outbound import on_status, place

    row = place(request(env), env["budget"])
    assert on_status(*status("nope")) == "quarantined"
    assert on_status(*status(row["correlation_id"], To="+420999999999")) == "quarantined"
    assert on_status(*status(row["correlation_id"], CallSid="CA" + "b" * 32)) == "quarantined"
    assert voice_outbound_calls_repo().get(row["id"])["twilio_call_sid"] == SID


def test_duplicate_and_out_of_order_callbacks_never_regress_a_state(env):
    from src.repositories import voice_outbound_calls_repo
    from src.voice.outbound import on_status, place

    row = place(request(env), env["budget"])
    corr = row["correlation_id"]
    on_status(*status(corr, CallStatus="in-progress"))
    on_status(*status(corr, CallStatus="completed", CallDuration="30"))
    on_status(*status(corr, CallStatus="ringing"))
    on_status(*status(corr, CallStatus="completed", CallDuration="30"))
    current = voice_outbound_calls_repo().get(row["id"])
    assert current["state"] in ("ended", "result_pending")
    assert current["provider_status"] == "completed" and current["call_seconds"] == 30
    assert env["kicks"]


def test_cancel_during_placement_is_remembered_and_hangs_up_when_the_sid_arrives(env):
    from src.repositories import voice_outbound_calls_repo
    from src.voice.outbound import on_status, place, reconcile, request_cancel

    env["twilio"].raises = TwilioUncertain("lost")
    row = place(request(env), env["budget"])
    assert request_cancel(row) is False
    assert voice_outbound_calls_repo().get(row["id"])["cancel_requested_at"] is not None
    on_status(*status(row["correlation_id"]))
    assert env["twilio"].hung == [SID]
    reconcile(voice_outbound_calls_repo().get(row["id"]))
    assert voice_outbound_calls_repo().get(row["id"])["state"] == "cancelled"


def test_cancel_of_a_connected_call_hangs_up_and_confirms(env):
    from src.repositories import voice_outbound_calls_repo
    from src.voice.outbound import place, request_cancel

    row = place(request(env), env["budget"])
    assert request_cancel(row) is True
    assert env["twilio"].hung == [SID]
    assert voice_outbound_calls_repo().get(row["id"])["state"] == "cancelled"


def test_a_definite_refusal_publishes_a_failed_result_and_releases_nothing_to_dial(env):
    from src.repositories import voice_outbound_calls_repo
    from src.voice.outbound import place

    env["twilio"].raises = TwilioRefused("HTTP 400")
    row = place(request(env), env["budget"])
    stored = voice_outbound_calls_repo().get(row["id"])
    assert stored["state"] == "failed" and stored["result"]["outcome"] == "failed"
    assert stored["counts_toward_cap"] is False
    assert reservation_states(env) == ["settled"]


def test_an_unknown_cost_is_kept_unknown_and_never_released_as_zero(env):
    from src.repositories import voice_calls_repo, voice_outbound_calls_repo
    from src.voice.outbound import place
    from src.voice.outbound_result import settle

    row = place(request(env), env["budget"])
    voice = voice_calls_repo().get(row["voice_call_id"])
    env["twilio"].info = {"CallStatus": "completed", "CallDuration": "42", "Price": None, "PriceUnit": None}
    stored = voice_outbound_calls_repo().get(row["id"])
    settle(
        {**stored, "ended_at": datetime.now(UTC)}, {**voice, "connected_at": datetime.now(UTC)}, now=datetime.now(UTC)
    )
    assert reservation_states(env) == ["unknown"]
    late = datetime.now(UTC) + timedelta(hours=25)
    settle(
        {**voice_outbound_calls_repo().get(row["id"]), "ended_at": datetime.now(UTC), "call_seconds": 42},
        {**voice, "connected_at": datetime.now(UTC)},
        now=late,
    )
    assert reservation_states(env) == ["settled"]


def test_the_daily_cap_and_cooldown_refuse_before_any_dial(env):
    from src.voice.outbound import OutboundRefusal, place

    place(request(env, "k1"), env["budget"])
    with pytest.raises(OutboundRefusal) as cooldown:
        place(request(env, "k2"), env["budget"])
    assert cooldown.value.code == "cooldown" and cooldown.value.transient
    assert len(env["twilio"].created) == 1
    assert [s for s in reservation_states(env)] == ["reserved"]


def test_an_outbound_call_still_writes_its_transcript_session(env):
    from src.repositories import chat_message_repo, voice_calls_repo
    from src.voice.lifecycle import append_transcript, finalize_call, mark_connected
    from src.voice.outbound import place

    row = place(request(env), env["budget"])
    voice_id = row["voice_call_id"]
    assert mark_connected(voice_id)
    append_transcript(voice_id, 0, "agent", "Hello, I am an AI assistant.")
    append_transcript(voice_id, 1, "caller", "We open at eight.")
    assert finalize_call(voice_id, "ended", "hangup")
    session = voice_calls_repo().get(voice_id)["chat_session_id"]
    messages = chat_message_repo().list_messages(session)
    assert len(messages) == 3 and "Outbound phone call" in messages[0].content


def test_the_result_is_published_once_with_only_callee_quotes_and_wakes_the_run(env, monkeypatch):
    from src.repositories import voice_calls_repo, voice_outbound_calls_repo
    from src.voice import outbound_result
    from src.voice.lifecycle import append_transcript, finalize_call, mark_connected
    from src.voice.outbound import on_status, place

    row = place(request(env), env["budget"])
    voice_id = row["voice_call_id"]
    on_status(*status(row["correlation_id"], CallStatus="in-progress"))
    mark_connected(voice_id)
    append_transcript(voice_id, 0, "agent", "Do you open at eight?")
    append_transcript(voice_id, 1, "caller", "We open at eight every day.")
    finalize_call(voice_id, "ended", "hangup")

    class Extractor:
        def extract_json(self, **kwargs):
            return {
                "conversation_outcome": "answered",
                "summary": "Opens at eight.",
                "quotes": [
                    {"chunk": 1, "text": "open at eight every day"},
                    {"chunk": 0, "text": "Do you open at eight?"},
                    {"chunk": 1, "text": "we close at nine"},
                ],
            }

    monkeypatch.setattr(outbound_result, "_extractor", lambda: Extractor())
    monkeypatch.setattr(outbound_result, "summary_cost", lambda row: Decimal(0))
    env["kicks"].clear()
    stored = voice_outbound_calls_repo().get(row["id"])
    assert voice_calls_repo().get(voice_id)["chat_session_id"]
    first = outbound_result.run_result_job(stored["id"])
    assert first["published"] is True
    result = voice_outbound_calls_repo().get(row["id"])["result"]
    assert result["outcome"] == "answered"
    assert [q["text"] for q in result["quotes"]] == ["open at eight every day"]
    assert result["quotes"][0]["speaker"] == "callee" and result["quotes"][0]["chunk_id"] == 1
    assert result["transcript_url"].startswith("/chat?session=")
    assert env["kicks"]
    assert outbound_result.run_result_job(stored["id"]) == {"skipped": "published", "call_id": stored["id"]}


def test_a_result_that_cannot_be_produced_in_time_is_published_degraded_not_lost(env):
    from src.repositories import voice_outbound_calls_repo
    from src.voice.outbound import on_status, place, reconcile

    row = place(request(env), env["budget"])
    on_status(*status(row["correlation_id"], CallStatus="completed", CallDuration="30"))
    stored = voice_outbound_calls_repo().get(row["id"])
    late = stored["post_processing_deadline_at"] + timedelta(seconds=1)
    reconcile(stored, late)
    final = voice_outbound_calls_repo().get(row["id"])
    assert final["state"] == "done" and final["result"]["processing_failed"] is True
    assert final["result"]["outcome"] in ("unknown", "no_answer")


def test_a_placement_that_stays_unknown_is_reported_uncertain_and_never_as_no_answer(env):
    from src.repositories import voice_outbound_calls_repo
    from src.voice.outbound import place, reconcile

    env["twilio"].raises = TwilioUncertain("lost")
    row = place(request(env), env["budget"])
    stored = voice_outbound_calls_repo().get(row["id"])
    reconcile(stored, stored["placement_deadline_at"] + timedelta(seconds=1))
    final = voice_outbound_calls_repo().get(row["id"])
    assert final["result"]["outcome"] == "unknown" and final["result"]["placement_uncertain"] is True
    assert final["cancel_requested_at"] is not None
    assert reservation_states(env) == ["unknown"]
