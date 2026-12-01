from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

from app.api.chat import (
    ReissuedTicket,
    TurnRecordResponse,
    TurnStatusResponse,
    _attribution_fields,
    _message_row,
    _session_row,
)
from app.api.chat_models import (
    ChatCost,
    ChatMessage,
    ChatSessionRow,
    ChatSuggestions,
    CreatedSession,
    JourneyState,
)
from app.chat.agent_display import AgentDisplay
from app.chat.artifact_sources import ArtifactResolver, conversation_artifacts
from app.chat.profiles import ARTIFACT_COMPANION_SLUG
from app.chat.session_status import publish_session_status, read_session_statuses
from src.agent_tool_preflight import SourceRowOut, ToolRowOut, ToolsetOut, snapshot_from_toolset
from src.chat_cost import build_payload
from src.repositories.user_journey import JOURNEY_DEFAULT

USER = {"id": "u1", "email": "u@example.com"}
STARTED = datetime(2026, 10, 1, 9, 30, tzinfo=UTC).replace(tzinfo=None)


def _served(model: type[BaseModel], returned: dict) -> dict:
    return model.model_validate(returned).model_dump(mode="json", exclude_unset=True)


def _companion_session() -> SimpleNamespace:
    return SimpleNamespace(
        id="chat_full",
        surface=SimpleNamespace(value="web"),
        title="Q3 revenue",
        started_at=STARTED,
        last_message_at=STARTED,
        message_count=4,
        sandbox_paused_at=STARTED,
        agent_id="agent_1",
        agent_thread="thread_1",
        pinned_at=STARTED,
        archived=False,
        memory_off=True,
        profile=ARTIFACT_COMPANION_SLUG,
        profile_subject_id="art_1",
        profile_context={"artifact_id": "art_1", "version": 3, "agent_id": None},
    )


def test_a_session_row_keeps_every_field_the_projection_emits():
    s = _companion_session()
    publish_session_status(
        USER["email"],
        {"chat_id": s.id, "state": "idle", "outcome": "completed", "turn_id": "t1", "at": "2026-10-01T09:31:00+00:00"},
    )
    subject = {"kind": "artifact", "title": "Q3", "version": 3, "url": "/a/art_1", "suggested_questions": ["Why?"]}
    row = _session_row(
        s, {"agent_1": "Analyst"}, lambda _s: subject, status=read_session_statuses([s.id])[s.id]
    ) | _attribution_fields(
        s, {"agent_1": AgentDisplay(name="Analyst", is_default=False, deleted=False, initials="AN")}, {s.id}
    )
    row["profile_context"]["refused"] = "pin_moved"
    row["artifact_chat"]["refused"] = "pin_moved"

    assert row["status"] is not None and row["agent_thread"] == "thread_1"
    assert _served(ChatSessionRow, row) == jsonable_encoder(row)


def _resolve(ref: str, user: object) -> dict:
    return {
        "artifact_id": ref,
        "share_id": "sh_1",
        "title": "Q3 deck",
        "url": "https://reader.example.com/sh_1",
        "review_url": "https://reader.example.com/sh_1/review",
        "head_version": 4,
    }


def test_a_message_row_keeps_every_field_the_projection_emits():
    parts = [
        {"type": "text", "text": "Read the deck."},
        {
            "type": "tool",
            "tool_use_id": "toolu_1",
            "tool": "mcp__agnes__artifact_read",
            "args": {"artifact_id": "art_1", "version": 2},
            "state": "output-available",
            "result": {"version": 2},
            "is_error": False,
            "approval": "allow",
        },
    ]
    m = SimpleNamespace(
        id="msg_1",
        session_id="chat_full",
        role="assistant",
        content="Revenue grew.\n\n```sources\ntable: orders\nassumption: fiscal year | origin: user | why: they said so\n```",
        tool_calls=[{"interrupted": True, "reason": "stopped"}, {"tool": "mcp__agnes__artifact_read", "args": {}}],
        parts=parts,
        sender_email=None,
        created_at=STARTED,
        turn_id="turn_1",
        client_msg_id=None,
    )
    cache = ArtifactResolver(USER, resolver=_resolve)
    files = {"turn_1": [{"path": "outputs/q3.csv", "name": "q3.csv", "size_bytes": 12}]}
    row = _message_row(m, USER, artifact_cache=cache, files_by_turn=files)
    row["agent_question"] = {
        "question_id": "q_1",
        "state": "open",
        "paused": False,
        "expires_at": STARTED,
        "answered": False,
        "answered_late": False,
    }
    row["artifacts"] = conversation_artifacts([parts], USER, subject_ref="art_1", cache=cache)

    assert row["sources"]["claims"] and row["files"] and row["artifacts"]
    assert _served(ChatMessage, row) == jsonable_encoder(row)


