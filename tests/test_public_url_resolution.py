"""``get_public_url`` resolver and the ``app.state.public_url`` wiring.

Resolution order is env > yaml > ``""`` (unset), mirroring
:func:`app.instance_config.get_home_route`. ``PUBLIC_URL`` is the
Terraform-overrideable knob — operators set it on the VM without forking
instance.yaml.

Regression guard for the Slack magic-link bug: the bot (Socket Mode) reads
``app.state.public_url`` to mint *absolute* ``/slack/bind`` links, but nothing
ever assigned it, so every link came out root-relative (``/slack/bind?code=…``)
and was not clickable from Slack. These tests pin the resolver precedence and
the boot-time wiring so it can't silently regress to unset again.
"""

from __future__ import annotations

import tempfile

import pytest


@pytest.fixture
def fresh_env(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("DATA_DIR", tmp)
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-minimum-32-chars!!")
        monkeypatch.delenv("PUBLIC_URL", raising=False)
        monkeypatch.delenv("AGNES_BASE_URL", raising=False)
        monkeypatch.delenv("SERVER_URL", raising=False)
        # instance.yaml cache is process-global; drop it so each test reads
        # a clean config (no server.public_url leaking across tests).
        from app.instance_config import reset_cache

        reset_cache()
        yield tmp
        reset_cache()


def test_server_url_is_the_fallback(fresh_env, monkeypatch):
    """The instance module writes SERVER_URL at boot and nothing else; an
    instance with no PUBLIC_URL and no server.public_url must still resolve
    its own origin, or the artifacts reader host cannot hand a reader off."""
    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com/")
    from app.instance_config import get_public_url

    assert get_public_url() == "https://agnes.example.com"


def test_schemeless_server_url_is_not_used(fresh_env, monkeypatch):
    """A bare ``host:port`` does not say which transport it serves; guessing
    would put a wrong origin into links and trusted-origin checks."""
    monkeypatch.setenv("SERVER_URL", "agnes.example.com:8000")
    from app.instance_config import get_public_url

    assert get_public_url() == ""


def test_malformed_pinned_url_is_not_used(fresh_env, monkeypatch):
    """``urlsplit`` raises on an unclosed IPv6 bracket; that must read as
    unset, not escape as a 500 from every surface that builds a link."""
    monkeypatch.setenv("AGNES_BASE_URL", "http://[::1")
    from app.instance_config import get_public_url

    assert get_public_url() == ""


def test_env_wins_over_server_url(fresh_env, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://public.example.com")
    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com")
    from app.instance_config import get_public_url

    assert get_public_url() == "https://public.example.com"


def test_app_state_public_url_is_wired_on_boot(fresh_env, monkeypatch):
    """The actual bug: booting the app must populate ``app.state.public_url``
    from PUBLIC_URL so the Slack bot's request-less handlers can build
    absolute links. Before the fix this attribute was never set."""
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")

    from fastapi.testclient import TestClient
    from app.main import app

    # Entering the TestClient context runs the lifespan startup, which is
    # where app.state.public_url is resolved and stashed.
    with TestClient(app, follow_redirects=False):
        assert app.state.public_url == "https://agnes.example.com"


def test_bind_prompt_is_absolute_when_public_url_set(fresh_env, monkeypatch):
    """End-to-end on the message text: with PUBLIC_URL set, the bot's bind
    prompt contains an absolute, clickable magic link."""
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")

    from app.instance_config import get_public_url
    from services.slack_bot.binding import bind_prompt

    msg = bind_prompt(get_public_url(), "123456")
    assert "https://agnes.example.com/slack/bind?code=123456" in msg


@pytest.mark.parametrize(
    ("env", "yaml_url", "expected"),
    [
        (
            {"PUBLIC_URL": "https://env.example.com/", "SERVER_URL": "https://pin.example.com"},
            "https://yaml.example.com",
            "https://env.example.com",
        ),
        ({"SERVER_URL": "https://pin.example.com"}, "https://yaml.example.com/", "https://yaml.example.com"),
        (
            {"AGNES_BASE_URL": "https://base.example.com/", "SERVER_URL": "https://pin.example.com"},
            "",
            "https://base.example.com",
        ),
        ({"SERVER_URL": "https://pin.example.com/"}, "", "https://pin.example.com"),
        ({}, "", "http://proxy-host:8000"),
        ({"PUBLIC_URL": "agnes.example.com"}, "", "http://proxy-host:8000"),
        ({"PUBLIC_URL": "agnes.example.com"}, "https://yaml.example.com", "https://yaml.example.com"),
        (
            {"AGNES_BASE_URL": "agnes.example.com:8000", "SERVER_URL": "https://pin.example.com"},
            "",
            "https://pin.example.com",
        ),
        ({"PUBLIC_URL": "https://env.example.com/agnes/?x=1#top"}, "", "https://env.example.com/agnes"),
    ],
)
def test_report_links_use_the_instance_public_url(fresh_env, monkeypatch, env, yaml_url, expected):
    from pathlib import Path

    from starlette.requests import Request

    from app.api.issues import _public_base_url

    for key, value in env.items():
        monkeypatch.setenv(key, value)
    if yaml_url:
        state = Path(fresh_env) / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(f"server:\n  public_url: {yaml_url}\n")
    request = Request(
        {"type": "http", "scheme": "http", "server": ("proxy-host", 8000), "path": "/", "headers": [], "root_path": ""}
    )

    assert _public_base_url(request) == expected
