from __future__ import annotations

import types

from src.artifacts import ids


def test_new_id_never_starts_with_a_dash(monkeypatch):
    tokens = iter(["-first", "-second", "third"])
    monkeypatch.setattr(ids, "secrets", types.SimpleNamespace(token_urlsafe=lambda n: next(tokens)))
    assert ids.new_id() == "third"


def test_new_id_keeps_a_token_that_does_not_start_with_a_dash(monkeypatch):
    monkeypatch.setattr(ids, "secrets", types.SimpleNamespace(token_urlsafe=lambda n: "a-b_c"))
    assert ids.new_id() == "a-b_c"
