"""The caller's "Suggested for you" chat starters (spec §5.4).

This module ports the selection logic that used to live entirely in
``app/web/static/js/chat_dashboard.js`` (the rail ``/chat`` empty-state
Dashboard) to the server, so the desktop client and any other future caller
get the same starter chips the web page shows, without re-implementing the
selection in a second language.

**What the JS did (frozen here, verbatim in content).** The module defined
four fixed task sets:

- ``TASKS`` — the four member starters on an instance that HAS data:
  ``summarize``, ``find-owner``, ``explain-metric``, ``compare-revenue``.
- ``ADMIN_TASKS`` — the four admin starters on an instance that HAS data:
  ``admin-who-sees-what``, ``admin-unreachable``, ``admin-definitions``,
  ``admin-try-as-analyst``. These ask about who can reach the data rather
  than about the numbers themselves — an admin's own governance questions.
- ``MEMBER_ZERO_TASKS`` — the two member starters when NOTHING is reachable:
  ``zero-what-is-here``, ``zero-get-access``. A member cannot connect a data
  source, so their route is asking whoever can.
- ``ADMIN_ZERO_TASKS`` — the two admin starters when NOTHING is reachable:
  ``zero-how-to-connect``, ``zero-what-possible``. An admin CAN act, so these
  starters are about connecting data rather than asking for access.

**The two inputs that pick between them**, both read off the caller's own
capability snapshot: ``tables_total`` (the caller's RBAC-scoped registered
table count) and ``is_admin``.

**The tri-state selection rule**, unchanged from the JS:

1. ``tables_total == 0`` → nothing is reachable, so the data starters in
   ``TASKS``/``ADMIN_TASKS`` could only apologise. Use the zero set, split by
   who can act on it: ``ADMIN_ZERO_TASKS`` for an admin, ``MEMBER_ZERO_TASKS``
   otherwise.
2. Otherwise, an admin gets ``ADMIN_TASKS``.
3. Otherwise (a member with data), ``TASKS``.

**The null-capabilities fallthrough**: ``tables_total`` absent (or the whole
snapshot absent/unparseable) means UNKNOWN, never EMPTY — the JS read
``_capabilities ? (_capabilities.tables_total || 0) : null`` and only matched
the zero branch on the literal value ``0``, so a ``None``/missing count falls
through to the normal (non-zero, non-admin-zero) set rather than accusing a
working workspace of being empty. This port preserves that: only an explicit
``tables_total == 0`` selects a zero set.

**Ordering**: items keep the source array's own order — the JS assigned
``priority = 10 + index`` for the empty-state ordering, but never re-sorted by
it, so the array order IS the display order. This port keeps that: the list
comprehension below walks the selected tuple in the order it is written.
There is no cap on the sets' sizes (each set here happens to hold two or four
items, but nothing truncates a larger one).

**Not stack-filtered.** The JS never filtered the four member/admin task
lists by the caller's Stack contents (skills, knowledge sources) — it only
branched on ``tables_total``/``is_admin``. The spec's "filtered to the
caller's stack" is satisfied here the same way: ``snapshot["tables_total"]``
is already the caller's own RBAC-scoped count (see
``app/web/router.py::_chat_capability_snapshot``), not a global figure, so
the selection is per-caller without a second, separate filtering step. No
extra filter is introduced in this module.

The capture-and-compare test (``tests/test_chat_suggestions_parity.py``)
against a frozen JS-output fixture is what holds all of the above true across
the migration — this module changes the SOURCE of the list, never its
content.

**Eligibility is dropped, deliberately.** Every JS task carried an
``available`` flag (render enabled vs. disabled-with-a-hint); in practice
every entry in every one of the four arrays was always ``True`` — no task
was ever conditionally disabled. This port does not carry the field at
all: every item this module returns is unconditionally actionable, and the
wire shape has no eligibility key for a future task to disable one without
first deciding what a disabled item on the wire should look like.
"""

from __future__ import annotations

from typing import Any

from app.auth_context import AuthContext
from app.instance_config import get_instance_brand_short

#: Semantic icon names. The catalog ships NAMES, not SVG: the web keeps its
#: inline sprites (`ICONS` in chat_dashboard.js) and the desktop draws its
#: own, so shipping markup would make one client's asset the wire format.
ICON_KEYS = ("doc", "person", "chart", "compare", "calendar", "chat", "bars", "search", "x")

