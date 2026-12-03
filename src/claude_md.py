"""Render the analyst-workspace CLAUDE.md prompt.

The template source is admin-editable at /admin/workspace-prompt.  When no
override is set, the default content is the Jinja2 markdown template shipped
at config/claude_md_template.txt.  When an override is saved, it replaces the
default for every call to render_claude_md().

Override content is a Jinja2 template (autoescape=False, StrictUndefined).
Available placeholders: instance.{name,subtitle}, server.{url,hostname},
sync_interval, data_source.{type,source_types}, tables (list of
{name,description,query_mode,source_type}), metrics.{count,categories},
semantic_layer.has_models (True iff the calling user can read >=1 valid
semantic model), semantic_layer.models (list of {slug,name,description,instructions}
for every model the user can read — the one-line catalog; `instructions`
is the author's own `ai_context.instructions`, truncated),
semantic_layer.cache_ttl_hours (the TTL `agnes pull` stamps into every
rendered `semantic/<slug>/…` cache file's header,
src/semantic/cache_render.py), graph.enabled (True iff the `graph` feature
switch is on for this instance), collections.{entries,total} (the document
collections the caller can reach — `entries` is RBAC-filtered
{id,slug,name,description,source,files} capped at PROMPT_COLLECTIONS_LIMIT,
`source` the connected system a collection mirrors or None; `total` the
uncapped count), marketplaces (RBAC-filtered list),
user.{id,email,name,is_admin,groups}, now, today, chat_icons (inline icon
names the chat UI renders — see src/chat_icons.py).

See also: surfaced as the "Agent Workspace Prompt" admin editor at
/admin/workspace-prompt.
"""

from __future__ import annotations

import logging
import unicodedata
import posixpath
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import duckdb

from app.instance_config import (
    get_data_source_type,
    get_instance_name,
    get_instance_subtitle,
    get_sync_interval,
)
from connectors.internal.claude_enterprise_notes import with_claude_enterprise_notes
from src.chat_icons import CHAT_INLINE_ICON_NAMES
from src.how_to_talk import HOW_TO_TALK, HOW_TO_TALK_INTRO
from src.prompt_render import make_prompt_env

logger = logging.getLogger(__name__)


def _load_default_template() -> str:
    """Load the shipped CLAUDE.md default template.

    Resolution order (first hit wins):
      1. importlib.resources lookup in the installed `config` package — works
         in both editable installs and wheel-installed deployments. This is
         the canonical path on container deployments where `/app/config/`
         may be bind-mounted to overlay instance-specific config (instance.yaml)
         and shadow the image-baked template file.
      2. Filesystem path relative to this module — for dev runs from a checkout.
      3. Last-resort embedded fallback so the renderer never fails outright.
    """
    # 1. Package-resource path (preferred — works under wheel installs)
    try:
        from importlib import resources

        ref = resources.files("config").joinpath("claude_md_template.txt")
        if ref.is_file():
            return ref.read_text(encoding="utf-8")
    except (ModuleNotFoundError, FileNotFoundError, OSError):
        pass

    # 2. Filesystem path relative to this module (dev checkout)
    fs_path = Path(__file__).resolve().parent.parent / "config" / "claude_md_template.txt"
    if fs_path.exists():
        return fs_path.read_text(encoding="utf-8")

    # 3. Embedded fallback (image stripped down, partial Docker COPY, etc.)
    return (
        "# {{ instance.name }} — AI Harness\n\n"
        "This workspace is connected to {{ server.url }}.\n"
        "Data refreshes every {{ sync_interval }}.\n"
    )


def _missing_table_excs() -> tuple[type[BaseException], ...]:
    """Exception types that mean 'the backing table doesn't exist yet'
    (e.g. a half-migrated DB) — the graceful-degrade boundary this module
    has tolerated since the original DuckDB-only ``duckdb.CatalogException``
    catch. Postgres surfaces the same condition as
    ``sqlalchemy.exc.ProgrammingError`` (wrapping ``UndefinedTable``), so
    both are caught regardless of which backend the repo factory resolves
    to."""
    excs: tuple[type[BaseException], ...] = (duckdb.CatalogException,)
    try:
        from sqlalchemy.exc import ProgrammingError

        excs = excs + (ProgrammingError,)
    except ImportError:
        pass
    return excs


