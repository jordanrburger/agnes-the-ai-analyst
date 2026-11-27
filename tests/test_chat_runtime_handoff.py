"""Cross-runtime conversation handoff — the pure helpers.

A chat's ``sandbox_id`` prefix is the only durable record of which runtime
last ran it (``kai-engine:`` for the engine provider, ``agnes-chatsbx-`` for
the docker provider). When the instance's provider changes, the next spawn
must carry the conversation across: the persisted transcript seeds the new
runtime, and the files Agnes already harvested from the old sandbox are put
back where the new one looks for them.
"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

from app.chat.runtime_handoff import (
    full_history_markdown,
    is_foreign_runtime_ref,
    runtime_of_ref,
)


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


class _Store:
    def __init__(self, blobs: dict[str, bytes]):
        self.blobs = blobs
        self.reads: list[str] = []

    def get_bytes(self, key: str) -> bytes | None:
        self.reads.append(key)
        return self.blobs.get(key)


def test_runtime_of_ref_reads_the_provider_prefix():
    assert runtime_of_ref("kai-engine:0b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6a") == "kai-agent"
    assert runtime_of_ref("agnes-chatsbx-chat-ab12cd34-9f8e7d6c") == "docker"
    assert runtime_of_ref(None) is None
    assert runtime_of_ref("parked-sandbox") is None


def test_a_ref_is_foreign_only_when_it_names_another_known_runtime():
    assert is_foreign_runtime_ref("kai-engine:x", current="docker") is True
    assert is_foreign_runtime_ref("agnes-chatsbx-x", current="kai-agent") is True
    assert is_foreign_runtime_ref("agnes-chatsbx-x", current="docker") is False
    assert is_foreign_runtime_ref("kai-engine:x", current="kai-agent") is False
    assert is_foreign_runtime_ref(None, current="docker") is False
    assert is_foreign_runtime_ref("parked-sandbox", current="docker") is False


def test_full_history_preserves_large_transcripts_and_refuses_explicit_bounds():
    import pytest

    msgs = [SimpleNamespace(role="assistant", content=f"turn {i} " + "x" * 1200) for i in range(2100)]
    text = full_history_markdown(msgs)
    assert "turn 0 " in text
    assert "turn 2099 " in text
    assert len(text) > 2 * 1024 * 1024
    with pytest.raises(ValueError):
        full_history_markdown(msgs, max_chars=1500)
    assert full_history_markdown([]) == ""


def test_engine_chat_key_passes_a_uuid_through_and_aliases_everything_else():
    """The engine keys chats by uuid; a docker-born ``chat_<hex>`` id gets a
    stable uuid5 alias so the same conversation can continue on the engine
    after a provider switch. The alias is a function of the id alone — no
    stored mapping — so every process derives the same key."""
    import uuid

    from app.chat.runtime_handoff import engine_chat_key

    native = "0b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6a"
    assert engine_chat_key(native) == native
    alias = engine_chat_key("chat_ab12cd34ef56")
    assert alias != "chat_ab12cd34ef56"
    assert str(uuid.UUID(alias)) == alias
    assert engine_chat_key("chat_ab12cd34ef56") == alias
    assert engine_chat_key("chat_ab12cd34ef57") != alias

