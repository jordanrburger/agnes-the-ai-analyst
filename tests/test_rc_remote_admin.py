from __future__ import annotations

import copy
from typing import Any

import httpx
import pytest

from tests.remote._admin import OVERLAY_PATH, SERVER_CONFIG_PATH, nested, post_sections, preserved

BASE_URL = "https://instance.example.com"
NEWS = ("features", "news_enabled")


def _merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for key, value in patch.items():
        out[key] = _merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def _write_overlay(overlay: dict, patch: dict) -> dict:
    out = dict(overlay)
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _write_overlay(out[key], value)
            if not out[key]:
                del out[key]
        else:
            out[key] = value
    return out


class FakeServerConfig:
    def __init__(self, static: dict[str, Any], overlay: dict[str, Any], *, applies_writes: bool = True) -> None:
        self.static = static
        self.overlay = overlay
        self.applies_writes = applies_writes
        self.posts: list[dict[str, Any]] = []

    def _response(self, method: str, path: str, body: dict[str, Any]) -> httpx.Response:
        return httpx.Response(200, json=body, request=httpx.Request(method, BASE_URL + path))

    def get(self, path: str) -> httpx.Response:
        if path == OVERLAY_PATH:
            return self._response("GET", path, {"sections": copy.deepcopy(self.overlay)})
        assert path == SERVER_CONFIG_PATH
        return self._response("GET", path, {"sections": _merge(self.static, self.overlay)})

    def post(self, path: str, json: dict[str, Any]) -> httpx.Response:
        assert path == SERVER_CONFIG_PATH
        self.posts.append(json)
        if self.applies_writes:
            self.overlay = _write_overlay(self.overlay, json["sections"])
        return self._response("POST", path, {"restart_required": False})


def test_a_leaf_set_only_in_the_static_config_is_skipped_before_any_write() -> None:
    server = FakeServerConfig(static={"features": {"news_enabled": False}}, overlay={})
    with pytest.raises(pytest.skip.Exception, match="C7-005"), preserved(server, NEWS):
        pytest.fail("the block must not run")
    assert server.posts == []
    assert server.overlay == {}


def test_a_leaf_set_nowhere_stays_absent_after_the_restore() -> None:
    server = FakeServerConfig(static={}, overlay={})
    with preserved(server, NEWS):
        post_sections(server, nested(NEWS, True))
    assert server.overlay == {}


def test_an_overlay_value_is_restored_exactly() -> None:
    server = FakeServerConfig(
        static={"features": {"news_enabled": True}}, overlay={"features": {"news_enabled": False}}
    )
    with preserved(server, NEWS):
        post_sections(server, nested(NEWS, True))
    assert server.overlay == {"features": {"news_enabled": False}}


def test_a_restore_the_overlay_does_not_reflect_fails_the_test() -> None:
    server = FakeServerConfig(static={}, overlay={"features": {"news_enabled": False}})
    with pytest.raises(pytest.fail.Exception, match="NOT restored.*after restore") as failure, preserved(server, NEWS):
        server.overlay = {"features": {"news_enabled": True}}
        server.applies_writes = False
    assert "features.news_enabled: value differs: overlay holds True after restore, expected False" in str(
        failure.value
    )


def test_a_legacy_null_leaf_unset_by_the_restore_counts_as_restored() -> None:
    server = FakeServerConfig(static={}, overlay={"features": {"news_enabled": None}})
    with preserved(server, NEWS):
        post_sections(server, nested(NEWS, True))
    assert server.overlay == {}
    assert server.posts[-1] == {"sections": nested(NEWS, None), "confirm_danger": True}


def test_a_null_leaf_that_masked_a_static_value_fails_with_the_merged_change() -> None:
    server = FakeServerConfig(static={"features": {"news_enabled": True}}, overlay={"features": {"news_enabled": None}})
    with pytest.raises(pytest.fail.Exception) as failure, preserved(server, NEWS):
        post_sections(server, nested(NEWS, False))
    assert "features.news_enabled: was a null leaf, now absent, and merged value changed from None to True" in str(
        failure.value
    )
