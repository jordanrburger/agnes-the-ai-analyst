from types import SimpleNamespace

import pytest

import app.instance_config as instance_config


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_owner_hold_is_not_found_while_scoring_is_off(seeded_app, monkeypatch):
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: None)
    resp = seeded_app["client"].put(
        "/api/upload/restricted-sessions/abc",
        json={"restricted": True},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == {"error": "session_sensitivity_disabled"}


def test_override_is_refused_to_a_non_admin(seeded_app):
    resp = seeded_app["client"].put(
        "/api/admin/session-analysis/sensitivity/analyst/abc/override",
        json={"decision": "normal"},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 403


def test_categories_are_blanked_for_an_admin_who_cannot_read_restricted_sessions(monkeypatch):
    from types import SimpleNamespace

    from app.api import admin_session_sensitivity as route
    from src.session_sensitivity.policy import SensitivityConfig

    row = {
        "source": "analyst",
        "thread_id": "t1",
        "user_id": "u1",
        "decision": "restrict",
        "categories": {"mnpi": {"score": 0.93, "decision": "yes"}},
        "classified_at": None,
        "override_at": None,
        "purged_at": None,
        "override_decision": None,
        "owner_restricted": False,
    }
    repo = SimpleNamespace(
        report=lambda since, limit: {"held": [row], "counts": {}, "overridden": 0, "purged": 0, "unclassified": 0}
    )
    monkeypatch.setattr(route, "session_classification_repo", lambda: repo)
    monkeypatch.setattr(route, "get_session_sensitivity_config", lambda: SensitivityConfig())
    for reaches in (False, True):
        monkeypatch.setattr(route, "actor_reaches_restricted", lambda actor, conn=None, reaches=reaches: reaches)
        held = route.sensitivity_report(days=30, user={"id": "a"}).held[0]
        assert bool(held.categories) is reaches


def _world(seeded_app, tmp_path, monkeypatch, *, row, reaches=False, config=True, store_lines=None, unrated=False):
    import json
    from datetime import UTC, datetime

    from app.auth import session_sensitivity as gate
    from src.session_sensitivity import events as ev
    from src.session_sensitivity.policy import SensitivityConfig

    root = tmp_path / "user_sessions"
    (root / "analyst1").mkdir(parents=True)
    monkeypatch.setenv("SESSION_DATA_DIR", str(root))
    path = root / "analyst1" / "s.jsonl"
    lines = [
        {
            "type": "user" if index % 2 else "assistant",
            "uuid": f"u{index}",
            "sessionId": "t1",
            "timestamp": f"2026-11-18T08:0{index}:00Z",
            "message": {
                "role": "user" if index % 2 else "assistant",
                "content": [{"type": "text", "text": f"line {index} word{index}"}],
            },
        }
        for index in range(1, 6)
    ]
    if unrated:
        lines[1]["message"]["content"] += [
            {"type": "image", "source": {"type": "base64", "data": "SECRETIMG"}},
            {"type": "text", "text": "<system-reminder>REMINDER</system-reminder>"},
        ]
        meta = {"type": "user", "isMeta": True, "uuid": "m1", "sessionId": "t1", "timestamp": "2026-11-18T08:01:30Z"}
        lines.insert(1, {**meta, "message": {"role": "user", "content": "Caveat METATEXT"}})
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    if store_lines is None:
        events = ev._file_events([path])
    else:
        events = [event for _, event in ev.served_events(lines[:store_lines], store_backed=True)]
    if row is not None:
        row = {
            "source": "analyst",
            "thread_id": "t1",
            "user_id": "analyst1",
            "status": "ok",
            "error_mark": False,
            "rated_at": datetime(2026, 11, 18, 9, tzinfo=UTC),
            "override_decision": None,
            "owner_restricted": False,
            **row,
        }
        row["checked"] = [[event.key, event.sha256] for event in events[: row.pop("checked_count", 0)]]

    class Repo:
        def get(self, source, thread_id):
            return row

        def rows_for_threads(self, source, thread_ids):
            return {"t1": row} if row is not None and "t1" in thread_ids else {}

    monkeypatch.setattr(gate, "session_classification_repo", lambda: Repo())
    monkeypatch.setattr(gate, "session_events", lambda thread_id, owner: (events, []))
    monkeypatch.setattr(gate, "has_store_session", lambda thread_id, owner: store_lines is not None)
    monkeypatch.setattr(gate, "actor_reaches_restricted", lambda actor, conn=None: reaches)
    monkeypatch.setattr(
        instance_config, "get_session_sensitivity_config", lambda: SensitivityConfig() if config else None
    )
    return path


def _transcript_world(seeded_app, tmp_path, monkeypatch, **kwargs):
    _world(seeded_app, tmp_path, monkeypatch, **kwargs)
    return seeded_app["client"].get(
        "/api/admin/sessions/analyst1/s.jsonl/transcript", headers=_auth(seeded_app["admin_token"])
    )


def test_unrated_session_is_hidden_even_from_a_super_admin(seeded_app, tmp_path, monkeypatch):
    resp = _transcript_world(
        seeded_app, tmp_path, monkeypatch, row={"decision": "pending", "rated_at": None}, reaches=True
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "transcript_pending"


def test_normal_session_shows_only_the_checked_part(seeded_app, tmp_path, monkeypatch):
    resp = _transcript_world(seeded_app, tmp_path, monkeypatch, row={"decision": "normal", "checked_count": 3})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [event["text"] for event in body["events"]] == ["line 1 word1", "line 2 word2", "line 3 word3"]
    assert body["content_hidden_after"] == "f:u3:0"


def test_switch_off_changes_nothing(seeded_app, tmp_path, monkeypatch):
    resp = _transcript_world(
        seeded_app, tmp_path, monkeypatch, row={"decision": "restrict", "checked_count": 1}, config=False
    )
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["events"]) == 5
    assert "content_hidden_after" not in resp.json()


def test_a_turn_the_checked_store_does_not_hold_is_not_served(seeded_app, tmp_path, monkeypatch):
    resp = _transcript_world(
        seeded_app, tmp_path, monkeypatch, row={"decision": "normal", "checked_count": 4}, store_lines=4
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [event["text"] for event in body["events"]] == [f"line {n} word{n}" for n in range(1, 5)]
    assert body["content_hidden_after"]


def test_search_reads_a_partly_checked_session_only_in_its_checked_part(seeded_app, tmp_path, monkeypatch):
    from src.db import get_system_db
    from tests.test_admin_sessions_cost_and_source import _seed_session

    path = _world(seeded_app, tmp_path, monkeypatch, row={"decision": "normal", "checked_count": 3})
    _seed_session(get_system_db(), "analyst1/s.jsonl", session_id="t1")

    found = (
        seeded_app["client"]
        .get(
            "/api/admin/sessions/search",
            headers=_auth(seeded_app["admin_token"]),
            params={"q": "word2", "since_minutes": 60},
        )
        .json()
    )
    assert [row["match"] for row in found["rows"]] == ["transcript"]
    assert found["search"]["scanned_bytes"] > path.stat().st_size
    assert _search(seeded_app, "word5") == []


def _search(seeded_app, q):
    resp = seeded_app["client"].get(
        "/api/admin/sessions/search",
        headers=_auth(seeded_app["admin_token"]),
        params={"q": q, "since_minutes": 60},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["rows"]


def test_search_never_reads_a_turn_the_checked_store_does_not_hold(seeded_app, tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from src.db import get_system_db
    from tests.test_admin_sessions_cost_and_source import _seed_session

    seen = datetime(2099, 1, 1, tzinfo=UTC)
    _world(
        seeded_app,
        tmp_path,
        monkeypatch,
        row={"decision": "normal", "checked_count": 4, "content_seen_at": seen},
        store_lines=4,
    )
    _seed_session(get_system_db(), "analyst1/s.jsonl", session_id="t1")
    assert [row["match"] for row in _search(seeded_app, "word4")] == ["transcript"]
    assert _search(seeded_app, "word5") == []


def test_never_rated_parts_are_placeholders_for_a_plain_admin(seeded_app, tmp_path, monkeypatch):
    from src.session_sensitivity.projection import PLACEHOLDER

    _world(seeded_app, tmp_path, monkeypatch, row={"decision": "normal", "checked_count": 5}, unrated=True)
    headers = _auth(seeded_app["admin_token"])
    base = "/api/admin/sessions/analyst1/s.jsonl"
    transcript = seeded_app["client"].get(f"{base}/transcript", headers=headers)
    assert transcript.status_code == 200, transcript.text
    texts = [event.get("text") for event in transcript.json()["events"]]
    assert PLACEHOLDER in texts
    download = seeded_app["client"].get(f"{base}/download", headers=headers)
    assert download.status_code == 200
    for body in (transcript.text, download.text):
        for unrated in ("SECRETIMG", "REMINDER", "METATEXT"):
            assert unrated not in body
    assert PLACEHOLDER in download.text
    assert '"isMeta": true' in download.text


def test_a_super_admin_reads_a_held_or_error_marked_session_whole(seeded_app, tmp_path, monkeypatch):
    for row in (
        {"decision": "restrict", "checked_count": 3},
        {"decision": "pending", "rated_at": None, "status": "error", "error_mark": True},
    ):
        path = _world(seeded_app, tmp_path / row["decision"], monkeypatch, row=row, reaches=True, unrated=True)
        headers = _auth(seeded_app["admin_token"])
        base = "/api/admin/sessions/analyst1/s.jsonl"
        transcript = seeded_app["client"].get(f"{base}/transcript", headers=headers)
        assert transcript.status_code == 200, transcript.text
        assert "word5" in transcript.text
        assert "content_hidden_after" not in transcript.json()
        assert seeded_app["client"].get(f"{base}/download", headers=headers).content == path.read_bytes()


def test_the_owner_downloads_the_raw_file(seeded_app, tmp_path, monkeypatch):
    path = _world(
        seeded_app,
        tmp_path,
        monkeypatch,
        row={"decision": "normal", "checked_count": 2, "user_id": "admin1"},
        unrated=True,
    )
    resp = seeded_app["client"].get(
        "/api/admin/sessions/analyst1/s.jsonl/download", headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 200
    assert resp.content == path.read_bytes()


def _sensitivity_on(monkeypatch, *, reaches):
    from app.api import admin_session_sensitivity as route
    from src.session_sensitivity.policy import SensitivityConfig

    monkeypatch.setattr(route, "get_session_sensitivity_config", lambda: SensitivityConfig())
    monkeypatch.setattr(route, "actor_reaches_restricted", lambda actor, conn=None: reaches)
    return route


def test_ordinary_admin_gets_403_on_all_ratings(seeded_app, monkeypatch):
    _sensitivity_on(monkeypatch, reaches=False)
    for token in ("admin_token", "analyst_token"):
        resp = seeded_app["client"].get(
            "/api/admin/session-analysis/sensitivity/ratings", headers=_auth(seeded_app[token])
        )
        assert resp.status_code == 403, resp.text


def test_a_plain_admin_in_super_admin_mode_gets_403_on_the_rating_history(seeded_app, monkeypatch, super_admin_on):
    from app.api import admin_session_sensitivity as route
    from src.session_sensitivity.policy import SensitivityConfig

    monkeypatch.setattr(route, "get_session_sensitivity_config", lambda: SensitivityConfig())
    super_admin_on(["root@test.com"])
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/sensitivity/history", headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 403, resp.text
    assert "super_admin_required" in resp.text


def test_the_rating_history_checks_its_inputs(seeded_app, monkeypatch):
    _sensitivity_on(monkeypatch, reaches=True)
    base = "/api/admin/session-analysis/sensitivity/history"
    for query in ("?thread_id=t1", "?limit=201", "?source=other"):
        resp = seeded_app["client"].get(base + query, headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 422, (query, resp.text)
    resp = seeded_app["client"].get(base + "?cursor=junk", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "invalid_cursor"


def test_backfill_window_is_validated(seeded_app, monkeypatch):
    _sensitivity_on(monkeypatch, reaches=True)
    for body in (
        {"from": "2026-01-01T00:00:00Z"},
        {"from": "2026-02-01T00:00:00Z", "to": "2026-01-01T00:00:00Z"},
        {"from": "2026-01-01T00:00:00Z", "to": "2026-01-01T00:00:00Z"},
        {"from": "2025-01-01T00:00:00Z", "to": "2026-01-03T00:00:00Z"},
    ):
        for path in ("backfill", "backfill/estimate"):
            resp = seeded_app["client"].post(
                f"/api/admin/session-analysis/sensitivity/{path}",
                json=body,
                headers=_auth(seeded_app["admin_token"]),
            )
            assert resp.status_code == 422, (path, body, resp.text)


def test_backfill_run_enqueues_a_job(seeded_app, monkeypatch):
    from types import SimpleNamespace

    route = _sensitivity_on(monkeypatch, reaches=True)
    enqueued = []

    def enqueue(kind, payload, *, idempotency_key=None, **_):
        enqueued.append((kind, payload, idempotency_key))
        return {"id": f"job-{len(enqueued)}", "deduped": False}

    monkeypatch.setattr(route, "session_classification_repo", lambda: SimpleNamespace())
    monkeypatch.setattr(route, "jobs_repo", lambda: SimpleNamespace(enqueue=enqueue))
    windows = [
        {"from": "2026-01-01T00:00:00Z", "to": "2026-02-01T00:00:00Z"},
        {"from": "2026-02-01T00:00:00Z", "to": "2026-03-01T00:00:00Z"},
    ]
    for window in windows:
        resp = seeded_app["client"].post(
            "/api/admin/session-analysis/sensitivity/backfill", json=window, headers=_auth(seeded_app["admin_token"])
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "enqueued"
    assert [kind for kind, _, _ in enqueued] == ["session-sensitivity-rate"] * 2
    assert enqueued[0][1] == {"from": "2026-01-01T00:00:00+00:00", "to": "2026-02-01T00:00:00+00:00"}
    assert enqueued[0][2] != enqueued[1][2]


def test_a_plain_admin_in_super_admin_mode_gets_403_on_all_ratings(seeded_app, monkeypatch, super_admin_on):
    from app.api import admin_session_sensitivity as route
    from src.session_sensitivity.policy import SensitivityConfig

    monkeypatch.setattr(route, "get_session_sensitivity_config", lambda: SensitivityConfig())
    super_admin_on(["root@test.com"])
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/sensitivity/ratings", headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 403, resp.text


def test_ratings_are_withheld_while_viewing_as(seeded_app, monkeypatch):
    from types import SimpleNamespace

    from app.api import me_session_ratings, me_stats
    from app.auth import session_sensitivity as gate
    from app.auth import view_as
    from src.session_sensitivity.policy import SensitivityConfig

    monkeypatch.setattr(me_session_ratings, "get_session_sensitivity_config", lambda: SensitivityConfig())
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: SensitivityConfig())
    ticket = view_as.ViewAsTicket(
        viewer_user_id="admin1",
        viewer_email="admin@test.com",
        target_user_id="analyst1",
        target_email="analyst@test.com",
    )
    monkeypatch.setattr(view_as, "active_ticket", lambda: ticket)
    resp = seeded_app["client"].get("/api/me/sessions/ratings", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "view_as_not_allowed"
    resp = seeded_app["client"].get("/api/me/sessions/ratings/history", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "view_as_not_allowed"

    stored = {
        "t1": {
            "user_id": "analyst1",
            "rated_at": "2026-11-18T09:00:00",
            "source": "analyst",
            "thread_id": "t1",
            "categories": {"mnpi": {"score": 81.5, "decision": "yes"}},
        }
    }
    repo = SimpleNamespace(
        effective_decisions=lambda source, ids: {},
        rows_for_threads=lambda source, ids: stored,
        analysed_by_owner=lambda source, ids, user_id: set(),
    )
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    monkeypatch.setattr(gate, "held_back_threads", lambda source, ids: {})
    for show_scores in (True, False):
        rows = [{"session_id": "t1"}]
        me_stats._attach_sensitivity(rows, "analyst1", show_scores=show_scores)
        assert bool(rows[0].get("scores")) is show_scores


def test_super_admin_overrides_a_chat_rating_and_unknown_sources_are_refused(monkeypatch):
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException

    from app.api import admin_session_sensitivity as route
    from src import session_purge
    from src.session_sensitivity.policy import SensitivityConfig

    calls, withdrawn = [], []
    repo = SimpleNamespace(
        set_override=lambda source, thread_id, decision, by, erase_after=None, hold=None: (
            calls.append((source, thread_id, decision)) or True
        )
    )
    monkeypatch.setattr(route, "session_classification_repo", lambda: repo)
    monkeypatch.setattr(route, "get_session_sensitivity_config", lambda: SensitivityConfig())
    monkeypatch.setattr(route, "actor_reaches_restricted", lambda actor, conn=None: True)
    monkeypatch.setattr(
        session_purge, "withdraw_held_signals", lambda ids, source="analyst": withdrawn.extend((source, i) for i in ids)
    )
    body = route.OverrideBody(decision="normal")
    result = route.set_override("chat", "c1", body, user={"id": "a"})
    assert (result.source, result.override_decision, calls) == ("chat", "normal", [("chat", "c1", "normal")])
    route.set_override("chat", "c1", route.OverrideBody(decision="restrict"), user={"id": "a"})
    assert withdrawn == [("chat", "c1")]
    with pytest.raises(HTTPException) as refused:
        route.set_override("telegram", "t1", body, user={"id": "a"})
    assert refused.value.status_code == 400


def _chat_world(seeded_app, tmp_path, monkeypatch, *, reader):
    import json
    from datetime import UTC, datetime

    from app.auth import session_sensitivity as gate
    from app.chat.session_export import messages_to_turns
    from app.chat.types import ChatMessage
    from src.session_sensitivity.events import chat_message_events
    from src.session_sensitivity.policy import SensitivityConfig

    at = datetime(2026, 11, 18, 8, tzinfo=UTC)
    tool = {"type": "tool", "tool": "query", "args": {"sql": "word3"}, "state": "output-available", "result": "rows"}
    messages = [
        ChatMessage("m1", "c1", "user", "question word1", None, None, None, None, at),
        ChatMessage(
            "m2",
            "c1",
            "assistant",
            "answer word2",
            None,
            10,
            5,
            "m",
            at,
            parts=[{"type": "text", "text": "answer word2"}, tool],
        ),
        ChatMessage("m3", "c1", "user", "later word4", None, None, None, None, at),
    ]
    root = tmp_path / "user_sessions"
    (root / "analyst1").mkdir(parents=True)
    monkeypatch.setenv("SESSION_DATA_DIR", str(root))
    path = root / "analyst1" / "chat-c1.jsonl"
    path.write_text("".join(json.dumps(t) + "\n" for t in messages_to_turns("c1", messages)), encoding="utf-8")
    events = chat_message_events(messages)
    row = {
        "source": "chat",
        "thread_id": "c1",
        "user_id": "analyst1",
        "status": "ok",
        "error_mark": False,
        "rated_at": datetime(2026, 11, 18, 9, tzinfo=UTC),
        "decision": "normal",
        "override_decision": None,
        "owner_restricted": False,
        "checked": [[event.key, event.sha256] for event in events[:4]],
    }

    class Repo:
        def get(self, source, thread_id):
            return row if (source, thread_id) == ("chat", "c1") else None

        def rows_for_threads(self, source, thread_ids):
            return {"c1": row} if source == "chat" and "c1" in thread_ids else {}

        def chat_readers(self, chat_ids, user_id, email):
            return {"c1": "participant"} if user_id == reader else {}

    monkeypatch.setattr(gate, "session_classification_repo", lambda: Repo())
    monkeypatch.setattr(gate, "chat_messages", lambda chat_id: list(messages))
    monkeypatch.setattr(gate, "actor_reaches_restricted", lambda actor, conn=None: False)
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: SensitivityConfig())
    return seeded_app["client"].get(
        "/api/admin/sessions/analyst1/chat-c1.jsonl/transcript", headers=_auth(seeded_app["admin_token"])
    )


def test_a_plain_admin_reads_only_the_rated_text_of_someone_elses_chat(seeded_app, tmp_path, monkeypatch):
    resp = _chat_world(seeded_app, tmp_path, monkeypatch, reader="analyst1")
    assert resp.status_code == 200, resp.text
    assert "word1" in resp.text and "word2" in resp.text and "word3" in resp.text
    assert "word4" not in resp.text
    assert resp.json()["content_hidden_after"] == "c:m2:1:result"


def test_a_chat_participant_reads_the_whole_chat(seeded_app, tmp_path, monkeypatch):
    resp = _chat_world(seeded_app, tmp_path, monkeypatch, reader="admin1")
    assert resp.status_code == 200, resp.text
    assert "word4" in resp.text
    assert "content_hidden_after" not in resp.json()


def test_the_admin_tail_of_someone_elses_chat_is_refused_while_the_switch_is_on(seeded_app, monkeypatch):
    from types import SimpleNamespace

    import pytest
    from starlette.websockets import WebSocketDisconnect

    from app.api import admin_chat
    from app.auth import session_sensitivity as gate
    from src.session_sensitivity.policy import SensitivityConfig

    client = seeded_app["client"]
    session = SimpleNamespace(knowledge_repository_touched_at=None, user_email="analyst@test.com")
    monkeypatch.setattr(gate, "session_classification_repo", lambda: SimpleNamespace(chat_readers=lambda *a: {}))
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: SensitivityConfig())
    client.app.state.chat_repo = SimpleNamespace(get_session=lambda chat_id: session)
    try:
        resp = client.post("/admin/chat/c1/tail-ticket", headers=_auth(seeded_app["admin_token"]))
        ticket = admin_chat._issue_admin_ticket("admin1")
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(f"/admin/chat/c1/tail?ticket={ticket}") as ws:
                ws.receive_json()
    finally:
        del client.app.state.chat_repo
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "transcript_pending"
    assert (closed.value.code, closed.value.reason) == (4403, "transcript_pending")


def test_search_gives_no_snippet_of_a_session_without_an_id(seeded_app, tmp_path, monkeypatch):
    from src.db import get_system_db
    from tests.test_admin_sessions_cost_and_source import _seed_session

    _world(seeded_app, tmp_path, monkeypatch, row={"decision": "normal", "checked_count": 5})
    conn = get_system_db()
    _seed_session(conn, "analyst1/s.jsonl", session_id="t1")
    conn.execute("UPDATE usage_session_summary SET session_id = '' WHERE session_file = 'analyst1/s.jsonl'")
    assert _search(seeded_app, "word2") == []


def test_a_participant_restricts_a_chat_and_a_stranger_cannot(seeded_app, monkeypatch):
    from types import SimpleNamespace

    from app.auth import session_sensitivity as gate
    from src.session_sensitivity.policy import SensitivityConfig

    restricted, withdrawn = [], []
    repo = SimpleNamespace(restrict_chat=lambda chat_id: restricted.append((chat_id, True)) or True)
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: SensitivityConfig())
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    monkeypatch.setattr(
        "src.session_purge.withdraw_held_signals", lambda ids, source="analyst": withdrawn.append(source)
    )
    for joined, status in ((True, 200), (False, 404)):
        monkeypatch.setattr(gate, "chat_participant", lambda actor, chat_id, joined=joined: joined)
        resp = seeded_app["client"].put(
            "/api/upload/restricted-sessions/c1",
            json={"restricted": True, "source": "chat"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == status, resp.text
    release = seeded_app["client"].put(
        "/api/upload/restricted-sessions/c1",
        json={"restricted": False, "source": "chat"},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert (release.status_code, release.json()["detail"]["error"]) == (409, "chat_restriction_is_add_only")
    assert (restricted, withdrawn) == ([("c1", True)], ["chat"])


def test_view_as_downloads_of_an_own_session_follow_the_sensitivity_rules(seeded_app, tmp_path, monkeypatch):
    from app.auth import view_as

    _world(seeded_app, tmp_path, monkeypatch, row={"decision": "restrict", "checked_count": 5})
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    headers = _auth(seeded_app["analyst_token"])
    assert seeded_app["client"].get("/profile/sessions/s.jsonl", headers=headers).status_code == 200
    ticket = view_as.ViewAsTicket(
        viewer_user_id="admin1",
        viewer_email="admin@test.com",
        target_user_id="analyst1",
        target_email="analyst@test.com",
    )
    monkeypatch.setattr(view_as, "active_ticket", lambda: ticket)
    assert seeded_app["client"].get("/profile/sessions/s.jsonl", headers=headers).status_code == 404


def test_the_agent_api_reads_a_held_chat_through_the_helper(monkeypatch):
    from datetime import UTC, datetime

    from app.api import agent_sessions
    from app.auth import session_sensitivity as gate
    from app.chat.types import ChatMessage
    from src.session_sensitivity.events import chat_message_events
    from src.session_sensitivity.policy import SensitivityConfig

    at = datetime(2026, 11, 18, 8, tzinfo=UTC)
    messages = [
        ChatMessage("m1", "c1", "user", "question", None, None, None, None, at),
        ChatMessage("m2", "c1", "assistant", "answer", None, None, None, None, at),
    ]
    checked = [[event.key, event.sha256] for event in chat_message_events(messages)[:1]]
    row = {"user_id": "u", "rated_at": at, "decision": "normal", "override_decision": None, "checked": checked}
    repo = SimpleNamespace(
        get=lambda source, thread_id: row,
        chat_readers=lambda ids, user_id, email: {"c1": "participant"} if user_id == "builder" else {},
    )
    monkeypatch.setattr(gate, "session_classification_repo", lambda: repo)
    monkeypatch.setattr(gate, "chat_messages", lambda chat_id: list(messages))
    monkeypatch.setattr(gate, "actor_reaches_restricted", lambda actor, conn=None: False)
    config = SensitivityConfig(owner_reads_restricted=False)
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: config)
    chat = SimpleNamespace(id="c1", user_email="creator@example.com")
    shown, hidden = agent_sessions._sensitivity_shown({"id": "other"}, chat, messages)
    assert ([m.id for m in shown], hidden) == (["m1"], {"content_hidden_after": checked[0][0]})
    assert agent_sessions._sensitivity_shown({"id": "builder"}, chat, messages) == (messages, {})
    row["decision"] = "restrict"
    assert agent_sessions._sensitivity_shown({"id": "builder"}, chat, messages) == ([], {"content_hidden": True})


def test_the_mcp_tool_refuses_history_filters_without_history():
    import asyncio

    pytest.importorskip("mcp", reason="mcp package not installed")
    import app.api.mcp_http as mcp_mod

    with pytest.raises(ValueError, match="history"):
        asyncio.run(mcp_mod.session_ratings(thread_id="abc", source="chat"))
    with pytest.raises(ValueError, match="history"):
        asyncio.run(mcp_mod.session_ratings(cursor="abc"))
    with pytest.raises(ValueError, match="offset"):
        asyncio.run(mcp_mod.session_ratings(history=True, offset=10))
