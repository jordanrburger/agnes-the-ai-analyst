"""The Library page model — the row set the web page and (soon) the API share.

Extracted from ``app/web/router.py::library_page`` (spec: docs/superpowers/
specs/2026-09-15-desktop-web-ia-parity-design.md, principle 3 and section
5.1). ``build_library_model`` is the ONE builder of "what does this caller
have in their Library" — the web route calls it and renders the template
over ``model["library_sections"]`` / ``model["library_tabs"]`` exactly as
before the extraction; a later task puts ``GET /api/library`` and
``agnes library`` on top of the same function, through a serializer that
strips session-only fields.

Every row keeps its existing template keys (``title``, ``stack_pill``,
``type_key``, ...) AND carries the new structured blocks this module adds —
``owner``, ``sharing``, ``access``, ``backing``, ``detail_path``, ``key``,
``kind`` — so the template and a future API/CLI client read one row, never
two different projections of the same data.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from app.auth_context import AuthContext
from app.cursor import decode_key_cursor, encode_key_cursor
from app.web import vocabulary

logger = logging.getLogger(__name__)

def builtin_marketplace_label() -> str:
    """What a member reads for the marketplace bundled with every instance,
    wherever marketplaces are named beside the ones an admin registered.

    Named after THIS instance ("From <instance name>"), never after the
    product: a white-labelled instance is the only name its members know, and
    `get_instance_name` already falls back to the brand when the name was left
    at the shipped placeholder. Read per call, so a rename applies at once.
    """
    from app.instance_config import get_instance_name

    return f"From {get_instance_name()}"


# Artifact type facets for the /artefacts toolbar filter. A single-file
# artifact filters by its file's kind (so "Images", "Spreadsheets" etc. group
# naturally); a multi-file artifact is always a "Collection". Keys are stable
# filter tokens (emitted as data-type); labels are what the dropdown shows.
_ARTEFACT_TYPE_FACETS: dict[str, tuple[str, str]] = {
    "pdf": ("pdf", "PDF"),
    "doc": ("document", "Document"),
    "docx": ("document", "Document"),
    "txt": ("document", "Document"),
    "md": ("document", "Document"),
    "rtf": ("document", "Document"),
    "odt": ("document", "Document"),
    "csv": ("spreadsheet", "Spreadsheet"),
    "tsv": ("spreadsheet", "Spreadsheet"),
    "xls": ("spreadsheet", "Spreadsheet"),
    "xlsx": ("spreadsheet", "Spreadsheet"),
    "ods": ("spreadsheet", "Spreadsheet"),
    "ppt": ("presentation", "Presentation"),
    "pptx": ("presentation", "Presentation"),
    "png": ("image", "Image"),
    "jpg": ("image", "Image"),
    "jpeg": ("image", "Image"),
    "gif": ("image", "Image"),
    "svg": ("image", "Image"),
    "webp": ("image", "Image"),
    "heic": ("image", "Image"),
    "json": ("data", "Data"),
    "ndjson": ("data", "Data"),
    "parquet": ("data", "Data"),
}


def _file_ext(first_file: dict | None) -> str:
    """Lowercased extension for a stored file, from its recorded ``file_type`` or
    else from its filename. "" when neither carries one."""
    if not first_file:
        return ""
    ext = (first_file.get("file_type") or "").lower().lstrip(".")
    if not ext:
        fn = first_file.get("filename") or ""
        ext = fn.rsplit(".", 1)[-1].lower() if "." in fn else ""
    return ext


def _artefact_type(file_count: int, first_file: dict | None) -> tuple[str, str]:
    """(filter_key, label) for the type facet. Multi-file → Collection; a lone
    file → its extension's facet, falling back to a generic File."""
    if file_count != 1 or not first_file:
        return ("collection", "Collection")
    return _ARTEFACT_TYPE_FACETS.get(_file_ext(first_file), ("file", "File"))


def _artefact_format(first_file: dict | None) -> str:
    """The file's FORMAT as the Library's Name cell shows it — "PNG", "SVG",
    "PDF". This is what a file row prints where every other kind prints a
    description: for a file, "A private file — searchable by your agents." was
    boilerplate identical on every row, while the format is the one fact about a
    file the name may not already carry.

    Deliberately the concrete format, not `_artefact_type`'s facet label: the
    facet buckets svg/png/heic all as "Image", which the row's own glyph already
    conveys. "" when there is no extension to read, so the caller can fall back
    to the description rather than print an empty line. Bounded to a plausible
    extension (short, alphanumeric) so a dotted filename can't push an arbitrary
    slice of itself into the cell."""
    ext = _file_ext(first_file)
    return ext.upper() if ext and len(ext) <= 8 and ext.isalnum() else ""


# What a file's extraction state is CALLED on a Library row. `indexed` is
# deliberately absent: a healthy file is the overwhelming majority, and a row
# that says "indexed" on every line spends the slot on the one value that
# carries no information. Absence means fine; a label means look.
_INGEST_LABELS = {
    "pending": "Not indexed yet",
    "processing": "Indexing",
    "needs_review": "Needs review",
    "rejected": "Not indexed",
}


def _ingest_label(f: dict | None) -> str:
    """The row-level note for a file whose text your agents cannot search yet."""
    if not f:
        return ""
    return _INGEST_LABELS.get(f.get("processing_status") or "", "")


def _human_size(n: int) -> str:
    """Format bytes as a short human string. Mirrors the format used on
    the marketplace card meta line."""
    if not n:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}".replace(".0 ", " ")
        n /= 1024
    return f"{n:.1f} PB"


_SKILL_VISIBILITY: dict[str, tuple[str, str]] = {
    "approved": ("workspace", "Everyone"),
    "pending": ("private", "In review"),
    # 'hidden' is now the state the builder writes for "Private" access.
    "hidden": ("private", "Private"),
    "archived": ("private", "Archived"),
}

#: Tooltips for a membership the caller cannot drop. Two kinds of row reach
#: these — an auto-membership grant (data package / memory domain / recipe,
#: where the grant IS the membership) and the subset of plugin rows the
#: uninstall API refuses (``is_system`` or required-tier). Module constants
#: rather than literals at each site because they are the same sentence
#: making the same promise, and ``tests/test_web_library.py`` asserts them
#: verbatim so the shipped copy cannot drift from the spec.
_LOCKED_STACK_TOOLTIP = "Required by your admin — your agents get this automatically, and you cannot remove it."
_GRANTED_STACK_TOOLTIP = (
    "Granted to your group by your admin — your agents can already use it, and only an admin can change that."
)

#: The Access column asks ONE question — *can my agent use this* — and the
#: three kinds answer it differently, which is the honest shape of the
#: product rather than an inconsistency to paper over: a capability is the
#: caller's to add, granted data is the admin's to give. The old copy named
#: the MECHANISM instead ("Install", "Add to stack", "In stack"), which said
#: what the server does and left the reader to infer what they get. Named
#: once, because this column has already collected four spellings of one
#: state and every extra literal is how a fifth arrives.
_AGENT_ADD = vocabulary.ADD
_AGENT_REMOVE = vocabulary.REMOVE
# The resting states drop the possessive the ACTION keeps ("Add to my
# agents"): the action is a sentence about you, the state is a fact about the
# row, and repeating "your agents" on every line both clipped the 142px cell
# and said nothing the lede above the list has not already said.
_AGENT_HAS = vocabulary.HAS
_AGENT_CAN_QUERY = vocabulary.CAN_QUERY
_AGENT_ADD_TOOLTIP = vocabulary.ADD_TOOLTIP
_AGENT_HAS_TOOLTIP = vocabulary.HAS_TOOLTIP


def _library_row_base(
    *,
    item_id: str,
    kind: str,
    title: str,
    description: str,
    href: str,
    glyph: str,
    type_key: str,
    type_label: str,
    origin: str,
    origin_label: str,
    added_iso: str | None,
    owner_label: str,
    ownership: str,
    visibility: str,
    visibility_label: str,
    meta_text: str,
    share_type: str | None,
    extra_search: str = "",
    requirement: str = "optional",
    tags: list | None = None,
    owner_key: str | None = None,
) -> dict:
    """Assemble one Library row.

    Every kind (artifact / skill / agent) funnels through this so the table,
    the grid projection and the toolbar facets read the same field names
    regardless of which registry the item came from.

    ``share_type`` is the ``resource_grants`` resource type the Share dialog
    should PUT to, or ``None`` for a kind that isn't grant-shareable (skills —
    see ``app/services/library_sharing.py``).
    """
    return {
        "id": item_id,
        "kind": kind,
        # Stack state. "in_stack" = the default agent can already use this;
        # "available" = the caller can reach it but it isn't in their Stack.
        # EVERY row that can be filtered carries one of the two — a row with no
        # state would be silently dropped by the "In stack only" toggle while its
        # own pill claimed membership. The row renders the state as the
        # presence/absence of the "In stack" badge, so the filter never hides
        # anything for an invisible reason.
        "stack_state": "",
        "stack_title": "",
        # What the pill READS on the row, kept separate from ``stack_state`` so
        # the wording can differ from the filtered value. Empty → the template
        # falls back to "In stack".
        "stack_pill": "",
        # The VERB, per kind. One label ("Add to stack") used to sit on every
        # row while the click posted to four different endpoints meaning four
        # different things — install a skill, install a plugin, ask for a local
        # copy of granted data, pin a collection. A control has to name what it
        # does, so each kind supplies its own three words: the action, the
        # resting state once done, and the undo. Blank falls back to the old
        # stack vocabulary, which is still right for a collection.
        "stack_action": "",
        "stack_undo": "",
        # Membership the caller cannot drop — any group grant, whichever tier.
        # It reads the SAME "In stack" as any other member (it is one) and is
        # marked by a LOCK plus a tooltip naming who *can* remove it. The tier
        # is an attribute of the membership, not a different state, and the
        # separate Optional/Required facet is where the tier is filterable.
        # Driving the lock off this flag rather than off the pill's text keeps
        # the wording and the affordance independent; driving the FLAG off
        # droppability rather than off the tier is what keeps a non-removable
        # row from wearing the removable row's rest state.
        "stack_locked": False,
        # What Add/Remove writes to, and which of the two the caller may do.
        # Artifacts and store entities have different membership APIs, so the row
        # carries its own endpoint rather than the template guessing from `kind`.
        "stack_endpoint": "",
        "stack_addable": False,
        "stack_removable": False,
        "title": title,
        "description": description,
        "href": href,
        "glyph": glyph,
        "type_key": type_key,
        "type_label": type_label,
        "origin": origin,
        "origin_label": origin_label,
        "added_iso": added_iso,
        "owner_label": owner_label,
        "ownership": ownership,
        "visibility": visibility,
        "visibility_label": visibility_label,
        "meta_text": meta_text,
        "share_type": share_type,
        "shareable": share_type is not None,
        # Facet fields. ``requirement`` is the grant tier an admin set, shown
        # in the vocabulary every admin surface speaks: "required" (the API
        # enum) reads **Automatic** — in members' stacks without an add —
        # and everything else reads **Optional**. ``tags`` reuses
        # whatever the source registry already carries (data-package tags,
        # store-entity category) — no generic tagging table exists, so kinds
        # without tags simply never match a Tags filter. ``owner_key`` is the
        # stable value the Owner facet groups on (the label is what's shown).
        "requirement": requirement,
        "requirement_label": "Automatic" if requirement == "required" else "Optional",
        "tags": tags or [],
        "owner_key": owner_key or "",
        "search": " ".join(s for s in (title, description, type_label, owner_label, extra_search) if s).lower(),
    }


def _library_type_map(user: dict) -> list[dict]:
    """Node types with caller-scoped counts for the Knowledge tab's head.

    Fails soft on every axis, because this is a decoration on a page that
    must render without it: the `facts` feature can be off, the app-state
    backend can be DuckDB (the facts repo is PG-only under the A3 ratchet),
    and the graph can simply be empty. Any of those renders the Library
    exactly as it does today, with no type map — never a 500 on the
    caller's main inventory page.
    """
    try:
        from app.instance_config import feature_enabled_with_legacy

        if not feature_enabled_with_legacy("graph", "enabled", env_var="AGNES_GRAPH_ENABLED", default=False):
            return []
        from src.repositories import graph_repo

        counts = graph_repo().count_visible_nodes_by_type(user)
    except Exception:
        logger.debug("library: type map unavailable", exc_info=True)
        return []
    return [{"type": t, "count": n} for t, n in counts.items()]


def library_file_href(slug: str, file_id: str) -> str:
    """The Library's own per-file detail page path.

    THE one place ``/library/{slug}/f/{file_id}`` is spelled. A file's own
    row (below, which appends ``?from=library`` for its own back-arrow
    behavior) and any other caller that needs to link straight to a file's
    Library page — e.g. a search hit's ``open`` routing, spec §5.9 — build
    off this, so the path can never drift between the two call sites.
    """
    return f"/library/{slug}/f/{file_id}"


def _library_child_row(
    f: dict,
    col: dict,
    *,
    origin: str,
    owner_label: str,
    ownership: str,
    owner_key: str,
    visibility: str,
    stack_state: str,
    stack_title: str,
    stack_pill: str,
) -> dict:
    """One FILE row nested under its collection's folder row in the Library.

    Extracted from ``library_page``'s own loop because a second caller needs
    the identical dict: ``library_matching_file_rows`` renders the files a
    live Library search matched but the folder's peek did not include
    (#2141 item 2), and it renders them through the SAME ``library_row``
    macro. Two builders would have meant two answers to "what does a file row
    say about its sharing", which is not a question this page may answer
    twice.

    The collection-level facts (`origin`, owner, stack membership) are passed
    in rather than re-derived: they belong to the FOLDER, and a file inside it
    inherits them — Stack membership in particular is per collection, so a
    file claiming an independent state would be wrong, not merely redundant.
    ``visibility`` is the exception and is the file's OWN (per-file sharing is
    real and independent of the folder's).
    """
    from app.resource_types import ResourceType
    from app.services.artefact_access import VISIBILITY_LABELS

    ftype_key, ftype_label = _artefact_type(1, f)
    fsize = f.get("size_bytes")
    slug = col.get("slug") or ""
    created = f.get("created_at")
    child = _library_row_base(
        item_id=f["id"],
        kind="artifact",
        title=f.get("filename") or "Untitled file",
        description="",
        # Per-file detail page (files inside a folder had none). `?from=library`
        # is what tells that page the reader arrived from THIS list, so its
        # back arrow returns here (with the folder reopened) instead of to the
        # collection page they have never seen — see the crumb block in
        # library_file_detail.html.
        href=f"{library_file_href(slug, f['id'])}?from=library",
        glyph="doc",
        type_key="files",
        type_label=ftype_label,
        origin=origin,
        origin_label="Generated" if origin == "generated" else "Uploaded",
        added_iso=(created.isoformat() if created is not None else None),
        owner_label=owner_label,
        ownership=ownership,
        # A file's own sharing is independent of its folder's.
        visibility=visibility,
        visibility_label="",
        meta_text=_human_size(fsize) if fsize else "",
        share_type=ResourceType.CORPUS_FILE.value,
        owner_key=owner_key,
    )
    child["file_kind"] = ftype_key
    # A file inside a folder is titled by its FILENAME and carries no
    # description at all, so before this its second line was blank. It gets
    # the same format line as a loose file — the nested rows are files too,
    # and the retired Type column is where their format used to show.
    child["file_format"] = _artefact_format(f)
    child["format_keys"] = [child["file_format"]] if child["file_format"] else []
    # Whether the extraction pass actually got text out of this file. Only
    # surfaced when it is NOT `indexed`: a healthy file saying "indexed" on
    # every row is noise, but a file nobody can search is worth knowing about
    # without opening the collection page to find it.
    child["ingest_label"] = _ingest_label(f)
    child["file_id"] = f["id"]
    child["file_name"] = f.get("filename") or ""
    child["slug"] = slug
    child["is_folder"] = False
    # Stack membership is per collection, so a file inherits its folder's
    # state rather than claiming an independent one.
    child["stack_state"] = stack_state
    child["stack_title"] = stack_title
    child["stack_pill"] = stack_pill
    child["parent_id"] = col["id"]
    # Same vocabulary as every other row — read off the shared map rather than
    # restated here, which is how this slot came to hold a fourth spelling of
    # the same three states.
    child["visibility_label"] = VISIBILITY_LABELS.get(child["visibility"], VISIBILITY_LABELS["private"])
    return child


_SECTION_ORDER = [
    "data_package",
    "plugin",
    "skill",
    "agent",
    "recipe",
    # Loose files + collections-as-folders.
    "files",
    # Apps read AFTER the caller's own files — the same reading order they
    # had as a trailing block inside the Artifacts band, now carried by the
    # section order instead of by row order within one band.
    "data_app",
    "memory_domain",
]
#: Which TAB a section belongs to. The Library answers two questions that
#: a single flat list served badly: "what does this organization know"
#: (documents, governed data, memory, recipes, and the apps built on that
#: data — everything you read, query or open) and "what can my agent do"
#: (the three kinds that actually change an agent's behaviour). Anything
#: unlisted falls to Knowledge, which is the browse half.
_TAB_KNOWLEDGE = "knowledge"
_TAB_CAPABILITIES = "capabilities"
_SECTION_TAB = {
    "data_package": _TAB_KNOWLEDGE,
    "data_app": _TAB_KNOWLEDGE,
    "recipe": _TAB_KNOWLEDGE,
    "files": _TAB_KNOWLEDGE,
    "memory_domain": _TAB_KNOWLEDGE,
    "plugin": _TAB_CAPABILITIES,
    "skill": _TAB_CAPABILITIES,
    "agent": _TAB_CAPABILITIES,
}
#: Data apps used to land INSIDE the Files band (``_SECTION_OF``). They
#: have their own band now: an app is not an artifact the caller uploaded,
#: and the Files hint had to claim it was one. Their rows keep
#: ``type_key="data_app"`` either way, so the Type facet and the row label
#: are unaffected.