_ACTION_PROMPT = "prompt"

#: The four member starters — id, label, icon, opener — copied verbatim from
#: chat_dashboard.js's TASKS so the migration changes the SOURCE of the list,
#: never its content. The capture-and-compare test is what holds that true.
_MEMBER_TASKS: tuple[dict[str, Any], ...] = (
    {
        "id": "summarize",
        "label": "Summarize a document",
        "icon": "doc",
        "description": "Key points from any document in your company knowledge",
        "text": (
            "Help me summarize a document from our company knowledge. Ask me which document and "
            "how I'd like it summarized (executive, key decisions, action items, or detailed), "
            "then find it and summarize it — and tell me if you can't find it."
        ),
    },
    {
        "id": "find-owner",
        "label": "Find an owner or expert",
        "icon": "person",
        "description": "Who owns — or knows the most about — a topic, dataset, or area",
        "text": (
            "Help me find who owns or knows the most about something. Ask me the topic, dataset, "
            "project, or area, then search our company knowledge and tell me who to talk to — "
            "separating confirmed owners from likely experts."
        ),
    },
    {
        "id": "explain-metric",
        "label": "Explain a metric or term",
        "icon": "chart",
        "description": "Grounded in your company's canonical definitions",
        "text": (
            "Help me understand a metric or term we use. Ask me which one, then explain it using "
            "our canonical definition (from the catalog), how it's calculated, and who owns it — "
            "and say if we don't have a company definition."
        ),
    },
    {
        "id": "compare-revenue",
        "label": "Compare revenue trends",
        "icon": "bars",
        "description": "Across products, regions, or time periods",
        "text": (
            "Help me compare revenue trends. Ask me the metric, whether to break it down by "
            "product, region, or time, and the time range — then run the numbers from our data "
            "and show the breakdown with sources."
        ),
    },
)

#: The four admin starters on an instance that HAS data — copied verbatim
#: from chat_dashboard.js's ADMIN_TASKS.
_ADMIN_TASKS: tuple[dict[str, Any], ...] = (
    {
        "id": "admin-who-sees-what",
        "label": "Who has access to which data?",
        "icon": "person",
        "description": "Which groups can reach each data package, and how many people that is",
        "text": (
            "Give me an access picture of this instance: which data packages exist, which groups "
            "are granted each one, and roughly how many people are in those groups. Check the "
            "real state rather than guessing, and tell me plainly if you cannot read some of it."
        ),
    },
    {
        "id": "admin-unreachable",
        "label": "What is shared with no one?",
        "icon": "search",
        "description": "Tables in no package and packages granted to no group — invisible to every analyst",
        "text": (
            "Find the things nobody can reach in this instance: registered tables that are in no "
            "data package, and packages that are granted to no group. Both are invisible to "
            "analysts. List what you find and say which fix each one needs — and if you cannot "
            "check, say so."
        ),
    },
    {
        "id": "admin-definitions",
        "label": "What are we missing definitions for?",
        "icon": "chart",
        "description": "Metrics people will ask about that have no canonical answer",
        "text": (
            "Look at what data is registered here and tell me which important metrics have no "
            "canonical definition in the catalog yet — the ones where two people would compute a "
            "different number. Do not invent definitions; just tell me where the gaps are."
        ),
    },
    {
        "id": "admin-try-as-analyst",
        "label": "What does a non-admin see?",
        "icon": "compare",
        "description": "This workspace from a member's side: what they can ask, and where they hit a wall",
        "text": (
            "Describe what someone on my team with ordinary (non-admin) access would find in "
            "this workspace right now — what they could ask about, and what they would hit a "
            "wall on. Base it on the real grants, not on what is theoretically installed."
        ),
    },
)

