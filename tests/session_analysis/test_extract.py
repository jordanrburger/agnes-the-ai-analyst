import json
from datetime import UTC, datetime

import pytest

from connectors.llm.exceptions import LLMError
from src.session_analysis.extract import FacetExtractionError, extract_facets
from src.session_analysis.record import PROMPT_VERSION, SIGNALS_PROMPT_VERSION, ConversationRecord, Message
from src.session_analysis.signals import KnowledgeSignalRef

_GOOD = {
    "task_summary": "The user wanted a count of recent orders.",
    "task_label": "Count recent orders",
    "task_category": "data-analysis",
    "outcome_type": "query-result",
    "task_succeeded": True,
    "failure_type": "",
    "failure_detail": "",
    "improvement_suggestion": "",
    "conversation_completed": True,
    "user_acknowledgment": True,
    "follow_up_question": False,
    "task_completed": True,
    "user_sentiment": "positive",
    "task_success_confidence": 0.9,
    "explicit_feedback": "thanks!",
}


class FakeExtractor:
    def __init__(self, payload=None, error=None):
        self.payload = payload if payload is not None else dict(_GOOD)
        self.error = error
        self.calls = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls.append({"prompt": prompt, "system": system, "schema": json_schema, "timeout_s": timeout_s})
        if self.error:
            raise self.error
        return self.payload


def _record(**overrides):
    base = dict(
        source="chat",
        thread_id="t1",
        conversation_start=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        transcript="user: count orders\nassistant: 42",
        messages=(Message("user", "count orders"), Message("assistant", "42.")),
        turn_count=2,
        message_count=4,
        tool_call_count=1,
        tool_names=("query",),
        tool_error_count=0,
        last_run_status="ok",
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=100,
        total_cost=0.001,
        primary_model="test-model",
    )
    base.update(overrides)
    return ConversationRecord(**base)


def test_happy_path_produces_a_full_row():
    facets = extract_facets(_record(), FakeExtractor(), model="m1")
    row = facets.to_row()
    assert row["source"] == "chat"
    assert row["thread_id"] == "t1"
    assert row["task_category"] == "data-analysis"
    assert row["task_succeeded"] is True
    assert row["success_signal_source"] == "llm_verdict"
    assert row["model"] == "m1"
    assert row["prompt_version"] == PROMPT_VERSION
    assert row["contains_code"] is False
    assert row["tools_used"] == ["query"]


def test_system_prompt_is_passed_separately_from_the_transcript():
    # A nonsense token that could not occur in a prompt template: if it
    # leaked into the system channel, that would mean transcript CONTENT
    # reached the instructions channel rather than the data channel.
    marker = "xk7q9-zzyzx-nonce-4471"
    fake = FakeExtractor()
    extract_facets(_record(transcript=f"user: {marker}\nassistant: 42"), fake, model="m1")
    call = fake.calls[0]
    assert call["system"], "system prompt must be supplied via the system channel"
    assert "BEGIN TRANSCRIPT" in call["prompt"]
    assert marker in call["prompt"]
    assert marker not in call["system"]


def test_keys_in_the_transcript_reach_the_llm_masked():
    aws = "AKIA" + "QX7RT2MZ8KLP4WNB"
    github = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    fake = FakeExtractor()
    extract_facets(_record(transcript=f"user: use {aws} and {github}\nassistant: ok"), fake, model="m1")
    prompt = fake.calls[0]["prompt"]
    assert aws not in prompt
    assert github not in prompt
    assert prompt.count("<secret>") == 2


def test_a_key_inside_a_long_transcript_is_masked_before_it_is_clipped():
    body = "QXpSdGZ2bkZoZ0Vob3JHZ1hwWkRzd3Ztb2t4cUxtVHlVaVB5aVdSd2JLeWo4TnhY\n" * 400
    key = "-----BEGIN " + f"PRIVATE KEY-----\n{body}-----END " + "PRIVATE KEY-----"
    transcript = "user: " + "intro " * 300 + key + "\nassistant: done\n" + "tail " * 300
    fake = FakeExtractor()
    extract_facets(_record(transcript=transcript, messages=()), fake, model="m1")
    prompt = fake.calls[0]["prompt"]
    assert "QXpSdGZ2bkZoZ0Vob3JH" not in prompt
    assert "assistant: done" in prompt


def test_call_is_tagged_for_the_llm_cost_ledger():
    seen = {}

    class ContextSniffingExtractor(FakeExtractor):
        def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
            from src.observability.llm_context import current_llm_context

            ctx = current_llm_context()
            seen["workload"] = ctx.workload
            seen["purpose"] = ctx.purpose
            return dict(_GOOD)

    extract_facets(_record(), ContextSniffingExtractor(), model="m1")
    assert seen["workload"] == "session_analysis"
    assert seen["purpose"] == "session_facets"