def _list_tables(conn: duckdb.DuckDBPyConnection | None, *, user: dict) -> list[dict[str, Any]]:
    """Return registered tables filtered by the calling user's RBAC grants.

    For admins, returns all tables. For non-admins, returns only tables the
    user has explicit ``resource_grants(resource_type='table')`` access to.
    """
    from src.rbac import get_accessible_tables
    from src.repositories import table_registry_repo

    try:
        allowed_ids = get_accessible_tables(user, conn)  # None=admin, list=non-admin
        if allowed_ids is not None and not allowed_ids:
            return []
        rows = table_registry_repo().list_all()
    except _missing_table_excs():
        return []
    if allowed_ids is not None:
        allowed_set = set(allowed_ids)
        rows = [r for r in rows if r.get("id") in allowed_set]
    return [
        {
            "name": r.get("name"),
            "description": r.get("description") or "",
            "query_mode": r.get("query_mode") or "local",
            "source_type": r.get("source_type") or "",
        }
        for r in with_claude_enterprise_notes(rows)
    ]


def _metrics_summary(conn: duckdb.DuckDBPyConnection | None, *, user: dict) -> dict[str, Any]:
    """Count/categories for metrics the calling user's table-stack grants
    cover — same gate as GET /api/metrics (app/api/metrics.py:_first_inaccessible_table).
    A metric with no table_name/tables (nothing to gate) is always visible.
    """
    from app.api.metrics import _first_inaccessible_table
    from src.rbac import get_accessible_tables
    from src.repositories import metric_repo

    try:
        rows = metric_repo().list()
        allowed = get_accessible_tables(user, conn)  # None=admin, list=non-admin
        allowed_set = None if allowed is None else set(allowed)
        rows = [r for r in rows if _first_inaccessible_table(r, allowed_set) is None]
    except _missing_table_excs():
        return {"count": 0, "categories": []}
    return {
        "count": len(rows),
        "categories": sorted({r.get("category") for r in rows if r.get("category")}),
    }


# `ai_context.instructions` is authored prose of unbounded length, and this
# file is read on every session start — a model author's essay must not become
# the prompt. Long enough for a real rule ("always filter orders by tenant_id;
# refunds are excluded"), short enough that ten models stay affordable.
_MODEL_INSTRUCTIONS_MAX_CHARS = 300


def _model_instructions(document_json: Any) -> str:
    """The model author's own ``ai_context.instructions``, truncated to
    ``_MODEL_INSTRUCTIONS_MAX_CHARS``.

    Reads the document's TOP-LEVEL model ``ai_context`` — the Ossie schema
    allows either a bare string or an object with ``instructions``, and both
    forms are the same authored steering (same reading as
    ``src/semantic_context.py::_summary``). Per-dataset and per-metric
    ``ai_context`` is deliberately NOT gathered here: it belongs to the
    object, reaches the agent through the rendered `semantic/<slug>/` cache
    and ``get_semantic_context``, and would flood this file.

    A row holding several models (legal, though rare) contributes the first
    one that declares instructions — an arbitrary pick would be worse than a
    deterministic one, and the full text is one `agnes semantic-model
    context` call away either way.
    """
    if not isinstance(document_json, dict):
        return ""
    for model in document_json.get("semantic_model") or []:
        if not isinstance(model, dict):
            continue
        ai_context = model.get("ai_context")
        if isinstance(ai_context, dict):
            ai_context = ai_context.get("instructions")
        if not isinstance(ai_context, str) or not ai_context.strip():
            continue
        text = " ".join(ai_context.split())
        if len(text) > _MODEL_INSTRUCTIONS_MAX_CHARS:
            return text[: _MODEL_INSTRUCTIONS_MAX_CHARS - 1].rstrip() + "…"
        return text
    return ""


