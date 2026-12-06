from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only

_CHAT = (
    "insert into chat_sessions (id, user_email, surface, title, started_at, last_message_at, message_count, "
    "archived, ephemeral, private_since) values (:id, 'analyst@test.com', 'web', 't', :start, :end, 1, false, false, "
    ":private)"
)
_MESSAGE = (
    "insert into chat_messages (id, session_id, role, content, created_at) "
    "values (:id || '_m', :id, 'user', 'revenue is net of refunds', :end)"
)
_FACETS = (
    "insert into session_facets (source, thread_id, conversation_start, conversation_end, extracted_at, model, "
    "prompt_version, contains_code, tool_error_count, assistant_responded_after_last_tool, "
    "final_assistant_message_complete, is_very_short_conversation, is_very_long_conversation, abandonment_risk_score, "
    "conversation_completed, user_acknowledgment, follow_up_question, task_completed, task_succeeded, "
    "is_technical_failure, is_probe) values ('chat', :id, :start, :end, :extracted, 'm', 7, false, 0, true, true, "
    "false, false, 0, true, true, false, true, true, false, false)"
)


def test_a_settled_chat_is_exported_neutral_and_lands_as_a_gated_copy(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from src.db_pg import get_engine
    from src.instance_mirror import export
    from src.instance_mirror.entities import CHAT_SESSIONS
    from src.instance_mirror.sync import LocalDirectory
    from src.instance_mirror.wire import Resolver
    from src.repositories import chat_session_repo, instance_mirror_repo, users_repo

    end = datetime.now(UTC) - timedelta(hours=1)
    with get_engine().begin() as conn:
        for chat_id, private, at in (
            ("chat_open", None, end),
            ("chat_private", end, end),
            ("chat_old", None, end - timedelta(days=30)),
        ):
            params = {"id": chat_id, "start": at - timedelta(minutes=5), "end": at, "private": private}
            conn.execute(sa.text(_CHAT), params)
            conn.execute(sa.text(_MESSAGE), params)
            conn.execute(sa.text(_FACETS), {**params, "extracted": at + timedelta(minutes=30)})

    since = (end - timedelta(days=7)).isoformat()
    assert [row["id"] for row in export.rows_page("chat_sessions", None, None, 50)["rows"]] == ["chat_old", "chat_open"]
    assert export.eligible_page("chat_sessions", None, 100, since)["ids"] == ["chat_open"]
    old = export.child_page("chat_sessions", "chat_messages", ["chat_old"], None, 100, since)["rows"]
    assert old == []
    page = export.rows_page("chat_sessions", None, None, 50, since=since)
    assert [row["id"] for row in page["rows"]] == ["chat_open"]
    assert page["rows"][0]["user_email"] == {"u": "analyst@test.com"}
    assert page["refs"]["people"]["analyst@test.com"]["source_id"] == "analyst1"
    messages = export.child_page("chat_sessions", "chat_messages", ["chat_open", "chat_private"], None, 100)["rows"]
    assert [row["session_id"] for row in messages] == ["chat_open"]

    repo = instance_mirror_repo()
    resolver = Resolver(repo, LocalDirectory())
    resolver.learn({"people": {"newcomer@example.com": {"source_id": "src-u1", "name": "New", "kind": "human"}}})
    copies, unmapped = resolver.decode(
        [{**page["rows"][0], "id": "chat_copy", "user_email": {"u": "newcomer@example.com"}}],
        CHAT_SESSIONS.refs,
        CHAT_SESSIONS.required,
    )
    copied_messages = [{**messages[0], "id": "chat_copy_m", "session_id": "chat_copy", "_mirror_root": "chat_copy"}]
    report = repo.write_page(CHAT_SESSIONS, copies, {"chat_messages": copied_messages}, "source-instance")

    newcomer = users_repo().get_by_email_ci("newcomer@example.com")
    assert unmapped == 0 and report["written"] == 1 and report["children"]["chat_messages"]["written"] == 1
    assert newcomer is not None and newcomer["active"]
    assert repo.person("src-u1")["user_id"] == newcomer["id"]
    assert copies[0]["user_email"] == "newcomer@example.com"
    walked = [
        row["id"] for row in chat_session_repo().list_completed_between(end - timedelta(days=1), datetime.now(UTC))
    ]
    assert "chat_open" in walked and "chat_copy" not in walked


def test_a_mirrored_rating_history_keeps_its_owner_through_the_account_mapping(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from src.db_pg import get_engine
    from src.instance_mirror import export
    from src.instance_mirror.entities import CHAT_SESSIONS, child
    from src.instance_mirror.sync import LocalDirectory
    from src.instance_mirror.wire import Resolver
    from src.repositories import instance_mirror_repo, users_repo

    end = datetime.now(UTC) - timedelta(hours=1)
    params = {"id": "chat_rated", "start": end - timedelta(minutes=5), "end": end, "private": None}
    with get_engine().begin() as conn:
        conn.execute(sa.text(_CHAT), params)
        conn.execute(sa.text(_MESSAGE), params)
        conn.execute(sa.text(_FACETS), {**params, "extracted": end + timedelta(minutes=30)})
        conn.execute(
            sa.text(
                "insert into session_classification_history (source, thread_id, user_id, rated_at, status, decision) "
                "values ('chat', 'chat_rated', 'analyst1', :end, 'ok', 'normal')"
            ),
            params,
        )

    history = child("chat_sessions", "session_classification_history")
    (row,) = export.child_page("chat_sessions", history.name, ["chat_rated"], None, 100)["rows"]
    assert row["user_id"] == {"u": "analyst@test.com"}

    repo = instance_mirror_repo()
    resolver = Resolver(repo, LocalDirectory())
    resolver.learn({"people": {"newcomer@example.com": {"source_id": "src-u1", "name": "New", "kind": "human"}}})
    page = export.rows_page("chat_sessions", None, None, 50)["rows"]
    copies, _ = resolver.decode(
        [{**page[0], "id": "chat_copy", "user_email": {"u": "newcomer@example.com"}}],
        CHAT_SESSIONS.refs,
        CHAT_SESSIONS.required,
    )
    sent = [
        {**row, "thread_id": "chat_copy", "_mirror_root": "chat_copy", "user_id": {"u": "newcomer@example.com"}},
        {key: value for key, value in row.items() if key != "user_id"}
        | {"thread_id": "chat_copy", "_mirror_root": "chat_copy"},
    ]
    decoded, unmapped = resolver.decode(sent, history.refs, history.required)
    report = repo.write_page(CHAT_SESSIONS, copies, {history.name: decoded}, "source-instance")

    newcomer = users_repo().get_by_email_ci("newcomer@example.com")
    assert unmapped == 0 and report["children"][history.name]["written"] == 2
    with get_engine().connect() as conn:
        owners = conn.execute(
            sa.text("select user_id from session_classification_history where thread_id = 'chat_copy' order by id")
        ).scalars()
        assert list(owners) == [newcomer["id"], None]
