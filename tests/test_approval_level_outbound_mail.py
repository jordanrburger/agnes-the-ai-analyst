from __future__ import annotations

from app.chat.approval_level import is_critical


def test_outbound_mail_tools_are_critical_and_reads_are_not():
    for prefix in ("mcp__host__", "mcp__agnes-foundation__", "mcp__agnes__gmail."):
        for tool in ("send_message", "forward", "reply", "create_filter"):
            assert is_critical(prefix + tool, {"to": "a@example.com"}) is True, prefix + tool
    assert is_critical("mcp__host__search_threads", None) is False
    assert is_critical("mcp__agnes__google_gmail_send_message", None) is True
    assert is_critical("mcp__agnes-foundation__issue_reply", None) is False
