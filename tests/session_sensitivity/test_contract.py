from __future__ import annotations

import pytest

from src.session_sensitivity.contract import validate_response
from src.session_sensitivity.events import SessionEvent


def _events(count: int = 3) -> list[SessionEvent]:
    return [SessionEvent(f"k{i}", "user", f"text {i}", None, f"h{i}") for i in range(count)]


def _ok(**overrides) -> dict:
    payload = {
        "status": "ok",
        "covered_through_position": 1,
        "categories": {"mnpi": {"score": 72.5, "decision": "yes"}, "personal": {"score": 3, "decision": "no"}},
        "extras": {"review": False},
        "versions": {"model": "m"},
        "chunks": [{"index": 0, "sha256": "ab", "chars": 10, "details": {"x": 1}}],
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize(
    "payload",
    [
        _ok(categories={"mnpi": {"score": 10}}),
        _ok(categories={"mnpi": {"score": 101, "decision": "no"}}),
        _ok(categories={"mnpi": {"score": "50", "decision": "no"}}),
        _ok(categories={"mnpi": {"score": None, "decision": "no"}}),
        _ok(categories={"mnpi": {"score": float("nan"), "decision": "no"}}),
        _ok(covered_through_position=3),
        _ok(status="error", error="boom"),
        _ok(chunks={"index": 0}),
        _ok(extras=[]),
        _ok(versions="v1"),
        _ok(chunks=[{"index": 0, "sha256": "ab", "chars": 1, "details": []}]),
        _ok(categories={"mnpi": {"score": 10**400, "decision": "no"}}),
        _ok(chunks=[{"index": -1, "sha256": "ab", "chars": 1, "details": {}}]),
        _ok(chunks=[{"index": 0, "sha256": "ab", "chars": -1, "details": {}}]),
        "not an object",
    ],
)
def test_validate_rejects(payload):
    rating = validate_response(payload, _events())
    assert rating.status == "error"
    assert rating.error
    assert "boom" not in rating.error


def test_validate_maps_position_to_key():
    rating = validate_response(_ok(), _events())
    assert rating.status == "ok"
    assert rating.covered_through_key == "k1"
    assert rating.categories["mnpi"].decision == "yes"
    assert rating.chunks[0].details == {"x": 1}