def _semantic_layer_models(conn: duckdb.DuckDBPyConnection | None, *, user: dict[str, Any]) -> list[dict[str, Any]]:
    """Every ``status='valid'`` semantic model the calling user can read,
    as ``{"slug", "name", "description", "instructions"}`` — same RBAC tier
    as ``GET /api/semantic-models/search`` (``app/api/semantic_models.py::
    _can_read_model``: admin, a grant on the model itself, or a grant on a
    Data Package it's linked to).

    Feeds both the "Semantic layer" section's gate (``semantic_layer
    .has_models``, unchanged since it's now ``bool(models)``) and its
    one-line model catalog (Fáze 1 physical-distribution plan, item 4) — a
    user with zero accessible models gets neither.

    ``instructions`` is the author's own ``ai_context.instructions``: the one
    field a model declares *for the agent*, which until now reached no agent
    surface at all. Empty string when the model declares none.
    """
    from app.api.semantic_models import _can_read_model
    from src.repositories import semantic_model_repo
    from src.semantic.effective import effective_rows

    try:
        rows = semantic_model_repo().list_all()
        # _can_read_model stays INSIDE the guard: it hits resource_grants /
        # user_group_members / data_package_semantic_models, any of which may be
        # absent on a half-migrated database — the whole onboarding document
        # must degrade to "no section", not error (mirrors _metrics_summary;
        # Devin review on #1398).
        # `conn` may be None on Postgres (see this module's entry points). The
        # callee's annotation has not caught up, and it is reached only inside
        # the guard above, which degrades to "no section" — so widening
        # `app/api/semantic_models._can_read_model` is left to whoever owns it.
        readable = [
            row
            for row in rows
            if row.get("status") == "valid" and _can_read_model(user, row, conn)  # type: ignore[arg-type]
        ]
        return [
            {
                "slug": row.get("slug"),
                "name": row.get("name"),
                "description": row.get("description") or "",
                "instructions": _model_instructions(row.get("document_json")),
            }
            for row in effective_rows(readable)
        ]
    except _missing_table_excs():
        return []


def _user_memory_enabled() -> bool:
    try:
        from app.chat.user_memory import chat_user_memory_available

        return chat_user_memory_available()
    except Exception:
        logger.exception("CLAUDE.md render: user memory availability could not be resolved; leaving it out")
        return False


def _brain_autopilot_on() -> bool:
    try:
        from src.corporate_memory.autopilot import autopilot_on

        return autopilot_on()
    except Exception:
        logger.exception("CLAUDE.md render: brain autopilot could not be resolved; treating it as off")
        return False


def _company_decisions_enabled() -> bool:
    try:
        from src.company_decisions.delivery import delivery_active

        return delivery_active()
    except Exception:
        logger.exception("CLAUDE.md render: company decisions availability could not be resolved; leaving it out")
        return False


def _cant_answer_reports_available() -> bool:
    from src.repositories import use_pg

    return bool(use_pg())


def _metric_governance_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("metric_governance"))


def _mention_count_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("collections_mention_count"))


def _answer_card_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("answer_card"))


def _artifacts_enabled() -> bool:
    from app.artifacts.access import artifacts_enabled

    return artifacts_enabled()


def _data_app_agent_access_enabled() -> bool:
    from app.instance_config import get_agent_data_app_access_enabled

    return get_agent_data_app_access_enabled()


def _quick_choices_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("quick_choices"))


def _agent_chat_setup_enabled() -> bool:
    from src.agent_chat_setup.switch import available

    return available()


def _settings_card_rails() -> str:
    from app.chat.agent_profile import SETTINGS_CARD_RAILS

    return SETTINGS_CARD_RAILS


def _chief_of_staff_enabled() -> bool:
    from src.chief_of_staff.provisioning import enabled

    return enabled()


def _tool_search_enabled() -> bool:
    try:
        from app.chat.tool_search import tool_search_enabled

        return tool_search_enabled()
    except Exception:
        logger.exception("CLAUDE.md render: chat tool search could not be resolved; leaving it out")
        return False


_ONTOLOGY_TERMS = 12
_ONTOLOGY_SYNONYMS = 4
_ONTOLOGY_NAME_CHARS = 60


def _ontology_name(name: str) -> str:
    visible = "".join(ch for ch in str(name) if unicodedata.category(ch) not in ("Cc", "Cf") or ch.isspace())
    return " ".join(visible.replace(";", ",").split())[:_ONTOLOGY_NAME_CHARS]


def _ontology_terms(reader: Any, conn: duckdb.DuckDBPyConnection | None) -> list[str]:
    from src.search.ontology_map import visible_terms

    out: list[str] = []
    for term in visible_terms(reader, conn)[:_ONTOLOGY_TERMS]:
        names = [_ontology_name(n) for n in term.synonyms[:_ONTOLOGY_SYNONYMS]]
        out.append(f"{_ontology_name(term.name)} (also: {', '.join(names)})" if names else _ontology_name(term.name))
    return out


