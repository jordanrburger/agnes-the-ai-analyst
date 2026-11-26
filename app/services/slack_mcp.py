from __future__ import annotations

from typing import Any

from src.mcp_catalog import normalize_endpoint

SLACK_ENDPOINT = "https://mcp.slack.com/mcp"
_THREAD_PERMALINK_GUIDANCE = (
    "For a Slack message permalink, the channel ID follows /archives/. "
    "The p-prefixed path component is the message timestamp with the decimal point removed. "
    "For example, /archives/C123/p1700000000123456 is channel_id C123 and timestamp 1700000000.123456. "
    "If the link contains thread_ts, pass thread_ts as message_ts to read the parent thread, "
    "then locate the linked reply in the result by its exact path timestamp. "
    "Use a direct read for a permalink before trying keyword search."
)


def is_slack_source(source: dict[str, Any]) -> bool:
    return normalize_endpoint(source.get("url")).partition("?")[0] == SLACK_ENDPOINT


def description(source: dict[str, Any], row: dict[str, Any], base: str | None) -> str | None:
    if row.get("original_name") != "slack_read_thread" or not is_slack_source(source):
        return base
    if not base:
        return _THREAD_PERMALINK_GUIDANCE
    if _THREAD_PERMALINK_GUIDANCE in base:
        return base
    return f"{base.rstrip()}\n\n{_THREAD_PERMALINK_GUIDANCE}"
