"""The declarative table behind the `named_browse_destinations` switch
(`app/switches.py`) — sibling of `app/web/admin_nav.py`, same discipline: one
source of truth that the rail, the routes, `_RAIL_DETAIL_BACK` and the legacy
redirects all read, so a label or an href can never drift between them.

Design: `docs/superpowers/specs/2026-09-23-named-browse-destinations-design.md`.

Each `Destination` is a real page: its own URL, its own rail row, its own
`library.html` heading (h1/lede/eyebrow), its own empty state, the Library
section keys it holds, and — for Marketplace only — a tab strip. The switch
does not change which template renders (every destination still renders
`library.html`, narrowed by `LibraryQuery.sections`); it changes which
destinations exist and what each one's URL points at. See `library.html`'s
`destination` context object and `app/web/router.py::_render_library`.

Agents and Activity center are listed here too, for the RAIL resolver only —
neither renders through `library.html` (Agents keeps its own page; Activity
center is `/me/activity`, `me_activity.html`, out of this module's scope
entirely — see the design doc's decision log), so their `sections`/`h1`/
`lede`/`empty_*`/`tabs` fields are unused and left at their defaults.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Destination:
    """One named browse destination.

    ``library_tab`` is the Knowledge/Capabilities bucket every one of this
    destination's sections shares (`app/library_model.py::_SECTION_TAB`) —
    every destination's sections happen to land in exactly one bucket, which
    is what lets `_render_library` set `library_active_tab` to it and avoid
    the section-level "wrong tab" hide the old two-tab strip used, without
    needing a new flag. Not consulted for a destination (Agents, Activity)
    that never renders `library.html`.
    """

    key: str
    label: str
    href: str
    rail_id: str
    icon: str
    #: Chrome-context flag name gating the rail row (e.g. ``can_agent_
    #: profiles``), or ``None`` when every signed-in caller sees it.
    gate: str | None
    sections: tuple[str, ...] = ()
    library_tab: str = "knowledge"
    h1: str = ""
    lede: str = ""
    empty_title: str = ""
    empty_body: str = ""
    #: What an ADMIN reads in the empty state instead of `empty_body` — the
    #: member copy says "ask an admin", which is the wrong sentence for the
    #: one reader who IS the admin.
    empty_body_admin: str = ""
    empty_actions: tuple[dict[str, str | bool], ...] = ()
    #: Tab keys this destination's OWN strip renders (e.g. ``("verified",
    #: "community")``) — real URLs (`?tab=<key>`), not the shared Knowledge/
    #: Capabilities segmented control. Empty means no tab strip at all.
    tabs: tuple[str, ...] = ()
    tab_labels: dict[str, str] = field(default_factory=dict)
    #: Which "+ Add" menu groups this page offers — `source` (connect a data
    #: source, admin), `tools` (connect a tool server, admin), `package` (new data package, admin),
    #: `apps` (publish external apps, admin), `build` (skill / plugin / agent
    #: template), `upload` (a private file), `agent` (build an agent). Empty
    #: means no "+ Add" button at all; unnarrowed /library shows every group.
    add_menu: tuple[str, ...] = ()
    #: Whether the Definitions strip (metrics + glossary) renders on this
    #: page. Data semantics belong to the data destination, not to skills or
    #: memory; unnarrowed /library keeps it regardless.
    show_definitions: bool = False
    #: Label of the page's create button — says what it does HERE ("+ Build" on
    #: Marketplace), never a generic verb the reader has to open to decode.
    add_label: str = "+ Add"
    default_view: str = "table"


MARKETPLACE = Destination(
    key="marketplace",
    label="Marketplace",
    href="/marketplace",
    rail_id="nav-marketplace",
    icon="marketplace",
    gate=None,
    sections=("skill", "plugin", "agent", "mcp_source"),
    library_tab="capabilities",
    h1="Marketplace",
    lede="Give your agents new superpowers. Skills, plugins and agent templates built by your organization and shared by colleagues — browse, then add what you need.",
    empty_title="Nothing in the marketplace yet",
    empty_body="Skills, plugins and agent templates your organization publishes or approves land here.",
    empty_actions=({"href": "/skills", "label": "Build your own"},),
    tabs=("verified", "community"),
    tab_labels={"verified": "Verified", "community": "Community"},
    add_menu=("build",),
    add_label="+ Build",
    default_view="grid",
)

DATA_PACKAGES = Destination(
    key="data_packages",
    label="Data packages",
    href="/data-packages",
    rail_id="nav-data-packages",
    icon="data_packages",
    gate=None,
    sections=("data_package", "recipe"),
    library_tab="knowledge",
    h1="Data packages",
    lede="Your next insight starts here. Governed data you can query, plus ready-made analyses on it, all in one place.",
    empty_title="No data packages yet",
    empty_body="Governed tables and the recipes that run on them reach you through a grant — an admin shares one with a group you're in.",
    empty_body_admin="You are the admin here: connect a data source, then create a data package and grant it to a group. Recipes — ready-made analyses on that data — join it on this page.",
    empty_actions=({"href": "/admin/data-sources", "label": "Connect a source", "admin_only": True},),
    add_menu=("source", "package"),
    add_label="+ New",
    show_definitions=True,
    default_view="grid",
)

MEMORY = Destination(
    key="memory",
    label="Memory",
    href="/memory",
    rail_id="nav-memory",
    icon="memory",
    gate=None,
    sections=("memory_domain",),
    library_tab="knowledge",
    h1="Memory",
    lede="Good knowledge gets better shared. The answers, decisions and how-tos your organization has written down, so nobody solves the same thing twice.",
    empty_title="Nothing in Memory yet",
    empty_body=(
        "Memory is the knowledge your organization has written down for its agents — "
        "answers, decisions and how-tos. It shows up here once an admin shares a "
        "memory collection with one of your groups. Not sure who that is? Ask on your team channel."
    ),
    empty_body_admin=(
        "Memory is the knowledge your organization has written down for its agents — "
        "answers, decisions and how-tos. You are the admin here: create a memory collection "
        "and share it with a group, and it appears on this page for everyone in that group."
    ),
    # Admins see the one action that fills this page; a member sees the copy alone.
    empty_actions=({"href": "/admin/improvement/items", "label": "Open corporate memory", "admin_only": True},),
    default_view="grid",
)

#: The on-state Library — narrowed to what the caller has and creates,
#: now that Marketplace/Data packages/Memory are their own destinations.
#: `empty_title` is deliberately unset: the page's own load-error /
#: not-granted / "your library is empty" branches already cover this
#: destination correctly (see `library.html`), so it falls through to them
#: rather than getting a fourth, redundant copy.
LIBRARY_NARROW = Destination(
    key="library",
    label="Library",
    href="/library",
    rail_id="nav-artefacts",
    icon="library",
    gate=None,
    sections=("files", "data_app"),
    library_tab="knowledge",
    h1="Library",
    lede="Your own shelf. Files you upload, the outputs your agents generate, and the collections you keep them in.",
    add_menu=("upload", "apps"),
    default_view="grid",
)

#: Rail-only entries — neither renders through `library.html`.
AGENTS = Destination(
    key="agents",
    label="Agents",
    href="/agents",
    rail_id="nav-agents",
    icon="agents",
    gate="can_agent_profiles",
)

ACTIVITY = Destination(
    key="activity",
    label="Activity center",
    href="/me/activity",
    rail_id="nav-activity",
    icon="activity",
    gate=None,
)

#: Every destination, keyed for lookup — including the two rail-only ones.
DESTINATIONS: dict[str, Destination] = {
    d.key: d for d in (MARKETPLACE, DATA_PACKAGES, MEMORY, LIBRARY_NARROW, AGENTS, ACTIVITY)
}

#: The three destinations that own a Library section — what `_detail_back`,
#: the `/library?section=` redirect table and `_render_library`'s trust-tab
#: filtering all resolve through. Order matters only for `section_owner`'s
#: linear scan; every section key belongs to exactly one of these three.
_SECTION_OWNERS: tuple[Destination, ...] = (MARKETPLACE, DATA_PACKAGES, MEMORY)


def section_owner(section: str) -> Destination | None:
    """Which named destination holds *section*, or ``None`` for a section
    that stays inside Library even when the switch is on (``files``,
    ``data_app``) or an unrecognised key."""
    for dest in _SECTION_OWNERS:
        if section in dest.sections:
            return dest
    return None


def rail_named_rows() -> tuple[Destination, ...]:
    """Marketplace, Data Packages and Memory, in the order the rail draws
    them — BEFORE Library (design doc §3.1), unlike the `rail_library_bands`
    rows they replace, which sit after it."""
    return (MARKETPLACE, DATA_PACKAGES, MEMORY)