def test_llm_error_is_wrapped_so_the_driver_can_retry():
    fake = FakeExtractor(error=LLMError("boom"))
    with pytest.raises(FacetExtractionError):
        extract_facets(_record(), fake, model="m1")


def test_timeout_s_is_forwarded_to_the_extractor():
    fake = FakeExtractor()
    extract_facets(_record(), fake, model="m1", timeout_s=42.0)
    assert fake.calls[0]["timeout_s"] == 42.0


def test_timeout_s_omitted_reaches_the_extractor_as_none():
    fake = FakeExtractor()
    extract_facets(_record(), fake, model="m1")
    assert fake.calls[0]["timeout_s"] is None


def test_unknown_category_is_coerced_to_other():
    payload = dict(_GOOD, task_category="astrology", outcome_type="haiku")
    facets = extract_facets(_record(), FakeExtractor(payload), model="m1")
    row = facets.to_row()
    assert row["task_category"] == "other"
    assert row["outcome_type"] == "other"


def test_missing_optional_fields_do_not_crash():
    facets = extract_facets(_record(), FakeExtractor({"task_summary": "s"}), model="m1")
    row = facets.to_row()
    assert row["task_summary"] == "s"
    assert row["task_label"] == ""
    # No verdict returned must not be scored as a win.
    assert row["task_succeeded"] is False


def test_an_unknown_sentiment_reads_as_no_reaction_and_satisfaction_is_not_stored():
    facets = extract_facets(_record(), FakeExtractor(dict(_GOOD, user_sentiment="ecstatic")), model="m1")
    assert facets.to_row()["user_sentiment"] == "no_reaction"
    assert facets.to_row()["estimated_satisfaction"] is None


def test_recorded_error_beats_the_model_verdict_end_to_end():
    rec = _record(last_run_status="error", error_types=("rate_limited",))
    row = extract_facets(rec, FakeExtractor(), model="m1").to_row()
    assert row["task_succeeded"] is False
    assert row["failure_type"] == "rate_limit_error"
    assert row["success_signal_source"] == "recorded_error"


def test_to_row_keys_are_stable():
    row = extract_facets(_record(), FakeExtractor(), model="m1").to_row()
    expected = {
        "source",
        "thread_id",
        "user_id",
        "agent_id",
        "conversation_start",
        "conversation_end",
        "extracted_at",
        "model",
        "prompt_version",
        "knowledge_signals",
        "conversation_language",
        "contains_code",
        "tools_used",
        "tool_count_by_name",
        "tool_error_count",
        "tool_error_count_by_name",
        "failure_signatures",
        "last_message_role",
        "assistant_responded_after_last_tool",
        "final_assistant_message_complete",
        "is_very_short_conversation",
        "is_very_long_conversation",
        "abandonment_risk_score",
        "is_probe",
        "task_summary",
        "task_label",
        "task_category",
        "outcome_type",
        "failure_detail",
        "improvement_suggestion",
        "conversation_completed",
        "user_acknowledgment",
        "follow_up_question",
        "task_completed",
        "estimated_satisfaction",
        "user_sentiment",
        "task_success_confidence",
        "explicit_feedback",
        "llm_failure_type",
        "llm_failure_detail",
        "task_succeeded",
        "failure_type",
        "failure_category",
        "is_technical_failure",
        "success_signal_source",
        "turn_count",
        "message_count",
        "tool_call_count",
        "total_tokens",
        "total_cost",
        "brain_definitions",
    }
    assert set(row) == expected


def test_knowledge_signals_are_parsed_into_facets_and_the_row():
    payload = dict(_GOOD)
    payload["knowledge_signals"] = [
        {"kind": "user_taught", "subject": "order count source", "turn_ids": [0]},
        {"kind": "user_stated_self", "subject": "user's role", "turn_ids": [0]},
    ]
    facets = extract_facets(_record(), FakeExtractor(payload), model="m1", knowledge_signals=True)
    assert facets.knowledge_signals == (
        KnowledgeSignalRef("user_taught", "order count source", (0,)),
        KnowledgeSignalRef("user_stated_self", "user's role", (0,)),
    )
    assert facets.to_row()["knowledge_signals"] == [
        {"kind": "user_taught", "subject": "order count source", "turn_ids": [0]}
    ]


