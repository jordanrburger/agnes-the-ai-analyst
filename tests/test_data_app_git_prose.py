from pathlib import Path

import pytest

SKILL = Path("src/_builtin_marketplace/plugins/data-app-builder/skills/agnes-data-apps-extras/SKILL.md")
RELAY = "/data-apps.git/<slug>"
TOOLS = ("data_app_create", "data_app_create_draft", "data_app_git_credential")


def _surface(name: str):
    pytest.importorskip("mcp", reason="mcp package not installed")
    if name == "sse":
        from app.api import mcp_http
        from app.api.mcp.foundation_tools import TOOL_DOCS

        return mcp_http.mcp, TOOL_DOCS
    from cli.mcp import server

    return server.mcp, server.TOOL_DOCS


def _flat(text: str) -> str:
    return " ".join(text.split())


@pytest.fixture(params=["sse", "stdio"])
def surface(request):
    return _surface(request.param)


def test_data_app_create_seeds_through_the_relay_not_a_minted_url(surface):
    _mcp, docs = surface
    text = _flat(docs["data_app_create"])
    assert "clone the repo with" not in text
    assert "clone with ``data_app_git_credential``" not in text
    assert "in a chat sandbox clone the repo through the relay" in text
    assert "outside the chat sandbox clones with the URL from" in text
    assert RELAY in text


def test_data_app_create_draft_says_a_chat_sandbox_gets_the_relay_url(surface):
    _mcp, docs = surface
    text = _flat(docs["data_app_create_draft"])
    assert "ignore that URL" not in text
    assert "From a chat sandbox the URL is the credential-free relay" in text
    assert "no push credential is minted" in text
    assert RELAY in text


def test_data_app_git_credential_says_a_chat_sandbox_gets_the_relay_url(surface):
    _mcp, docs = surface
    body = _flat(docs["data_app_git_credential"])
    assert "From a chat sandbox this mints nothing" in body
    assert "never lands in the conversation" in body
    assert "prefer the CLI" not in body
    assert "Not gated to an interactive session" not in body
    assert RELAY in _flat(docs["data_app_git_credential"])


def test_every_tool_is_still_documented(surface):
    _mcp, docs = surface
    for name in TOOLS:
        assert docs[name]


def test_skill_resumes_a_draft_through_the_relay_without_minting():
    body = SKILL.read_text(encoding="utf-8")
    assert "mint a fresh credential" not in body
    assert "set the clone's remote the way section 0b says for your sandbox" in body
    assert "`AGNES_SERVER_BASE` set, re-point it at the relay rather than minting" in body
    assert "mint no token: they return `$AGNES_SERVER_BASE/data-apps.git/<slug>` as text" in body
