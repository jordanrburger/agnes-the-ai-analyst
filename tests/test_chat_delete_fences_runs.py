from __future__ import annotations

from tests.test_web_chats_page import _enable_chat, _seed, admin_cookie, web_client  # noqa: F401


class _Runs:
    def __init__(self, events: list[str], fail: bool = False) -> None:
        self.events = events
        self.fail = fail

    def fence_sessions(self, session_ids, *, user_id=None, canceller=None):
        if self.fail:
            raise RuntimeError("database unavailable")
        self.events.append(f"fence:{session_ids[0]}")
        return 1


def _patch(monkeypatch, events, *, fail=False):
    import app.api.chat as chat_api

    async def _kill(request, chat_id, *, reason, confirm=False):
        events.append(f"kill:{chat_id}")
        return True, ""

    monkeypatch.setattr(chat_api, "_kill_quietly", _kill)
    monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: _Runs(events, fail))


def test_permanent_delete_stops_the_runs_before_the_teardown(web_client, admin_cookie, monkeypatch):  # noqa: F811
    _enable_chat(web_client, monkeypatch)
    sid = _seed(web_client, title="Paying run")
    events: list[str] = []
    _patch(monkeypatch, events)
    r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
    assert r.status_code == 204, r.text
    assert events == [f"fence:{sid}", f"kill:{sid}"]


def test_permanent_delete_that_cannot_stop_the_runs_touches_nothing(web_client, admin_cookie, monkeypatch):  # noqa: F811
    _enable_chat(web_client, monkeypatch)
    sid = _seed(web_client, title="Paying run")
    events: list[str] = []
    _patch(monkeypatch, events, fail=True)
    r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
    assert r.status_code == 503, r.text
    assert r.json()["detail"]["code"] == "run_fence_unavailable"
    assert events == []
    assert web_client.app.state.chat_repo.get_session(sid) is not None
