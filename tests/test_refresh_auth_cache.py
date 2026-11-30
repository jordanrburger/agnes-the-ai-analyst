from __future__ import annotations

from types import SimpleNamespace

from src import refresh_auth_cache
from src.refresh_auth_cache import refresh_cached, refresh_scope


def _person(user_id: str, **extra) -> dict:
    return {"id": user_id, "email": f"{user_id}@example.com", "kind": "person", **extra}


def _counting():
    reads: list[int] = []

    def read() -> dict:
        reads.append(1)
        return {"read": len(reads)}

    return reads, read


def test_a_refresh_never_serves_one_persons_authorization_rows_to_another_principal():
    reads, read = _counting()
    with refresh_scope(_person("u1")):
        first = refresh_cached(("row", "u1"), read, principal="u1")
        again = refresh_cached(("row", "u1"), read, principal="u1")
        asked_for_another = refresh_cached(("row", "u1"), read, principal="u2")
        with refresh_scope(_person("u2")):
            inside_another = refresh_cached(("row", "u1"), read, principal="u1")
        with refresh_scope(_person("u1", pat_kind="agent_pat")):
            agent_token = refresh_cached(("row", "u1"), read, principal="u1")
    assert first == again == {"read": 1}
    assert (asked_for_another, inside_another, agent_token) == ({"read": 2}, {"read": 3}, {"read": 4})
    with refresh_scope(_person("u1", pat_kind="agent_pat")):
        refresh_cached(("row", "u1"), read, principal="u1")
        refresh_cached(("row", "u1"), read, principal="u1")
    assert len(reads) == 6


def test_nothing_is_reused_after_ten_minutes_or_once_the_refresh_ends(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(refresh_auth_cache, "time", SimpleNamespace(monotonic=lambda: now[0]))
    reads, read = _counting()
    with refresh_scope(_person("u1")):
        store = refresh_auth_cache._store.get()
        refresh_cached("shared", read)
        now[0] += refresh_auth_cache.MAX_AGE_S - 1
        assert refresh_cached("shared", read) == {"read": 1}
        now[0] += 1
        assert refresh_cached("shared", read) == {"read": 2}
        assert refresh_cached("shared", read) == {"read": 3}
    assert store is not None
    with refresh_scope(_person("u1")):
        refresh_cached("shared", read)
    now[0] = 0.0
    assert store.lookup(("refresh_auth", "shared"), read) == {"read": 5}
    assert store.lookup(("refresh_auth", "shared"), read) == {"read": 6}
    assert refresh_cached("shared", read) == {"read": 7}
    assert refresh_cached("shared", read) == {"read": 8}
