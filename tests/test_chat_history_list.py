from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.chat.history_list import answered, curate_history, read_heads
from app.chat.types import ChatSession, ConversationHead, Surface

T0 = datetime(2026, 10, 21, 20, 0, tzinfo=UTC)


def _session(sid: str, *, minutes: int = 0, title: str | None = None, **over) -> ChatSession:
    return ChatSession(
        id=sid,
        user_email=over.pop("user_email", "dana@example.com"),
        surface=over.pop("surface", Surface.WEB),
        slack_channel_id=None,
        slack_thread_ts=None,
        title=title,
        started_at=T0 + timedelta(minutes=minutes),
        last_message_at=T0 + timedelta(minutes=minutes),
        message_count=1,
        archived=over.pop("archived", False),
        **over,
    )


def _head(question: str, questions: int = 1, last: str = "user") -> ConversationHead:
    return ConversationHead(first_question=question, questions=questions, last_speaker=last)


def test_hides_conversations_nobody_asked_anything_in_unless_pinned():
    empty = _session("empty")
    pinned = _session("pinned", pinned_at=T0)
    asked = _session("asked", title="Which region sells more")

    out = curate_history([empty, pinned, asked], {"asked": _head("Which region sells more?")})

    assert [s.id for s in out] == ["pinned", "asked"]


def test_a_list_can_keep_unasked_conversations_and_still_collapse_repeats():
    empty = _session("empty")
    older = _session("older", minutes=0)
    newer = _session("newer", minutes=10)
    heads = {"older": _head("Summarize a document"), "newer": _head("Summarize a document")}

    out = curate_history([newer, empty, older], heads, keep_unasked=True)

    assert [s.id for s in out] == ["newer", "empty"]


def test_repeated_one_question_chats_collapse_to_the_newest():
    older = _session("older", minutes=0, title="Summarize a document")
    newer = _session("newer", minutes=10, title="Summarize a document")
    followed_up = _session("followed", minutes=5, title="Summarize a document")
    archived = _session("archived", minutes=20, title="Summarize a document", archived=True)
    heads = {
        "older": _head("Summarize a document"),
        "newer": _head("Summarize a document!"),
        "followed": _head("Summarize a document", questions=2, last="assistant"),
        "archived": _head("Summarize a document"),
    }

    out = curate_history([newer, followed_up, older, archived], heads)

    assert [s.id for s in out] == ["newer", "followed", "archived"]


def test_untitled_chat_is_titled_from_its_first_question():
    untitled = _session("u", title="  ")

    (out,) = curate_history([untitled], {"u": _head("Why did MRR dip in March? Finance says -2.1%")})

    assert out.title == "Why did MRR dip in March"
    assert untitled.title == "  "


def test_unreadable_heads_leave_the_list_alone():
    class Broken:
        def conversation_heads(self, ids):
            raise RuntimeError("down")

    sessions = [_session("a"), _session("b")]

    heads = read_heads(Broken(), sessions)

    assert heads is None
    assert curate_history(sessions, heads) == sessions


def test_answered_means_the_assistant_spoke_last():
    assert answered(_head("q", last="assistant")) is True
    assert answered(_head("q", last="user")) is False
    assert answered(None) is False


def test_same_question_from_the_default_agent_on_the_web_collapses():
    older = _session("older", minutes=0, agent_id="default")
    newer = _session("newer", minutes=10, agent_id="default")
    heads = {"older": _head("Summarize a document"), "newer": _head("Summarize a document")}

    out = curate_history([newer, older], heads, plain_agents={"default"})

    assert [s.id for s in out] == ["newer"]


def test_same_question_on_different_agents_surfaces_or_profiles_stays_separate():
    sessions = [
        _session("web", minutes=0),
        _session("slack", minutes=1, surface=Surface.SLACK_DM),
        _session("scout", minutes=2, agent_id="scout"),
        _session("builder", minutes=3, profile="agent-builder", profile_subject_id="a1"),
        _session("builder2", minutes=4, profile="agent-builder", profile_subject_id="a2"),
        _session("scheduled", minutes=5, surface=Surface.API, agent_id="scout"),
        _session("scheduled2", minutes=6, surface=Surface.API, agent_id="scout"),
        _session("other", minutes=7, user_email="lee@example.com"),
    ]
    heads = {s.id: _head("Summarize a document") for s in sessions}

    out = curate_history(sessions, heads, plain_agents={"default"})

    assert [s.id for s in out] == [s.id for s in sessions]
