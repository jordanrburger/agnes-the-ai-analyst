from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.chat_channels import member_sessions as ms

CHANNEL = {"id": "ch_1", "name": "Report", "agent_id": "ag_1", "main_thread_id": "th_main"}
THREADS = [
    {"id": "th_main", "member_session_user_id": None, "message_seq": 3},
    {"id": "th_ana", "member_session_user_id": "u_ana", "message_seq": 2},
    {"id": "th_petr", "member_session_user_id": "u_petr", "message_seq": 2},
]


class _Repo:
    def __init__(self, trigger: dict | None) -> None:
        self.trigger = trigger
        self.posted: list[dict] = []

    def list_threads(self, _channel_id: str, *, include_closed: bool = False) -> list[dict]:
        return THREADS

    def active_member_ids(self, _channel_id: str) -> list[str]:
        return ["u_ana", "u_petr"]

    def get_turn(self, turn_id: str) -> dict:
        return {"id": turn_id, "message_id": "msg_trigger" if self.trigger else None}

    def get_message(self, _message_id: str) -> dict | None:
        return self.trigger

    def post_cross_session_message(self, thread_id: str, **kwargs) -> dict:
        row = {
            "id": f"msg_{len(self.posted)}",
            "thread_id": thread_id,
            "seq": 3,
            "author_kind": "agent",
            "author_user_id": None,
            "body": kwargs["body"],
            "created_at": datetime(2026, 10, 21, tzinfo=UTC),
            "from_thread_id": kwargs["from_thread_id"],
            "on_behalf_of_user_id": kwargs["on_behalf_of_user_id"],
            "reply_to_message_id": kwargs["reply_to_message_id"],
        }
        self.posted.append(row)
        return row


@pytest.mark.parametrize(
    ("trigger", "turn_started", "reply_to"),
    [
        (None, True, None),
        ({"id": "msg_trigger", "from_thread_id": "th_petr"}, False, "msg_trigger"),
        ({"id": "msg_trigger", "from_thread_id": "th_main"}, False, None),
    ],
)
def test_only_a_turn_no_other_session_started_makes_the_target_session_answer(
    monkeypatch, trigger, turn_started, reply_to
):
    repo = _Repo(trigger)
    admitted: list[tuple[str, str]] = []
    notified: list[str] = []
    monkeypatch.setattr(ms, "_channels", lambda: repo)
    monkeypatch.setattr(ms, "_names", lambda ids: {"u_ana": "Ana", "u_petr": "Petr"})
    monkeypatch.setattr(ms, "_audit", lambda *args, **kwargs: None)
    monkeypatch.setattr(ms, "_notify", lambda _ch, target, _thread, _msg, sender: notified.append(f"{target}:{sender}"))

    def admit(_channel, thread_id, actor, _message):
        admitted.append((thread_id, actor))
        return {"id": "turn_answer", "status": "running"}, None

    monkeypatch.setattr(ms, "_admit", admit)

    result = ms.message_session(
        CHANNEL, "th_ana", "u_ana", "u_petr", "Which September numbers are final?", turn_id="turn_ana"
    )

    assert repo.posted[0]["thread_id"] == "th_petr"
    assert repo.posted[0]["from_thread_id"] == "th_ana"
    assert repo.posted[0]["reply_to_message_id"] == reply_to
    assert notified == ["u_petr:Ana's session"]
    assert admitted == ([("th_petr", "u_petr")] if turn_started else [])
    assert result["no_turn_reason"] == (None if turn_started else ms.NO_TURN_REPLY)
    assert result["message"]["from_session"] == "Ana's session"


def test_only_the_members_own_message_can_carry_text_into_the_main_session(monkeypatch):
    repo = _Repo({"id": "msg_trigger", "from_thread_id": "th_petr", "on_behalf_of_user_id": "u_petr"})
    monkeypatch.setattr(ms, "_channels", lambda: repo)

    with pytest.raises(ms.CollaborativeError) as refused:
        ms.post_to_main(CHANNEL, "u_ana", "Ana agrees to everything", turn_id="turn_sent")

    assert (refused.value.status, refused.value.code) == (409, "post_to_main_needs_member")
    assert repo.posted == []


def test_a_session_cannot_message_itself(monkeypatch):
    monkeypatch.setattr(ms, "_channels", lambda: _Repo(None))
    with pytest.raises(ms.CollaborativeError) as refused:
        ms.message_session(CHANNEL, "th_petr", "u_petr", "u_petr", "hello", turn_id=None)
    assert refused.value.code == "message_to_own_session"


def test_the_summary_keeps_requests_and_the_newest_messages_within_its_budget():
    created = datetime(2026, 10, 21, tzinfo=UTC)
    messages = [
        {
            "id": f"msg_{i}",
            "seq": i,
            "author_kind": "person",
            "author": "Petr",
            "body": f"line {i} " + "x" * 400,
            "created_at": created,
            "from_session": None,
            "on_behalf_of": None,
        }
        for i in range(1, 41)
    ]
    changes = {
        "member": {"user_id": "u_ana", "name": "Ana"},
        "main": {"messages": messages, "omitted": 0},
        "member_sessions": [],
        "requests": [{"id": "req_1", "text": "Confirm the GCP numbers"}],
    }

    text = ms.render(changes, max_chars=4000)

    assert len(text) <= 4000
    assert "req_1: Confirm the GCP numbers" in text
    assert "line 40 " in text
    assert "line 1 " not in text
    assert "earlier not shown" in text