def _graph_enabled() -> bool:
    """True iff this instance has the `graph` feature switched on.

    Gates the "Facts — entity and relationship questions" CLAUDE.md section:
    an instance with the feature off must not steer its agent toward tools
    that would all 404 (``app.auth.access.require_graph_enabled``). No RBAC
    narrowing here — the section only teaches WHEN to reach for the fact
    tools; the tools themselves (`graph_repo()`) enforce per-caller
    visibility on every call regardless of what this file says.
    """
    from app.instance_config import graph_guidance_enabled

    return graph_guidance_enabled()


def _marketplaces_for_user(conn: duckdb.DuckDBPyConnection | None, user: Any) -> list[dict[str, Any]]:
    """Return marketplaces with the plugins the user is allowed to see.

    Delegates RBAC filtering entirely to resolve_allowed_plugins, which
    returns List[dict] with marketplace_slug, original_name, etc.
    Results are grouped by marketplace slug; display names are fetched
    from marketplace_registry via the repo factory.
    """
    from src.repositories import marketplace_registry_repo

    try:
        from app.auth.session_principal import PRINCIPAL_TYPES
        from src.marketplace_filter import resolve_allowed_plugins, resolve_user_marketplace

        # Same as above: None-tolerant in practice (this whole block is wrapped),
        # annotation not yet widened at the callee.
        if isinstance(user, PRINCIPAL_TYPES):
            allowed = [e for e in resolve_user_marketplace(conn, user) if e.get("source") == "marketplace"]  # type: ignore[arg-type]
        else:
            allowed = resolve_allowed_plugins(conn, user)  # type: ignore[arg-type]
    except Exception:
        logger.exception("_marketplaces_for_user: marketplace plugin resolution failed")
        return []
    if not allowed:
        return []

    # Build slug → display name lookup from registry
    slugs = {p["marketplace_slug"] for p in allowed}
    try:
        all_rows = marketplace_registry_repo().list_all()
    except _missing_table_excs():
        all_rows = []
    slug_to_name: dict[str, str] = {r["id"]: r["name"] for r in all_rows if r["id"] in slugs}

    grouped: dict[str, dict[str, Any]] = {}
    for plugin in allowed:
        slug = plugin["marketplace_slug"]
        bucket = grouped.setdefault(
            slug,
            {
                "slug": slug,
                "name": slug_to_name.get(slug, slug),
                "plugins": [],
            },
        )
        bucket["plugins"].append({"name": plugin["original_name"]})

    return list(grouped.values())


#: How many collections the Workspace Prompt names inline. Every session
#: reads the prompt, so the inventory is a short, ranked list — connector
#: mirrors first, since they are the ones that answer "is it in
#: SharePoint?" — and past this the agent is told the total and pointed at
#: `collections_list` for the rest.
PROMPT_COLLECTIONS_LIMIT = 15


