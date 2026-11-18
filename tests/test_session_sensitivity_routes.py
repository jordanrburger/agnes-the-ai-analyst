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


def _world(
    seeded_app, tmp_path, monkeypatch, *, row, reaches=False, config=True, store_lines=None, changed=None, image=False
):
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
    if image:
        lines[1]["message"]["content"].append({"type": "image", "source": {"type": "base64", "data": "SECRETIMG"}})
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

        def content_changed_at(self, thread_ids):
            return {"t1": changed} if changed is not None else {}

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

    def search(q):
        resp = seeded_app["client"].get(
            "/api/admin/sessions/search",
            headers=_auth(seeded_app["admin_token"]),
            params={"q": q, "since_minutes": 60},
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    found = search("word2")
    assert [row["match"] for row in found["rows"]] == ["transcript"]
    assert found["search"]["scanned_bytes"] >= path.stat().st_size
    assert search("word5")["rows"] == []


def test_search_reads_a_file_appended_after_its_rating_only_in_the_checked_part(seeded_app, tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from src.db import get_system_db
    from tests.test_admin_sessions_cost_and_source import _seed_session

    seen = datetime(2026, 11, 18, 9, tzinfo=UTC)
    _world(
        seeded_app,
        tmp_path,
        monkeypatch,
        row={"decision": "normal", "checked_count": 4, "content_seen_at": seen},
        changed=datetime(2026, 11, 18, 10, tzinfo=UTC),
    )
    _seed_session(get_system_db(), "analyst1/s.jsonl", session_id="t1")

    def rows(q):
        resp = seeded_app["client"].get(
            "/api/admin/sessions/search",
            headers=_auth(seeded_app["admin_token"]),
            params={"q": q, "since_minutes": 60},
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["rows"]

    assert [row["match"] for row in rows("word4")] == ["transcript"]
    assert rows("word5") == []


def test_blocks_that_are_never_rated_reach_only_the_owner(seeded_app, tmp_path, monkeypatch):
    from app.auth import session_sensitivity as gate

    _world(seeded_app, tmp_path, monkeypatch, row={"decision": "normal", "checked_count": 5}, image=True)
    headers = _auth(seeded_app["admin_token"])
    base = "/api/admin/sessions/analyst1/s.jsonl"
    events = seeded_app["client"].get(f"{base}/transcript", headers=headers).json()["events"]
    assert gate.UNRATED_PLACEHOLDER in [event.get("text") for event in events]
    download = seeded_app["client"].get(f"{base}/download", headers=headers)
    assert download.status_code == 200
    assert "SECRETIMG" not in download.text
    assert gate.UNRATED_PLACEHOLDER in download.text