def test_a_created_session_keeps_the_run_start_tool_snapshot():
    toolset = ToolsetOut(
        engine="docker",
        surface="interactive",
        checked_at="2026-10-01T09:30:00+00:00",
        check="ok",
        tools=[
            ToolRowOut(
                tool_id="t1",
                name="crm",
                source_id="s1",
                source_name="CRM",
                mutating=False,
                status="unavailable",
                code="sign_in",
                message="Sign in.",
                remedy="Open settings.",
            ),
            ToolRowOut(
                tool_id="t2",
                name="erp",
                source_id="s2",
                source_name="ERP",
                mutating=True,
                status="limited",
                code="read_only",
                message="Read only.",
                remedy="Ask an admin.",
            ),
        ],
        sources=[SourceRowOut(source_id="s3", source_name="Wiki", code="offline", message="Down.")],
        hidden_unavailable=2,
    )
    returned = {
        **snapshot_from_toolset(toolset),
        "id": "chat_new",
        "surface": "web",
        "title": None,
        "agent_id": "agent_1",
        "memory_off": False,
        "attached_upload_ids": ["up_1"],
        "subject": None,
        "artifact_chat": {"bound": True},
        "ws_ticket": "tkt",
        "ws_url": "/api/chat/sessions/chat_new/stream?ticket=tkt",
    }

    assert _served(CreatedSession, returned) == jsonable_encoder(returned)


def test_a_cost_readout_keeps_every_field_the_builder_emits():
    row = {
        "session_id": "chat_full",
        "user_email": USER["email"],
        "model": "claude-sonnet-5-5",
        "messages": 3,
        "cache_recorded_messages": 2,
        "tokens_in": 1200,
        "tokens_out": 300,
        "cache_read_tokens": 5000,
        "cache_creation_tokens": 800,
        "timing_recorded_messages": 2,
        "llm_calls": 4,
        "llm_duration_ms": 9000,
        "llm_ttfb_ms": 1200,
        "last_message_at": STARTED,
    }
    returned = build_payload([row], window="7d", since=datetime(2026, 9, 24, tzinfo=UTC))

    assert returned["notes"]
    assert _served(ChatCost, returned) == jsonable_encoder(returned)


def test_a_reissued_ticket_keeps_the_durable_turn_records():
    status = TurnStatusResponse(
        state="running",
        last_assistant_message_id="msg_1",
        turns=[
            TurnRecordResponse(
                turn_id="t1", seq=1, state="running", exec_state="delivered", evidence="none", stop="requested"
            )
        ],
        durable=True,
    )
    returned = {
        "id": "chat_full",
        "ws_ticket": "tkt",
        "ws_url": "/api/chat/sessions/chat_full/join?ticket=tkt",
        "turn_in_flight": True,
        "turn_status": status.model_dump(exclude_unset=True),
    }

    assert _served(ReissuedTicket, returned) == jsonable_encoder(returned)


def test_the_journey_and_suggestions_shapes_survive_their_models():
    suggestion = {
        "id": "explore",
        "label": "Explore",
        "icon": "compass",
        "description": "Look around",
        "action": {"kind": "prompt", "text": "What can I ask?"},
        "sources": [{"kind": "data_package", "id": "crm"}],
    }

    assert _served(JourneyState, dict(JOURNEY_DEFAULT)) == JOURNEY_DEFAULT
    assert _served(ChatSuggestions, {"items": [suggestion]}) == {"items": [suggestion]}
