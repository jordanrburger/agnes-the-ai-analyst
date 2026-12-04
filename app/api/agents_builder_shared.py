"""Shared helpers behind the `/agents` builder's declaration -> enforced
scope mapping.

Originally lived in `app/api/agents.py`, the FastAPI router that served the
builder's own `/api/agents*` CRUD surface. Task C1.1 (remediation-program
Track C1, "one agent model") folded that surface's request/response shape
into `/api/v1/agents*` (`app/api/agents_admin.py`); Task C1.2 then deleted
the now-redundant router outright (LD3: no deprecation window — see
`docs/superpowers/plans/2026-08-26-one-agent-model.md`). These helpers moved
here, unchanged, because `agents_admin.py` still needs them and a router
module is the wrong home for functions with no route of their own.

The builder's `knowledge` / `plugins` columns are the UI's declaration;
`agent_scope` + the four `*_mode` columns are what the runtime actually
enforces (`src/agent_scope_intersection.py`). `_sync_builder_scope` keeps the
two in agreement on every create/update through either surface, so the JSON
columns stay authoritative for what the page renders while never drifting
from what the runtime honours.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Any

from fastapi import HTTPException

from app.resource_types import ResourceType
from src.repositories import agents_repo, resource_grants_repo

logger = logging.getLogger(__name__)

AGENT_SLUG_MAX = 64
_LEGACY_SLUG_MAX = 100
_SLUG_RE = re.compile(r"[^a-z0-9]+")
# Reserved for the per-owner seeded default agent (``agents_repo().
# get_or_create_default``), never claimable by a user-created one. Mirrors
# ``app/api/agents_admin.py``'s ``_RESERVED_SLUGS``.
_DEFAULT_AGENT_SLUG = "default"

# An agent's real id is always ``str(uuid.uuid4())`` (``src/repositories/
# agents.py::create``). ``get_runnable_by_slug`` checks the caller's OWN slug
# namespace before falling back to treating the string as an id (TEAG-220),
# so a caller who owns a slug shaped exactly like some OTHER agent's id would
# have that owned agent silently run instead of the one they meant to
# address (Devin review on PR #2865) — the id-shaped string never even
# reaches the id branch. Reserved here so neither an explicit slug
# (``app.api.agents_admin._validate_new_slug``) nor an auto-derived one
# (``_unique_slug`` below, and by extension ``_draft_slug_rename``) can ever
# produce that shape.
_AGENT_ID_SHAPE_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _looks_like_agent_id(slug: str) -> bool:
    return bool(_AGENT_ID_SHAPE_RE.match(slug))


def _auto_slug(name: str, *, max_length: int = AGENT_SLUG_MAX) -> str:
    """URL-safe slug from an agent name.

    Falls back to ``"agent"`` for names with no alphanumerics (e.g. "!!!"),
    which would otherwise collapse to an empty slug and cause spurious
    collisions on the second such name. Mirrors
    ``app/api/collections.py::_auto_slug``.
    """
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return _SLUG_RE.sub("-", folded.lower()).strip("-")[:max_length].strip("-") or "agent"


def _slug_tracks_name(slug: str, name: Any, *, allow_legacy: bool = True) -> bool:
    """Is ``slug`` what this module would derive from ``name``?

    Accepts the uniqueness suffix (``revenue-analyst-2``), so an agent that
    lost a name race still counts as tracking. An unnamed agent tracks the
    literal ``agent`` placeholder, since that is what a blank-name create
    derives — the placeholder is not a special case, it is just the slug of
    a nameless agent.
    """
    text = (name or "").strip() if isinstance(name, str) else ""
    suffixed = re.fullmatch(r"(.+)(-\d+)", slug)
    limits = (AGENT_SLUG_MAX, _LEGACY_SLUG_MAX) if allow_legacy else (AGENT_SLUG_MAX,)
    for limit in limits:
        base = _auto_slug(text, max_length=limit)
        if slug == base or (
            suffixed is not None and suffixed.group(1) == base[: limit - len(suffixed.group(2))].rstrip("-")
        ):
            return True
    return False


def _draft_slug_rename(before: dict[str, Any], new_name: Any, owner_user_id: str) -> str | None:
    """The slug to move to when renaming a draft, else ``None``.

    The builder creates the row on "New agent", before the user types a
    name, so a blank-name create falls back to the slug ``agent`` (then
    ``agent-2``, …). Nothing re-derived it afterwards, so an agent
    displayed as "Revenue Analyst" kept answering on ``/agent`` — and the
    slug is the public address (``POST /api/v1/agents/{slug}/responses``,
    ``agnes chat <slug>``), which the builder shows nowhere.

    The slug follows the name for as long as BOTH hold:

    - the agent is still a ``draft``. Marking it ready is what publishes
      the address, and from then on it may be wired into a script, so it
      freezes — placeholder or not.
    - its slug still tracks its current name. A slug set by any other
      means has stopped being a function of the name, so a rename must not
      silently relocate it.

    Re-deriving on EVERY draft rename, rather than once off the
    placeholder, is what the builder's save behaviour requires: it PATCHes
    each field edit behind a short debounce, so pausing mid-word flushes a
    partial name. A once-only rule would latch onto that fragment and hand
    the finished agent the address ``rev`` — worse than the placeholder it
    replaced, and not fixable from the UI (Devin Review on #1225).

    Returns ``None`` when the re-derived slug would equal the current one,
    so an unsluggable name ("!!!", which falls back to ``agent``) cannot
    push the agent onto ``agent-2`` via the uniqueness search.
    """
    name = (new_name or "").strip() if isinstance(new_name, str) else ""
    if not name:
        return None
    if before.get("is_default"):
        # The seeded default agent's slug is a RESERVED address —
        # `POST /api/v1/agents/default/responses`, `_RESERVED_SLUGS` in
        # agents_admin.py, and every web chat's attribution
        # (`app/api/chat.py::_default_agent_id`) resolve through it. It is
        # also seeded with no status, which COALESCEs to `draft`, so it is a
        # PERMANENT draft the builder happily renames: without this exemption
        # the rule would relocate that address and never freeze it again.
        return None
    from src.agent_chat_setup.names import is_placeholder_name

    if (before.get("status") or "") != "draft" and not is_placeholder_name(before.get("name")):
        return None
    current = before.get("slug") or ""
    if not _slug_tracks_name(current, before.get("name")):
        return None
    old_name = (before.get("name") or "").strip() if isinstance(before.get("name"), str) else ""
    if name == old_name:
        return None
    new_base = _auto_slug(name)
    if _slug_tracks_name(current, name, allow_legacy=False) and (
        current == new_base or new_base == _auto_slug(old_name) or _unique_slug(new_base, owner_user_id) != new_base
    ):
        # Already an acceptable slug for the NEW name — including a suffixed
        # form. Bailing here is what stops the slug walking upward: the
        # builder re-sends the unchanged `name` on every field edit, and
        # `_unique_slug` has no notion of the row being updated, so it counts
        # this agent's own `revenue-analyst-2` as taken and would answer
        # `-3`, then `-4` on the next save, up to the 999 cap. It also covers
        # the unsluggable rename ("!!!" -> the `agent` placeholder the row
        # already holds).
        return None
    resolved = _unique_slug(new_base, owner_user_id)
    return None if resolved == current else resolved


def _unique_slug(base: str, owner_user_id: str) -> str:
    """First free slug in ``base``, ``base-2``, ``base-3``, … for one owner.

    Agents are user-named and duplicates are ordinary (one person naming two
    agents "Analyst"), so a name clash must not surface as a 409 the way an
    admin-curated slug would. The table's ``(owner_user_id, slug)`` UNIQUE is
    per-owner, so the search is scoped to the owner.

    ``include_deleted=True`` is load-bearing: ``delete`` only sets
    ``deleted_at`` while the UNIQUE spans deleted rows, so searching live rows
    only would report a soft-deleted agent's slug as free and drive the INSERT
    straight into a ConstraintException.

    ``"default"`` is reserved for the per-owner seeded default agent, exactly as
    ``app/api/agents_admin.py``'s ``_RESERVED_SLUGS`` treats it. The governance
    router rejects it outright; here the slug is derived from a user-typed name,
    so an agent called "Default" is suffixed to ``default-2`` rather than 400'd.
    Without this an ordinary name could claim the slug before the owner's first
    chat seeded the real default — which then lands on ``default-2``, and
    ``POST /api/v1/agents/default/responses`` would address the user's agent
    instead of the default.

    ``_looks_like_agent_id(base)`` is reserved the same way: an agent
    literally named after a UUID would otherwise auto-derive a slug shaped
    exactly like some OTHER agent's real id, which ``get_runnable_by_slug``
    would resolve to THIS owned agent before ever trying the id branch
    (TEAG-220, Devin review on PR #2865).
    """

    base = base[:AGENT_SLUG_MAX].rstrip("-") or "agent"
    repo = agents_repo()
    if (
        base != _DEFAULT_AGENT_SLUG
        and not _looks_like_agent_id(base)
        and repo.get_by_slug(owner_user_id, base, include_deleted=True) is None
    ):
        return base
    for n in range(2, 1000):
        suffix = f"-{n}"
        candidate = f"{base[: AGENT_SLUG_MAX - len(suffix)].rstrip('-')}{suffix}"
        if repo.get_by_slug(owner_user_id, candidate, include_deleted=True) is None:
            return candidate
    # Pathological (999 same-named agents) — fall back to a random suffix
    # rather than raising, so creation never hard-fails on naming alone.
    import secrets

    suffix = f"-{secrets.token_hex(4)}"
    return f"{base[: AGENT_SLUG_MAX - len(suffix)].rstrip('-')}{suffix}"


def _decode(raw: Any, fallback: Any) -> Any:
    """Decode a JSON-text column (knowledge/plugins/surfaces) to its object."""
    if raw is None or raw == "":
        return fallback
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


#: Knowledge-section item types, in probe order. A knowledge id is one of
#: these three kinds (see `agents_page`'s `knowledge_sources`), and only the
#: id reaches the API, so the server re-derives the kind by lookup.
_KNOWLEDGE_ITEM_TYPES = ("data_package", "memory_domain", "collection")

#: Scope rows the builder OWNS and may therefore replace wholesale. Any other
#: item_type — `slack_channel` routing bindings, `table` / `connection` rows
#: set through `/api/v1/agents` or `agnes agent scope set` — belongs to the
#: governance surface and must survive a builder edit untouched.
_BUILDER_ITEM_TYPES = frozenset({*_KNOWLEDGE_ITEM_TYPES, "plugin"})


def _classify_knowledge(ids: list[str]) -> list[tuple]:
    """Map builder knowledge ids onto ``(item_type, item_id)`` scope rows.

    Does NOT itself check whether the caller can reach the resource — that
    is `_sync_builder_scope`'s job (the D-C2 write-gate, task C2.1), which
    runs on the ``(item_type, item_id)`` pairs this returns and 403s a
    non-admin writer's UNREACHABLE ``data_package``/``collection`` id before
    it ever reaches `set_scope`. This function only resolves WHICH registry
    an id belongs to.

    An id matching no registry is dropped with a log line — storing it would
    be an enforced-scope row that can never resolve.
    """
    from src.repositories import data_packages_repo, file_corpora_repo, memory_domains_repo

    out: list[tuple] = []
    for raw in ids:
        item_id = (raw or "").strip()
        if not item_id:
            continue
        for item_type, lookup in (
            ("data_package", lambda i: data_packages_repo().get(i)),
            ("memory_domain", lambda i: memory_domains_repo().get(i)),
            ("collection", lambda i: file_corpora_repo().get(i)),
        ):
            try:
                if lookup(item_id):
                    out.append((item_type, item_id))
                    break
            except Exception as e:  # a registry blip must not fail the save
                logger.warning("agents: %s lookup failed for %s: %s", item_type, item_id, e)
        else:
            logger.warning("agents: knowledge id %s matches no known resource — not scoped", item_id)
    return out


_STORE_LISTING_PREFIX = "flea-"
_CURATED_LISTING_PREFIX = "curated-"


def _canonical_plugin_id(raw: str) -> str:
    from src.repositories import marketplace_registry_repo, store_entities_repo

    if raw.startswith(_STORE_LISTING_PREFIX) and "/" not in raw:
        entity_id = raw[len(_STORE_LISTING_PREFIX) :]
        try:
            return entity_id if entity_id and store_entities_repo().get(entity_id) else raw
        except Exception as e:
            logger.warning("agents: store lookup failed for plugin id %s: %s", raw, e)
            return raw
    if raw.startswith(_CURATED_LISTING_PREFIX):
        slug, sep, name = raw.partition("/")
        marketplace_id = slug[len(_CURATED_LISTING_PREFIX) :]
        if not sep or not name or not marketplace_id:
            return raw
        try:
            registry = marketplace_registry_repo()
            if registry.get(slug) is None and registry.get(marketplace_id) is not None:
                return f"{marketplace_id}/{name}"
        except Exception as e:
            logger.warning("agents: marketplace lookup failed for plugin id %s: %s", raw, e)
    return raw


_SCOPE_ITEM_NOUNS = {"connection": "connection", "data_package": "data", "collection": "collection", "table": "table"}


def scope_item_refused(item_type: str, item_id: str) -> HTTPException:
    noun = _SCOPE_ITEM_NOUNS.get(item_type, item_type.replace("_", " "))
    return HTTPException(
        status_code=403,
        detail={
            "code": "scope_item_not_accessible",
            "message": f"You don't have access to this {noun} yourself, so you can't add it to this agent. "
            "Ask an admin to give you access, or to add it for you.",
            "item_type": item_type,
            "item_id": item_id,
        },
    )


def _sync_builder_scope(
    agent_id: str,
    knowledge: list[str],
    plugins: list[str],
    writer_user_id: str,
    connections: list[str] | None = None,
) -> None:
    """Rewrite the agent's builder-owned ``agent_scope`` rows from a
    declaration, preserving every governance-owned row.

    ``set_scope`` replaces the whole set, so the preserved rows have to be
    read and passed back through — dropping a `slack_channel` binding here
    would silently unroute a channel whose turns then fall back to the
    mentioning user's own authority.

    ``writer_user_id`` is the authenticated caller making THIS save — every
    row `set_scope` (re-)writes below is attributed to them (C2.1). Both
    callers of this function (`create_agent`/`update_agent` in
    `agents_admin.py`) are ownership-gated (`_load_agent(require_owner=
    True)`), so this is always the agent's owner in practice; it is also the
    D-C2 write-gate's WRITER — a non-admin ``writer_user_id`` may only
    declare a ``data_package``/``collection`` id they can currently reach
    themselves (403 ``scope_item_not_accessible`` otherwise). Preserved
    governance rows are NOT re-checked here — they were already gated when
    THEIR writer originally wrote them.
    """

    repo = agents_repo()
    owned = _BUILDER_ITEM_TYPES if connections is None else _BUILDER_ITEM_TYPES | {"connection"}
    current = [(i["item_type"], i["item_id"]) for i in repo.get_scope(agent_id)]
    held = set(current)
    preserved = [pair for pair in current if pair[0] not in owned]
    declared = _classify_knowledge(knowledge or [])
    declared += [("plugin", _canonical_plugin_id(p.strip())) for p in (plugins or []) if (p or "").strip()]
    if connections is not None:
        held_connections = {item_id for item_type, item_id in held if item_type == "connection"}
        declared += [
            ("connection", c) for c in (_validated_connections(connections, writer_user_id, held_connections) or [])
        ]

    from src.agent_scope_intersection import first_inaccessible_data_item

    offender = first_inaccessible_data_item(writer_user_id, [pair for pair in declared if pair not in held])
    if offender is not None:
        raise scope_item_refused(*offender)

    # Dedupe, preserving order: `agent_scope`'s composite PK rejects a
    # repeated pair, and `set_scope` inserts row by row.
    seen: set = set()
    items: list[tuple] = []
    for pair in preserved + declared:
        if pair in seen:
            continue
        seen.add(pair)
        items.append(pair)
    repo.set_scope(agent_id, items, granted_by=writer_user_id)


def _granted_agent_ids(user_id: str) -> set:
    """Agent ids granted to one of ``user_id``'s groups."""

    try:
        return set(resource_grants_repo().list_resource_ids_for_user(user_id, ResourceType.AGENT.value))
    except Exception as e:
        logger.warning("agents: could not resolve grants for %s: %s", user_id, e)
        return set()


def _hydrate_builder_axes(
    agent_id: str,
    knowledge: list[str],
    plugins: list[str],
    scope_rows: list[dict] | None = None,
) -> tuple:
    """Fill empty ``knowledge``/``plugins`` from the stored ``agent_scope`` rows.

    The two writers disagree about where a builder-axis scope lives.
    ``/api/v1/agents`` and ``agnes agent scope set`` write ``agent_scope`` rows
    and never touch the JSON columns; the builder-shape create/update writes
    both. The same agent is listed either way (``list_for_user`` returns
    every owned agent), so a governance-created agent rendered "0 sources ·
    0 tools" while holding real scope — and the first declaration edit wiped
    all four builder-owned axes through :func:`_sync_builder_scope`, with the
    user never having seen what they were destroying.

    Hydrating on read makes the screen agree with what the runtime enforces and
    makes a save round-trip lossless. Only EMPTY lists are filled: once the
    builder has written a declaration, that declaration is the truth and an
    axis the user cleared must stay cleared.

    ``scope_rows`` lets a caller supply this agent's rows from a batched read.
    The list endpoint projects every agent the caller can see, so leaving each
    to fetch its own made the listing an N+1 (Devin Review on #1520). Omitted,
    the rows are read here for the single-agent path.
    """

    if knowledge and plugins:
        return knowledge, plugins
    if scope_rows is not None:
        rows = scope_rows
    else:
        try:
            rows = agents_repo().get_scope(agent_id)
        except Exception as e:  # a scope read must never 500 the caller
            logger.warning("agents: could not hydrate builder axes for %s: %s", agent_id, e)
            return knowledge, plugins
    if not knowledge:
        knowledge = [r["item_id"] for r in rows if r.get("item_type") in _KNOWLEDGE_ITEM_TYPES]
    if not plugins:
        plugins = [r["item_id"] for r in rows if r.get("item_type") == "plugin"]
    return knowledge, plugins


def _validated_connections(
    connections: list[str] | None,
    writer_user_id: str,
    held: set[str] | frozenset[str] = frozenset(),
) -> list[str] | None:
    if connections is None:
        return None
    from src.agent_scope_intersection import first_inaccessible_data_item
    from src.repositories import mcp_sources_repo

    out: list[str] = []
    for raw in connections:
        source_id = (raw or "").strip()
        if not source_id or source_id in out:
            continue
        if mcp_sources_repo().get(source_id) is None:
            logger.warning("agents: connection id %s matches no MCP source — not scoped", source_id)
            continue
        out.append(source_id)
    offender = first_inaccessible_data_item(writer_user_id, [("connection", c) for c in out if c not in held])
    if offender is not None:
        raise scope_item_refused(*offender)
    return out


def _connection_ids(rows: list[dict]) -> list[str]:
    return [r["item_id"] for r in rows if r.get("item_type") == "connection"]


def _template_prefill(entity_id: str, user: dict) -> dict[str, Any]:
    """Read an Agent Template's markdown into builder fields.

    The template brings the role, instructions, tone and greeting. Data is
    named, not carried: a template lists the data packages it works best
    with by name, and only the ones that exist on this instance and that the
    caller can use come back, as ``knowledge`` package ids the person can
    remove again in the builder.

    Visibility is enforced with the store's own gate, so a template the caller
    cannot read 404s here exactly as it would on the store detail route.
    """
    from app.agent_templates import BUILTIN_PREFIX, load_builtin, template_fields
    from app.api.agent_templates import offered_and_gaps, suggested_schedule

    if entity_id.startswith(BUILTIN_PREFIX):
        builtin = load_builtin(entity_id[len(BUILTIN_PREFIX) :])
        if builtin is None:
            raise HTTPException(status_code=404, detail="template_not_found")
        prefilled: dict[str, Any] = {
            "name": builtin["title"],
            "instructions": builtin["instructions"],
            "role": builtin["role"] or builtin["description"],
        }
        for key in ("tone", "greeting"):
            if builtin[key]:
                prefilled[key] = builtin[key]
        offered, gaps = offered_and_gaps(builtin["suggested_data"], user["id"])
        if offered:
            prefilled["knowledge"] = [d["package_id"] for d in offered]
        prefilled["suggested_schedule"] = suggested_schedule(builtin)
        prefilled["data_gaps"] = gaps
        return prefilled

    from app.api.store import _enforce_visibility, _entity_dir
    from app.auth.dependencies import _get_db
    from src.repositories import store_entities_repo

    entity = store_entities_repo().get(entity_id)
    if not entity or entity.get("type") != "agent":
        raise HTTPException(status_code=404, detail="template_not_found")

    conn = next(_get_db())
    try:
        _enforce_visibility(entity, user, conn)
    finally:
        try:
            conn.close()
        except Exception:
            pass

    agents_dir = _entity_dir(entity_id) / "plugin" / "agents"
    docs = sorted(agents_dir.glob("*.md")) if agents_dir.is_dir() else []
    if not docs:
        raise HTTPException(status_code=422, detail="template_has_no_content")

    fields = template_fields(docs[0].read_text(encoding="utf-8", errors="replace"))
    out: dict[str, Any] = {
        "instructions": fields["instructions"],
        "name": (entity.get("title") or fields.get("title") or entity.get("name") or "").strip(),
    }
    for key in ("role", "tone", "greeting"):
        if fields.get(key):
            out[key] = fields[key]
    if "role" not in out:
        out["role"] = (entity.get("description") or "").strip()[:500]
    offered, gaps = offered_and_gaps(fields["suggested_data"], user["id"])
    if offered:
        out["knowledge"] = [d["package_id"] for d in offered]
    out["suggested_schedule"] = suggested_schedule(fields)
    out["data_gaps"] = gaps
    return out