def _collections_for_user(conn: duckdb.DuckDBPyConnection | None, *, user: dict[str, Any]) -> dict[str, Any]:
    """The document collections the caller can reach, for the "Documents"
    section — ``{"entries": [...], "total": N}``.

    ``conn`` is handed to the RBAC check exactly as ``_list_tables`` hands
    it to ``get_accessible_tables`` — the admin/grant lookup must read the
    same system DB the rest of this render reads (``None`` on Postgres, where
    the factory resolves it).

    (``entries``, not ``items``: Jinja resolves ``collections.items`` to the
    dict's own ``.items`` method before it tries the key, so a template
    author writing the natural dotted form would get a bound method.)

    Each item is ``{id, slug, name, description, source, files}``; ``source``
    is the connected system the collection MIRRORS
    (``src/collection_sources.py`` — ``{type, type_label, connection_name,
    paths, label}``) or ``None`` for a hand-uploaded one. The same RBAC
    filter as ``GET /api/collections`` (``accessible_collection_ids``: admin
    sees all, otherwise grants ∪ owned), so the prompt never names a
    collection the caller's tools would then refuse.

    Why the prompt carries this at all (TEAG-21): a chat agent asked for a
    document "in SharePoint" looked for a mount and a connector CLI and told
    the user it had no SharePoint access, while the SharePoint mirror sat in
    a collection called ``00_Customers`` that nothing in its context tied to
    the word "SharePoint". Putting the collection and its source in the same
    line, before the first tool call, is what closes that gap.

    Fails EMPTY, never loud — same contract as every other helper here.
    """
    from app.auth.access import accessible_collection_ids
    from src.collection_sources import collection_sources
    from src.repositories import corpus_files_repo, file_corpora_repo
    from src.sharepoint_access.scope import file_count_scope

    empty: dict[str, Any] = {"entries": [], "total": 0}
    try:
        allowed = accessible_collection_ids(user, conn)  # None => admin, sees every collection
        rows = file_corpora_repo().list_all()
    except _missing_table_excs():
        return empty
    except Exception:
        logger.exception("_collections_for_user: collection read failed")
        return empty
    count_scope = file_count_scope(user, conn, allowed)
    if count_scope is not None:
        allowed = count_scope.accessible_collection_ids
    if allowed is not None:
        allowed_set = set(allowed)
        rows = [r for r in rows if r.get("id") in allowed_set]
    if not rows:
        return empty
    sources = collection_sources(count_scope)
    try:
        counts = corpus_files_repo().count_by_corpus(count_scope)
    except Exception:  # noqa: BLE001 — a count is decoration here, never a reason to fail
        counts = {}
    items = [
        {
            "id": r.get("id"),
            "slug": r.get("slug") or "",
            "name": r.get("name") or r.get("slug") or "",
            "description": r.get("description") or "",
            "source": sources.get(r.get("id") or ""),
            "files": int(counts.get(r.get("id"), 0) or 0),
        }
        for r in rows
    ]
    items.sort(key=lambda c: (c["source"] is None, -c["files"], c["name"].lower()))
    return {"entries": items[:PROMPT_COLLECTIONS_LIMIT], "total": len(items)}


