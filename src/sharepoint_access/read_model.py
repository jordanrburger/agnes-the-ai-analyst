from __future__ import annotations

from typing import Literal

from app.switches import switch_value


def current() -> Literal["collection", "document"]:
    return "document" if switch_value("sharepoint_read_model") == "document" else "collection"
