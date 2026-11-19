from __future__ import annotations

import re
from typing import Any

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+!|~])")


def markdown_label(text: str) -> str:
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def with_share_markdown(row: Any) -> Any:
    if isinstance(row, dict) and isinstance(row.get("share_url"), str) and row["share_url"]:
        label = markdown_label(" ".join(str(row.get("title") or "").split()) or "Artifact")
        row["share_markdown"] = f"[{label}]({row['share_url']})"
    return row


__all__ = ["markdown_label", "with_share_markdown"]
