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


def test_every_provider_and_kind_a_writer_can_produce_is_one_the_unmatched_model_knows():
    import asyncio

    from src.directory import hr_pairing, sync
    from src.directory.sources import hr
    from src.directory.unmatched import KINDS, PROVIDERS, REASONS, checked_listing, provider_for

    assert set(hr_pairing.IDENTITY_KIND) | set(hr.HR_KINDS) | {hr.SCIM_KIND, "sync"} <= set(KINDS)
    assert {provider_for(kind, "any") for kind in hr_pairing.IDENTITY_KIND} <= set(PROVIDERS)
    assert {provider_for("sync", source) for source in sync.SYNC_SOURCES} == set(sync.PROVIDERS)
    assert set(sync.PROVIDERS) <= set(PROVIDERS)
    with pytest.raises(ValueError):
        checked_listing("hris:bamboo", "bamboo")
    with pytest.raises(ValueError):
        checked_listing("sync", "sync:jumpcloud")

    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http

    from app.api.mcp.foundation_tools import TOOL_DOCS

    asyncio.run(mcp_http.mcp.list_tools())
    described = TOOL_DOCS["admin_directory_unmatched"]
    assert "{UNMATCHED_REASONS}" not in described
    assert all(f"``{reason}``" in described for reason in REASONS)
