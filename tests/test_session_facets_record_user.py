from app.worker.kinds_session_facets import record_from_conversation
from services.session_processors.facets import record_from_turns


def test_chat_record_carries_the_conversation_user():
    record = record_from_conversation(
        {"thread_id": "c1", "user_id": "u-42", "messages_json": [{"role": "user", "content": "hi"}]}
    )
    assert record.user_id == "u-42"
    assert record.transcript == "[t0] user: hi"


def test_analyst_record_carries_the_given_user():
    turns = [
        {
            "type": "user",
            "sessionId": "s1",
            "timestamp": "2026-09-01T10:00:00+00:00",
            "message": {"role": "user", "content": "hello"},
        }
    ]
    record = record_from_turns(turns, thread_id="s1", user_id="alice")
    assert record.user_id == "alice"
    assert record.transcript.startswith("[t0] user: hello")
