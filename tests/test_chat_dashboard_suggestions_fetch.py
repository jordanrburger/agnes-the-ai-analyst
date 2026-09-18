"""OBSOLETE — kept as a skipped record of a design this merge retired.

This test pinned `chat_dashboard.js`'s own `GET /api/chat/suggestions` fetch
and its single-flight coalescing: the branch had switched the web `/chat`
empty state to fetch its starter chips from the server (spec §5.4), and two
callers (`initChatDashboard` at boot, chat.js after its sidebar sync) could
otherwise duplicate every card.

`origin/main` replaced that whole row while this branch was open. The
suggestions the page shows are now the SELECTED AGENT's own offerable
questions, resolved and gated server-side (`_chat_agent_reach` in
`app/web/router.py`) and embedded in the page, with only the two zero-data
product questions left client-side. `chat_dashboard.js` therefore performs no
fetch at all any more, and `updateDashboardSuggestions` takes the starters as
an argument — so there is no request left to coalesce and nothing here to
assert.

What the branch contributed survives where it is still a real surface:
``GET /api/chat/suggestions`` (`app/chat/suggestions.py`), its
``agnes chat suggestions`` CLI command and its MCP tool are untouched — the
desktop/CLI parity deliverable — and their own tests
(`tests/test_chat_suggestions.py`, `tests/test_chat_suggestions_parity.py`)
still cover them. Only the WEB page stopped being one of that endpoint's
callers.

Left skipped rather than deleted so the decision is visible in review: delete
this file if you agree the coalescing guard has no subject left.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.skip(
    reason="chat_dashboard.js no longer fetches /api/chat/suggestions — see this module's docstring"
)


def test_two_concurrent_callers_share_one_fetch_and_render_once() -> None:
    """Retired with the fetch it guarded (see the module docstring)."""