# Section headings name the CATEGORY, so they're plural regardless of how
# many rows are in them ("Skills", not "Skill"). Spelled out rather than
# suffixing "s" because several are irregular (PDFs, Memory, Data files).
_SECTION_LABELS = {
    # Documents, images and every other format share one section, with
    # collections nested inside it as folders — and hosted data apps as a
    # trailing block (_SECTION_OF): everything the caller or their agent
    # made, hence the umbrella name.
    "files": "Artifacts",
    "skill": "Skills",
    "plugin": "Plugins",
    "agent": "Agent templates",
    "recipe": "Recipes",
    "data_package": "Data packages",
    # The name this surface carries everywhere — the /semantic-layer page's
    # own title, the nav label, this section (#1844). "Definitions" was the
    # footer aside's name and is retired with it: it named the CONTENTS
    # (metrics, terms) while the section holds the documents those are
    # projected from.
    "data_app": "Apps",
    "memory_domain": "Memory",
}
#: One line per group, in the header beside the label — the same slot My
#: Stack uses to say why a group exists ("Optional resources you added.").
#: Now that the groups are bands inside ONE list rather than separate
#: tables, the label alone no longer has a heading's worth of space around
#: it to explain itself. Kept to a short clause; a group with no hint simply
#: renders none.
_SECTION_HINTS = {
    "files": "Files you upload and the outputs your agent generates.",
    "skill": "Skills built here.",
    "plugin": "Bundles of skills and commands.",
    # NOT "assistants": these are definitions, and the thing they define
    # is not running. Says both jobs, because installing one does both —
    # every agent gains the specialist, and you can start an agent of your
    # own from it (the row's second action).
    "agent": "Reusable role definitions. Install one and your agents gain a ready-made specialist — or start an agent of your own from it.",
    "recipe": "Prepared analyses you can run.",
    "data_package": "Governed data you can query.",
    "data_app": "Hosted apps running next to your data.",
    "memory_domain": "Curated organizational knowledge.",
}
#: Marker for a kind that will land INSIDE an existing section rather than
#: getting its own. Rendered by `group_toggle`, so the table and the grid
#: pick it up from one place.
#: "<kind> coming soon" badges, keyed by the section the kind will ship
#: INTO. Empty because the one entry it carried — "Data apps coming soon",
#: on the Files band — has shipped: apps now list inside that band,
#: and leaving the badge would have the same page list your apps and tell
#: you they do not exist yet (Devin Review on this PR). The mechanism stays
#: for the next kind; the badge is meant to delete itself when the kind
#: lands, which is what this is.
_SECTION_SOON: dict[str, str] = {}
_SECTION_SOON_TIP: dict[str, str] = {}
#: Each section wears the SAME accent its members' detail pages wear, so a
#: type is recognizable by colour before the label is read. Values are the
#: `--ds-kind-*` vocabulary the detail hero resolves through
#: (macros/_detail.html sets `--kind: var(--ds-kind-{kind})`), paired with
#: that kind's canonical glyph for the section heading.
_SECTION_KINDS = {
    "files": ("library", "library"),
    "skill": ("skill", "skill"),
    "plugin": ("plugin", "plugins"),
    # Colour stays the agent hue; the GLYPH is the template's own — the
    # band lists role definitions, not the running agents /agents holds.
    "agent": ("agent", "agent_template"),
    "recipe": ("recipe", "recipes"),
    "data_package": ("data", "data"),
    "data_app": ("app", "app"),
    "memory_domain": ("memory", "memory"),
}


def _section_rows(key: str, rows: list) -> list:
    """Row order inside one section.

    Files is the only mixed section: collections (folders) and loose files
    share it, so the folders come FIRST as their own block — the reader sees
    the containers before the loose contents, and the drop targets are all
    in one place. Everything else keeps the global recency order.

    Data apps had a third block here while they lived inside this band;
    they have their own section now, so folders-then-loose is the whole
    rule.
    """
    if key != "files":
        return rows
    folders = [r for r in rows if r.get("is_folder")]
    loose = [r for r in rows if not r.get("is_folder")]
    return folders + loose


#: The tab bar itself — one entry per tab, in reading order, each with the
#: number of top-level rows behind it (a folder counts once, matching the
#: section counts). A tab with nothing in it still renders: the pair is the
#: page's structure, and hiding one would make the remaining tab look like
#: a stray control. The labels are the two questions the page answers.
_TAB_LABELS = [(_TAB_KNOWLEDGE, "Knowledge"), (_TAB_CAPABILITIES, "Capabilities")]


#: Label a locked Remove control wears when the membership belongs to the
#: admin, not the caller (spec 5.1, decision 4). A module constant beside the
#: tooltips above, for the same reason they are: the wording is asserted
#: verbatim by tests and must not grow a second spelling at a second call site.
LOCKED_LABEL = "Required by your admin"

#: The closed `actions.*.reason` vocabulary (spec 5.1). Constants, because the
#: CLI renders a hint per reason and the desktop switches on them: a fifth
#: spelling of "already in" is how a client silently stops matching.
REASON_ALREADY_MEMBER = "already_member"
REASON_NOT_MEMBER = "not_member"
REASON_REQUIRED_BY_ADMIN = "required_by_admin"
REASON_ADMIN_ONLY = "admin_only"
REASON_UNSUPPORTED_KIND = "unsupported_kind"
REASON_INTERACTIVE_SESSION_REQUIRED = "interactive_session_required"

#: The Library's own row vocabulary (`type_key`, from `_library_row_base`)
#: is not the spec's wire `kind`: every kind matches except agent templates,
#: whose `type_key` is the ambiguous `"agent"` (spec 5.1: *"`kind`
#: distinguishes `agent_template` from a runnable agent (which never appears
#: in Library)"* — `"agent"` is exactly the spelling that must not be
#: ambiguous). Computed once per row and reused by every structured block
#: and by `LIBRARY_DISPATCH`'s own keys below, so the wire value, the
#: dispatch lookup and `key`/`backing` can never name three different kinds
#: for the same row.
_WIRE_KIND_OVERRIDES = {"agent": "agent_template"}


def _wire_kind_for(type_key: str) -> str:
    return _WIRE_KIND_OVERRIDES.get(type_key, type_key)


#: Backing service per wire kind — normative for `agnes library add|remove`
#: (spec 5.1) and for this extraction. `add`/`remove` are (method,
#: path-template) or None when the kind has no membership action at all.
#: Keyed by the WIRE kind (`_wire_kind_for`), matching the spec's own
#: dispatch table exactly — `"agent_template"`, not the row's internal
#: `type_key` spelling `"agent"`.
LIBRARY_DISPATCH: dict[str, dict] = {
    "data_package": {
        "service": "stack",
        "add": ("POST", "/api/stack/subscribe"),
        "remove": ("DELETE", "/api/stack/subscription/{type}/{id}"),
    },
    "memory_domain": {
        "service": "stack",
        "add": ("POST", "/api/stack/subscribe"),
        "remove": ("DELETE", "/api/stack/subscription/{type}/{id}"),
    },
    "files": {
        "service": "stack_artefacts",
        "add": ("POST", "/api/stack/artefacts/{id}"),
        "remove": ("DELETE", "/api/stack/artefacts/{id}"),
    },
    "data_app": {"service": "data_apps", "add": None, "remove": None},
    "recipe": {
        "service": "recipes",
        "add": ("POST", "/api/stack/subscribe"),
        "remove": ("DELETE", "/api/stack/subscription/{type}/{id}"),
    },
    "skill": {
        "service": "marketplace",
        "add": ("POST", "/api/store/entities/{id}/install"),
        "remove": ("DELETE", "/api/store/entities/{id}/install"),
    },
    "plugin": {
        "service": "marketplace",
        "add": ("POST", "/api/marketplace/curated/{marketplace_id}/{plugin_name}/install"),
        "remove": ("DELETE", "/api/marketplace/curated/{marketplace_id}/{plugin_name}/install"),
    },
    "agent_template": {
        "service": "marketplace",
        "add": ("POST", "/api/store/entities/{id}/install"),
        "remove": ("DELETE", "/api/store/entities/{id}/install"),
    },
}


def _owner_block(row: dict) -> dict:
    """The Owner cell as structured data (spec 5.1).

    Derived from the same ``ownership`` / ``owner_label`` fields every row
    already carries via `_library_row_base` — never a second lookup, so the
    text a reader sees and the ``owner.kind`` a client branches on cannot
    disagree.
    """
    from app.api.store import ORGANIZATION_PUBLISHER_LABEL

    ownership = row.get("ownership")
    owner_label = row.get("owner_label") or ""
    if ownership in ("mine", "shared_by_me"):
        return {"kind": "me", "label": owner_label or "You", "name": None, "is_me": True}
    if owner_label == ORGANIZATION_PUBLISHER_LABEL:
        return {"kind": "organization", "label": owner_label, "name": None, "is_me": False}
    if owner_label == "Your workspace":
        return {"kind": "workspace", "label": owner_label, "name": None, "is_me": False}
    return {"kind": "user", "label": owner_label, "name": owner_label or None, "is_me": False}


def _sharing_block(row: dict) -> dict:
    """The Sharing cell as structured data (spec 5.1).

    Derived from the same ``visibility`` field the template renders
    (``collection_visibility`` / `_SKILL_VISIBILITY` / the per-kind
    visibility computed above) — `workspace` reads "everyone"; `shared`
    reads "group" when the caller is the sharer and "shared_with_me" when
    the caller is the recipient (the two directions the same `visibility`
    value covers); `private` reads "private".
    """
    visibility = row.get("visibility")
    ownership = row.get("ownership")
    if visibility == "workspace":
        return {"kind": "everyone", "label": row.get("visibility_label") or "Everyone"}
    if visibility == "shared":
        if ownership in ("mine", "shared_by_me"):
            return {"kind": "group", "label": row.get("visibility_label") or "Specific groups"}
        return {"kind": "shared_with_me", "label": row.get("visibility_label") or "Shared with you"}
    return {"kind": "private", "label": row.get("visibility_label") or "Private"}


def _access_block(row: dict, auth: AuthContext, *, wire_kind: str) -> dict:
    """The Access cell as structured data (spec 5.1, decision 4).

    Derived from the SAME `stack_*` fields the template renders, so the pill a
    reader sees and the `actions` a client acts on cannot disagree. Keyed by
    `wire_kind` (`_wire_kind_for` — see `LIBRARY_DISPATCH`'s own docstring
    for why, not the row's legacy `type_key`/`kind` fields).

    `auth` narrows the answer for a credential that cannot actually perform
    the mutation: an agent-scoped run (`CREDENTIAL_AGENT_PAT`) is a
    RESTRICTION of its owner's authority (C2.2) with no browser and no
    interactive session behind it, so it must never appear able to change
    the OWNER's Library membership on its own initiative — the same "never
    an elevation, and no ambient authority to act for the human" rule
    `AuthContext.build_auth_context` already applies to admin status. A
    stack-scoped or full-surface PAT (`agnes init`'s own default credential,
    and the CLI's `agnes library add`) performs these same mutations
    routinely today and is NOT narrowed here — principle 3's "documented,
    tested subset" is about credentials that genuinely cannot act, not
    every credential short of a browser session.
    """
    from app.auth_context import CREDENTIAL_AGENT_PAT

    member = bool(row.get("stack_state") == "in_stack")
    dispatch = LIBRARY_DISPATCH.get(wire_kind)
    # A row's own `requirement` field defaults to "optional" even for kinds
    # with no admin-set tier at all (files, skills, agent templates) — so
    # "required" always means a real admin mandate, but "optional" alone
    # cannot tell "available, not yet added" apart from "no tier concept
    # here". Only the grant-backed kinds in LIBRARY_DISPATCH have one.
    if row.get("requirement") == "required":
        requirement = "required"
    elif dispatch is not None and dispatch.get("add") is not None:
        requirement = "available"
    else:
        requirement = "none"
    if dispatch is None or dispatch.get("add") is None:
        add = {"available": False, "reason": REASON_UNSUPPORTED_KIND, "label": None}
        remove = {"available": False, "reason": REASON_UNSUPPORTED_KIND, "label": None}
    elif auth.credential == CREDENTIAL_AGENT_PAT:
        add = {"available": False, "reason": REASON_INTERACTIVE_SESSION_REQUIRED, "label": None}
        remove = {"available": False, "reason": REASON_INTERACTIVE_SESSION_REQUIRED, "label": None}
    else:
        add = (
            {"available": False, "reason": REASON_ALREADY_MEMBER, "label": None}
            if member
            else {
                "available": bool(row.get("stack_addable")),
                "reason": None if row.get("stack_addable") else REASON_ADMIN_ONLY,
                "label": row.get("stack_action") or None,
            }
        )
        remove = (
            {
                "available": bool(row.get("stack_removable")),
                "reason": None if row.get("stack_removable") else REASON_REQUIRED_BY_ADMIN,
                "label": row.get("stack_undo") or (LOCKED_LABEL if row.get("stack_locked") else None),
            }
            if member
            else {"available": False, "reason": REASON_NOT_MEMBER, "label": None}
        )
    return {
        "member": member,
        "requirement": requirement,
        "label": row.get("stack_pill") or None,
        "actions": {"add": add, "remove": remove},
    }


#: Default/max page size for `GET /api/library` (Task 2) and `agnes library
#: list`. Not applied to the web page's own call, which asks for every row
#: (see `LibraryQuery.limit`'s docstring) so the rendered page is unaffected
#: by paging introduced for the API/CLI surface.
LIBRARY_DEFAULT_PAGE_SIZE = 50
LIBRARY_MAX_PAGE_SIZE = 200


@dataclass(frozen=True)
class LibraryQuery:
    """One caller's request against the Library — the shape `GET /api/library`
    (Task 2) and `agnes library list` will both parse into, and what the web
    route also constructs (with everything at its default) so both callers
    of `build_library_model` speak one query language.
    """

    tab: str | None = None
    section: str | None = None
    #: A NAMED-BROWSE-DESTINATION narrowing (`app/web/browse_destinations.py`)
    #: — the set of section keys this page is allowed to hold at all, applied
    #: to `library_sections`/`library_tabs` (what the web route renders), not
    #: only to the API's per-request `tabs[].sections[]`. Empty means no
    #: narrowing — every section the caller is authorized to see, exactly
    #: today's behavior. Distinct from `section` (singular): that one selects
    #: ONE section within an unnarrowed page (a detail page's "back" link,
    #: `?section=` on `/library`); this one changes what the PAGE ITSELF is
    #: (a destination's own URL holds only its own kinds). Validated against
    #: `_SECTION_ORDER`, same as `section`.
    sections: tuple[str, ...] = ()
    query: str = ""
    filters: tuple[str, ...] = ()
    sort: str | None = None
    in_stack: bool = False
    #: 0 means "no cap" — the value the web route passes, since the page
    #: renders every row it is authorized to see with no pagination UI.
    #: Task 2's API/CLI default to `LIBRARY_DEFAULT_PAGE_SIZE` when the
    #: caller does not specify one; this dataclass does not bake that
    #: default in because the web caller's own default must stay unbounded.
    limit: int = 0
    cursor: str | None = None
    #: Single-row lookup: the `"<type_key>:<id>"` key of the ONE row the
    #: caller wants (`app.api.library._resolve_row`, behind `GET/POST/DELETE
    #: /api/library/{kind}/{item_id}`). Narrows the flattened result to that
    #: row and skips the work only a LISTING needs — the Definitions strip,
    #: which costs an accessible-tables resolution plus a metric sweep and
    #: which no single-row caller reads. Not a filter a client can pass: it
    #: is set by that one internal caller, which is why it takes a row key
    #: rather than a user-facing vocabulary.
    only_key: str | None = None


#: The Library cursor's parts: the query fingerprint, then the position —
#: section key, section rank, index inside the section, the row's own unique
#: `key`, and its value under the ACTIVE sort. Named once because
#: `app.cursor.decode_key_cursor` refuses a cursor of a different width,
#: which is what retires an older build's cursors instead of silently
#: misreading them.
LIBRARY_CURSOR_PARTS = 6


def library_cursor_scope(query: LibraryQuery) -> str:
    """A short fingerprint of everything that SHAPES the result set.

    A cursor is a position inside one particular ordered list. Replaying it
    against a differently filtered or sorted Library is not a continuation
    at all, so the fingerprint travels inside the cursor and a mismatch is
    refused (Devin Review on #2529, round 7). `limit` is deliberately NOT
    part of it: changing the page size does not change the list, only how
    much of it a request takes.
    """
    import hashlib

    shape = "\x1e".join(
        [
            query.tab or "",
            query.section or "",
            query.query or "",
            ",".join(sorted(query.filters or ())),
            query.sort or "",
            "1" if query.in_stack else "0",
        ]
    )
    return hashlib.sha256(shape.encode()).hexdigest()[:12]


class InvalidLibraryCursorError(ValueError):
    """`LibraryQuery.cursor` is not a position in THIS list.

    Raised for every way a cursor can be wrong — corrupt base64, the wrong
    kind of cursor, the wrong number of fields, coordinates that are not
    numbers, an empty row key, or a fingerprint from a differently shaped
    query. An opaque token fails CLOSED (Devin Review on #2529, round 8):
    silently restarting at page one is the one answer a paging client
    cannot detect, and it re-serves rows it has already processed.
    `GET /api/library` turns this into the typed `400 invalid_cursor` every
    other paged route in this family answers with.
    """


