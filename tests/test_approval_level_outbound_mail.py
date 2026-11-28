from __future__ import annotations

import pytest

from app.chat.approval_level import is_critical


@pytest.mark.parametrize("tool", ["send_message", "forward", "reply", "create_filter"])
@pytest.mark.parametrize("prefix", ["mcp__host__", "mcp__agnes-foundation__", "mcp__agnes__gmail."])
def test_outbound_mail_tools_are_critical(prefix, tool):
    assert is_critical(prefix + tool, {"to": "a@example.com"}) is True


def test_gmail_read_tool_is_not_critical():
    assert is_critical("mcp__host__search_threads", None) is False
