from __future__ import annotations

import copy
from typing import Any

import httpx
import pytest

from tests.remote._admin import OVERLAY_PATH, SERVER_CONFIG_PATH, nested, post_sections, preserved

BASE_URL = "https://instance.example.com"
NEWS = ("features", "news_enabled")


def _merge(base: dict, patch: dict) -> dict:
    # Same semantics as the server's _deep_merge: a null patch value is stored, never deletes the key.
    out = dict(base)
    for key, value in patch.items():
        out[key] = _merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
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
            self.overlay = _merge(self.overlay, json["sections"])
        return self._response("POST", path, {"restart_required": False})


def test_a_leaf_set_only_in_the_static_config_is_skipped_before_any_write() -> None:
    server = FakeServerConfig(static={"features": {"news_enabled": False}}, overlay={})
    with pytest.raises(pytest.skip.Exception, match="C7-005"), preserved(server, NEWS):
        pytest.fail("the block must not run")
    assert server.posts == []
    assert server.overlay == {}


def test_a_leaf_set_nowhere_is_restored_to_a_null_that_reads_as_unset() -> None:
    server = FakeServerConfig(static={}, overlay={})
    with preserved(server, NEWS):
        post_sections(server, nested(NEWS, True))
    assert server.overlay == {"features": {"news_enabled": None}}


def test_an_overlay_value_is_restored_exactly() -> None:
    server = FakeServerConfig(
        static={"features": {"news_enabled": True}}, overlay={"features": {"news_enabled": False}}
    )
    with preserved(server, NEWS):
        post_sections(server, nested(NEWS, True))
    assert server.overlay == {"features": {"news_enabled": False}}


def test_a_restore_the_overlay_does_not_reflect_fails_the_test() -> None:
    server = FakeServerConfig(static={}, overlay={"features": {"news_enabled": False}})
    with pytest.raises(pytest.fail.Exception, match="NOT restored.*after restore"), preserved(server, NEWS):
        server.overlay = {"features": {"news_enabled": True}}
        server.applies_writes = False
