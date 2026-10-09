from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterator

import pytest

from app.api.admin import _KNOWN_FIELDS
from app.switches import SWITCHES
from src.audit_events import CATALOG

TRACKER_REF = re.compile(
    r"(?<![\w&/#])#\d{2,5}\b"
    r"|\b(?:TCRD|TEAG|UT)-\d+\b"
    r"|linear\.app/"
    r"|github\.com/[\w.-]+/[\w.-]+/(?:issues|pull)/"
)


def _strings(value: object, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _strings(item, f"{path}[{index}]")


def _switch_texts() -> Iterator[tuple[str, str]]:
    for switch in SWITCHES:
        for field in dataclasses.fields(switch):
            yield from _strings(getattr(switch, field.name), f"switch {switch.name}.{field.name}")


def _audit_texts() -> Iterator[tuple[str, str]]:
    for action, event in CATALOG.items():
        yield f"audit event {action}.description", event.description


def _server_config_texts() -> Iterator[tuple[str, str]]:
    yield from _strings(_KNOWN_FIELDS, "server-config _KNOWN_FIELDS")


@pytest.mark.parametrize(
    "source",
    [_switch_texts, _audit_texts, _server_config_texts],
    ids=["switches", "audit_catalog", "server_config_hints"],
)
def test_operator_facing_text_cites_no_tracker_ids(source):
    offenders = [f"{path}: {match.group()!r}" for path, text in source() if (match := TRACKER_REF.search(text))]
    assert not offenders, (
        "Operator-facing text must not cite internal issue numbers or tracker ids "
        "(they mean nothing on a customer's instance); put the reference in the PR "
        "description instead:\n  " + "\n  ".join(offenders)
    )


@pytest.mark.parametrize(
    "text",
    ["Not yet wired (#1971).", "See TCRD-396", "TEAG-37 follow-up", "https://linear.app/x/issue/UT-1"],
)
def test_pattern_catches_tracker_refs(text):
    assert TRACKER_REF.search(text)


@pytest.mark.parametrize(
    "text",
    ["UTF-8 encoded", "SHA-256 digest", "color &#123;", "https://github.com/org/repo", "step #1"],
)
def test_pattern_ignores_ordinary_text(text):
    assert not TRACKER_REF.search(text)
