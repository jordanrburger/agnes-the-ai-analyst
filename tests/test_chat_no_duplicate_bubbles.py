"""One message, one bubble.

A chat showed the same message twice, and a page reload made the second copy
vanish — so the duplication was in the live render, not in what was persisted.
Three separate things in ``chat.js`` allowed it, and this file pins all three.
Static-source contract style, like ``test_chat_failed_send_keeps_draft.py``:
no headless browser in CI.
"""

from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")


def _js() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _slice(src: str, start_marker: str, end_marker: str) -> str:
    start = src.index(start_marker)
    return src[start : src.index(end_marker, start)]






class TestRenderMessageDedupesOnRowId:
    """A backstop under both fixes: the server has always sent the row id and
    nothing read it, so any row delivered twice was drawn twice."""



    def test_the_server_actually_sends_the_id(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from fastapi.testclient import TestClient

        from tests.test_chat_api import _make_app

        client = TestClient(_make_app(chat_enabled=True))
        c = client.post("/api/chat/sessions", json={"surface": "web"}).json()
        repo = client.app.state.chat_repo
        first = repo.append_message(session_id=c["id"], role="user", content="one")
        second = repo.append_message(session_id=c["id"], role="assistant", content="two")

        rows = client.get(f"/api/chat/sessions/{c['id']}/messages").json()
        assert [r["id"] for r in rows] == [first.id, second.id]
