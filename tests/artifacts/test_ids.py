from __future__ import annotations

import types

import pytest

from src.artifacts import ids


@pytest.mark.parametrize(
    ("mint", "tokens", "expected"),
    [
        (ids.new_id, ["-first", "-second", "third"], "third"),
        (ids.new_id, ["a-b_c"], "a-b_c"),
        (ids.new_id, ["abc_", "abc-", "abcd"], "abcd"),
        (ids.new_design_system_id, ["abc_", "abc-", "abcd"], "ds_abcd"),
    ],
)
def test_minted_ids_never_start_with_a_dash_or_end_with_underscore_or_dash(monkeypatch, mint, tokens, expected):
    draws = iter(tokens)
    monkeypatch.setattr(ids, "secrets", types.SimpleNamespace(token_urlsafe=lambda n: next(draws)))
    assert mint() == expected
