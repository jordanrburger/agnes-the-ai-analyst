from __future__ import annotations

import time

import pytest

from src.directory import scim
from src.directory.scim import ScimError
from src.directory.sources.hr import validate_source_settings
from src.directory.sources.personio_events import ID_PATTERN


def test_a_quoted_value_with_and_inside_stays_one_value():
    assert scim.parse_filter('userName eq "a and b"') == {"username": "a and b"}
    assert scim.parse_filter('userName eq "x" and externalId eq "y"') == {"username": "x", "externalid": "y"}


def test_a_long_or_dangling_filter_is_refused_quickly():
    started = time.monotonic()
    for expression in ("userName eq " + " " * 100000, 'userName eq "x" and', 'userName eq "x"' + " and " * 5000):
        with pytest.raises(ScimError):
            scim.parse_filter(expression)
    assert time.monotonic() - started < 1


@pytest.mark.parametrize("value", [".", "..", "...", "a/b", ""])
def test_a_person_reference_that_is_a_path_is_refused(value):
    assert ID_PATTERN.match(value) is None
    assert ID_PATTERN.match("a.b") is not None


def test_a_workday_tenant_with_a_path_is_refused():
    base = {"kind": "hris:workday", "base_url": "https://wd5.example", "username": "u@t"}
    assert validate_source_settings("w", {**base, "tenant": "../x"}) is not None
    assert validate_source_settings("w", {**base, "tenant": "lumen_1-a"}) is None
