"""``share_markdown``: an artifact's readable link as a titled Markdown link.

One builder for every surface that hands it out (the MCP tools and the CLI's
``--json``), so the title is escaped the same way everywhere: the title is
author-written text, and an unescaped ``]`` or ``(`` would let it rewrite the
link it labels.
"""

from __future__ import annotations

import re
from typing import Any

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+!|~])")


def markdown_label(text: str) -> str:
    """``text`` with every Markdown-special character backslash-escaped."""
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def with_share_markdown(row: Any) -> Any:
    """Adds ``share_markdown`` = ``[Title](share_url)`` to a row that has a readable link."""
    if isinstance(row, dict) and isinstance(row.get("share_url"), str) and row["share_url"]:
        label = markdown_label(" ".join(str(row.get("title") or "").split()) or "Artifact")
        row["share_markdown"] = f"[{label}]({row['share_url']})"
    return row


__all__ = ["markdown_label", "with_share_markdown"]
