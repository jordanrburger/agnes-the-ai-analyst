"""``src.artifacts.reader_menu`` — the reader-menu item vocabulary and its
deny-list validator. This module's contract is frozen (per the builder
brief); these tests exercise it, they do not change it."""

from __future__ import annotations

import pytest

from src.artifacts.errors import ArtifactError
from src.artifacts.reader_menu import READER_MENU_ITEMS, normalize_reader_menu_hidden


def test_none_is_the_empty_list():
    assert normalize_reader_menu_hidden(None) == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(["markdown", "versions"], ["versions", "markdown"], id="list_round_trips_in_canonical_order"),
        pytest.param("markdown,versions", ["versions", "markdown"], id="comma_separated_string"),
        pytest.param(
            " markdown , , versions ",
            ["versions", "markdown"],
            id="comma_separated_string_tolerates_whitespace_and_blank_parts",
        ),
        pytest.param(["markdown", "markdown", "versions"], ["versions", "markdown"], id="duplicates_are_deduplicated"),
        pytest.param(list(READER_MENU_ITEMS), list(READER_MENU_ITEMS), id="every_known_item"),
        pytest.param([], [], id="empty_list_stays_empty"),
    ],
)
def test_normalize_reader_menu_hidden_accepts(value, expected):
    assert normalize_reader_menu_hidden(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(["not_a_real_item"], id="unknown_key"),
        pytest.param("versions,bogus", id="unknown_key_in_a_comma_string"),
        pytest.param([1, 2], id="non_string_item_in_a_list"),
        pytest.param(42, id="non_list_non_string_non_iterable_value"),
    ],
)
def test_normalize_reader_menu_hidden_refuses(value):
    with pytest.raises(ArtifactError) as exc_info:
        normalize_reader_menu_hidden(value)
    err = exc_info.value
    assert err.code == "invalid_reader_menu_item"
    assert err.status == 422
