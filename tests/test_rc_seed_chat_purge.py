from __future__ import annotations

import dataclasses

import httpx
import pytest

from tests.remote._config import load_config
from tests.remote._seed import CHAT_SESSIONS, Persona, Seeder
from tests.remote.conftest import last_in_module


class FakeClient:
    def __init__(self, pages: list[httpx.Response], delete_status: int = 204) -> None:
        self.pages = pages
        self.delete_status = delete_status
        self.listed: list[dict] = []
        self.deleted: list[str] = []
        self.log: list[str] = []

    def get(self, path: str, **kwargs) -> httpx.Response:
        assert path == CHAT_SESSIONS
        self.listed.append(dict(kwargs.get("params") or {}))
        self.log.append("list")
        return self.pages.pop(0)

    def delete(self, path: str, **kwargs) -> httpx.Response:
        self.deleted.append(path)
        self.log.append(f"delete {path}")
        return httpx.Response(self.delete_status, request=httpx.Request("DELETE", "https://x" + path))

    def close(self) -> None:
        pass


def _page(ids: list[str], next_cursor: str | None, status: int = 200) -> httpx.Response:
    body = {"sessions": [{"id": i} for i in ids], "next_cursor": next_cursor}
    return httpx.Response(status, json=body, request=httpx.Request("GET", "https://x" + CHAT_SESSIONS))


@pytest.fixture
def seeder(monkeypatch: pytest.MonkeyPatch) -> Seeder:
    monkeypatch.setenv("AGNES_RC_URL", "https://instance.example.com")
    monkeypatch.setenv("AGNES_RC_TOKEN", "unused")
    monkeypatch.setenv("AGNES_RC_CHAT_PURGE_PAGE_SIZE", "2")
    cfg = load_config()
    instance = Seeder(cfg, FakeClient([]))
    instance._personas = {
        "analyst_a": Persona(key="analyst_a", email="a@example.com", user_id="u1", pat="pat-a"),
        "viewer": Persona(key="viewer", email="v@example.com", user_id="u2", pat=None),
    }
    return instance


def _wire(seeder: Seeder, monkeypatch: pytest.MonkeyPatch, client: FakeClient) -> None:
    monkeypatch.setattr(seeder, "client", lambda key, credential="pat": client)


def test_every_page_of_chats_is_deleted_permanently(seeder, monkeypatch):
    client = FakeClient([_page(["c1", "c2"], "next"), _page(["c3"], None)])
    _wire(seeder, monkeypatch, client)
    assert seeder.purge_persona_chats() == []
    assert client.deleted == [f"{CHAT_SESSIONS}/{c}/permanent" for c in ("c1", "c2", "c3")]
    assert client.listed == [{"all": "true", "limit": 2}, {"all": "true", "limit": 2, "cursor": "next"}]


def test_personas_without_a_token_are_skipped(seeder, monkeypatch):
    client = FakeClient([_page([], None)])
    _wire(seeder, monkeypatch, client)
    seeder.purge_persona_chats()
    assert len(client.listed) == 1


@pytest.mark.parametrize("status", [403, 404, 501, 503])
def test_chat_unavailable_is_not_a_failure(seeder, monkeypatch, status):
    client = FakeClient([_page([], None, status=status)])
    _wire(seeder, monkeypatch, client)
    assert seeder.purge_persona_chats() == []
    assert client.deleted == []


def test_a_persona_without_chat_access_is_skipped_and_the_others_are_purged(seeder, monkeypatch):
    seeder._personas["viewer"].pat = "pat-v"
    clients = {"analyst_a": FakeClient([_page(["c1"], None)]), "viewer": FakeClient([_page([], None, status=403)])}
    monkeypatch.setattr(seeder, "client", lambda key, credential="pat": clients[key])
    assert seeder.purge_persona_chats() == []
    assert clients["analyst_a"].deleted == [f"{CHAT_SESSIONS}/c1/permanent"]
    assert clients["viewer"].deleted == []


def test_a_failed_listing_or_delete_is_reported(seeder, monkeypatch):
    client = FakeClient([_page([], None, status=500)])
    _wire(seeder, monkeypatch, client)
    assert seeder.purge_persona_chats() == [f"chats of analyst_a: GET {CHAT_SESSIONS} status=500"]
    client = FakeClient([_page(["c1"], None)], delete_status=409)
    _wire(seeder, monkeypatch, client)
    failures = seeder.purge_persona_chats()
    assert failures == [f"chat c1 of analyst_a: DELETE {CHAT_SESSIONS}/c1/permanent status=409"]


def test_chats_are_purged_after_test_cleanups_and_before_the_personas(seeder, monkeypatch):
    client = FakeClient([_page(["c1"], None)])
    _wire(seeder, monkeypatch, client)
    seeder.register_cleanup("user analyst_a", lambda: client.log.append("delete user"))
    seeder.register_cleanup("persona chats", seeder._purge_chats_action())
    seeder.register_cleanup("chat c0", lambda: client.log.append("test cleanup"))
    assert seeder.teardown() == []
    assert client.log == ["test cleanup", "list", f"delete {CHAT_SESSIONS}/c1/permanent", "delete user"]


def test_purge_failures_surface_as_one_teardown_failure(seeder, monkeypatch):
    client = FakeClient([_page(["c1"], None)], delete_status=409)
    _wire(seeder, monkeypatch, client)
    seeder.register_cleanup("persona chats", seeder._purge_chats_action())
    failures = seeder.teardown()
    assert len(failures) == 1 and failures[0].startswith("persona chats: chat c1 of analyst_a:")


def test_page_size_comes_from_config(monkeypatch):
    monkeypatch.delenv("AGNES_RC_CHAT_PURGE_PAGE_SIZE", raising=False)
    assert dataclasses.asdict(load_config())["chat_purge_page_size"] == 200


class _Item:
    def __init__(self, path: str) -> None:
        self.path = path


def test_the_purge_runs_once_a_module_is_finished():
    first, same, other = _Item("a.py"), _Item("a.py"), _Item("b.py")
    assert last_in_module(first, same) is False
    assert last_in_module(first, other) is True
    assert last_in_module(first, None) is True


def test_has_personas_reflects_seeding(seeder):
    assert seeder.has_personas is True
    seeder._personas = None
    assert seeder.has_personas is False
