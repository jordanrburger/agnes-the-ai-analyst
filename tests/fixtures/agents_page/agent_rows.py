"""The fixed set of synthetic agent rows both the recorder and the parity
test render — kept in ONE place so "before" and "after" never drift on the
INPUT, only on the template code under test.

Each row is what `_serialize` would hand the template before this task
(no `card` key) — the recorder renders these against the OLD `agents.html`
(no `card` reads at all); the parity test attaches a `card` via
`app.agents_model.build_agent_card` and renders the SAME rows against the
CURRENT `agents.html`. Comments call out which review finding each row
pins.
"""

from __future__ import annotations

ROWS: list[dict] = [
    {
        # A caller's own ready agent with a role, 2 tools, 1 knowledge item,
        # one non-base surface planned.
        "id": "a1",
        "slug": "sales",
        "name": "Sales",
        "role": "Answers revenue questions",
        "status": "ready",
        "knowledge": [{"id": "crm"}],
        "plugins": [{"id": "p1"}, {"id": "p2"}],
        "surfaces": {"web": True, "slack": True},
        "mine": True,
        "is_default": False,
    },
    {
        # A caller's own draft with no role/name yet, zero tools (Minor 5:
        # the singular/plural boundary at zero).
        "id": "a2",
        "slug": None,
        "name": "",
        "role": "",
        "status": "draft",
        "knowledge": [],
        "plugins": [],
        "surfaces": {"web": True},
        "mine": True,
        "is_default": False,
    },
    {
        # A caller's own agent with exactly ONE tool (Minor 5: the singular
        # "1 tool" boundary).
        "id": "a3",
        "slug": "one-tool",
        "name": "Solo",
        "role": "Does one thing",
        "status": "ready",
        "knowledge": [],
        "plugins": [{"id": "p1"}],
        "surfaces": {"web": True},
        "mine": True,
        "is_default": False,
    },
    {
        # The caller's OWN seeded default agent — "Default" tag, no Delete.
        "id": "a4",
        "slug": "default",
        "name": "Default",
        "role": "",
        "status": "ready",
        "knowledge": [],
        "plugins": [],
        "surfaces": {"web": True},
        "mine": True,
        "is_default": True,
    },
    {
        # A non-default agent shared into the caller's group — "Owned by
        # Dana", no Delete/Default tag.
        "id": "a5",
        "slug": "ops",
        "name": "Ops",
        "role": "Handles ops questions",
        "status": "ready",
        "knowledge": [{"id": "t1"}],
        "plugins": [],
        "surfaces": {"web": True},
        "mine": False,
        "is_default": False,
        "owner_name": "Dana",
    },
    {
        # THE regression case (Important 1): the DEFAULT agent shared into
        # the caller's group. Before this task: "Owned by Dana". A naive
        # `is_default`-first ownership computation renders "Default"
        # instead, which is the bug the coordinator's ruling fixes.
        "id": "a6",
        "slug": "default",
        "name": "Default",
        "role": "",
        "status": "ready",
        "knowledge": [],
        "plugins": [],
        "surfaces": {"web": True},
        "mine": False,
        "is_default": True,
        "owner_name": "Dana",
    },
    {
        # A shared row whose owner lookup came back empty (Minor 5): falls
        # back to "Shared with you", never a blank "Owned by ".
        "id": "a7",
        "slug": "orphaned",
        "name": "Orphaned",
        "role": "",
        "status": "ready",
        "knowledge": [],
        "plugins": [],
        "surfaces": {"web": True},
        "mine": False,
        "is_default": False,
    },
]