def decode_library_cursor(cursor: str | None, query: LibraryQuery) -> tuple[str, int, int, str, str] | None:
    """The validated position in `cursor`, or `None` when there is none.

    One decoder for both callers — the route (which turns a failure into
    `400 invalid_cursor` before any row work happens) and
    `build_library_model` (which must not be handed a half-checked tuple) —
    so there is no shape the two disagree about.
    """
    if not cursor:
        return None
    try:
        key = decode_key_cursor(cursor, parts=LIBRARY_CURSOR_PARTS)
    except ValueError as exc:
        raise InvalidLibraryCursorError("malformed cursor") from exc
    if key is None:
        return None
    scope, section_key, section_rank_raw, index_raw, row_key, sort_value = key
    if scope != library_cursor_scope(query):
        raise InvalidLibraryCursorError("cursor was issued for a different query")
    if not section_key or not row_key:
        raise InvalidLibraryCursorError("malformed cursor")
    try:
        section_rank, index_in_section = int(section_rank_raw), int(index_raw)
    except ValueError as exc:
        raise InvalidLibraryCursorError("malformed cursor") from exc
    if section_rank < 0 or index_in_section < 0:
        raise InvalidLibraryCursorError("malformed cursor")
    return (section_key, section_rank, index_in_section, row_key, sort_value)


class UnsupportedLibraryQueryError(ValueError):
    """`LibraryQuery.filters`/`.sort` named something outside the closed
    vocabulary. Raised rather than silently ignored (ruling c, fix round 1)
    — a caller that believes it filtered/sorted and got unfiltered,
    unsorted data back is a correctness bug, not a graceful degradation.
    Task 2's API/CLI layer turns this into a typed 400."""


@dataclass(frozen=True)
class LibraryRowModel:
    """One Library row for two audiences at once (ruling b, fix round 1).

    `wire` holds EXACTLY the spec 5.1 row fields (`key`, `kind`, `id`,
    `backing`, `name`, `description`, `owner`, `sharing`, `access`,
    `detail_path`) — what Task 2's API serializer emits to a PAT/CLI caller,
    and no more. `page` holds everything else: the template-only vocabulary
    (`stack_endpoint`, `stack_body`, `owner_key`, the legacy `kind` field,
    `search`, `children`, ...) that `library_page` needs to render
    `library.html` unchanged, and that Task 2's serializer must never
    forward to a caller who only asked for the Library.
    """

    wire: dict
    page: dict


#: The Library's own row vocabulary, in the shape `_owner_block`,
#: `_sharing_block` and `_access_block` all key on. Reused here so the
#: `query`/`filters`/`sort`/`in_stack` predicates below read the identical
#: fields the structured blocks and the template already agree on, rather
#: than a second, possibly-drifting reading of "is this row a member".
def _row_matches_text(c: dict, text: str) -> bool:
    """Case-insensitive substring match on name/description (spec 5.1
    `query`)."""
    if not text:
        return True
    needle = text.lower()
    return needle in (c.get("title") or "").lower() or needle in (c.get("description") or "").lower()


#: `filters` closed vocabulary (spec 5.1): `kind=<k>` (the wire kind —
#: `_wire_kind_for`), `not_added` (stack_state != in_stack), `yours`
#: (the caller's own — mine or shared_by_me), `shared` (came from
#: someone/something else — shared_with_me or admin_visible).
_FIXED_FILTER_TOKENS = ("not_added", "yours", "shared")


def _validate_filter_token(token: str) -> None:
    """Raises for a `filters` token outside the closed vocabulary.

    Called ONCE per token, up front (`_validate_query`), independent of any
    row — never folded into a per-row predicate. A per-row check can be
    short-circuited by `all()`/an empty candidate set, which is exactly the
    failure mode that let an unsupported filter silently return an empty
    result instead of raising (N2, fix round 2).

    `kind=<v>` is checked against `LIBRARY_DISPATCH`'s own keys — the exact
    wire-kind vocabulary (`data_package`, `memory_domain`, `files`,
    `data_app`, `recipe`, `skill`, `plugin`, `agent_template`) — rather than
    accepted unconditionally: a caller filtering on a kind that does not
    exist got an unfiltered result back, indistinguishable from "matched
    everything" (D1, ledger fix round 2)."""
    if token in _FIXED_FILTER_TOKENS:
        return
    if token.startswith("kind="):
        kind = token.split("=", 1)[1]
        if kind in LIBRARY_DISPATCH:
            return
        raise UnsupportedLibraryQueryError(
            f"unsupported_filter:{token} (allowed kinds: {', '.join(sorted(LIBRARY_DISPATCH))})"
        )
    raise UnsupportedLibraryQueryError(
        f"unsupported_filter:{token} (allowed: {', '.join(_FIXED_FILTER_TOKENS)}, kind=<kind>)"
    )


def _row_matches_filter(c: dict, token: str) -> bool:
    """Assumes `token` already passed `_validate_filter_token` — this is
    the per-row predicate, not the validity check."""
    if token == "not_added":
        return c.get("stack_state") != "in_stack"
    if token == "yours":
        return c.get("ownership") in ("mine", "shared_by_me")
    if token == "shared":
        return c.get("ownership") in ("shared_with_me", "admin_visible")
    return c.get("_wire_kind") == token.split("=", 1)[1]


#: `sort` closed vocabulary (spec 5.1 / the desktop-plan cross-plan
#: contract in progress.md): exactly these eight keys, nothing else.
_SORT_KEY_FNS: dict[str, Any] = {
    "recently_added": lambda c: c.get("added_iso") or "",
    "oldest_first": lambda c: c.get("added_iso") or "",
    "name_asc": lambda c: (c.get("title") or "").lower(),
    "name_desc": lambda c: (c.get("title") or "").lower(),
    "owner_asc": lambda c: (c.get("owner_label") or "").lower(),
    "owner_desc": lambda c: (c.get("owner_label") or "").lower(),
    "sharing_asc": lambda c: (c.get("visibility_label") or "").lower(),
    "sharing_desc": lambda c: (c.get("visibility_label") or "").lower(),
}
_SORT_REVERSE: dict[str, bool] = {
    "recently_added": True,
    "oldest_first": False,
    "name_asc": False,
    "name_desc": True,
    "owner_asc": False,
    "owner_desc": True,
    "sharing_asc": False,
    "sharing_desc": True,
}


def _validate_sort(sort: str | None) -> None:
    """Raises for a `sort` value outside the closed vocabulary. Called
    ONCE, up front (`_validate_query`) — never only inside the per-section
    loop, which runs zero times (and so never validates anything) for a
    caller whose result set happens to be empty (N2, fix round 2)."""
    if sort is not None and sort not in _SORT_KEY_FNS:
        raise UnsupportedLibraryQueryError(f"unsupported_sort:{sort} (allowed: {', '.join(_SORT_KEY_FNS)})")


def _stable_section_rank(tab_key: str, section_key: str) -> int:
    """A section's position in the CANONICAL order — the same number this
    request and the next one compute for it.

    The cursor carries this rank so a section that empties out between pages
    cannot renumber the ones after it (Devin Review on #2529, round 14: the
    rank used to be the index into the current NON-EMPTY sections, so
    deleting every row of an earlier section shifted the later ones down and
    a cursor from the old numbering found nothing greater than its own rank
    — the rest of the Library simply stopped being delivered).

    Derived from the closed vocabularies only (`_TAB_LABELS`,
    `_SECTION_ORDER`), never from what happens to be populated. A section key
    outside `_SECTION_ORDER` cannot occur through `LibraryQuery`
    (`_VALID_SECTIONS` is that same list) and ranks last within its tab.
    """
    tab_i = next((i for i, (k, _label) in enumerate(_TAB_LABELS) if k == tab_key), len(_TAB_LABELS))
    try:
        sec_i = _SECTION_ORDER.index(section_key)
    except ValueError:
        sec_i = len(_SECTION_ORDER)
    return tab_i * (len(_SECTION_ORDER) + 1) + sec_i


#: One page of the store-entity sweep. The repository pages `(items,
#: total)`; this is how much of it the Library asks for at a time.
_STORE_PAGE_SIZE = 1000


