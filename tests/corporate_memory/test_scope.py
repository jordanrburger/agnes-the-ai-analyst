from __future__ import annotations

import pytest
from src.corporate_memory.scope import MemoryReader, Scope


def test_scopes_parse_strictly_and_each_reader_admits_only_its_own():
    for text in ("all", "group:g1", "user:u-1", "agent:2f1c-9a", "agent:2f1c-9a/user:u-1"):
        assert str(Scope.parse(text)) == text
    for bad in (
        "",
        "everyone",
        "group:",
        "group:a/b",
        "user: u1",
        "agent:a/user:",
        "group:Finance Team",
        "user:" + "x" * 129,
        "all\n",
        "group:g1\n",
    ):
        with pytest.raises(ValueError):
            Scope.parse(bad)
    assert Scope.parse("group:g1").organisational and not Scope.parse("user:u1").organisational

    organisation = MemoryReader.organisation()
    member = MemoryReader.member({"g1"})
    assert organisation.admits("all") and organisation.admits("group:g9")
    assert member.admits("all") and member.admits("group:g1") and not member.admits("group:g9")
    for reader in (organisation, member):
        assert not reader.admits("user:u1")
        assert not reader.admits("agent:a1")
        assert not reader.admits("agent:a1/user:u1")
        assert not reader.admits("group:Finance Team")