#: The two admin starters when nothing is reachable — copied verbatim from
#: chat_dashboard.js's ADMIN_ZERO_TASKS.
_ADMIN_ZERO_TASKS: tuple[dict[str, Any], ...] = (
    {
        "id": "zero-how-to-connect",
        "label": "How do I connect our data?",
        "icon": "doc",
        "description": "What {brand} needs from your warehouse, and in what order",
        "text": (
            "I am an admin setting this instance up and nothing is connected yet. Walk me "
            "through connecting our data: ask which system it lives in, then tell me what you "
            "need from me, what happens after the connection exists, and what I still have to do "
            "before anyone on my team can ask a question. Be concrete about the order."
        ),
    },
    {
        "id": "zero-what-possible",
        "label": "What will people be able to ask?",
        "icon": "chat",
        "description": "What {brand} can answer once data is connected",
        "text": (
            "Nothing is connected here yet. Explain what my team will be able to ask you once "
            "our data is connected and shared — the kinds of questions you can answer well, and "
            "the kinds you cannot. Be honest about the limits."
        ),
    },
)

#: The two member starters when nothing is reachable — copied verbatim from
#: chat_dashboard.js's MEMBER_ZERO_TASKS.
_MEMBER_ZERO_TASKS: tuple[dict[str, Any], ...] = (
    {
        "id": "zero-what-is-here",
        "label": "What is in this workspace?",
        "icon": "search",
        "description": "What exists here, and what you can reach",
        "text": (
            "I cannot reach any company data here yet. Tell me what this workspace contains, "
            "what I personally have access to, and what I would need access to before I can ask "
            "real questions about our numbers."
        ),
    },
    {
        "id": "zero-get-access",
        "label": "How do I get access?",
        "icon": "person",
        "description": "Who grants it, and what to ask them for",
        "text": (
            "I do not have access to any data here. Explain how access works in {brand} — who "
            "grants it, what the unit of access is called, and exactly what I should ask my "
            "admin for. Do not guess at a person's name unless you can find one."
        ),
    },
)


def _select(snapshot: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """Which set is honest for this caller — the JS rule, unchanged.

    `tables_total` absent means UNKNOWN, never empty: an unparseable snapshot
    is not evidence of an empty instance, so it falls through to the normal
    set rather than accusing a working workspace of being empty.
    """
    total = snapshot.get("tables_total")
    is_admin = bool(snapshot.get("is_admin"))
    if total == 0:
        return _ADMIN_ZERO_TASKS if is_admin else _MEMBER_ZERO_TASKS
    return _ADMIN_TASKS if is_admin else _MEMBER_TASKS


def build_suggestions(auth: AuthContext, snapshot: dict[str, Any]) -> dict[str, Any]:
    """The caller's suggested actions (spec §5.4).

    Filtering to the caller's own reach happens HERE, before any caching, and
    the result is never cached across users: `snapshot["tables_total"]` is the
    RBAC-scoped count `_chat_capability_snapshot` computed for THIS caller.

    `auth` is accepted (and required) for interface parity with the rest of
    the desktop/web IA parity port even though the current selection rule
    only reads `snapshot` — a future personalization pass (see the retired
    `TODO(personalization)` in chat_dashboard.js) may need the resolved
    identity without a second signature change.

    Every item's `sources` is `[]` BY CONSTRUCTION today, not a placeholder
    left unfilled (task-13 final-review M-5): the spec's own example shows a
    populated `sources` (e.g. `[{"kind": "data_package", "id": "crm"}]`),
    but the migration contract (spec §5.4 steps 1-3, `tests/
    test_chat_suggestions_parity.py`'s capture-and-compare) forbids changing
    the SELECTION while porting it off `chat_dashboard.js`, and that
    retired JS never carried per-source items either — there is nothing to
    port `sources` from yet. A caller (desktop or otherwise) must not key a
    cache, a "refresh after membership change" trigger, or any other
    behavior on this field being populated; it never is on the current
    selection rule.
    """
    del auth  # not read by the current selection rule; see docstring above.
    # `{brand}` in a task's description/text is resolved HERE, per request,
    # rather than baked into the module-level tuples above — a white-labeled
    # instance's configured brand must show up without a restart (the same
    # reason app.chat.runner.turn_stopped_no_answer_message() resolves it at
    # call time rather than at import). .format() is a no-op on a task with
    # no placeholder, so this is safe for every set, not just the zero ones.
    brand = get_instance_brand_short()
    return {
        "items": [
            {
                "id": task["id"],
                "label": task["label"],
                "icon": task["icon"],
                "description": task["description"].format(brand=brand),
                "action": {"kind": _ACTION_PROMPT, "text": task["text"].format(brand=brand)},
                "sources": [],
            }
            for task in _select(snapshot)
        ]
    }
