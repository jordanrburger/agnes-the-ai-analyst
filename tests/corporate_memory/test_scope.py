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


def test_notebook_readers_admit_only_their_own_notes():
    me = MemoryReader.notebook_of_user("u1")
    assert me.admits("user:u1") and not me.admits("user:u2") and not me.admits("all")
    assert not me.admits("agent:a1/user:u1")

    curator = MemoryReader.notebook_of_agent("a1")
    assert curator.admits("agent:a1") and curator.admits("agent:a1/user:u2") and not curator.admits("agent:a2")

    solo = MemoryReader.agent_run("a1", ["u2"])
    assert solo.admits("agent:a1") and solo.admits("agent:a1/user:u2")
    assert not solo.admits("agent:a1/user:owner") and not solo.admits("user:u2")

    shared = MemoryReader.agent_run("a1", ["u2", "u3"])
    assert shared.admits("agent:a1") and not shared.admits("agent:a1/user:u2")

    governance = MemoryReader.agent_shared("a1")
    assert governance.admits("agent:a1") and not governance.admits("agent:a1/user:u2")

    for reader in (MemoryReader.organisation(), MemoryReader.member({"g1"}), MemoryReader.export_metadata(["s1"])):
        assert not reader.admits("user:u1") and not reader.admits("agent:a1")
