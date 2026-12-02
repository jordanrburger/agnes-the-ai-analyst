from __future__ import annotations

import asyncio
import json

import pytest

from app.coordination.memory import MemoryCoordinationBackend
from src.data_apps import code_store
from src.data_apps.git_repos import resolve_ref
from tests.test_data_app_code_store import _commit

CHAT = "chat-1"


@pytest.fixture
def kv(monkeypatch):
    from app.chat import data_app_edit_notes

    backend = MemoryCoordinationBackend()
    monkeypatch.setattr(data_app_edit_notes, "coordination", lambda: backend)
    return backend


@pytest.fixture
def repo(e2e_env):
    from src.data_apps.git_repos import ensure_branch, init_app_repo
    from src.repositories import data_apps_repo, users_repo

    users_repo().create(id="owner1", email="owner1@test.com", name="Owner")
    parent_id = data_apps_repo().create(slug="wac", name="WAC", owner_user_id="owner1")
    init_app_repo("wac")
    _commit("wac", {"public/app.js": b"1\n2\n"}, None, "s@x")
    ensure_branch("wac", "ana")
    data_apps_repo().create_draft(parent_app_id=parent_id, slug="wac--ana", branch="ana", owner_user_id="owner1")
    return "wac"


def _save(repo: str, data: bytes, *, name: str, email: str, path: str = "public/app.js") -> str:
    head = resolve_ref(repo, "refs/heads/ana")
    return code_store.write_commit(
        repo,
        "ana",
        base=head,
        ops=[code_store.Put(path=path, data=data)],
        author_name=name,
        author_email=email,
        message="save",
    )


def _agent_pushes(repo: str, data: bytes) -> str:
    from app.chat import data_app_edit_notes

    sha = _save(repo, data, name=code_store.AGENT_GIT_NAME, email=code_store.AGENT_GIT_EMAIL)
    data_app_edit_notes.record_agent_push(CHAT, repo, {"ana": sha})
    return sha


def test_note_lists_only_person_commits_after_the_agent_push(repo, kv):
    from app.chat import data_app_edit_notes

    _save(repo, b"0\n2\n", name="Bob", email="bob@x")
    agent_head = _agent_pushes(repo, b"1\n2\n")
    assert json.loads(kv.kv_get(data_app_edit_notes.heads_key(CHAT))) == {"wac:ana": agent_head}

    _save(repo, b"1\n3\n", name="Ana", email="ana@x")
    _save(repo, b"x\n", name=code_store.AGENT_GIT_NAME, email=code_store.AGENT_GIT_EMAIL, path="server.js")
    edits = data_app_edit_notes.edits_since(CHAT)

    assert [(e.draft, e.author, e.path, e.added, e.removed) for e in edits] == [
        ("wac--ana", "Ana", "public/app.js", 1, 1)
    ]
    assert edits[0].head == resolve_ref(repo, "refs/heads/ana")
    assert data_app_edit_notes.note_for(edits) == (
        "[Agnes note, not written by the user. Since your last turn:\n"
        "- `Ana` saved `public/app.js` (+1 −1) to draft wac--ana\n]\n\n"
    )


def test_a_save_between_the_push_and_the_record_is_still_noted(repo, kv):
    from app.chat import data_app_edit_notes

    pushed = _save(repo, b"1\n3\n", name=code_store.AGENT_GIT_NAME, email=code_store.AGENT_GIT_EMAIL)
    _save(repo, b"1\n4\n", name="Ana", email="ana@x")
    data_app_edit_notes.record_agent_push(CHAT, repo, {"ana": pushed})

    assert json.loads(kv.kv_get(data_app_edit_notes.heads_key(CHAT))) == {"wac:ana": pushed}
    assert [(e.author, e.path) for e in data_app_edit_notes.edits_since(CHAT)] == [("Ana", "public/app.js")]


def test_note_is_empty_when_nothing_changed(repo, kv):
    from app.chat import data_app_edit_notes

    assert data_app_edit_notes.edits_since(CHAT) == []
    _agent_pushes(repo, b"1\n3\n")
    assert data_app_edit_notes.edits_since(CHAT) == []
    _save(repo, b"x\n", name=code_store.AGENT_GIT_NAME, email=code_store.AGENT_GIT_EMAIL, path="server.js")
    assert data_app_edit_notes.edits_since(CHAT) == []


def test_mark_told_moves_the_head_so_the_note_is_said_once(repo, kv):
    from app.chat import data_app_edit_notes

    _agent_pushes(repo, b"1\n3\n")
    _save(repo, b"1\n4\n", name="Ana", email="ana@x")
    edits = data_app_edit_notes.edits_since(CHAT)
    assert len(edits) == 1

    data_app_edit_notes.mark_told(CHAT, edits)

    assert data_app_edit_notes.edits_since(CHAT) == []
    assert json.loads(kv.kv_get(data_app_edit_notes.heads_key(CHAT))) == {"wac:ana": edits[0].head}


def test_a_broken_coordination_store_never_fails_a_turn_or_a_push(repo, monkeypatch):
    from app.chat import data_app_edit_notes
    from app.coordination.base import CoordinationUnavailable

    def _down():
        raise CoordinationUnavailable("down")

    monkeypatch.setattr(data_app_edit_notes, "coordination", _down)
    data_app_edit_notes.record_agent_push(CHAT, repo, ["ana"])
    assert data_app_edit_notes.edits_since(CHAT) == []
    data_app_edit_notes.mark_told(CHAT, [data_app_edit_notes.PersonEdit("wac--ana", "Ana", "a", 1, 0, "0" * 40)])


def test_agent_commits_in_the_sandbox_carry_the_fixed_identity(monkeypatch):
    import os

    from app.chat import relay as relay_mod
    from app.chat import runner

    class _Relay:
        def __init__(self, *a, **k):
            pass

        async def start(self):
            return 45678

    env = dict(os.environ)
    monkeypatch.setattr(os, "environ", env)
    monkeypatch.setattr(relay_mod, "Relay", _Relay)
    monkeypatch.setattr(runner, "_relay", None)
    asyncio.run(runner._start_relay())

    assert (env["GIT_AUTHOR_NAME"], env["GIT_AUTHOR_EMAIL"]) == (code_store.AGENT_GIT_NAME, code_store.AGENT_GIT_EMAIL)
    assert (env["GIT_COMMITTER_NAME"], env["GIT_COMMITTER_EMAIL"]) == (
        code_store.AGENT_GIT_NAME,
        code_store.AGENT_GIT_EMAIL,
    )
