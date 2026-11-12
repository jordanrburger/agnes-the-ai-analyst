from __future__ import annotations

import pytest

from app.api.chat_channels import _mentions


@pytest.mark.parametrize(
    "text",
    [
        "@ana＠example.com hello",
        "@ana@example.com hello",
        "@ana.smith hello",
        "@ana+tag hello",
        "@ana-lee hello",
    ],
)
def test_a_member_handle_that_starts_with_the_agent_handle_never_asks_the_agent(text):
    assert _mentions(text, "ana") is False


@pytest.mark.parametrize("text", ["@ana", "hey @ANA, look", "@ana. what now", "(@ana)"])
def test_the_agent_handle_alone_still_asks_the_agent(text):
    assert _mentions(text, "ana") is True