def build_claude_md_context(
    # Accepts ``None`` for the same reason ``render_claude_md`` does. It DOES
    # pass the conn on (``_list_tables``, ``_metrics_summary``,
    # ``_semantic_layer_models``, ``_marketplaces_for_user``) — an earlier version
    # of this comment claimed otherwise, from a grep whose range collapsed on
    # its own end pattern. What is true is that every one of those tolerates
    # ``None`` and falls through to the repository factory
    # (``get_accessible_tables``'s conn is Optional, and the marketplace read
    # is wrapped), which is why Postgres has passed ``None`` here since #518.
    conn: duckdb.DuckDBPyConnection | None,
    *,
    user: dict[str, Any],
    server_url: str,
    is_sandbox: bool = False,
    has_cli: bool = True,
    data_overview: bool = False,
    now: datetime | None = None,
    graph_enabled: bool = True,
    access_reader: Any = None,
) -> dict[str, Any]:
    """Compose the Jinja2 render context for the CLAUDE.md template. Pure, no side effects.

    ``now`` pins the clock the template renders (``{{ now }}``, ``{{ today }}``).
    The default is the wall clock, which is right for a document written once at
    workspace init. A caller that must produce the SAME bytes for the same
    inputs has to pin it: the shipped template ends with "generated
    {{ today }}", so an unpinned render changes at every UTC date rollover.

    ``is_sandbox`` distinguishes the two surfaces that render this same
    template: the ephemeral chat sandbox (``app/main.py``'s
    ``_render_workspace_prompt``, always ``True``) versus an analyst's own
    laptop workspace (``GET /api/welcome``, called by ``agnes init`` — the
    default, ``False``). A handful of claims in the template (preinstalled
    libraries, "this filesystem is not the user's computer") are only true
    for the former; template sections that need to say something different
    for a laptop workspace branch on this flag.
    """
    from app.auth.public_url import shareable_origin
    from src.semantic.cache_render import DEFAULT_TTL_SECONDS

    now = datetime.now(UTC) if now is None else now
    parsed = urlparse(server_url)
    public_url = shareable_origin() or ("" if is_sandbox else server_url)
    reader = user if access_reader is None else access_reader
    tables = _list_tables(conn, user=reader)
    semantic_models = _semantic_layer_models(conn, user=reader)
    return {
        "instance": {
            "name": get_instance_name(),
            "subtitle": get_instance_subtitle(),
        },
        "server": {
            "url": server_url,
            "hostname": parsed.hostname or "",
            "public_url": public_url,
        },
        "sync_interval": get_sync_interval(),
        "data_source": {
            "type": get_data_source_type(),
            # Distinct source_types of the tables the CALLER can see. The
            # primary `type` alone can't gate engine-specific template
            # sections: a multi-source instance registers e.g. BigQuery or
            # Databricks remote rows while `type` stays 'local'/'keboola'.
            "source_types": sorted({t["source_type"] for t in tables if t["source_type"]}),
        },
        "tables": tables,
        "metrics": _metrics_summary(conn, user=reader),
        "semantic_layer": {
            "has_models": bool(semantic_models),
            "models": semantic_models,
            # Fáze 1 physical-distribution cache: `agnes pull` writes each
            # accessible model to `semantic/<slug>/` and stamps this same
            # TTL into every rendered file's header
            # (`src/semantic/cache_render.py`, `app/api/semantic_models.py
            # ::semantic_models_bundle`) — single source of truth so the
            # prose here can never drift from what the CLI actually writes.
            "cache_ttl_hours": DEFAULT_TTL_SECONDS // 3600,
        },
        "graph": {"enabled": graph_enabled and _graph_enabled()},
        "ontology": {"terms": _ontology_terms(reader, conn)},
        "cant_answer_reports": {"enabled": _cant_answer_reports_available()},
        "metric_governance": {"enabled": _metric_governance_enabled()},
        "how_to_talk": HOW_TO_TALK,
        "short_answers": {"enabled": False},
        "texting_style": {"enabled": False},
        "data_app_agent_access": {"enabled": _data_app_agent_access_enabled()},
        "mention_count": {"enabled": _mention_count_enabled()},
        "answer_card": {"enabled": _answer_card_enabled()},
        "artifacts": {"enabled": _artifacts_enabled()},
        "quick_choices": {"enabled": _quick_choices_enabled()},
        "agent_chat_setup": {
            "enabled": _agent_chat_setup_enabled(),
            "opens_ready": True,
            "card_rails": _settings_card_rails(),
        },
        "chief_of_staff": {"enabled": _chief_of_staff_enabled()},
        "collections": _collections_for_user(conn, user=reader),
        "marketplaces": _marketplaces_for_user(conn, reader),
        "user": {
            "id": user.get("id", ""),
            "email": user.get("email", ""),
            "name": user.get("name") or "",
            "is_admin": bool(user.get("is_admin")),
            "groups": user.get("groups") or [],
        },
        "now": now,
        "today": now.date().isoformat(),
        "is_sandbox": is_sandbox,
        "has_cli": has_cli,
        "data_overview": {"shipped": bool(data_overview)},
        "user_memory": {"enabled": _user_memory_enabled(), "autopilot": _brain_autopilot_on()},
        "company_decisions": {"enabled": _company_decisions_enabled()},
        "tool_search": {"enabled": is_sandbox and has_cli},
        # The inline icon vocabulary the chat UI renders (#1503) — the
        # template's "Icons — never emoji" rule lists exactly these names, so
        # the model is only ever told about icons that actually render.
        "chat_icons": list(CHAT_INLINE_ICON_NAMES),
    }


def compute_default_claude_md(
    conn: duckdb.DuckDBPyConnection,
    *,
    user: dict[str, Any],
    server_url: str,
    is_sandbox: bool = False,
    has_cli: bool = True,
) -> str:
    """Return the rendered default CLAUDE.md from config/claude_md_template.txt.

    Renders the shipped Jinja2 template with the given user's RBAC context.
    On TemplateError, raises — callers that want graceful fallback should catch.
    """
    source = _load_default_template()
    env = make_prompt_env()
    template = env.from_string(source)
    return template.render(
        **build_claude_md_context(conn, user=user, server_url=server_url, is_sandbox=is_sandbox, has_cli=has_cli)
    )


