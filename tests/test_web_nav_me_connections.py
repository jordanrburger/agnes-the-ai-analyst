"""The /settings/connections page must be reachable from the user dropdown menu.

Shipped in #919 (per-user MCP connections self-service) but never wired into
the header — users could only reach it by typing the URL. Same placement
contract as the AI Connector entry (user dropdown, not primary nav).

The contract covers BOTH chromes. The original guard asserted only the
default topnav render, so the rail redesign shipped without the entry and
/settings/connections went URL-only again on every ``AGNES_UI_LAYOUT=rail``
instance — the exact regression this file exists to prevent.
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
