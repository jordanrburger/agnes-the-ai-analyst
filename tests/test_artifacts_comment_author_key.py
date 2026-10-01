from __future__ import annotations

import json

from app.api.artifacts_reader import _thread_payload
from src.artifacts.secrets import comment_author_key


def _thread(author, reply_authors=()):
    return {
        "id": "pct_1",
        "version_number": 1,
        "created_at": "",
        "author_user_id": author,
        "replies": [{"id": f"pcr_{i}", "author_user_id": a} for i, a in enumerate(reply_authors)],
    }


def test_threads_and_replies_carry_a_key_and_never_the_raw_user_id():
    out = _thread_payload([_thread("usr-alice-1", ["usr-bob-2"])], {}, None, "art-1")[0]
    assert out["author_key"] == comment_author_key("art-1", "usr-alice-1")
    assert out["replies"][0]["author_key"] == comment_author_key("art-1", "usr-bob-2")
    assert out["author_key"] != out["replies"][0]["author_key"]
    dumped = json.dumps(out)
    assert "usr-alice-1" not in dumped
    assert "usr-bob-2" not in dumped
    assert "art-1" not in dumped


def test_the_key_is_stable_for_one_author_across_threads_and_versions():
    first = _thread_payload([_thread("usr-alice-1")], {}, None, "art-1")[0]
    second = _thread_payload([{**_thread("usr-alice-1"), "version_number": 4}], {}, None, "art-1")[0]
    assert first["author_key"] == second["author_key"]


def test_the_key_differs_across_artifacts_for_the_same_user():
    one = _thread_payload([_thread("usr-alice-1")], {}, None, "art-1")[0]["author_key"]
    other = _thread_payload([_thread("usr-alice-1")], {}, None, "art-2")[0]["author_key"]
    assert one != other
    assert len(one) == len(other) == 16


def test_an_authorless_row_has_no_key():
    out = _thread_payload([_thread(None, [None])], {}, None, "art-1")[0]
    assert out["author_key"] is None
    assert out["replies"][0]["author_key"] is None


def test_replies_say_which_ones_are_mine():
    out = _thread_payload([_thread("usr-alice-1", ["usr-bob-2", "usr-alice-1"])], {}, "usr-alice-1", "art-1")[0]
    assert out["mine"] is True
    assert [r["mine"] for r in out["replies"]] == [False, True]


def test_the_live_pointer_moves_when_a_reply_is_added(monkeypatch):
    from types import SimpleNamespace

    import src.repositories as repositories
    from app.api import artifacts_reader

    monkeypatch.setattr(repositories, "artifacts_repo", lambda: SimpleNamespace(list_versions=lambda _id: [{}]))
    ctx = SimpleNamespace(artifact_id="art-1", artifact={"head_version": 1, "updated_at": "", "status": "published"})
    visible = [_thread("usr-alice-1", ["usr-bob-2"])]
    monkeypatch.setattr(artifacts_reader, "_visible_threads", lambda _ctx: visible)
    before = json.loads(artifacts_reader.live(ctx).body)
    visible[0]["replies"].append({"id": "pcr_9", "author_user_id": "usr-carol-3"})
    after = json.loads(artifacts_reader.live(ctx).body)
    assert before["comment_threads"] == after["comment_threads"] == 1
    assert (before["comment_replies"], after["comment_replies"]) == (1, 2)