#: The spelling convention (#2499). The shipped template carries it as one
#: bullet of the analyst rails; an admin override saved at
#: /admin/workspace-prompt REPLACES that template wholesale, so on every
#: instance that customized its prompt the rule would silently vanish — and
#: those are the instances most likely to also generate documents. The
#: rendered override therefore gets this section appended unless the
#: override already STATES the rule — which takes both halves below: the
#: machine-owned marker (an HTML comment, invisible to the reader, that the
#: shipped template's bullet and the appended section carry) AND the rule's
#: own phrase. Neither alone suppresses the floor: prose that merely mentions
#: the phrase (a quote, a negation, "do not write American English") has no
#: marker, and a marker left behind after an admin deleted the bullet has no
#: phrase. In the template the marker sits on the bullet's first line, so
#: deleting the bullet deletes it too. Same wording as
#: ``app/chat/agent_profile.WRITING_LOCALE_RAILS``, which does the same job
#: for a persona that replaces the workspace prompt.
WRITING_LOCALE_MARKER = "<!-- agnes:spelling-convention -->"

#: The phrase the rule is recognised by, next to the marker.
WRITING_LOCALE_PHRASE = "Write American English"

WRITING_LOCALE_RULE = f"""
---

## Spelling convention {WRITING_LOCALE_MARKER}

{WRITING_LOCALE_PHRASE} in every reply and every document you produce —
"organize", "color", "behavior", "artifact" — regardless of your own
default. This is a platform convention, not a per-answer choice.
"""


def _states_locale_rule(rendered: str) -> bool:
    """True when ``rendered`` carries BOTH the marker and the phrase.

    The marker alone is a leftover (the admin deleted the bullet and missed
    the comment); the phrase alone is prose (a quote or a negation). Only the
    pair says the platform floor is stated.
    """
    return WRITING_LOCALE_MARKER in rendered and WRITING_LOCALE_PHRASE in rendered


def _with_locale_rule(rendered: str) -> str:
    """Append :data:`WRITING_LOCALE_RULE` unless ``rendered`` states the rule."""
    if _states_locale_rule(rendered):
        return rendered
    return rendered.rstrip("\n") + "\n" + WRITING_LOCALE_RULE


#: The open-period date-bound convention (TEAG-221). Same shape as
#: :data:`WRITING_LOCALE_MARKER` and for the same reason: the shipped
#: template carries this as one paragraph of the Metrics Workflow section,
#: and an admin override saved at /admin/workspace-prompt REPLACES that
#: template wholesale, so the rule would silently vanish on every instance
#: that customized its prompt. Same wording as
#: ``app/chat/agent_profile.PERIOD_BOUND_RAILS``, which does the same job
#: for a persona that replaces the workspace prompt.
PERIOD_BOUND_MARKER = "<!-- agnes:period-bound-today -->"

#: The phrase the rule is recognised by, next to the marker.
PERIOD_BOUND_PHRASE = "bound the upper end of the date range to today's actual date"

PERIOD_BOUND_RULE = f"""
---

## Open periods default to today {PERIOD_BOUND_MARKER}

An open-ended or "current" period in a question — "this year", "this
quarter", "this month", "YTD" — has no fixed end date of its own. Unless a
metric definition, a glossary term, or the user's own words say otherwise,
{PERIOD_BOUND_PHRASE}, not the calendar period's nominal end. State that
choice as an `assumption:` line in the answer's provenance block, `origin:
judgment`, whenever you resolved it yourself rather than being told or
asked.
"""


def _states_period_bound_rule(rendered: str) -> bool:
    """True when ``rendered`` carries BOTH the marker and the phrase — see
    :func:`_states_locale_rule` for why both are required."""
    return PERIOD_BOUND_MARKER in rendered and PERIOD_BOUND_PHRASE in rendered


def _with_period_bound_rule(rendered: str) -> str:
    """Append :data:`PERIOD_BOUND_RULE` unless ``rendered`` states the rule."""
    if _states_period_bound_rule(rendered):
        return rendered
    return rendered.rstrip("\n") + "\n" + PERIOD_BOUND_RULE


CHECKED_FACTS_MARKER = "<!-- agnes:checked-facts -->"

CHECKED_FACTS_PHRASE = "Never save a value you inferred or guessed"

CHECKED_FACTS_RULE = f"""
---

## Say what you checked, and never save a guess {CHECKED_FACTS_MARKER}

- State as fact only what you read or ran in this conversation. When you could
  not check something, such as whether a system has an API, the name of a table
  or an address, say that you could not check it and give it as an assumption.
- {CHECKED_FACTS_PHRASE}: not in an app's settings or
  secrets, a workflow, an agent's settings or a connection. Ask the person to
  confirm it first, and show the value you would use.
"""


