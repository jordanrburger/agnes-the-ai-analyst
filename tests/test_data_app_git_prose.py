import asyncio
from pathlib import Path

import pytest

SKILL = Path("app/initial_workspace_default/.claude/skills/agnes-data-apps-extras/SKILL.md")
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


def test_data_app_create_draft_tells_a_sandbox_to_ignore_the_returned_url(surface):
    _mcp, docs = surface
    text = _flat(docs["data_app_create_draft"])
    assert "chat sandbox ignore that URL" in text
    assert RELAY in text


def test_data_app_git_credential_warns_off_chat_sandboxes_in_its_first_paragraph(surface):
    mcp, docs = surface
    listed = {t.name: t.description for t in asyncio.run(mcp.list_tools())}
    summary = _flat(listed["data_app_git_credential"])
    assert "outside the chat sandbox only" in summary
    body = _flat(docs["data_app_git_credential"])
    assert "so a chat agent uses the relay instead" in body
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
    assert "re-point the clone's remote at the relay (section 0b)" in body
    assert "Do **not** use the URL from `data_app_git_credential(slug)` here" in body
