import importlib.util

import pytest

from cli.main import _prefer_http_proxy_over_unusable_socks


@pytest.fixture
def no_socksio(monkeypatch):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a, **k: None if name == "socksio" else real(name, *a, **k))


def _clear(monkeypatch):
    for name in ("ALL_PROXY", "all_proxy", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)


def test_socks_all_proxy_is_dropped_when_an_http_proxy_exists_and_socks_is_unusable(monkeypatch, no_socksio):
    _clear(monkeypatch)
    monkeypatch.setenv("ALL_PROXY", "socks5h://127.0.0.1:1080")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
    _prefer_http_proxy_over_unusable_socks()
    import os

    assert "ALL_PROXY" not in os.environ and os.environ["HTTPS_PROXY"] == "http://127.0.0.1:3128"


def test_socks_proxy_is_kept_when_it_is_the_only_proxy(monkeypatch, no_socksio):
    _clear(monkeypatch)
    monkeypatch.setenv("ALL_PROXY", "socks5h://127.0.0.1:1080")
    _prefer_http_proxy_over_unusable_socks()
    import os

    assert os.environ["ALL_PROXY"] == "socks5h://127.0.0.1:1080"


def test_an_http_all_proxy_is_left_alone(monkeypatch, no_socksio):
    _clear(monkeypatch)
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
    _prefer_http_proxy_over_unusable_socks()
    import os

    assert os.environ["ALL_PROXY"] == "http://127.0.0.1:3128"


def test_httpx_client_builds_under_the_codex_proxy_environment(monkeypatch, no_socksio):
    import httpx

    _clear(monkeypatch)
    monkeypatch.setenv("ALL_PROXY", "socks5h://127.0.0.1:1080")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:3128")
    _prefer_http_proxy_over_unusable_socks()
    with httpx.Client() as client:
        assert {pattern.pattern for pattern in client._mounts} == {"http://", "https://"}
