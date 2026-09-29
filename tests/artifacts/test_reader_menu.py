"""``src.artifacts.reader_menu`` — the reader-menu item vocabulary and its
deny-list validator. This module's contract is frozen (per the builder
brief); these tests exercise it, they do not change it."""

from __future__ import annotations

import pytest

from src.artifacts.errors import ArtifactError
from src.artifacts.reader_menu import READER_MENU_ITEMS, normalize_reader_menu_hidden


def test_none_is_the_empty_list():
    assert normalize_reader_menu_hidden(None) == []


def test_a_list_of_known_keys_round_trips_in_canonical_order():
    assert normalize_reader_menu_hidden(["markdown", "versions"]) == ["versions", "markdown"]


def test_a_comma_separated_string_is_accepted():
    assert normalize_reader_menu_hidden("markdown,versions") == ["versions", "markdown"]


def test_a_comma_separated_string_tolerates_whitespace_and_blank_parts():
    assert normalize_reader_menu_hidden(" markdown , , versions ") == ["versions", "markdown"]


def test_duplicates_are_deduplicated():
    assert normalize_reader_menu_hidden(["markdown", "markdown", "versions"]) == ["versions", "markdown"]


def test_every_known_item_is_accepted():
    assert normalize_reader_menu_hidden(list(READER_MENU_ITEMS)) == list(READER_MENU_ITEMS)


def test_empty_list_stays_empty():
    assert normalize_reader_menu_hidden([]) == []


def test_unknown_key_raises_invalid_reader_menu_item():
    with pytest.raises(ArtifactError) as exc_info:
        normalize_reader_menu_hidden(["not_a_real_item"])
    err = exc_info.value
    assert err.code == "invalid_reader_menu_item"
    assert err.status == 422


def test_unknown_key_in_a_comma_string_raises_too():
    with pytest.raises(ArtifactError) as exc_info:
        normalize_reader_menu_hidden("versions,bogus")
    assert exc_info.value.code == "invalid_reader_menu_item"


def test_non_string_item_in_a_list_raises():
    with pytest.raises(ArtifactError) as exc_info:
        normalize_reader_menu_hidden([1, 2])
    assert exc_info.value.code == "invalid_reader_menu_item"


def test_non_list_non_string_non_iterable_value_raises():
    with pytest.raises(ArtifactError) as exc_info:
        normalize_reader_menu_hidden(42)
    assert exc_info.value.code == "invalid_reader_menu_item"