def _with_checked_facts_rule(rendered: str) -> str:
    if CHECKED_FACTS_MARKER in rendered and CHECKED_FACTS_PHRASE in rendered:
        return rendered
    return rendered.rstrip("\n") + "\n" + CHECKED_FACTS_RULE


HOW_TO_TALK_HEADING = "## How to talk"

HOW_TO_TALK_RULE = f"""
---

{HOW_TO_TALK_HEADING}

{HOW_TO_TALK}"""


def _with_how_to_talk_rule(rendered: str) -> str:
    if HOW_TO_TALK_HEADING in rendered and HOW_TO_TALK_INTRO in rendered:
        return rendered
    return rendered.rstrip("\n") + "\n" + HOW_TO_TALK_RULE


PERSONAL_INSTRUCTIONS_IMPORT = "@.claude/CLAUDE.local.md"

PERSONAL_INSTRUCTIONS_RULE = f"""
---

## Personal instructions

Your own instructions for this workspace, from `.claude/CLAUDE.local.md` when that file exists:

{PERSONAL_INSTRUCTIONS_IMPORT}
"""


def _with_personal_instructions(rendered: str) -> str:
    from src.memory_imports import import_targets, strip_comments

    wanted = posixpath.normpath(PERSONAL_INSTRUCTIONS_IMPORT[1:])
    if any(posixpath.normpath(target) == wanted for target in import_targets(strip_comments(rendered))):
        return rendered
    return rendered.rstrip("\n") + "\n" + PERSONAL_INSTRUCTIONS_RULE


def render_claude_md(
    # Optional because Postgres instances pass ``None``: the function routes
    # its own state reads through the repository factory, so on PG there is no
    # system DuckDB to open (opening it there is a forbidden invariant). Both
    # sandbox callers have always passed None on PG; the annotation had simply
    # not caught up.
    conn: duckdb.DuckDBPyConnection | None,
    *,
    user: dict[str, Any],
    server_url: str,
    is_sandbox: bool = False,
    has_cli: bool = True,
    data_overview: bool = False,
    now: datetime | None = None,
    graph_enabled: bool = True,
    access_reader: Any = None,
) -> str:
    """Resolve the active template (override or default) and render it for the given user.

    ``now`` pins the rendered clock — see :func:`build_claude_md_context`.

    When an admin override is set, renders it via Jinja2 (StrictUndefined, autoescape=False).
    When no override is set, renders the shipped default template.

    On TemplateError, raises — the API layer catches this and returns 400/500.

    #622: resolution honors the workspace prompt's ``source_mode`` toggle —
    ``'editor'`` returns the DB override (or default when unset, today's
    behavior); ``'git'`` binds to the IWT clone file. A None result (no
    override, or a git-bound file that's missing) falls back to the shipped
    default, then renders through Jinja as before.

    ``is_sandbox``: see ``build_claude_md_context``. Callers rendering for the
    chat sandbox must pass ``True``; the default (``False``) matches the
    laptop-workspace / ``GET /api/welcome`` path.

    An override that does not state the spelling rule (marker AND phrase,
    see :data:`WRITING_LOCALE_MARKER`) gets :data:`WRITING_LOCALE_RULE`
    appended after rendering (#2499) — the rule
    is a platform convention the shipped template carries and an override
    would otherwise drop. Same for the open-period date-bound rule (TEAG-221,
    see :data:`PERIOD_BOUND_MARKER`).
    """
    from src.initial_workspace import resolve_prompt

    content, _mode = resolve_prompt("workspace", conn)
    source = content if content else _load_default_template()
    env = make_prompt_env()
    template = env.from_string(source)
    rendered = template.render(
        **build_claude_md_context(
            conn,
            user=user,
            server_url=server_url,
            is_sandbox=is_sandbox,
            has_cli=has_cli,
            data_overview=data_overview,
            now=now,
            graph_enabled=graph_enabled,
            access_reader=access_reader,
        )
    )
    # An override replaced the shipped template, and with it the spelling
    # rule the template carries; the rule is a platform convention, not part
    # of what an admin customizes — see WRITING_LOCALE_RULE. Same reasoning
    # for the open-period date-bound rule — see PERIOD_BOUND_RULE.
    if not content:
        return rendered
    return _with_personal_instructions(
        _with_how_to_talk_rule(_with_checked_facts_rule(_with_period_bound_rule(_with_locale_rule(rendered))))
    )