def test_a_personal_signal_is_parsed_but_never_stored_on_the_facet_row():
    payload = dict(_GOOD)
    payload["knowledge_signals"] = [
        {"kind": "user_stated_self", "subject": "user's role", "turn_ids": [0]},
        {"kind": "user_taught", "subject": "order count source", "turn_ids": [0]},
    ]
    facets = extract_facets(_record(), FakeExtractor(payload), model="m1", knowledge_signals=True)
    assert [ref.kind for ref in facets.knowledge_signals] == ["user_stated_self", "user_taught"]
    assert facets.to_row()["knowledge_signals"] == [
        {"kind": "user_taught", "subject": "order count source", "turn_ids": [0]}
    ]


def test_without_signals_a_stray_knowledge_signals_reply_is_ignored():
    payload = dict(_GOOD)
    payload["knowledge_signals"] = [{"kind": "user_taught", "subject": "order count source", "turn_ids": [0]}]
    facets = extract_facets(_record(), FakeExtractor(payload), model="m1")
    assert facets.knowledge_signals == ()
    assert facets.to_row()["knowledge_signals"] == []


def test_a_reply_without_knowledge_signals_stores_an_empty_list():
    facets = extract_facets(_record(), FakeExtractor(), model="m1", knowledge_signals=True)
    assert facets.knowledge_signals == ()
    assert facets.to_row()["knowledge_signals"] == []


def test_rows_carry_the_prompt_version_of_the_prompt_that_ran():
    assert PROMPT_VERSION == 2
    assert SIGNALS_PROMPT_VERSION == 5
    assert extract_facets(_record(), FakeExtractor(), model="m1").to_row()["prompt_version"] == 2
    signals = extract_facets(_record(), FakeExtractor(), model="m1", knowledge_signals=True)
    assert signals.to_row()["prompt_version"] == SIGNALS_PROMPT_VERSION


def test_extractor_model_reads_the_resolved_model():
    """Provenance must name the model that RAN, not the one requested.

    Every shipped provider stores its resolved model as the private
    ``_model``; the protocol exposes no public accessor. Reading the wrong
    attribute silently yields "" and the callers then fall back to the
    configured pin — which is exactly the lie this helper exists to prevent,
    and it fails invisibly, so it gets a test.
    """
    from connectors.llm.anthropic_provider import AnthropicExtractor
    from src.session_analysis.llm_model import extractor_model

    assert extractor_model(AnthropicExtractor(api_key="k", model="claude-test")) == "claude-test"

    class PublicAttr:
        model = "public-wins"
        _model = "private-loses"

    assert extractor_model(PublicAttr()) == "public-wins"
    assert extractor_model(object()) == ""


def test_facets_name_the_model_a_fallback_answered_on():
    from connectors.llm.exceptions import LLMRateLimitError
    from connectors.llm.fallback import FallbackExtractor

    class Hop(FakeExtractor):
        def __init__(self, model, **kwargs):
            super().__init__(**kwargs)
            self._model = model

        def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None, **_):
            return super().extract_json(prompt, max_tokens, json_schema, schema_name, system, timeout_s=timeout_s)

    route = Hop("route-model", error=LLMRateLimitError("429"))
    extractor = FallbackExtractor(route, [("spare-model", lambda: Hop("spare-model"))])
    assert extract_facets(_record(), extractor, model="route-model").model == "spare-model"


def test_a_probe_is_stored_without_an_llm_call():
    extractor = FakeExtractor()
    probe = _record(
        messages=(Message("user", "Reply with exactly: OK"), Message("assistant", "OK")),
        turn_count=1,
        tool_call_count=0,
        tool_names=(),
    )
    row = extract_facets(probe, extractor, model="m1", knowledge_signals=True).to_row()
    assert extractor.calls == []
    assert row["is_probe"] is True
    assert row["task_category"] is None
    assert row["task_label"] == ""
    assert row["success_signal_source"] == "probe"
    assert row["prompt_version"] == SIGNALS_PROMPT_VERSION


def test_a_reply_that_thinks_past_the_old_cap_is_one_call_not_three():
    from unittest.mock import MagicMock, patch

    from connectors.llm.anthropic_provider import AnthropicExtractor

    reply_that_outgrew_4800_on_prod = 4801
    reply = json.dumps({**_GOOD, "knowledge_signals": []})

    def create(**kwargs):
        fits = kwargs["max_tokens"] >= reply_that_outgrew_4800_on_prod
        block = MagicMock(text=reply if fits else '{"task_')
        return MagicMock(content=[block], stop_reason="end_turn" if fits else "max_tokens")

    with patch("connectors.llm.anthropic_provider.anthropic.Anthropic") as client_cls:
        client_cls.return_value.messages.create.side_effect = create
        extractor = AnthropicExtractor(api_key="sk-ant-test", model="claude-sonnet-5")
        facets = extract_facets(_record(), extractor, model="claude-sonnet-5", knowledge_signals=True)

    assert client_cls.return_value.messages.create.call_count == 1
    assert facets.llm.task_category == "data-analysis"