def _granted_store_entity_ids(auth: AuthContext) -> frozenset[str]:
    """Store entities this caller reaches through a `store_entity` GRANT.

    The third leg of the Store's own visibility rule (public approval OR
    ownership OR grant) — `app/api/store.py`'s listing resolves it with
    `granted_store_entity_ids`, and this calls that same reader rather than
    re-deriving the grant set (Devin Review on #2529, round 14: the Library
    supplied only the first two legs, so a private item shared with a group
    was absent from list/show/add/remove while its detail and install guards
    accepted that group's members).

    A RESTRICTED principal answers from its own live intersection instead:
    that is the authority it actually holds this request, and resolving the
    driving human's grants would hand an agent more than its scope.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType

    if isinstance(auth.user, PRINCIPAL_TYPES):
        return frozenset(auth.user.intersection.get(ResourceType.STORE_ENTITY.value, frozenset()))
    if not auth.account_id:
        return frozenset()
    from app.auth.access import granted_store_entity_ids

    return granted_store_entity_ids(auth.account_id)


def usage_text(active: int, calls: int, installed: int) -> str:
    """The one-line usage summary a Marketplace card and its table cell print —
    the same three numbers, in the same order, as the detail page's telemetry
    chip ("N active · N calls · N installed", last 30 days)."""
    if not (active or calls or installed):
        return "No usage yet"
    return f"{active} active · {calls} call{'s' if calls != 1 else ''} · {installed} installed"


def _attach_marketplace_usage(items: list[dict]) -> None:
    """Give every skill/plugin/agent-template row its 30-day usage.

    Two bulk reads per source at most — the same `invocation_stats` rollup and
    curated stack counts `GET /api/marketplace/items` already renders its cards
    from — so the cost is fixed per page, never per row. A source with no row
    on the page is not read at all. A failed read leaves the rows without a
    usage line rather than printing zeros that would claim "nobody uses this".
    """
    keyed = [row for row in items if row.get("_usage_key")]
    sources = {row["_usage_key"][0] for row in keyed}
    stats: dict[str, dict] = {}
    curated_counts: dict = {}
    try:
        from src.repositories import reports_repo

        for source in sources:
            stats[source] = reports_repo().invocation_stats(source)
        if "curated" in sources:
            from app.api.marketplace import _load_curated_stack_counts

            curated_counts = _load_curated_stack_counts()
    except Exception as e:
        logger.warning("/library: could not load marketplace usage: %s", e)
        for row in keyed:
            row.pop("_usage_key", None)
        return
    for row in keyed:
        source, name, extra = row.pop("_usage_key")
        stat = stats.get(source, {}).get(name, {}) if name else {}
        installed = extra if source == "flea" else int(curated_counts.get(extra, 0))
        active = int(stat.get("distinct_users_30d") or 0)
        calls = int(stat.get("invocations_30d") or 0)
        row["usage"] = {"active_30d": active, "calls_30d": calls, "installed": installed}
        row["usage_text"] = usage_text(active, calls, installed)


def _all_store_entities(entity_type: str, uid: str, granted_ids: frozenset[str] = frozenset()) -> list[dict]:
    """EVERY store entity of `entity_type` this caller may see.

    The sweep used to take one page of 1 000 and throw the `total` away
    (Devin Review on #2529, round 13), so on an instance with more than that
    the rest simply were not in the Library — and, because
    `app.api.library._resolve_row` rebuilds the same list, `show`/`add`/
    `remove` answered "not found" for them too. The page is a repository
    detail, not a limit on what the caller owns or was granted.

    Pages on the repository's own `(items, total)` contract and stops on the
    total, a short page, or a page that adds nothing — the last two are
    belt-and-braces so a repository that ever reported a stale `total`
    cannot spin this loop.
    """
    from src.repositories import store_entities_repo

    out: list[dict] = []
    skip = 0
    while True:
        page, total = store_entities_repo().list(
            type=entity_type,
            visibility_status=["approved"],
            include_owner_id=uid,
            # The grant leg — same escape hatch `app/api/store.py`'s listing
            # passes for the same reason.
            include_ids=sorted(granted_ids) or None,
            skip=skip,
            limit=_STORE_PAGE_SIZE,
        )
        if not page:
            return out
        out.extend(page)
        if len(page) < _STORE_PAGE_SIZE or len(out) >= int(total or 0):
            return out
        skip += len(page)


def _sort_rows(rows: list, sort: str | None) -> list:
    """Assumes `sort` already passed `_validate_sort`.

    The row's own `key` closes the order (Devin Review on #2529, round 11):
    `sorted` is stable, so rows that tie on the sort value keep whatever
    order they arrived in — which is not a total order, and a keyset cursor
    over a non-total order can skip or repeat a row inside a tie group. With
    the key as the tiebreak the emitted order is exactly the order
    `_resume_index` compares against.
    """
    if sort is None:
        return rows
    fn = _SORT_KEY_FNS[sort]
    return sorted(rows, key=lambda c: (fn(c), str(c.get("key") or "")), reverse=_SORT_REVERSE[sort])


def _row_sort_value(row: dict, sort: str | None) -> str:
    """The row's position value under the ACTIVE sort — what the cursor
    carries so the next page resumes after the boundary's ORIGINAL place in
    the order, not after wherever that row has moved to since."""
    if sort is None:
        return ""
    return str(_SORT_KEY_FNS[sort](row))


#: `tab` closed vocabulary — the two keys `_SECTION_TAB` ever maps a section
#: onto (spec 5.1). Module-level tuple, not the local copy `build_library_
#: model` redefines for its own grouping loop, so a query can be validated
#: before that loop exists.
_VALID_TABS = (_TAB_KNOWLEDGE, _TAB_CAPABILITIES)

#: `section` closed vocabulary — every section key the Library can ever
#: group a row into (`_SECTION_ORDER`, module-level).
_VALID_SECTIONS = tuple(_SECTION_ORDER)


def _validate_tab(tab: str | None) -> None:
    """Raises for a `tab` value outside the closed vocabulary (D1, ledger fix
    round 2): an unrecognized `tab` used to filter every section out and
    return an empty result indistinguishable from "you have nothing"."""
    if tab is not None and tab not in _VALID_TABS:
        raise UnsupportedLibraryQueryError(f"unsupported_tab:{tab} (allowed: {', '.join(_VALID_TABS)})")


def _validate_section(section: str | None) -> None:
    """Raises for a `section` value outside the closed vocabulary (D1, same
    failure mode as `_validate_tab`)."""
    if section is not None and section not in _VALID_SECTIONS:
        raise UnsupportedLibraryQueryError(f"unsupported_section:{section} (allowed: {', '.join(_VALID_SECTIONS)})")


def _validate_query(query: LibraryQuery) -> None:
    """Every `tab`/`section`/`filters`/`sort` value checked against its
    closed vocabulary ONCE, before any row is touched — independent of how
    many rows match (or whether any do). The single call site
    `build_library_model` makes at the top of its query-handling, so an
    unsupported value always raises, never silently no-ops because the
    candidate set was empty or a short-circuiting `all()` never evaluated
    it."""
    _validate_tab(query.tab)
    _validate_section(query.section)
    for section in query.sections:
        _validate_section(section)
    for token in query.filters:
        _validate_filter_token(token)
    _validate_sort(query.sort)


def _build_wire(c: dict) -> dict:
    """The spec 5.1 row, and nothing else — see `LibraryRowModel`."""
    return {
        "key": c["key"],
        "kind": c["_wire_kind"],
        "id": c["id"],
        "backing": c["backing"],
        "name": c["title"],
        "description": c["description"],
        "owner": c["owner"],
        "sharing": c["sharing"],
        "access": c["access"],
        "detail_path": c["detail_path"],
    }


def _resume_index(
    position: tuple[str, int, int, str, str] | None,
    coords: list[tuple[str, int, int, str, str]],
    *,
    sort: str | None = None,
) -> int:
    """Where the next page starts, given the previous page's last row.

    KEYSET, not an offset (Devin Review on #2529, round 7): the Library is
    rebuilt and reordered on every request, so "skip N rows" points at a
    different row as soon as anything is installed, removed or renamed.

    WITH AN ACTIVE SORT this is a true keyset over that sort's own value
    (round 11). Resuming "after the boundary ROW" was wrong whenever the
    boundary itself moved: rename the last row of page one from `B` to `Z`
    under name sorting and the rebuilt order is `A, C, D, Z` — resuming
    after `Z` skipped `C` and `D` for good. Resuming after the boundary's
    ORIGINAL sort value (the cursor carries it) returns `C` next, which is
    what the caller was owed. The row's own `key` is the tiebreak, matching
    `_sort_rows`, so the comparison and the emitted order are the same
    total order. A row that moves later can be served again under its new
    position — the list is live, and serving a row twice is recoverable
    where losing rows is not.

    WITHOUT A SORT there is no comparable value: sections carry the natural
    order their builders produced (`_section_rows`), which no key can
    reproduce. There the boundary is the ROW, and resolution degrades in
    three steps, each narrower than a global offset:

    1. the row is still there -> resume right after it;
    2. it is gone but its section is -> resume AT the position it held
       inside that section (its successor shifted into that index);
    3. its whole section is gone -> resume at the first row of the first
       section that ranked after it.

    `position` is already validated (`decode_library_cursor`) — every way a
    cursor can be wrong raised before this, so nothing here falls back to
    "start from the top" for a cursor the caller believed in (round 8).
    """
    if position is None:
        return 0
    section_key, section_rank, index_in_section, row_key, sort_value = position
    if sort is not None:
        descending = bool(_SORT_REVERSE.get(sort))
        boundary = (sort_value, row_key)
        for pos, (_skey, srank, _i, key, sval) in enumerate(coords):
            if srank < section_rank:
                continue  # an earlier section: entirely before the boundary
            if srank > section_rank:
                return pos  # a later section: entirely after it
            candidate = (sval, key)
            if (candidate < boundary) if descending else (candidate > boundary):
                return pos
        return len(coords)
    for pos, (_skey, _srank, _i, key, _sval) in enumerate(coords):
        if key == row_key:
            return pos + 1
    in_section = [pos for pos, (skey, _srank, _i, _k, _sv) in enumerate(coords) if skey == section_key]
    if in_section:
        if index_in_section < len(in_section):
            return in_section[index_in_section]
        return in_section[-1] + 1
    for pos, (_skey, srank, _i, _k, _sv) in enumerate(coords):
        if srank > section_rank:
            return pos
    return len(coords)


def build_library_model(auth: AuthContext, query: LibraryQuery, conn: Any) -> dict:
    """Everything the Library page (and, later, `GET /api/library`) renders.

    Mechanically extracted from the former `library_page` route body — see
    that function's own docstring in `app/web/router.py` for the full
    behavioural contract (grant-aware scope, admin god-mode on artefacts
    only, per-kind Stack semantics, etc.), which is unchanged by this move.

    Returns a dict with the keys the spec's `GET /api/library` response
    needs (`definitions`, `counts`, `tabs`, `rows`, `load_errors`,
    `next_cursor`) plus the flat `library_sections` / `library_tabs` /
    `library_grantable_exists` shapes `library_page` already renders the
    template from — the template is untouched by this extraction, so it
    keeps reading those exact names.
    """
    # Validate the closed `filters`/`sort` vocabularies FIRST, before any
    # row is gathered — an unsupported value must always raise
    # (`UnsupportedLibraryQueryError`), never silently no-op because the
    # candidate set the per-row/per-section checks would have run against
    # happened to be empty (N2, fix round 2).
    _validate_query(query)

    # These stay defined in app.web.router (used by sibling routes there too —
    # see that module's own docstrings) rather than moving with this
    # function; imported locally, at call time, the same way the body below
    # already imports everything else it needs, so there is no import-time
    # cycle between the two modules.
    from app.api.semantic_models import readable_semantic_model_rows
    from app.instance_config import get_data_apps_config
    from app.resource_types import ResourceType
    from app.services.artefact_access import (
        VISIBILITY_LABELS,
        build_artefact_access_context,
        collection_visibility,
    )
    from app.web.router import (
        _LIBRARY_COLLECTIONS_FETCH_CAP,
        _LIBRARY_ENTITY_FACET_LIMIT,
        _LIBRARY_FOLDER_PEEK,
        _catalog_card_upload,
        _data_apps_nav_enabled,
        _entity_facet_spec,
        _entity_facet_token,
        _facts_repo_if_available,
        _glossary_count_label,
        _glossary_terms_count,
        _has_readable_semantic_model,
    )
    from src.repositories import (
        corpus_files_repo,
        data_packages_repo,
        file_corpora_repo,
        memory_domains_repo,
        metric_repo,
        resource_grants_repo,
        user_stack_subscriptions_repo,
        user_store_installs_repo,
        users_repo,
    )

    uid = auth.account_id

    def _sweep_needed(*section_keys: str) -> bool:
        """Whether a section's enumeration is worth running for THIS call.

        Always true for a listing: `counts` is computed over the whole
        authorized Library (see the `counts` comment at the end of this
        function), so a listing narrowed with `section=` still has to sweep
        everything. A SINGLE-ROW lookup (`LibraryQuery.only_key`, set only by
        `app.api.library._resolve_row`) reads neither the counts nor the other
        sections, so sweeping them is pure cost — and, now that the store
        sweep pages to exhaustion, cost that grows with the instance (Devin
        Review on #2529, round 13).
        """
        return not query.only_key or query.section in section_keys

    # `auth.user` is passed straight through to every RBAC/visibility helper
    # below (`get_accessible_tables`, `readable_semantic_model_rows`,
    # `count_visible_nodes_for_collections`) rather than downgraded to a
    # bare `{"id", "email"}` dict — `src/rbac.py` and its callers already
    # handle a restricted `Principal` (`AgentPrincipal`, ...) natively via
    # its own `intersection`, and downgrading it here would route an
    # agent-scoped run down the ordinary-dict branch, which re-derives
    # admin status from `owner_user_id`/`caller_user_id` and can hand back
    # the `None` "all tables" sentinel for an agent owned by an admin —
    # exactly the god-mode `build_auth_context` withholds from it.
    ct = ResourceType.COLLECTION.value
    # Artefacts get admin god-mode (see the handler docstring); the
    # grant-backed kinds below do not, so this is read ONCE here and reused
    # everywhere the artefacts section needs it — never re-derived per row.
    caller_is_admin = auth.is_admin

    # ── What could not be read ────────────────────────────────────────────
    # Every content block below is wrapped so one broken source cannot take the
    # page down — the right instinct, wrongly finished: a band that raised is
    # simply ABSENT, and every count on the page is derived from what survived,
    # so a library whose data packages failed to load looks exactly like a
    # library that has none. Bad enough and it renders "Your library is empty"
    # to someone whose library is not. Recorded here so the page can say so.
    #
    # Only CONTENT losses are recorded. A failed fact count, grant lookup or
    # item count degrades a detail on rows that are still there; a notice for
    # those would cry wolf and teach people to ignore the one that matters.
    _load_errors: list[str] = []

    #: What a lost content group is CALLED to the person reading the page —
    #: the internal type name means nothing to them.
    _ETYPE_LABELS = {"skill": "skills", "plugin": "plugins", "agent": "agent templates"}
    _RT_LABELS = {"data_package": "data packages", "memory_domain": "memory"}

    def _lost(label: str, exc: Exception) -> None:
        logger.warning("/library: could not resolve %s: %s", label, exc)
        if label not in _load_errors:
            _load_errors.append(label)

    # The onboarding "Explore your Library" bookkeeping write moved to
    # `library_page` (app/web/router.py) — a model builder shared with a
    # read-only CLI listing and an API poll (Task 2) must not have a side
    # effect merely for being called. See `library_page`'s own comment.

    access_ctx = build_artefact_access_context(uid)
    granted_to_me = access_ctx.granted_to_me
    shared_ids = access_ctx.shared_ids
    owner_name = access_ctx.owner_name

    # Per-file sharing state, tallied in ONE pass. A file inside a folder is
    # independently shareable, so each needs its own private/shared/workspace
    # verdict — resolving that with a visibility_for() call per row would
    # re-read every resource_grants row once per file.
    cft = ResourceType.CORPUS_FILE.value
    from src.grant_scopes import EVERYONE_TARGET_ID, carrier_group_id, reaches_everyone

    try:
        _carrier = carrier_group_id()
    except Exception:
        _carrier = None
    # An everyone-scoped grant is recorded under the SENTINEL, not under its
    # carrier group — same collapse `library_sharing.current_share_group_ids`
    # makes, so `file_visibility` below is one set-membership test.
    file_shared_groups: dict = {}
    try:
        for g in resource_grants_repo().list_all(resource_type=cft):
            key = EVERYONE_TARGET_ID if reaches_everyone(g, _carrier) else g["group_id"]
            file_shared_groups.setdefault(g["resource_id"], set()).add(key)
    except Exception as e:
        logger.warning("/library: could not resolve per-file grants: %s", e)

    def file_visibility(file_id: str) -> str:
        groups = file_shared_groups.get(file_id)
        if not groups:
            return "private"
        if EVERYONE_TARGET_ID in groups:
            return "workspace"
        return "shared"

    # Artifacts already in the caller's Stack — drives the "Add to stack" vs
    # quiet "In stack" badge on artifact rows.
    try:
        in_stack_ids = set(user_stack_subscriptions_repo().list_for_user(uid, ct))
    except Exception as e:
        logger.warning("/library: could not resolve stack membership: %s", e)
        in_stack_ids = set()

    items: list = []

    # ── Artifacts (file_corpora) ──────────────────────────────────────────
    # Resolving the repos and listing the collections sits INSIDE the guard
    # below, not above it: outside, a backend that cannot answer took the whole
    # page down with a 500, which is the one outcome this block's try/except
    # exists to prevent. The guard only ever protected the loop, so it covered
    # every failure except the one most likely to happen.
    fc_repo = None
    cf_repo = None
    # Resolved ONCE, not per collection: the flag/backend check is the same
    # for every row, and a fresh count query per row is only worth paying
    # when the surface is actually on (spec §13.2 "Library" — "N files ·
    # M facts").
    facts_repo_ = _facts_repo_if_available()
    _all_cols: list = []
    try:
        fc_repo = file_corpora_repo()
        cf_repo = corpus_files_repo()
        # Every collection up to `_LIBRARY_COLLECTIONS_FETCH_CAP`, in ONE
        # flat query — round 4 of the 2026-09-03 incident removed the
        # render cap that used to apply here (see that constant's
        # docstring). The owned-or-granted filter below decides what
        # actually renders; nothing here narrows the fetch by visibility,
        # so there is nothing left that could turn the caller's OWN visible
        # count into a truncated, misleading one.
        _all_cols = fc_repo.list(limit=_LIBRARY_COLLECTIONS_FETCH_CAP)
    except Exception as e:
        _lost("files and collections", e)
    # One batch call for every card, not one call per card: each singular
    # count re-resolved the caller's readable-collection set (a grants query
    # plus a full owned-collections scan), so the page cost grew with the
    # number of collections the caller can see. The batch resolves that set
    # once — visibility still decided inside the repo, never here.
    _node_counts: dict = {}
    if facts_repo_ is not None:
        # Admin god-mode widens this to EVERY collection (not just owned or
        # granted) so an admin-visible-only card's "N facts" is the real
        # count, never a silent 0 from a set the card-visibility filter below
        # no longer matches.
        _visible_ids = [
            c["id"] for c in _all_cols if caller_is_admin or c.get("created_by") == uid or c["id"] in granted_to_me
        ]
        try:
            if caller_is_admin:
                # `count_visible_nodes_for_collections` is a Python-level batch
                # over an exact, per-caller visibility CTE — but that CTE is
                # still ONE STATEMENT PER COLLECTION (its own docstring says
                # so), and on an admin Library that sees every collection
                # (390 here) that alone cost minutes (incident, 2026-09-03).
                # `approximate_counts_for_collections` is a single flat
                # `GROUP BY corpus_id` and is scoped, by its own contract, to
                # exactly this caller shape — `_readable_ids(caller) is None`
                # — which `caller_is_admin` stands in for without importing the
                # repo's private RBAC resolver here.
                approx = facts_repo_.approximate_counts_for_collections(_visible_ids)
                _node_counts = {cid: counts.get("facts", 0) for cid, counts in approx.items()}
            else:
                _node_counts = facts_repo_.count_visible_nodes_for_collections(auth.user, _visible_ids)
        except Exception as e:
            logger.warning("/library: fact counts failed: %s", e)
    # `file_count` per collection, in ONE query — replaces the per-collection
    # `list_for_corpus` fetch every card used to pay to learn its own count.
    # The only per-collection file read the index still does is the single
    # bounded `limit=1` fetch below, for the one-file "this card IS the file"
    # case — a folder's own rows are never listed here at all now, however
    # small (round 2 of the incident fix — see `_LIBRARY_FOLDER_PEEK`).
    _file_counts: dict = {}
    if cf_repo is not None:
        try:
            _file_counts = cf_repo.count_by_corpus()
        except Exception as e:
            logger.warning("/library: file counts failed: %s", e)
    # Which connected system each collection MIRRORS (SharePoint …) — one
    # connections read for the page, shown on the folder row so a reader can
    # tell a SharePoint mirror from an upload at a glance
    # (`src/collection_sources.py`, TEAG-21). Fails empty on its own.
    from src.collection_sources import collection_sources

    _col_sources = collection_sources()
    # What each collection is ABOUT — the values its entity facets slice on.
    # Two bounded batch calls beside the counts above (round 3 of the
    # 2026-09-03 incident: the exact per-caller `facet_values_for_collections`
    # has no cap of its own, so tallying it across every rendered row built
    # an 18 MB facet MENU and cost seconds even for a caller whose own visible
    # set was small — the unbounded CANDIDATE SCAN, not the output size, was
    # the expensive part). `facet_top_values_for_collections` picks the menu's
    # own vocabulary — top `_LIBRARY_ENTITY_FACET_LIMIT` per type by document
    # count, bounded IN SQL. `facet_membership_for_collections` then asks,
    # for exactly those (already small) values, which of THIS page's rows
    # carry one — a row only needs to declare membership in a value the menu
    # can actually offer, so this is naturally as bounded as the menu is.
    _entity_facets = _entity_facet_spec()
    _entity_values: dict = {}
    _entity_top: dict = {}
    if facts_repo_ is not None and _entity_facets:
        try:
            _entity_top = facts_repo_.facet_top_values_for_collections(
                _visible_ids,
                types=[t for t, _k, _lbl in _entity_facets],
                limit_per_type=_LIBRARY_ENTITY_FACET_LIMIT,
            )
            _menu_fact_ids = [v["fact_id"] for vals in _entity_top.values() for v in vals]
            if _menu_fact_ids:
                _entity_values = facts_repo_.facet_membership_for_collections(_visible_ids, _menu_fact_ids)
        except Exception as e:
            # Fails soft exactly as the type map does: the facets are a
            # refinement on a page whose job is the inventory, so a graph
            # that cannot answer costs the menu four categories, not the page.
            logger.warning("/library: entity facets failed: %s", e)
    try:
        for col in _all_cols:
            owned = col.get("created_by") == uid
            granted = col["id"] in granted_to_me
            # Admin god-mode (see the handler docstring): a caller who is
            # neither the owner nor granted access still sees the row when
            # they are an admin. `admin_only` marks exactly that case, so the
            # ownership tag and card meta below can label it rather than
            # silently reading as an ordinary grant.
            admin_only = False
            if not owned and not granted:
                if not caller_is_admin:
                    continue  # not yours and not shared with you -> invisible here
                admin_only = True
            # `file_count` is the batched, exact count from `_file_counts` —
            # never `len(files)`. `files` is fetched — one bounded row,
            # `limit=1` — ONLY for the one-file case, to get that file's own
            # filename/type/size (the card reads as "this IS the file", not
            # "a folder holding one file"). A folder's rows are never listed
            # at index-render time regardless of its size: its peek is
            # fetched lazily on first expand (`GET /library/{slug}/peek`).
            file_count = _file_counts.get(col["id"], 0)
            files: list = []
            first_file = None
            if file_count == 1:
                try:
                    files = cf_repo.list_for_corpus(col["id"], limit=1)
                except Exception:
                    files = []
                if files:
                    f0 = files[0]
                    first_file = {
                        "filename": f0.get("filename"),
                        "file_type": f0.get("file_type"),
                        "size_bytes": f0.get("size_bytes"),
                    }
            fact_count = _node_counts.get(col["id"], 0)
            c = _catalog_card_upload(
                {
                    "id": col["id"],
                    "name": col.get("name") or col.get("slug"),
                    "description": col.get("description") or "",
                    "slug": col.get("slug"),
                    "file_count": file_count,
                    "first_file": first_file,
                    "fact_count": fact_count,
                }
            )
            _src = _col_sources.get(col["id"])
            if _src:
                c["meta_text"] = f"{c['meta_text']} · {_src['label']}" if c.get("meta_text") else _src["label"]
            if admin_only:
                # A user in this same Library would not see this card at
                # all — say so on the card itself, not just in an audit log
                # somewhere else, so the admin can tell admin-only visibility
                # apart from an ordinary grant at a glance.
                _not_shared_note = "Not shared with you"
                c["meta_text"] = f"{c['meta_text']} · {_not_shared_note}" if c.get("meta_text") else _not_shared_note
            shared = col["id"] in shared_ids
            if admin_only:
                ownership = "admin_visible"
                owner_label = owner_name.get(col.get("created_by"), "Someone")
            elif not owned:
                ownership = "shared_with_me"
                owner_label = owner_name.get(col.get("created_by"), "Someone")
            elif shared:
                ownership = "shared_by_me"
                owner_label = "You"
            else:
                ownership = "mine"
                owner_label = "You"
            visibility, visibility_label = collection_visibility(access_ctx, col["id"])
            file_type_key, file_type_label = _artefact_type(file_count, first_file)
            origin = col.get("origin") or "uploaded"
            created = col.get("created_at")
            is_folder = file_count != 1
            # What this row can be FOUND by, beyond its own name/description
            # (`_library_row_base` folds those into `c.search` unconditionally
            # — see there). A one-file card additionally carries that file's
            # own filename, since the card reads as the file, not a folder
            # holding one. A multi-file folder carries nothing further here —
            # `files` is never fetched for it at index-render time (round 2 of
            # the incident fix, `_LIBRARY_FOLDER_PEEK`) — so searching by a
            # filename INSIDE a folder now means opening it, same as searching
            # by anything else on its detail page.
            fname = first_file.get("filename") if first_file else ""
            row = _library_row_base(
                item_id=col["id"],
                kind="artifact",
                title=c.get("title") or "",
                description=c.get("description") or "",
                href=f"/library/{col.get('slug')}",
                # A collection sits beside loose files in the Files table, so it
                # wears a FOLDER glyph there — the container it actually is, and
                # the shape that reads as "you can drop a file on me". Its own
                # detail page keeps the two-sheet 'library' hero glyph.
                glyph="folder" if is_folder else (c.get("glyph") or "doc"),
                # Files and folders share ONE section; the per-row Type label
                # still names the real thing (Image / PDF / Collection / …) so
                # the merge doesn't cost the reader any information.
                type_key="files",
                type_label=file_type_label,
                origin=origin,
                origin_label="Generated" if origin == "generated" else "Uploaded",
                added_iso=created.isoformat() if created is not None else None,
                owner_label=owner_label,
                ownership=ownership,
                visibility=visibility,
                visibility_label=visibility_label,
                meta_text=c.get("meta_text") or "",
                share_type=ct,
                extra_search=fname or "",
                owner_key="me" if owned else (col.get("created_by") or ""),
            )
            # What this collection is ABOUT, from the fact graph — the values
            # its entity facets slice on. Empty lists, not absent keys:
            # `_present_multi` and the row template both iterate these
            # unconditionally, and a collection the graph says nothing about
            # is the common case. Set on `row` (what reaches `items`), never on
            # the intermediate card `c` — `_library_row_base` builds a fresh
            # dict, so a key left on `c` is silently dropped.
            _ent = _entity_values.get(col["id"]) or {}
            for _ftype, _fkey, _flabel in _entity_facets:
                row[f"entity_{_fkey}"] = [_entity_facet_token(v) for v in (_ent.get(_ftype) or [])]
            # Artefact-only affordances: Stack membership + file-count sort key.
            row["in_stack"] = col["id"] in in_stack_ids
            row["stack_state"] = "in_stack" if row["in_stack"] else "available"
            row["stack_title"] = _AGENT_HAS_TOOLTIP if row["in_stack"] else _AGENT_ADD_TOOLTIP
            # An artifact is the one kind whose membership IS the caller's to
            # set (no admin grant tier exists for a personal upload), so its
            # pill is a real toggle and the template supplies the button copy.
            # This value is what the *child* rows fall back to — a file inside
            # a folder shows its folder's state as a plain badge.
            row["stack_pill"] = _AGENT_HAS
            row["stack_action"] = _AGENT_ADD
            row["stack_undo"] = _AGENT_REMOVE
            # Membership here is a `user_stack_subscriptions` row, and it is the
            # caller's to add or drop either way. Children deliberately inherit
            # neither flag: Stack membership is per collection, so a file inside a
            # folder is added by adding its folder.
            row["stack_endpoint"] = f"/api/stack/artefacts/{col['id']}"
            row["stack_addable"] = not row["in_stack"]
            row["stack_removable"] = bool(row["in_stack"])
            row["file_count"] = file_count
            # Folder vs loose file. A folder is a drop target and expands to its
            # children; a loose file is draggable INTO a folder. Both keep their
            # own detail page and their own sharing.
            row["is_folder"] = is_folder
            row["file_kind"] = file_type_key
            # What a LOOSE FILE's row prints on its second line, in place of the
            # description every file shared word for word. A collection prints its
            # file count there instead, so it needs none.
            row["file_format"] = "" if is_folder else _artefact_format(first_file)
            row["ingest_label"] = "" if is_folder else _ingest_label(first_file)
            # `file_format` is what the row PRINTS (a folder prints its file
            # count instead, so it has none). `format_keys` is what the row can
            # be FILTERED by — for a one-file card, that one file's own format.
            # A folder offers no format facet at the index any more: it would
            # need every file's format, and `files` is never fetched for a
            # folder here (round 2 of the incident fix). The format facet
            # still works over a folder's OWN contents on its detail page.
            row["format_keys"] = [row["file_format"]] if row["file_format"] else []
            # A loose file's ROW id is its collection id (a single-file artifact
            # IS its collection), but moving it needs the corpus_files id — so
            # carry that separately rather than making the drag guess.
            row["file_id"] = files[0]["id"] if (not is_folder and files) else ""
            # The slug + the file's own name are what a client-side move needs to
            # rebuild the moved row (its per-file URL is /library/{slug}/f/{id},
            # and as a child it is titled by its FILENAME, not the artifact name)
            # without a round-trip to re-render the page.
            row["slug"] = col.get("slug") or ""
            row["file_name"] = fname or ""
            # The collection's OWN description, undefaulted. A collection row shows
            # its file COUNT where the description would go, so the real thing has
            # to travel separately for the client-side 1-file transition to restore
            # it (the file default differs from the collection default).
            row["own_description"] = col.get("description") or ""
            # A folder's children are NEVER rendered here, however small —
            # `GET /library/{slug}/peek` fetches them, lazily, the first time
            # the reader expands the row (round 2 of the incident fix). This
            # is pure arithmetic on the already-batched `file_count`, no
            # per-collection query: what the peek WOULD leave out, so the
            # "Browse all N files" row (`folder_more_row`) can render up
            # front — 0 means a click reveals the whole folder and no such
            # row is needed.
            row["children"] = []
            row["children_hidden"] = max(0, file_count - _LIBRARY_FOLDER_PEEK) if is_folder else 0
            items.append(row)
    except Exception as e:
        _lost("files and collections", e)

    # ── Store entities the caller may see: SKILLS and PLUGINS ─────────────
    # The Library is the single source of truth for what a user can reach, so it
    # lists the store the same way the store itself decides visibility — the rule
    # /api/marketplace browse already uses: entries whose review state is
    # ``approved`` (readable by every authenticated user, i.e. shared with
    # everyone) UNION the caller's own entries whatever state they are in. The
    # repo's ``include_owner_id`` knob is exactly that union, and it already
    # excludes the owner's archived rows.
    #
    # Deliberately NOT swept: pending or hidden entries belonging to someone
    # else. An admin may be *able* to read those, but they are submissions in
    # review, not things shared with anyone — moderation lives at /admin/store.
    # AGENTS are also not swept: they keep their own surface at /agents. An agent
    # the caller INSTALLED still lists (further down), as it always has.
    #
    # Visibility and Stack membership stay two separate properties: visibility is
    # who can DISCOVER the entity (above), while an install row is what makes the
    # default agent actually USE it. So authoring an entity does not put it in
    # your Stack, and "Add to stack" / "Remove from stack" on these rows write
    # POST / DELETE /api/store/entities/{id}/install.
    installed_store: dict = {}
    try:
        for inst in user_store_installs_repo().list_for_user(uid):
            installed_store[inst["id"]] = inst
    except Exception as e:
        _lost("skills, plugins and agent templates", e)

    # Agent templates were missing from this tuple, so a published one appeared
    # in no listing at all — while the error label three lines up, the type
    # label map, and the builder's own "Open in Library" success action all
    # said otherwise. The author followed their own success banner to a page
    # that did not contain their work.
    # Resolved ONCE for all three sweeps — one grant read per request.
    try:
        _granted_entity_ids = _granted_store_entity_ids(auth)
    except Exception as e:  # noqa: BLE001 — a lost grant read must not lose the sweep
        logger.warning("/library: could not resolve granted store entities: %s", e)
        _granted_entity_ids = frozenset()

    # Per-entity sharing state, tallied in ONE pass — same shape as
    # `file_shared_groups` above. `resource_grants` is the live truth of who a
    # store entity is shared with (`PUT /api/sharing/store_entity/{id}` writes
    # it and never touches `visibility_status`, which answers a different
    # question: "was this approved by review"). Deriving the badge from
    # `visibility_status` alone meant a shared-but-unapproved entry read
    # "Private" again the moment the page reloaded (TEAG-128), even though the
    # sharing endpoint itself answered correctly.
    # Gated like every other sweep read: a single-row lookup on another
    # section must not pay for every store-entity grant in the instance.
    store_shared_groups: dict[str, set[str]] = {}
    if _sweep_needed("skill", "plugin", "agent"):
        try:
            for g in resource_grants_repo().list_all(resource_type=ResourceType.STORE_ENTITY.value):
                key = EVERYONE_TARGET_ID if reaches_everyone(g, _carrier) else g["group_id"]
                store_shared_groups.setdefault(g["resource_id"], set()).add(key)
        except Exception as e:
            logger.warning("/library: could not resolve store-entity grants: %s", e)

    for _etype, _type_label in (("skill", "Skill"), ("plugin", "Plugin"), ("agent", "Agent template")):
        if not _sweep_needed(_etype):
            continue
        try:
            _entities = _all_store_entities(_etype, uid, _granted_entity_ids)
        except Exception as e:
            _lost(_ETYPE_LABELS.get(_etype, _etype + "s"), e)
            continue
        for s in _entities:
            status = s.get("visibility_status") or "pending"
            if status == "archived":
                continue  # soft-deleted; hidden from every listing
            owned = (s.get("owner_user_id") or "") == uid
            version = s.get("version") or ""
            meta_bits = [b for b in (s.get("category") or "", f"v{version}" if version else "") if b]
            created = s.get("created_at")
            _shared_groups = store_shared_groups.get(s["id"])
            if owned:
                # The caller's own entry reports its real store state, which is
                # the honest answer for an unpublished one ("In review",
                # "Private") as well as a published one ("Everyone") — UNLESS
                # a grant has already published it more narrowly than that:
                # `PUT /api/sharing/store_entity/{id}` writes `resource_grants`
                # and deliberately never touches `visibility_status` (a
                # separate question — review approval, not sharing), so a
                # `pending`/`hidden` row that also carries a grant used to
                # read "In review"/"Private" again on every reload even though
                # the sharing endpoint itself answered correctly (TEAG-128).
                # The grant is who can see this NOW, so it wins over the
                # review-state default.
                #
                # What an owner cannot change here is the ACCESS TIER (there is
                # no private→everyone endpoint for a store entity yet — #1133,
                # see the TODO on the badge in library.html); sharing to groups
                # is the badge's live control on exactly these rows. Either way
                # the row must NOT be labelled "Shared with you": this entry is
                # the caller's OWN, so that phrase would be false, and it would
                # erase "In review" — the one state whose whole value is being
                # visible at a glance.
                if status != "approved" and _shared_groups:
                    visibility = "workspace" if EVERYONE_TARGET_ID in _shared_groups else "shared"
                    visibility_label = VISIBILITY_LABELS[visibility]
                else:
                    visibility, visibility_label = _SKILL_VISIBILITY.get(status, ("private", "Private"))
                owner_label, owner_key = "You", "me"
                ownership = "shared_by_me" if visibility in ("workspace", "shared") else "mine"
                origin, origin_label = "built", "Built here"
            elif status != "approved":
                # Present only through a grant (628f8c45d): a private entry
                # someone else shared with this caller's group, or with
                # Everyone. `visibility_status` still reads "hidden"/"pending"
                # here — it is the GRANT, not the review state, that let this
                # caller see the row at all, so the grant decides the badge
                # rather than the "Someone else's approved entry" default
                # below (which would have printed "Everyone" for a one-group
                # grant too).
                if _shared_groups and EVERYONE_TARGET_ID in _shared_groups:
                    visibility, visibility_label = "workspace", "Everyone"
                    origin, origin_label = "shared", "Shared with everyone"
                else:
                    # Same vocabulary as every other group-scoped grant on
                    # this page (e.g. `_add_access_granted_row`) — "Shared
                    # with you" is the recipient's phrasing of `shared`, where
                    # the owner's own row instead reads "Specific groups".
                    visibility, visibility_label = "shared", "Shared with you"
                    origin, origin_label = "shared", "Shared with you"
                owner_label = owner_name.get(s.get("owner_user_id"), "Someone")
                owner_key = s.get("owner_user_id") or ""
                ownership = "shared_with_me"
            else:
                # Someone else's approved entry: shared with everyone here.
                # The label says the SCOPE ("Everyone"), not how the caller came
                # by it: an approved store entity is readable by every
                # authenticated user, so "Shared with you" would understate it —
                # it implies somebody picked this caller. The scope is known
                # here, so the more specific true thing wins.
                visibility, visibility_label = "workspace", "Everyone"
                owner_label = owner_name.get(s.get("owner_user_id"), "Someone")
                owner_key = s.get("owner_user_id") or ""
                ownership = "shared_with_me"
                origin, origin_label = "shared", "Shared with everyone"
            # v104: an organization-published item speaks for the instance, so
            # the Owner column names the organization rather than whoever
            # uploaded the bundle — including for the uploader themselves, since
            # publisher is a property of the item, not of who is looking.
            #
            # Deliberately NO Publisher facet on this page: the Ownership segment
            # (mine / shared with me / shared by me) already asks "whose is
            # this", and two controls for one question is what the marketplace
            # shelves got wrong. The Library gets the trust LABEL only.
            _publisher_kind = s.get("publisher_kind") or "user"
            if _publisher_kind == "organization":
                owner_label = "Your organization"
            items.append(
                _library_row_base(
                    item_id=s["id"],
                    kind=_etype,
                    title=s.get("name") or "",
                    description=s.get("description") or "",
                    href=f"/marketplace/flea/{s['id']}?from=library",
                    glyph={"plugin": "plugins", "agent": "agent_template"}.get(_etype, "doc"),
                    type_key=_etype,
                    type_label=_type_label,
                    origin=origin,
                    origin_label=origin_label,
                    added_iso=created.isoformat() if created is not None else None,
                    owner_label=owner_label,
                    ownership=ownership,
                    visibility=visibility,
                    visibility_label=visibility_label,
                    meta_text=" · ".join(meta_bits),
                    # The author's OWN item, so the badge is a control. It used
                    # to be inert here on the grounds that a grant on a store
                    # entity was read by nothing — true then, false now: a
                    # granted group can find, open and install a private item.
                    # An entity already published to everyone has nothing left
                    # to grant, so only a private one is shareable.
                    share_type=(
                        ResourceType.STORE_ENTITY.value if (s.get("visibility_status") or "") != "approved" else None
                    ),
                    tags=[s["category"]] if s.get("category") else [],
                    owner_key=owner_key,
                )
            )
            items[-1]["publisher_kind"] = _publisher_kind
            _is_verified = (s.get("verification_state") or "none") == "verified"
            items[-1]["verified"] = _is_verified
            # Explicit trust level for the 3-state chip: 'org' for organization
            # publishers, 'verified' for community items the instance has
            # reviewed, 'unverified' for everything else. The unverified branch
            # renders only when the opt-in flag is set (see template).
            if _publisher_kind == "organization":
                items[-1]["trust_level"] = "org"
            elif _is_verified:
                items[-1]["trust_level"] = "verified"
            else:
                items[-1]["trust_level"] = "unverified"
            # Usage is keyed by the invocation name the telemetry rollup
            # records; the install counter lives on the entity itself.
            items[-1]["_usage_key"] = ("flea", s.get("synthetic_name") or "", int(s.get("install_count") or 0))
            # Stack membership: the install row, addable and removable by the
            # caller either way — including on their own entity.
            _inst = installed_store.get(s["id"])
            items[-1]["stack_endpoint"] = f"/api/store/entities/{s['id']}/install"
            # The endpoint is ``/install`` and a store entity was never a stack
            # member (``/api/stack`` takes only data_package and memory_domain),
            # so the row says what the click actually does.
            items[-1]["stack_action"] = _AGENT_ADD
            items[-1]["stack_undo"] = _AGENT_REMOVE
            if _inst:
                items[-1]["stack_state"] = "in_stack"
                items[-1]["stack_pill"] = _AGENT_HAS
                items[-1]["stack_removable"] = True
                items[-1]["stack_title"] = _AGENT_HAS_TOOLTIP
            else:
                items[-1]["stack_state"] = "available"
                items[-1]["stack_addable"] = True
                # An author looking at their own unadded skill needs the extra
                # fact that authoring it did not add it; everyone else needs
                # only the general one.
                items[-1]["stack_title"] = (
                    "You wrote this, but your agents cannot use it until you add it." if owned else _AGENT_ADD_TOOLTIP
                )

    # ── Everything else the caller has ACCESS to ──────────────────────────
    # Beyond their own files/skills, the Library also lists what has been
    # SHARED WITH them: governed data packages, memory domains, recipes and
    # curated marketplace plugins granted to one of their groups, plus the
    # community-store items they have installed. None of these are theirs to
    # re-share, so they carry no Share action (``share_type=None``) — the grant
    # is an admin's to change. Their "Source" facet says where they came from.
    #
    # Deliberately NOT included: the whole public community store. An approved
    # store entity is readable by every authenticated user, so listing all of
    # them would make every user's Library a copy of /marketplace rather than
    # "the things I have". Installed items are the honest subset.
    # The kinds StackResolver does not serve (plugins, recipes) resolve through
    # `app.services.library_grants` — the one definition the admin Simulate
    # lens's Library preview reads too, so the preview OF this page and this
    # page cannot answer the same question differently.
    from app.services.library_grants import granted_plugins, granted_recipes
    from app.services.stack_resolver import StackResolver

    resolver = StackResolver()

    def _granted_ids(rt: str) -> set:
        try:
            return set(resource_grants_repo().list_resource_ids_for_user(uid, rt))
        except Exception as e:
            logger.warning("/library: could not resolve %s grants: %s", rt, e)
            return set()

    # Why the caller has a granted row, cached per resource type. The row
    # already said WHAT it is and that an admin put it there; the one thing a
    # member could not learn anywhere in the product was through WHICH of
    # their groups — which is also the only part they can act on, because it
    # is what they ask their admin to change.
    _via_cache: dict[str, dict[str, list[str]]] = {}

    def _granted_via(rt: str) -> dict[str, list[str]]:
        if rt not in _via_cache:
            try:
                _via_cache[rt] = resolver.granting_groups(uid, ResourceType(rt))
            except Exception as e:
                logger.warning("/library: could not resolve %s grant groups: %s", rt, e)
                _via_cache[rt] = {}
        return _via_cache[rt]

    #: Row type key -> RBAC resource type, where the two vocabularies differ.
    #: A row's `type_key` is the Library's own word: it drives `data-kind` in
    #: the DOM and the toolbar facet, so it cannot simply be renamed to match.
    #: For plugins the row says "plugin" while the grant is stored as
    #: "marketplace_plugin", and passing the row's word straight into
    #: `ResourceType()` raised `'plugin' is not a valid ResourceType` on EVERY
    #: render — swallowed by `_granted_via`, so the only visible effect was
    #: that plugin rows silently lost the "because you are in X" clause, the
    #: one part of the tooltip a member can actually act on. Found by running
    #: the page rather than by reading it: the warning is in the log of every
    #: single Library render.
    _GRANT_TYPE_FOR_ROW = {"plugin": ResourceType.MARKETPLACE_PLUGIN.value}

    def _because_of(type_key: str, item_id: str) -> str:
        """The trailing clause naming the caller's granting groups.

        Appended to the membership tooltip rather than replacing it, because
        the existing sentence answers "can I remove this" and this answers a
        different question. Capped at three names — past that the list stops
        being a fact a person holds in their head and the count is the more
        useful shape.
        """
        names = _granted_via(_GRANT_TYPE_FOR_ROW.get(type_key, type_key)).get(item_id) or []
        if not names:
            return ""
        if len(names) == 1:
            return f" You have it because you are in {names[0]}."
        if len(names) <= 3:
            return " You have it because you are in " + ", ".join(names[:-1]) + f" and {names[-1]}."
        return f" You have it through {len(names)} of your groups, including {names[0]} and {names[1]}."

    def _add_shared_row(
        *,
        item_id,
        title,
        description,
        href,
        glyph,
        type_key,
        type_label,
        origin,
        origin_label,
        added,
        meta_text,
        owner_label,
        requirement="optional",
        tags=None,
        owner_key=None,
        in_stack=True,
        droppable=False,
    ) -> None:
        """Append one access-granted row (never owner-shareable).

        ``droppable``: the membership is the caller's own subscription, which
        only exists under CLASSIC membership — there, subscribing is what makes
        a granted resource queryable, so the control is real and the caller may
        undo it. Under auto-membership (the default) the grant IS the
        membership and callers leave this False."""
        items.append(
            _library_row_base(
                item_id=item_id,
                kind=type_key,
                title=title or "",
                description=description or "",
                href=href,
                glyph=glyph,
                type_key=type_key,
                type_label=type_label,
                origin=origin,
                origin_label=origin_label,
                added_iso=added.isoformat() if added is not None else None,
                owner_label=owner_label,
                ownership="shared_with_me",
                visibility="shared",
                visibility_label="Shared with you",
                meta_text=meta_text,
                share_type=None,
                requirement=requirement,
                tags=tags,
                owner_key=owner_key or "workspace",
            )
        )
        # What this column can offer depends on which membership mode the
        # instance runs, because the two modes disagree about what a
        # subscription DOES.
        #
        # Auto-membership (the default since Wave 0): the grant already put the
        # resource in reach — StackResolver.stack returns required ∪ available
        # regardless of any subscription — so there is nothing here for the
        # caller to add. The only thing a subscription still decides is whether
        # `agnes pull` writes a local copy, which changes how fast THEIR
        # queries run and nothing about what their agents can do; that is a
        # workspace question and it lives on the package's own page
        # (/catalog/p/<slug>, sourced from `entry.materialized`) and in
        # `agnes stack add`. An "Add to my agents" control here would claim to
        # grant access the admin's grant already gave.
        #
        # Classic membership: subscribing is exactly what makes the resource
        # queryable (membership drives get_accessible_tables), so the control
        # is real, the verb is true, and a self-subscription is the caller's to
        # drop — rendering it as a locked admin mandate is what Devin Review
        # #1199 was about.
        if in_stack and droppable:
            import json as _json

            items[-1]["stack_state"] = "in_stack"
            items[-1]["stack_pill"] = _AGENT_CAN_QUERY
            items[-1]["stack_action"] = _AGENT_ADD
            items[-1]["stack_undo"] = _AGENT_REMOVE
            items[-1]["stack_removable"] = True
            # Remove is a path-param DELETE; re-add (after a remove, without a
            # reload) POSTs the generic subscribe endpoint with a body — the
            # row carries both so the click handler can cycle.
            items[-1]["stack_endpoint"] = "/api/stack/subscribe"
            items[-1]["stack_body"] = _json.dumps({"resource_type": type_key, "resource_id": item_id})
            items[-1]["stack_remove_endpoint"] = f"/api/stack/subscription/{type_key}/{item_id}"
            items[-1]["stack_title"] = _AGENT_HAS_TOOLTIP
        elif in_stack:
            items[-1]["stack_state"] = "in_stack"
            # ONE pill for both grant tiers, because the caller can do exactly
            # the same thing with either: query it, and not remove it. The
            # tiers differ only in WHY, which is what the tooltip is for — two
            # pills promising two different things about removal is what made
            # a single state read as two. The tier stays legible in the tooltip
            # and in the Access facet.
            items[-1]["stack_pill"] = _AGENT_CAN_QUERY
            items[-1]["stack_locked"] = True
            _why = _because_of(type_key, item_id)
            if requirement == "required":
                items[-1]["stack_title"] = _LOCKED_STACK_TOOLTIP + _why
            else:
                items[-1]["stack_title"] = _GRANTED_STACK_TOOLTIP + _why
        else:
            # Classic non-member: a real Add control, not a dead pill (Devin
            # Review on #1199, round 4). The generic subscribe endpoint takes
            # a JSON body, so the row carries it (`data-stack-body`) for the
            # shared click handler. The post-add state is the REMOVABLE
            # member above (the handler switches on data-stack-remove-endpoint),
            # matching what a reload would render — the old locked-after
            # contract claimed an admin mandate the caller had just created
            # themselves.
            import json as _json

            items[-1]["stack_state"] = "available"
            items[-1]["stack_addable"] = True
            items[-1]["stack_action"] = _AGENT_ADD
            items[-1]["stack_undo"] = _AGENT_REMOVE
            items[-1]["stack_endpoint"] = "/api/stack/subscribe"
            items[-1]["stack_body"] = _json.dumps({"resource_type": type_key, "resource_id": item_id})
            items[-1]["stack_remove_endpoint"] = f"/api/stack/subscription/{type_key}/{item_id}"
            items[-1]["stack_title"] = _AGENT_ADD_TOOLTIP

    # Governed data packages + memory domains — StackResolver.browse() is
    # exactly "required ∪ available for my groups" for these two types.
    # Both drill-downs are slug-keyed (/catalog/p/{slug}, /memory/d/{slug}),
    # so map id -> slug: a Library row is ONE package / ONE memory domain and
    # must open that item, not the generic listing page.
    try:
        pkg_slugs = {r["id"]: r.get("slug") for r in data_packages_repo().list(limit=100000)}
    except Exception:
        pkg_slugs = {}
    try:
        dom_slugs = {r["id"]: r.get("slug") for r in memory_domains_repo().list(limit=100000)}
    except Exception:
        dom_slugs = {}
    # Per-domain item/required counts — the same numbers the standalone
    # /corporate-memory cards carry (that page 302s here under rail, so the
    # band inherits its duties). One grouped COUNT query, not a per-domain
    # item load: pulling every knowledge item's full body to display two
    # numbers made the Library's render cost scale with the knowledge base
    # (Devin review on this PR). ``None`` means the counts are UNKNOWN (the
    # read failed) — the rows below then render without counts and, crucially,
    # without the empty-domain hiding rule, because "we could not count" must
    # not read as "there is nothing here" and silently drop granted knowledge.
    dom_counts: dict[str, tuple[int, int]] | None
    try:
        dom_counts = memory_domains_repo().count_items_by_domain()
    except Exception as e:
        logger.warning("/library: could not count memory-domain items: %s", e)
        dom_counts = None
    # Only classic membership has a subscription to drop; see _add_shared_row.
    from app.instance_config import get_stack_auto_membership

    _auto_membership = get_stack_auto_membership()
    # Under `named_browse_destinations` memory rows render on /memory, not in
    # the Library — so a `?source=library` drill-down would send the reader
    # "Back to library", a page that no longer lists memory. Tag them with
    # the destination they are drawn on instead.
    from app.instance_config import get_named_browse_destinations_enabled

    _memory_source = "memory" if get_named_browse_destinations_enabled() else "library"
    for rt, type_key, type_label, glyph in (
        (ResourceType.DATA_PACKAGE, "data_package", "Data package", "data"),
        (ResourceType.MEMORY_DOMAIN, "memory_domain", "Memory", "memory"),
    ):
        try:
            for e in resolver.browse(uid, rt):
                if type_key == "data_package":
                    slug = pkg_slugs.get(e.id)
                    href = f"/catalog/p/{slug}" if slug else "/catalog"
                    row_meta = e.category or ""
                else:
                    slug = dom_slugs.get(e.id)
                    # ?source=library so the drill-down's back link returns
                    # HERE instead of to the memory listing the caller never
                    # visited (also feeds the memory_domain.view event).
                    href = f"/memory/d/{slug}?source={_memory_source}" if slug else f"/corporate-memory#{e.id}"
                    if dom_counts is None:
                        # Counts unknown — render the row WITHOUT them rather
                        # than treating the failure as emptiness and hiding
                        # knowledge the caller is granted.
                        row_meta = e.category or ""
                    else:
                        n_items, n_required = dom_counts.get(e.id, (0, 0))
                        # A domain with KNOWN-zero content has nothing to opt
                        # into — same rule as the standalone page
                        # (_has_content): hidden unless the mandate itself is
                        # required. Admins manage empty placeholders at
                        # /admin/corporate-memory#domains.
                        if n_items == 0 and e.requirement != "required":
                            continue
                        row_meta = f"{n_items} item{'s' if n_items != 1 else ''}"
                        if n_required:
                            row_meta += f" · {n_required} required"
                _add_shared_row(
                    item_id=e.id,
                    title=e.name,
                    description=e.description,
                    href=href,
                    glyph=glyph,
                    type_key=type_key,
                    type_label=type_label,
                    origin="granted",
                    origin_label="Shared with you",
                    added=None,
                    meta_text=row_meta,
                    owner_label=e.owner_name or "Your workspace",
                    # StackResolver's non-required tier is "available";
                    # collapse it into "optional" so the facet has exactly two
                    # values rather than a duplicate pair.
                    requirement=("required" if e.requirement == "required" else "optional"),
                    tags=list(e.tags or []),
                    # Mode-resolved membership: auto → always True (rendering
                    # unchanged); classic → required ∪ subscribed only.
                    in_stack=e.in_stack,
                    droppable=(not _auto_membership and e.in_stack and e.requirement != "required"),
                )
        except Exception as e:
            _lost(_RT_LABELS.get(rt.value, rt.value), e)

    # Recipes — granted, resolved off `granted_recipes` (no _fetch_entries
    # support for this type in StackResolver, so the grant rows are the
    # projection; the shared helper is what keeps the Simulate preview of this
    # band reading the same rows as the band).
    try:
        for g in granted_recipes(uid):
            _add_shared_row(
                item_id=g.id,
                title=g.name,
                description=g.description,
                href=g.href,
                glyph="doc",
                type_key="recipe",
                type_label="Recipe",
                origin="granted",
                origin_label="Shared with you",
                added=g.row.get("created_at"),
                meta_text="",
                owner_label="Your workspace",
            )
    except Exception as e:
        _lost("recipes", e)

    # Curated marketplace plugins.
    #
    # The grant's resource_id is the canonical "<marketplace_id>/<plugin_name>"
    # path — the SAME key `require_resource_access(MARKETPLACE_PLUGIN,
    # "{marketplace_id}/{plugin_name}")` gates the API with. Matching it (and
    # dropping admin-disabled rows, which are instance-wide "does not exist"
    # for every user-facing surface, grants notwithstanding) lives in
    # `granted_plugins`; this loop renders what it returns.
    #
    # Plugins are the one granted kind whose membership is NOT automatic, so
    # they override the stack fields `_add_shared_row` sets: for a plugin the
    # grant is only ELIGIBILITY. Model B (v28+) has `resolve_user_marketplace`
    # serve `subscriptions ∪ required-tier grants`, so a plugin granted at the
    # `available` tier and never subscribed is genuinely absent from the
    # caller's served set — its skills and commands are NOT loaded in their
    # Claude Code. Treating the grant as membership (as this once did) made the
    # Library claim a locked "In stack" for every eligible plugin: it
    # contradicted both the /marketplace card and the agent's own
    # `marketplace_search`, and — because the row rendered locked — it removed
    # the only affordance that could have fixed the state. `granted_plugins`
    # derives `in_stack` from `_curated_stack_sets`, the same helper
    # `GET /api/marketplace/items` computes its `installed` flag from, which is
    # what keeps those surfaces from drifting again.
    try:
        from app.api.store import ORGANIZATION_PUBLISHER_LABEL

        _granted_plugins = granted_plugins(uid) if _sweep_needed("plugin") else []
        # Which registered marketplace each plugin came from, by its display
        # name — the Marketplace facet's value. An organization that keeps one
        # marketplace per business domain filters by domain through it. Read
        # only when a plugin row exists; a missing registry row falls back to
        # the id rather than dropping the plugin out of the facet.
        #
        # The marketplace bundled with every instance is not a team or a
        # domain, and its admin-facing name read like one beside them, so a
        # member sees it as `builtin_marketplace_label()` and it sorts last.
        _marketplace_names: dict = {}
        _builtin_marketplaces: set = set()
        if _granted_plugins:
            try:
                from src.repositories import marketplace_registry_repo

                for m in marketplace_registry_repo().list_all():
                    if m.get("is_builtin"):
                        _builtin_marketplaces.add(m["id"])
                        _marketplace_names[m["id"]] = builtin_marketplace_label()
                    else:
                        _marketplace_names[m["id"]] = m.get("name") or m["id"]
            except Exception as e:
                logger.warning("/library: could not read marketplace names: %s", e)

        for g in _granted_plugins:
            pl = g.row
            mid, pname = pl.get("marketplace_id"), pl.get("name")
            _add_shared_row(
                item_id=g.id,
                title=g.name,
                description=g.description,
                href=g.href,
                glyph="plugins",
                type_key="plugin",
                type_label="Plugin",
                origin="granted",
                origin_label="Shared with you",
                added=None,
                # The card's meta line names the marketplace ("Plugin ·
                # Marketing"): where an item comes from is what the reader
                # browses by, and the category it used to print here is now
                # the row's tag pill, so it would have read twice.
                meta_text=_marketplace_names.get(mid) or mid or "",
                # A curated plugin is served off an admin-registered
                # marketplace: the organization stands behind it, exactly as
                # `/api/marketplace/items` reports it (`publisher_kind=
                # "organization"`, `publisher_name=ORGANIZATION_PUBLISHER_LABEL`).
                # The Library used to call the same item "Your workspace" and
                # emit no trust marker, so the one class of item that IS
                # organization-published was the one class showing no
                # Organization marker — the two surfaces contradicted each
                # other on the same row.
                owner_label=ORGANIZATION_PUBLISHER_LABEL,
                # The tier is real for plugins too, so the Optional/Required
                # facet slices them the way it slices data packages.
                requirement=("required" if g.requirement == "required" else "optional"),
                # The category is a Tag here exactly as it is on a store
                # entity's row — `marketplace-metadata.json` promises it as a
                # filter, and without this a curated plugin was the one kind
                # the Tags facet could never match.
                tags=[pl["category"]] if pl.get("category") else [],
            )
            row = items[-1]
            row["marketplace_key"] = mid or ""
            row["marketplace_label"] = _marketplace_names.get(mid) or mid or ""
            row["marketplace_builtin"] = mid in _builtin_marketplaces
            if row["marketplace_label"]:
                row["search"] = f"{row['search']} {row['marketplace_label'].lower()}"
            # Same three fields the store-entity rows carry, so the trust
            # marker macro reads one vocabulary across every Library row.
            # A curated plugin has no per-item verification state — the
            # organization publishing it outranks verification anyway (see
            # `level_for()` in macros/_trustmark.html).
            row["publisher_kind"] = "organization"
            row["verified"] = False
            row["trust_level"] = "org"
            row["_usage_key"] = ("curated", pname or "", (mid, pname))
            # Same endpoint both ways: POST subscribes, DELETE unsubscribes
            # (`curated_install` / `curated_uninstall`). The Library's toggle
            # is kind-agnostic — it POSTs/DELETEs whatever the row names.
            row["stack_endpoint"] = f"/api/marketplace/curated/{mid}/{pname}/install"
            # Droppable unless an audience the caller is in holds it at
            # the required tier — which now covers the case a separate
            # `is_system` check used to catch, because "automatic for
            # everyone" is a required grant at `scope='everyone'`. That is
            # precisely the case `curated_uninstall` answers 409 to, so the
            # lock promises exactly what the API enforces.
            locked = g.requirement == "required"
            # Same verb as a store entity, and for the same reason.
            row["stack_action"] = _AGENT_ADD
            row["stack_undo"] = _AGENT_REMOVE
            if g.in_stack:
                row["stack_state"] = "in_stack"
                row["stack_pill"] = _AGENT_HAS
                row["stack_locked"] = locked
                row["stack_removable"] = not locked
                # `_add_shared_row` already composed a tooltip ending in the
                # "because you are in X" clause; these two lines REPLACE it,
                # so the clause has to be re-appended or a plugin row is the
                # one granted kind that never says why the caller has it —
                # the exact question the clause exists to answer, and the
                # only part of the row a member can act on.
                _why = _because_of("plugin", g.id)
                row["stack_title"] = (_LOCKED_STACK_TOOLTIP if locked else _AGENT_HAS_TOOLTIP) + _why
            else:
                row["stack_state"] = "available"
                row["stack_pill"] = ""
                row["stack_locked"] = False
                row["stack_addable"] = True
                row["stack_title"] = _AGENT_ADD_TOOLTIP
    except Exception as e:
        _lost("plugins from your organization", e)

    # Installed AGENT TEMPLATES the sweep did not already list.
    #
    # The sweep covers approved entities and the caller's own, of all three
    # types. This pass exists for the remainder: an entity the caller
    # installed that the sweep will not show them — someone else's item that
    # has since been archived, or one shared with them rather than published.
    # It used to be "agents are never swept", and when they joined the sweep
    # this loop started listing an installed one a second time. Skipping what
    # is already on the page is the durable form of that rule: it stays right
    # whichever types the sweep covers next.
    _listed_ids = {row.get("id") for row in items}
    try:
        for inst in installed_store.values() if _sweep_needed("agent") else ():
            if (inst.get("type") or "").lower() != "agent":
                continue
            if inst["id"] in _listed_ids:
                continue
            _add_shared_row(
                item_id=inst["id"],
                title=inst.get("name"),
                description=inst.get("description"),
                href=f"/marketplace/flea/{inst['id']}?from=library",
                glyph="agent_template",
                type_key="agent",
                # "Agent" was the row's tag while the section above it said
                # "Agent templates" and /agents held something else entirely
                # (#1956 item 3). The two are different things: a template is
                # a portable role DEFINITION, an agent is a running one with
                # its own scope, budget and address. The `/agents` picker
                # already spells this out for the same entity; the Library
                # never got the fix.
                type_label="Agent template",
                origin="installed",
                origin_label="From the marketplace",
                added=inst.get("installed_at") or inst.get("created_at"),
                meta_text=inst.get("category") or "",
                owner_label=inst.get("owner_display_name") or inst.get("owner_username") or "Someone",
                tags=[inst["category"]] if inst.get("category") else [],
                owner_key=inst.get("owner_user_id") or "",
            )
            # Installing a store item IS its Stack membership, and the caller may
            # undo it — the same install endpoint, removed.
            items[-1]["stack_state"] = "in_stack"
            items[-1]["stack_pill"] = _AGENT_HAS
            items[-1]["stack_action"] = _AGENT_ADD
            items[-1]["stack_undo"] = _AGENT_REMOVE
            items[-1]["stack_removable"] = True
            items[-1]["stack_endpoint"] = f"/api/store/entities/{inst['id']}/install"
            items[-1]["stack_title"] = _AGENT_HAS_TOOLTIP
            # Same usage as a swept template: an installed one is still used.
            items[-1]["_usage_key"] = (
                "flea",
                inst.get("synthetic_name") or "",
                int(inst.get("install_count") or 0),
            )
    except Exception as e:
        _lost("agent templates", e)

    # ── Hosted data apps ───────────────────────────────────────────────
    # Same visibility set as the /apps page (data_apps_list_page): the
    # caller's own apps plus apps granted to their groups, minus drafts and
    # `linked_hidden` rows. No stack membership — data-app access is
    # grant-driven, not stack-driven — and no lifecycle actions here; the
    # detail page owns start/stop/logs. The rows group into the FILES band
    # (_SECTION_OF below) — apps sit among the caller's artifacts — and under
    # the rail chrome they are the ONLY way to the apps inventory (/apps 302s
    # to that section — see data_apps_list_page), so removing them strands
    # the surface.
    _attach_marketplace_usage(items)

    if _data_apps_nav_enabled() and _sweep_needed("data_app"):
        from app.api.data_apps import _serialize as _da_serialize
        from src.repositories import data_apps_repo

        try:
            _da_cfg = get_data_apps_config()
            _da_users = users_repo()
            # Grant-scoped (OWNERSHIP ∪ explicit grant), deliberately NOT the
            # API's ``_can_view`` (and not ``can_access`` either — both
            # short-circuit on Admin): this page's contract (docstring above)
            # is no admin god-mode, an admin's Library lists what THEY have,
            # not every user's private app. The instance-wide inventory stays
            # on the API/CLI list and the admin surfaces (Devin review on
            # this PR). Grants on this type are keyed by SLUG (see
            # ``_can_view``), fetched ONCE like the recipe/plugin siblings —
            # same shape PR #1272 lands on main, so the two branches keep one
            # definition of "what an admin sees in the Library".
            _app_grants = _granted_ids(ResourceType.DATA_APP.value)
            # ALL grants on the type (any group), slug-keyed — one query, the
            # `file_shared_groups` idiom above. An owned row's Sharing badge
            # must reflect the grants that actually exist on it; hardcoding
            # "Private" showed an already-shared app as unshared right next
            # to the control that shares it (Devin Review on PR #1272's
            # follow-ups).
            _app_shared_groups: dict = {}
            try:
                for g in resource_grants_repo().list_all(resource_type=ResourceType.DATA_APP.value):
                    _key = EVERYONE_TARGET_ID if reaches_everyone(g, _carrier) else g["group_id"]
                    _app_shared_groups.setdefault(g["resource_id"], set()).add(_key)
            except Exception as e:
                logger.warning("/library: could not resolve data-app grants: %s", e)

            def _app_visibility(slug: str) -> tuple:
                groups = _app_shared_groups.get(slug)
                if not groups:
                    return "private", "Private"
                if EVERYONE_TARGET_ID in groups:
                    return "workspace", "Everyone"
                return "shared", "Specific groups"

            # ``limit=100000`` like every sibling listing in this function:
            # the repo defaults to 1000 newest-first, and that cap applies
            # BEFORE the ownership/grant filter — older apps would drop off
            # their owner's Library silently.
            for da in data_apps_repo().list(include_drafts=False, limit=100000):
                _da_mine = da["owner_user_id"] == uid
                if da.get("state") == "linked_hidden" or not (_da_mine or da["slug"] in _app_grants):
                    continue
                _da = _da_serialize(da, _da_cfg)
                _da_owner = _da_users.get_by_id(da["owner_user_id"]) or {}
                _da_meta = " · ".join(
                    b for b in (_da.get("state") or "", "linked" if _da.get("kind") == "linked" else "") if b
                )
                if _da_mine:
                    _da_vis, _da_vis_label = _app_visibility(da["slug"])
                else:
                    _da_vis, _da_vis_label = "shared", "Shared with you"
                _da_created = da.get("created_at")
                items.append(
                    _library_row_base(
                        # `kind` only surfaces as the row's inert `data-kind`
                        # attribute today (no CSS/JS reads it — the band
                        # accent rides the SECTION's kind), but say what the
                        # row is: the sibling app block on main said
                        # "data_app", and a future consumer keying on
                        # data-kind must not find apps filed as "library"
                        # (Devin review on PR #1278).
                        item_id=da["slug"],
                        kind="data_app",
                        title=da.get("name") or da["slug"],
                        description=_da.get("effective_description") or "",
                        href=f"/apps/detail/{da['slug']}",
                        glyph="app",
                        type_key="data_app",
                        type_label="Data app",
                        origin="built" if _da_mine else "granted",
                        origin_label="Built here" if _da_mine else "Shared with you",
                        added_iso=_da_created.isoformat() if hasattr(_da_created, "isoformat") else None,
                        # The owner's EMAIL on a grantee's row — deliberate,
                        # though sibling granted kinds say "Your workspace".
                        # Every other surface a granted viewer reaches already
                        # names the owner: /apps renders owner_email in its
                        # Owner column and /apps/detail/<slug> (this row's
                        # href, both chromes) shows the same field, all behind
                        # the same `_can_view` visibility this row mirrors. An
                        # app grant is an act by a person — hiding the email
                        # only here would have the Library disagree with the
                        # page it links to (Devin review on PR #1278).
                        owner_label="You" if _da_mine else (_da_owner.get("email") or da["owner_user_id"]),
                        ownership=(
                            "shared_by_me"
                            if (_da_mine and _da_vis != "private")
                            else ("mine" if _da_mine else "shared_with_me")
                        ),
                        visibility=_da_vis,
                        visibility_label=_da_vis_label,
                        meta_text=_da_meta,
                        # Data apps ARE grant-shareable (`ResourceType.DATA_APP`
                        # is a real `resource_grants` type and the proxy's
                        # `_can_view` honours it), so an owner's row carries the
                        # same Share control every other owner-held kind does,
                        # wired to the slug-keyed grant (Devin Review on PR
                        # #1272's follow-ups). Grantee rows render the read-only
                        # badge — the template keys that on `ownership`, and the
                        # sharing API enforces owner-or-admin regardless.
                        share_type=ResourceType.DATA_APP.value,
                        requirement="optional",
                        tags=[],
                        owner_key="me" if _da_mine else (da["owner_user_id"] or "workspace"),
                    )
                )
        except Exception as e:
            _lost("apps", e)

    # ── The semantic layer — a STRIP above the inventory, not a section ───
    # Three placements, and each move was the page learning what the object
    # is. A footer aside below an unbounded list (unreachable — after every
    # row is where a reader stops looking), then a named SECTION whose band
    # carried the two flat projections as links, and now a strip standing
    # between the type map and the toolbar.
    #
    # What the section got right survives here: a METRIC or a glossary term
    # is not a row — it is the organization's agreed vocabulary, which nobody
    # owns, shares, installs or drops, so as a row it had to neuter all four
    # of the table's columns at once (Owner / Sharing / Stack / Actions).
    #
    # What it got wrong is that the MODEL is not a peer of the rows either.
    # A Data Package is data you can reach; a semantic model is a statement
    # ABOUT that data and is useless without it — a dependent layer, not a
    # sibling entry in the same inventory. The table's own affordances say so:
    # Filter, sort and "Agents use it" are inventory controls, and none of the
    # three means anything applied to three documents. So the whole layer
    # leaves the table and becomes one destination above it, with the models,
    # the metrics and the glossary as the three tabs of `/semantic-layer` —
    # which is where a reader can act on all three at their own altitude.
    #
    # Stated in place rather than hidden behind the click: the counts ride the
    # strip's own sentence, so a caller who never opens it still leaves
    # knowing the vocabulary exists and roughly how much of it is defined.
    #
    # The counts are computed here — RBAC-filtered on the metric side by the
    # same `_first_inaccessible_table` predicate those tabs apply, so the
    # strip never advertises definitions the caller cannot open; the glossary
    # is deliberately ungated (business vocabulary, not data), so its count is
    # instance-wide.
    library_definitions: dict = {}
    try:
        from app.api.metrics import _first_inaccessible_table

        # No `conn` argument: /library takes no raw ``Depends(_get_db)``
        # connection, and passing one would be the backend-split bug class on a
        # Postgres instance. The default path reads through the repo factory.
        # One boundary per read, not one around all three. The comment below
        # claimed the model read already had its own guard; it did not — a
        # single `try` wrapped every read, so one failing table removed the
        # whole Definitions row and the reader was told a populated semantic
        # layer does not exist (Devin Review on #2069). A count that cannot be
        # read now degrades to "none of those", and the row still states the
        # two that could.
        _visible_metrics: list = []
        _glossary_count = 0
        _has_readable_model = False
        _model_count = 0

        try:
            from src.rbac import get_accessible_tables

            _accessible = get_accessible_tables(auth.user)
            _allowed = None if _accessible is None else set(_accessible)
            _visible_metrics = [m for m in metric_repo().list() if _first_inaccessible_table(m, _allowed) is None]
        except Exception as e:  # noqa: BLE001 — one lost count, not the row
            logger.warning("/library: could not count visible metrics: %s", e)
        # Through the shared helper, not a second inline
        # `glossary_repo().list(limit=500)`: this strip and the
        # `/semantic-layer` tab strip show the SAME number to the same caller
        # one click apart, and two call sites are two chances for that pair to
        # drift. Only the count is wanted here — the strip states how much
        # vocabulary exists and links out; the terms themselves are read and
        # searched on the page that owns them.
        try:
            _glossary_count = _glossary_terms_count()
        except Exception as e:  # noqa: BLE001 — one lost count, not the row
            logger.warning("/library: could not count glossary terms: %s", e)

        # Whether to offer the "Browse the semantic layer" link below — a
        # readable-model check scoped to what THIS caller can reach, the same
        # `_can_read_model` gate the /semantic-layer browse pages apply. It
        # answers "does this caller have a semantic model to browse at all", so
        # a caller who can read nothing is not pointed at an empty page. A
        # model with no metrics/glossary projected yet (or a purely native,
        # browse-only model) still counts — gating on the flat projection's
        # counts would hide the one thing this UI exists to browse. Read in
        # its own guard (see above) so a semantic_models failure leaves the
        # metric and glossary counts intact instead of suppressing the strip
        # entirely.
        #
        # The models are no longer ROWS on this page — the whole layer is one
        # destination now (see the note above), and `/semantic-layer`'s Models
        # tab is where a model is listed, with its object counts, dialects and
        # validation status. What survives here is the single question this
        # page still has to answer: does this caller have a readable document
        # at all, which decides where the strip's one link should land —
        # and HOW MANY, which the strip states beside the other two counts.
        #
        # The sweep was already paid for by that gate; only its length was
        # thrown away, and with it the one word on this page that says the
        # documents exist. Under the rail this strip is the ONLY entrance to
        # `/semantic-layer` (`_app_rail.html`), so a reader whose instance
        # holds two models and no mention of them cannot learn they are there.
        # Dropping the model ROWS was right; dropping the object from the
        # page's vocabulary was not (#2200).
        #
        # Counted per SLUG, not per row, to match the cards the Models tab
        # renders: a slug is unique only per `(source, source_ref)`, and that
        # page dedupes to the newest readable row per slug (Devin #1398), so
        # counting rows here would state a number the destination contradicts
        # one click later.
        #
        # One sweep for both answers — `_readable_semantic_model_rows`'s own
        # docstring is explicit that a page paying for `_can_read_model`
        # twice is the #1707 bug.
        try:
            _model_rows = readable_semantic_model_rows(auth.user, conn, surface="/library")
            _has_readable_model = _has_readable_semantic_model(auth.user, conn, surface="/library", rows=_model_rows)
            _model_count = len({str(r.get("slug") or "") for r in _model_rows})
        except Exception as e:  # noqa: BLE001 — one lost count, not the row
            logger.warning("/library: could not resolve a readable semantic model: %s", e)

        if _visible_metrics or _glossary_count or _has_readable_model:
            library_definitions = {
                # First in the sentence, because it is the thing that CONTAINS
                # the other two: a metric and a glossary term are declared by a
                # document, and naming the document last would read as a third
                # flat registry beside them.
                "model_count": _model_count,
                "metric_count": len(_visible_metrics),
                "glossary_count": _glossary_count,
                # The sentence says "N glossary terms"; N saturates at the
                # read limit, so say so rather than stating a cap as a total.
                "glossary_count_label": _glossary_count_label(_glossary_count),
                # Where the strip's ONE link lands. The strip offers a single
                # call to action by design — two competing links beside a
                # sentence is the band this replaced — so the target has to
                # carry what the two links used to say between them.
                #
                # Always the Metrics tab, for every caller. The fork this
                # replaced sent a reader who could read a document to the bare
                # `/semantic-layer` (its Models tab) and everyone else to the
                # metrics — written before this card's own copy became "21
                # metrics, 12 glossary terms". Against that sentence the Models
                # tab shows NEITHER of the two things just counted: the reader
                # clicks a promise about words and numbers and arrives at a list
                # of documents. The tab strip carries them on to the models in
                # one click, which is the right way round.
                # ...with one exception the paragraph above did not consider:
                # an instance that HAS a semantic layer but no metrics in it.
                # Sending that reader to the metrics tab lands them on the one
                # empty list on the page, having just been told the layer holds
                # 40 glossary terms (Devin Review on #2069). Pick the first tab
                # that actually holds something, in the order the card counts
                # them; metrics stay the default whenever they exist.
                "browse_href": (
                    "/semantic-layer?tab=all_metrics"
                    if _visible_metrics
                    else "/semantic-layer?tab=all_glossary"
                    if _glossary_count
                    else "/semantic-layer"
                ),
            }
    except Exception as e:
        logger.warning("/library: could not resolve the semantic layer: %s", e)

    # Default order = recently added first (undated rows sort last).
    items.sort(key=lambda c: c.get("added_iso") or "", reverse=True)

    # The Filter menu's facets (origins, requirements, owners, tags, entity
    # categories, age buckets, ownership tallies) and the Stack-toggle count
    # are page-only chrome derived purely from these rows — computed by
    # `library_page` itself now, straight off `model["rows"]`, rather than
    # here (see that route's own comment). `library_in_stack_count` is the
    # one count this function still needs for its own `counts.in_stack`.
    library_in_stack_count = sum(1 for c in items if c.get("stack_state") == "in_stack")

    # ── Grouping: one collapsible section per type ─────────────────────────
    # Section order is deliberate, and reads outward from what an agent is built
    # on: the governed DATA first, then the capabilities that act on it
    # (plugins, then the skills they bundle, then the agents and recipes made
    # from both), then the caller's own files, and curated Memory last. The
    # sections render folded, so this order is what the caller actually reads on
    # arrival — a list of what the Library holds — which is why the shared,
    # organization-wide inventory leads and personal uploads sit below it.
    # Unlisted types fall to the end, alphabetically.
    _SECTION_ORDER = [
        "data_package",
        "plugin",
        "skill",
        "agent",
        "recipe",
        # Loose files + collections-as-folders.
        "files",
        # Apps read AFTER the caller's own files — the same reading order they
        # had as a trailing block inside the Artifacts band, now carried by the
        # section order instead of by row order within one band.
        "data_app",
        "memory_domain",
    ]
    #: Which TAB a section belongs to. The Library answers two questions that
    #: a single flat list served badly: "what does this organization know"
    #: (documents, governed data, memory, recipes, and the apps built on that
    #: data — everything you read, query or open) and "what can my agent do"
    #: (the three kinds that actually change an agent's behaviour). Anything
    #: unlisted falls to Knowledge, which is the browse half.
    _TAB_KNOWLEDGE = "knowledge"
    _TAB_CAPABILITIES = "capabilities"
    _SECTION_TAB = {
        "data_package": _TAB_KNOWLEDGE,
        "data_app": _TAB_KNOWLEDGE,
        "recipe": _TAB_KNOWLEDGE,
        "files": _TAB_KNOWLEDGE,
        "memory_domain": _TAB_KNOWLEDGE,
        "plugin": _TAB_CAPABILITIES,
        "skill": _TAB_CAPABILITIES,
        "agent": _TAB_CAPABILITIES,
    }
    #: Data apps used to land INSIDE the Files band (``_SECTION_OF``). They
    #: have their own band now: an app is not an artifact the caller uploaded,
    #: and the Files hint had to claim it was one. Their rows keep
    #: ``type_key="data_app"`` either way, so the Type facet and the row label
    #: are unaffected.
    grouped: dict = {}
    for c in items:
        # The tab rides the ROW, not just the section: the filter engine's
        # segmented control reads it off `data-tab` (see library.html), which
        # is what makes tab switching share one code path with search, the
        # facets and the empty-section hiding instead of growing a second one.
        c["tab"] = _SECTION_TAB.get(c["type_key"], _TAB_KNOWLEDGE)
        # `query.sections` is the NAMED-BROWSE-DESTINATION narrowing — which
        # sections this PAGE holds at all (empty = every section, today's
        # behavior). Applied here, at the one place a row joins `grouped`
        # (the source `library_sections`/`library_tabs`/
        # `library_grantable_exists` are all built from), so a destination
        # page's bands, tab counts and "is there anything grantable" aggregate
        # all agree on the same narrowed set without a second filter anywhere
        # downstream. Distinct from `query.section` (singular), which narrows
        # the API's per-request `tabs[].sections[]` instead (see `_by_section`
        # below) and never touches this dict.
        if not query.sections or c["type_key"] in query.sections:
            grouped.setdefault(c["type_key"], []).append(c)
        # ── Structured blocks (additive; spec 5.1) ──────────────────────
        # The template keeps reading the flat keys above unchanged; these are
        # NEW keys alongside them so an API/CLI caller gets one honest shape
        # instead of guessing from the template vocabulary. Deliberately NOT
        # touching `c["kind"]` — that field is the template's own legacy
        # vocabulary (e.g. "artifact" for a row whose `type_key` is "files")
        # and `data-kind="{{ c.kind }}"` renders it verbatim. The wire kind
        # (`_wire_kind_for`) is its own field, computed once here and reused
        # by every structured block below — see that function's docstring
        # for why `type_key` alone is NOT the spec's `kind`.
        _wk = _wire_kind_for(c["type_key"])
        c["owner"] = _owner_block(c)
        c["sharing"] = _sharing_block(c)
        c["access"] = _access_block(c, auth, wire_kind=_wk)
        c["key"] = f"{_wk}:{c['id']}"
        _dispatch = LIBRARY_DISPATCH.get(_wk)
        c["backing"] = {"service": _dispatch["service"] if _dispatch else None, "type": _wk}
        c["detail_path"] = c["href"]
        c["_wire_kind"] = _wk

    def _section_rank(type_key: str) -> tuple:
        try:
            return (0, _SECTION_ORDER.index(type_key), "")
        except ValueError:
            return (1, 0, type_key)

    # Section headings name the CATEGORY, so they're plural regardless of how
    # many rows are in them ("Skills", not "Skill"). Spelled out rather than
    # suffixing "s" because several are irregular (PDFs, Memory, Data files).
    _SECTION_LABELS = {
        # Documents, images and every other format share one section, with
        # collections nested inside it as folders — and hosted data apps as a
        # trailing block (_SECTION_OF): everything the caller or their agent
        # made, hence the umbrella name.
        "files": "Artifacts",
        "skill": "Skills",
        "plugin": "Plugins",
        "agent": "Agent templates",
        "recipe": "Recipes",
        "data_package": "Data packages",
        # The name this surface carries everywhere — the /semantic-layer page's
        # own title, the nav label, this section (#1844). "Definitions" was the
        # footer aside's name and is retired with it: it named the CONTENTS
        # (metrics, terms) while the section holds the documents those are
        # projected from.
        "data_app": "Apps",
        "memory_domain": "Memory",
    }
    #: One line per group, in the header beside the label — the same slot My
    #: Stack uses to say why a group exists ("Optional resources you added.").
    #: Now that the groups are bands inside ONE list rather than separate
    #: tables, the label alone no longer has a heading's worth of space around
    #: it to explain itself. Kept to a short clause; a group with no hint simply
    #: renders none.
    _SECTION_HINTS = {
        "files": "Files you upload and the outputs your agent generates.",
        "skill": "Skills built here.",
        "plugin": "Bundles of skills and commands.",
        # NOT "assistants": these are definitions, and the thing they define
        # is not running. Says both jobs, because installing one does both —
        # every agent gains the specialist, and you can start an agent of your
        # own from it (the row's second action).
        "agent": "Reusable role definitions. Install one and your agents gain a ready-made specialist — or start an agent of your own from it.",
        "recipe": "Prepared analyses you can run.",
        "data_package": "Governed data you can query.",
        "data_app": "Hosted apps running next to your data.",
        "memory_domain": "Curated organizational knowledge.",
    }
    #: Marker for a kind that will land INSIDE an existing section rather than
    #: getting its own. Rendered by `group_toggle`, so the table and the grid
    #: pick it up from one place.
    #: "<kind> coming soon" badges, keyed by the section the kind will ship
    #: INTO. Empty because the one entry it carried — "Data apps coming soon",
    #: on the Files band — has shipped: apps now list inside that band,
    #: and leaving the badge would have the same page list your apps and tell
    #: you they do not exist yet (Devin Review on this PR). The mechanism stays
    #: for the next kind; the badge is meant to delete itself when the kind
    #: lands, which is what this is.
    _SECTION_SOON: dict[str, str] = {}
    _SECTION_SOON_TIP: dict[str, str] = {}
    #: Each section wears the SAME accent its members' detail pages wear, so a
    #: type is recognizable by colour before the label is read. Values are the
    #: `--ds-kind-*` vocabulary the detail hero resolves through
    #: (macros/_detail.html sets `--kind: var(--ds-kind-{kind})`), paired with
    #: that kind's canonical glyph for the section heading.
    _SECTION_KINDS = {
        "files": ("library", "library"),
        "skill": ("skill", "skill"),
        "plugin": ("plugin", "plugins"),
        # Colour stays the agent hue; the GLYPH is the template's own — the
        # band lists role definitions, not the running agents /agents holds.
        "agent": ("agent", "agent_template"),
        "recipe": ("recipe", "recipes"),
        "data_package": ("data", "data"),
        "data_app": ("app", "app"),
        "memory_domain": ("memory", "memory"),
    }

    def _section_rows(key: str, rows: list) -> list:
        """Row order inside one section.

        Files is the only mixed section: collections (folders) and loose files
        share it, so the folders come FIRST as their own block — the reader sees
        the containers before the loose contents, and the drop targets are all
        in one place. Everything else keeps the global recency order.

        Data apps had a third block here while they lived inside this band;
        they have their own section now, so folders-then-loose is the whole
        rule.
        """
        if key != "files":
            return rows
        folders = [r for r in rows if r.get("is_folder")]
        loose = [r for r in rows if not r.get("is_folder")]
        return folders + loose

    library_sections = []
    for key, rows in sorted(grouped.items(), key=lambda kv: _section_rank(kv[0])):
        kind, glyph = _SECTION_KINDS.get(key, ("library", "doc"))
        library_sections.append(
            {
                "key": key,
                "tab": _SECTION_TAB.get(key, _TAB_KNOWLEDGE),
                "label": _SECTION_LABELS.get(key) or (rows[0]["type_label"] + "s"),
                "hint": _SECTION_HINTS.get(key, ""),
                "soon": _SECTION_SOON.get(key, ""),
                "soon_tip": _SECTION_SOON_TIP.get(key, ""),
                "rows": _section_rows(key, rows),
                "kind": kind,
                "glyph": glyph,
                # One link across to the OTHER half of the story: the band
                # explains what a template IS, and this is the one thing you do
                # with it that does not happen here. It opens the builder's
                # template picker directly, so the label is literally true
                # rather than a signpost to a page you then have to work out.
                #
                # Band-level, not per row. A row already carries the act that
                # belongs to it — adding the template to your agents — and a
                # second link beside that one competed with it for a fixed
                # 170px column while offering something true of every row in
                # the band equally.
                "band_link": (
                    {"href": "/agents?from_template=1", "label": "Start from a template"} if key == "agent" else None
                ),
                # Top-level entries only — a folder counts once, not once per
                # file inside it (its own count rides the folder row).
                "count": len(rows),
            }
        )

    #: The tab bar itself — one entry per tab, in reading order, each with the
    #: number of top-level rows behind it (a folder counts once, matching the
    #: section counts). A tab with nothing in it still renders: the pair is the
    #: page's structure, and hiding one would make the remaining tab look like
    #: a stray control. The labels are the two questions the page answers.
    _TAB_LABELS = [(_TAB_KNOWLEDGE, "Knowledge"), (_TAB_CAPABILITIES, "Capabilities")]
    _tab_counts: dict[str, int] = {_TAB_KNOWLEDGE: 0, _TAB_CAPABILITIES: 0}
    for _sec in library_sections:
        _tab_counts[_sec["tab"]] = _tab_counts.get(_sec["tab"], 0) + _sec["count"]
    library_tabs = [{"key": k, "label": lbl, "count": _tab_counts.get(k, 0)} for k, lbl in _TAB_LABELS]

    #: A destination's narrowing also scopes THIS aggregate — without it, a
    #: caller on `/memory` with no memory domains granted would read "nothing
    #: has been shared with you yet" off an unrelated data package or plugin
    #: existing elsewhere in the (unnarrowed) Library, which is not a true
    #: statement about the page they are looking at.
    def _sec_in_scope(key: str) -> bool:
        return not query.sections or key in query.sections

    library_grantable_exists = False
    if not library_sections:
        library_grantable_exists = (_sec_in_scope("data_package") and bool(pkg_slugs)) or (
            _sec_in_scope("memory_domain") and bool(dom_counts)
        )
        if not library_grantable_exists and _sec_in_scope("plugin"):
            try:
                from src.repositories import marketplace_plugins_repo

                library_grantable_exists = bool(marketplace_plugins_repo().count_by_marketplace())
            except Exception as e:  # noqa: BLE001 - a copy decision must never take the page down
                logger.debug("/library: plugin existence check unavailable: %s", e)

    # ── Required response shape (spec 5.1), query-aware (ruling c) ──────
    # Every LibraryQuery field is honoured HERE, on tabs[].sections[].rows —
    # not only on the flat top-level `rows` — because the spec's own JSON
    # response has no top-level `rows` key at all; the sections are the
    # payload a `--tab`/`--filter`-scoped caller actually reads.
    _authorized = [
        c
        for c in items
        if _row_matches_text(c, query.query)
        and (not query.in_stack or c.get("stack_state") == "in_stack")
        and all(_row_matches_filter(c, tok) for tok in query.filters)
    ]
    _by_section: dict[str, list] = {}
    for c in _authorized:
        _by_section.setdefault(c["type_key"], []).append(c)
    for _skey, _rows in _by_section.items():
        # An explicit sort overrides the folder-first default; absent one,
        # `_section_rows` keeps the same order `library_sections` uses
        # (folders first, then the existing recency order `items` was
        # sorted into above).
        _by_section[_skey] = _sort_rows(_rows, query.sort) if query.sort else _section_rows(_skey, _rows)

    # Flatten in tab-then-section order — the order the cursor pages over.
    _known_order = list(_SECTION_ORDER) + sorted(set(_by_section) - set(_SECTION_ORDER))
    _tab_sections: list[tuple[str, str, str, list]] = []  # (tab_key, tab_label, section_key, rows)
    for _tkey, _tlabel in _TAB_LABELS:
        if query.tab and query.tab != _tkey:
            continue
        for _skey in _known_order:
            if _SECTION_TAB.get(_skey, _TAB_KNOWLEDGE) != _tkey:
                continue
            if query.section and _skey != query.section:
                continue
            _rows = _by_section.get(_skey) or []
            if not _rows:
                continue
            _tab_sections.append((_tkey, _tlabel, _skey, _rows))

    if query.only_key:
        # A single-row lookup keeps ONLY its row before anything per-row is
        # computed — the wire projection, the sync-state annotation and the
        # cursor bookkeeping below all run over what survives here.
        _tab_sections = [
            (_tk, _tl, _sk, [c for c in rows if str(c.get("key") or "") == query.only_key])
            for _tk, _tl, _sk, rows in _tab_sections
        ]
        _tab_sections = [entry for entry in _tab_sections if entry[3]]
    flat_ordered: list = [c for _, _, _, rows in _tab_sections for c in rows]
    # Each row's POSITION, in the same order — what the keyset cursor names.
    # `_tab_sections` is already flattened tab-then-section, so its index is
    # the combined tab+section rank.
    flat_coords: list[tuple[str, int, int, str, str]] = [
        (_skey, _stable_section_rank(_tk, _skey), _i, str(c.get("key") or ""), _row_sort_value(c, query.sort))
        for _tk, _tl, _skey, _rows in _tab_sections
        for _i, c in enumerate(_rows)
    ]

    # Paging: `limit <= 0` (the web route's own call) means "every row",
    # since the page has no pagination UI and must render everything it is
    # authorized to see. A positive limit is clamped to `LIBRARY_MAX_PAGE_
    # SIZE` — Task 2's API/CLI apply `LIBRARY_DEFAULT_PAGE_SIZE` themselves
    # when the caller passes none, so only the ceiling is enforced here.
    #
    # The cursor is opaque (`app.cursor`), not a bare offset string, so a
    # client can never build its own and skip the validation the decoder
    # does. `GET /api/library` decodes it a second time, ahead of this call,
    # purely to turn a malformed one into a typed 400 before any row work
    # happens — this decode is what actually drives the slice, and a junk
    # cursor here fails soft to offset 0 rather than crashing the web route,
    # whose own call never sets one.
    _scope = library_cursor_scope(query)
    # Fails CLOSED: an unusable cursor raises `InvalidLibraryCursorError`
    # rather than quietly restarting this caller at page one (round 8).
    _offset = _resume_index(decode_library_cursor(query.cursor, query), flat_coords, sort=query.sort)
    _limit = min(query.limit, LIBRARY_MAX_PAGE_SIZE) if query.limit and query.limit > 0 else 0
    if _limit > 0:
        page_slice = flat_ordered[_offset : _offset + _limit]
        _last = _offset + len(page_slice) - 1
        next_cursor = (
            encode_key_cursor((_scope, *(str(part) for part in flat_coords[_last])))
            if _last + 1 < len(flat_ordered)
            else None
        )
    else:
        page_slice = flat_ordered[_offset:] if _offset else flat_ordered
        next_cursor = None
    _page_ids = {id(c) for c in page_slice}

    tabs_structured = []
    for _tkey, _tlabel in _TAB_LABELS:
        if query.tab and query.tab != _tkey:
            continue
        _out_secs = [
            {
                "key": _skey,
                "label": _SECTION_LABELS.get(_skey) or _skey,
                "lede": _SECTION_HINTS.get(_skey, ""),
                # Authorized matches for the CURRENT query, independent of
                # the page window — not the pre-filter section count.
                "total": len(_rows),
                "rows": [LibraryRowModel(wire=_build_wire(c), page=c) for c in _rows if id(c) in _page_ids],
            }
            for _tk, _tl, _skey, _rows in _tab_sections
            if _tk == _tkey
        ]
        if _out_secs:
            tabs_structured.append({"key": _tkey, "label": _tlabel, "sections": _out_secs})

    # `rows` is the SAME paged, query-filtered set as the sections above,
    # built independently rather than aliasing `items` (a prior round's
    # `flat_rows = items` made the page-vs-model parity test tautological —
    # any consumer mutating one list could no longer silently affect the
    # other, and the two are now genuinely derived, not identical objects).
    wire_rows = [LibraryRowModel(wire=_build_wire(c), page=c) for c in page_slice]

    return {
        "definitions": library_definitions,
        # TWO deliberately different scopes, and the difference is the
        # contract (Devin Review on #2529, round 7 — "confirm clients expect
        # these different scopes"):
        #
        # * `counts` is the caller's WHOLE authorized Library — it does not
        #   move with `query`/`filters`/`section`. It answers "what is in
        #   here", which is what the web page renders server-side (the page
        #   asks for every row it may see, `limit=0`, and filters in the
        #   browser) and what its "Agents use it" badge deliberately keeps
        #   as an unfiltered tally (`data-stack-count` in `library.html`).
        # * `tabs[].sections[].total` is scoped to THIS request's query —
        #   authorized matches, independent of the page window. It answers
        #   "how much did I just match", the number the web recomputes
        #   client-side as the reader narrows (`refreshItemCount`, and the
        #   tab badges, which count matches under every facet EXCEPT the tab
        #   itself, as faceted search conventionally does).
        #
        # So a client building "N results" text reads `total`, never
        # `counts`; a client drawing an inventory/tab bar reads `counts`.
        "counts": {
            "knowledge": _tab_counts.get(_TAB_KNOWLEDGE, 0),
            "capabilities": _tab_counts.get(_TAB_CAPABILITIES, 0),
            "in_stack": library_in_stack_count,
        },
        "tabs": tabs_structured,
        "rows": wire_rows,
        "load_errors": _load_errors,
        "next_cursor": next_cursor,
        # ── Everything `library_page` still needs to build its own ctx,
        # unchanged in shape from before the extraction ──────────────────
        "library_sections": library_sections,
        "library_tabs": library_tabs,
        "library_definitions": library_definitions,
        "library_grantable_exists": library_grantable_exists,
        "library_items": items,
    }
