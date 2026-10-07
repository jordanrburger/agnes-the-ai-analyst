"""Web UI routes — Jinja2 templates served by FastAPI.

Replicates all Flask webapp routes with DuckDB-backed data.
"""

import logging
import os
import re
import secrets
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote, urlencode, urlsplit

import duckdb
import jinja2
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from app.api.me_debug import (
    _decoded_claims,
    _last_sync_summary,
    _read_session_token,
    _token_fingerprint,
    require_debug_auth_enabled,
)
from app.api.semantic_models import readable_semantic_model_rows
from app.auth.access import is_user_admin, require_admin
from app.auth.dependencies import _get_db, get_current_user, get_optional_user
from app.instance_config import (
    FEATURE_FLAGS,
    feature_enabled,
    get_agent_profiles_enabled,
    get_contribute_skill_enabled,
    get_custom_scripts,
    get_data_apps_config,
    get_hidden_login_features,
    get_home_automode_visibility,
    get_home_route,
    get_instance_brand,
    get_instance_brand_short,
    get_instance_copyright,
    get_instance_custom_preamble,
    get_instance_favicon,
    get_instance_logo_mark_svg,
    get_instance_logo_svg,
    get_instance_name,
    get_instance_overview,
    get_instance_subtitle,
    get_instance_support,
    get_instance_theme,
    get_knowledge_digests_ui_enabled,
    get_mcp_connector_ui_enabled,
    get_named_browse_destinations_enabled,
    get_nav_style,
    get_news_enabled,
    get_onboarding_enabled,
    get_privacy_policy_url,
    get_rail_library_bands_enabled,
    get_store_moderation_enabled,
    get_studio_enabled,
    get_theme_css_overrides,
    get_ui_layout,
    get_workspace_dir_name,
    get_workspace_launcher_word,
)
from app.library_model import (
    _AGENT_ADD_TOOLTIP,
    _AGENT_HAS,
    _AGENT_HAS_TOOLTIP,
    _human_size,
    _library_child_row,
    _library_type_map,
)
from app.services.activity_summary import (
    ACTIVITY_VIEWS,
    PERIOD_DAYS_CHOICES,
    build_activity_leaderboard,
    build_activity_strip,
    resolve_activity_view,
    resolve_period_days,
)
from app.services.data_packages_overview import domain_description, package_description
from app.services.package_overview import (
    _mode_words,  # noqa: F401 — re-exported; tests import it from this module
    build_package_overview,
    resolve_access_group_ctx,
    resolve_simulate_preview_ctx,
)
from app.services.semantic_object_detail import SemanticObjectNotFound, build_semantic_object_detail
from app.services.stack_resolver import UNDELIVERABLE_STATUSES
from app.web import vocabulary
from app.web.catalog_view import table_columns
from app.web.semantic_layer_view import DIRECT_LABEL, DeclaringModels
from app.web.semantic_layer_view import newest_by_slug as newest_rows_by_slug
from app.web.studio import STUDIO_DOMAINS
from app.web.studio import get_domain as get_studio_domain
from src.repositories import (
    audit_repo,
    corpus_files_repo,
    data_packages_repo,
    file_corpora_repo,
    glossary_repo,
    knowledge_repo,
    memory_domains_repo,
    metric_repo,
    news_template_repo,
    notifications_telegram_repo,
    recipes_repo,
    resource_grants_repo,
    semantic_model_repo,
    semantic_source_repo,
    store_entities_repo,
    store_lint_repo,
    store_submissions_repo,
    sync_state_repo,
    table_registry_repo,
    usage_repo,
    user_group_members_repo,
    user_groups_repo,
    user_stack_subscriptions_repo,
    user_store_installs_repo,
    users_repo,
)
from src.semantic.keboola_sources import KEBOOLA_SEMANTIC_LAYER_SOURCES
from src.store_guardrails import review_marker
from src.sync_state_key import fetch_sync_state_row_for_registry_row, sync_state_row_for_registry_row


def _resolved_home_route() -> str:
    """Lazy wrapper so tests/monkeypatch on env vars are honoured per-request."""
    return get_home_route()


_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _static_url(path: str) -> str:
    """Build /static/<path> with a cache-buster query string.

    Appends ``?v=<file_mtime_int>`` so a redeploy that changes a CSS/JS file
    invalidates browser + proxy caches without operator intervention.
    Missing files return the bare URL — FastAPI's StaticFiles will surface
    the 404 normally. Cheap (one ``os.stat`` per template variable use).
    """
    full = _STATIC_DIR / path
    try:
        v = int(full.stat().st_mtime)
        return f"/static/{path}?v={v}"
    except OSError:
        return f"/static/{path}"


logger = logging.getLogger(__name__)
router = APIRouter(tags=["web"])

TEMPLATES_DIR = Path(__file__).parent / "templates"


def _template_directories() -> list[str]:
    """Built-in templates first, then any deployment plugin template dirs (app/plugins.py).

    The configured dirs come from the operator's instance.yaml; missing ones are dropped.
    Defensive: a config-read failure falls back to the built-in dir only — this runs at
    import time, so it must never break app bootstrap.
    """
    from app.instance_config import get_value
    from app.plugins import extra_template_dirs

    try:
        extra = extra_template_dirs(get_value("plugins", "template_dirs", default=[]) or [])
    except Exception:
        extra = []
    return [str(TEMPLATES_DIR), *(str(d) for d in extra)]


templates = Jinja2Templates(directory=_template_directories())


# Make templates tolerant of missing variables (renders empty string instead of error)
class _SilentUndefined(jinja2.Undefined):
    """Silently handle any access on undefined variables — returns empty/falsy."""

    def __str__(self):
        return ""

    def __iter__(self):
        return iter([])

    def __bool__(self):
        return False

    def __len__(self):
        return 0

    def __getattr__(self, name):
        return self

    def __getitem__(self, name):
        return self

    def __call__(self, *args, **kwargs):
        return self

    def __int__(self):
        return 0


templates.env.undefined = _SilentUndefined

# Add custom JSON filter that handles _SilentUndefined and _FlexDict
import json as _json


class _SafeEncoder(_json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, (_SilentUndefined, _FlexDict)):
            if isinstance(obj, _FlexDict) and dict.__len__(obj) > 0:
                return dict(obj)
            return None
        return super().default(obj)


templates.env.policies["json.dumps_function"] = lambda obj, **kw: _json.dumps(obj, cls=_SafeEncoder, **kw)


def _humanbytes(value, precision: int = 2) -> str:
    """Render a byte count as the largest binary-prefixed unit it fits in.

    Below 1 KiB → integer bytes; otherwise ``precision`` decimal places of
    KB / MB / GB / TB (binary, 1024-based). Used by the Store detail
    template (default 2-decimal precision for fine-grained file sizes) and
    by the /dashboard stat tiles (1-decimal precision for headline numbers).
    Intentionally permissive about input type so missing / undefined values
    render as ``0 B`` rather than crashing the page.
    """
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return "0 B"
    if n < 1024:
        return f"{n} B"
    kb = n / 1024
    if kb < 1024:
        return f"{kb:.{precision}f} KB"
    mb = kb / 1024
    if mb < 1024:
        return f"{mb:.{precision}f} MB"
    gb = mb / 1024
    if gb < 1024:
        return f"{gb:.{precision}f} GB"
    tb = gb / 1024
    return f"{tb:.{precision}f} TB"


templates.env.filters["humanbytes"] = _humanbytes

# Knowledge-graph names and type labels, said the same way on the collection
# page's Facts section and a file's graph card (TEAG-237): `client:northwind`
# reads "Northwind", a `person` type counted twice reads "2 people".
from app.web.file_graph_view import humanize_key as _graph_key_label
from app.web.file_graph_view import humanize_slug as _graph_name
from app.web.file_graph_view import plural_label as _graph_type_label

templates.env.filters["graph_name"] = _graph_name
templates.env.filters["graph_type_label"] = _graph_type_label
templates.env.filters["graph_key_label"] = _graph_key_label


def _expiry_date_input(value: object) -> str:
    """An artifact's stored ``expires_at`` (the exclusive UTC boundary
    :func:`src.artifacts.service.parse_expiry` writes — midnight AFTER the
    last valid day) as the ``<input type=date>`` value for that last valid
    day, so re-saving it unchanged round-trips to the same stored instant.
    A timed expiry (an ISO instant that is not a UTC midnight) shows the date
    of the instant itself — it is not a day boundary, and the Lifecycle save
    sends the field only when the user changed it, so it survives unchanged.
    Empty when there is no expiry."""
    from datetime import UTC, datetime, time, timedelta

    if not value:
        return ""
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    dt = dt.astimezone(UTC)
    if dt.timetz().replace(tzinfo=None) == time(0):
        dt -= timedelta(days=1)
    return dt.strftime("%Y-%m-%d")


templates.env.filters["expiry_date_input"] = _expiry_date_input


def _utc_minute(value: "datetime | str | None") -> str:
    if not value:
        return ""
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


templates.env.filters["utc_minute"] = _utc_minute


def _store_display_name(name: str | None) -> str:
    """Strip the archive-rename suffix from a store entity's display
    name so admin queue / my-stack / detail templates show the
    original label instead of the internal `__archived__<epoch>`
    marker. Safe on plain (non-archived) names — no-op."""
    from src.store_naming import strip_archive_suffix

    return strip_archive_suffix(name or "")


templates.env.filters["store_display_name"] = _store_display_name


_SVG_ID_RE = re.compile(r"""\bid\s*=\s*(["'])([^"']+)\1""")


def _svg_scope(svg: str | None, scope: str) -> Markup:
    """Suffix every ``id`` an operator-supplied inline SVG declares, and every
    reference to it (``url(#id)``, ``href="#id"``), with *scope*.

    The instance's brand mark renders at more than one site on one page (the
    chat hero and the rail's collapsed strip), and a document holds one
    element per id: a ``fill="url(#grad)"`` in the visible copy resolved to
    the gradient inside the HIDDEN copy and painted nothing. Scoping per site
    keeps each copy self-contained without giving up inline SVG (an ``<img>``
    would lose ``currentColor``). Trusted-operator markup, same as the ``safe``
    it replaces — this only renames, never sanitises.
    """
    if not svg:
        return Markup("")
    # Only ids something in the markup points at: those are the ones a
    # duplicate breaks, and leaving the rest alone keeps e.g. a root `id` an
    # operator's own CSS might target.
    referenced = set(re.findall(r"""url\(\s*["']?#([^"')\s]+)""", svg))
    referenced |= set(re.findall(r"""\bhref\s*=\s*["']#([^"']+)["']""", svg))
    ids = {m.group(2) for m in _SVG_ID_RE.finditer(svg)} & referenced
    if not ids:
        return Markup(svg)
    suffix = f"--{scope}"
    alt = "|".join(re.escape(i) for i in sorted(ids, key=len, reverse=True))
    out = re.sub(
        rf"""(\bid\s*=\s*["'])({alt})(["'])""",
        lambda m: f"{m.group(1)}{m.group(2)}{suffix}{m.group(3)}",
        svg,
    )
    out = re.sub(
        rf"""(url\(\s*["']?#)({alt})(["']?\s*\))""", lambda m: f"{m.group(1)}{m.group(2)}{suffix}{m.group(3)}", out
    )
    out = re.sub(
        rf"""(\bhref\s*=\s*["']#)({alt})(["'])""",
        lambda m: f"{m.group(1)}{m.group(2)}{suffix}{m.group(3)}",
        out,
    )
    return Markup(out)


templates.env.filters["svg_scope"] = _svg_scope


_EXTERNAL_URL_PREFIXES: Final = ("http://", "https://", "//", "data:")


def has_cover_variant(url: str) -> bool:
    """True when ``url`` is one of our serving routes and can take a ``?w=`` variant.

    Our own cover-serving routes (the ``/uploads`` static mount, the two
    curated-marketplace asset routes, the store entity-photo route) are
    always emitted as relative paths, never absolute or protocol-relative
    URLs — so an ``http(s)://`` URL, a protocol-relative ``//host/...`` URL
    (the browser resolves that against the page's own scheme, still a
    foreign host), or a ``data:`` URL is by definition an external cover
    with no variant to request. Templates use this to skip emitting
    ``srcset``/``sizes`` for those (a duplicated URL under two width
    descriptors would be a lying srcset).
    """
    return not url.lower().startswith(_EXTERNAL_URL_PREFIXES)


def cover_variant_url(url: str, width: int) -> str:
    """Point a served cover-image URL at its ``?w=<width>`` WebP variant.

    An external absolute http(s) URL that isn't one of our own serving
    routes is returned unchanged — it has no variant to request. Every
    other URL gets the width appended, as ``&w=`` when it already carries
    a query string (store photo URLs carry ``?v=<version>``).
    """
    if not has_cover_variant(url):
        return url
    return f"{url}{'&' if '?' in url else '?'}w={width}"


templates.env.filters["cover_w"] = cover_variant_url
templates.env.filters["has_cover_variant"] = has_cover_variant


def _pager_href(qs: dict[str, Any], page_param: str, page: int) -> str:
    """Query string for one pager link.

    Copies every key in ``qs``, overrides ``page_param`` with ``page``, and
    drops keys that carry the "not filtering" default (``None``/``""``, or
    a page number of 1). Shared by every paginated section on a detail page
    (``macros/_detail.html``'s ``pager()`` macro) so a section's own "Next"
    link can never silently reset another section's active page or search
    term — the exact bug a bare ``?facts_page={{ n }}`` link had before this
    existed: it dropped every OTHER query param, which was latent only
    because there were none yet.
    """
    merged = dict(qs)
    merged[page_param] = page
    kept: dict[str, Any] = {}
    for k, v in merged.items():
        if v is None or v == "":
            continue
        if k.endswith("_page") and v == 1:
            continue
        kept[k] = v
    return "?" + urlencode(kept)


templates.env.globals["pager_href"] = _pager_href

# Stateless asset helper — register as a global so EVERY template resolves CSS/JS
# URLs even on routes that build a minimal context (e.g. the studio pages).
# Without this, base_ds.html emits <link href=""> and the page renders unstyled.
templates.env.globals["static_url"] = _static_url


def _agent_attention_count(user: dict | None) -> int:
    """Unacknowledged agent runs that need this caller — failures today, and
    parked questions once those are persisted.

    Reads the same `list_attention_for_owner` predicate `GET /api/v1/agent-runs/
    attention` serves, so the rail's number and the page it leads to can never
    disagree.

    Returns 0 for every reason it might not be answerable — agent profiles
    switched off, `agent_runs` unavailable on a DuckDB-backed instance, or the
    read simply failing. A badge is a claim that something needs you, and one
    that might be wrong is worse than no badge: it trains the reader to ignore
    the real one.
    """
    if not user or not get_agent_profiles_enabled():
        return 0
    try:
        from src.repositories import RequiresPostgresBackend, agent_runs_repo

        return int(agent_runs_repo().count_attention_for_owner(user["id"]))
    except RequiresPostgresBackend:
        # The frozen DuckDB backend cannot record runs. An ordinary state, not
        # a fault — every instance on that backend hits it on every page.
        logger.debug("rail: agent attention count needs the Postgres backend")
        return 0
    except Exception:
        # Anything else — a dead pool, a half-applied migration, a timeout —
        # produces a permanently-zero badge. The badge's whole premise is that
        # a nightly failure finds you, so "the badge is broken" must not be the
        # one failure nobody is told about.
        logger.warning("rail: agent attention count failed", exc_info=True)
        return 0


def _notifications_nav_enabled(user: dict | None) -> bool:
    if not user:
        return False
    from src.repositories import use_pg

    return use_pg()


def _notifications_unread_count(user: dict | None) -> int:
    if not _notifications_nav_enabled(user):
        return 0
    try:
        from src.repositories import notifications_inbox_repo

        return int(notifications_inbox_repo().unread_count(user["id"]))
    except Exception:
        logger.warning("rail: notification unread count failed", exc_info=True)
        return 0


def _data_apps_nav_enabled() -> bool:
    """Whether the "Apps" primary-nav entry should render. Registered as a
    Jinja global (like `static_url` above) rather than threaded through
    per-route context, so `_app_rail.html` — shared by both `base.html`
    (built via `_build_context`) and `base_ds.html`/`base_page.html` (built
    via `_chrome_ctx`) — gates consistently regardless of which context
    builder the current page uses. Re-read on every call (not cached at
    import time) so an admin flipping `data_apps.enabled` via
    /admin/server-config takes effect without a process restart."""
    try:
        return feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False)
    except Exception:
        return False


def _artifacts_nav_enabled() -> bool:
    """Whether the "Artifacts" rail entry should render (plan Task 11).

    Same read-live-not-cached rule as `_data_apps_nav_enabled` above: an
    admin flipping `artifacts.enabled` via /admin/server-config or the
    env var takes effect without a process restart, and the three
    `/artifacts*` page routes redirect to `/` on the same condition —
    this only decides whether the ENTRY POINT is drawn.
    """
    try:
        from app.instance_config import artifacts_config

        return bool(artifacts_config().get("enabled"))
    except Exception:
        return False


def _chat_user_memory_nav_enabled(user: dict | None) -> bool:
    from app.chat.user_memory import user_memory_page_visible

    return user_memory_page_visible(user, resync=False)


def _issue_reporting_available() -> bool:
    """Whether the "Report a problem" rail/user-menu entry and dialog should
    render.

    Off by default (TCRD-396): the feature shipped ahead of an agreed support
    channel and was never finished, so it went out to every instance with no
    way to withhold it. `issue_reports` (the switch, `app/switches.py`)
    follows the same shape as `news` /
    `store_moderation` / the other admin-cleanup switches: OFF everywhere
    until an admin opts an instance in via `/admin/server-config`, live, no
    restart. Issue reports (``issue_reports``/``issue_comments``, the TABLES)
    remain a Postgres-only pair (A3 PG-first ratchet) underneath — both
    conditions must hold, so a DuckDB-backed instance still shows no button
    even if it opts in."""
    from app.switches import switch_value
    from src.repositories import use_pg

    try:
        pg = bool(use_pg())
    except Exception:
        pg = False
    return bool(switch_value("issue_reports")) and pg


def _artifacts_enabled() -> bool:
    from app.instance_config import artifacts_config

    return bool(artifacts_config().get("enabled"))


def _support_tracker_categorizes() -> bool:
    """Whether a report's Category column can ever fill on this instance.

    ``issue_reports.external_category`` has exactly one writer: the inbound
    push at ``POST /api/support/changes``, which needs
    ``support.push_secret``. With no tracker pushing, every row's category is
    null for ever and the column would ship permanently blank.

    Deliberately an INSTANCE-WIDE answer rather than a property of the rows
    on screen: deciding it from the current page would make the column appear
    and disappear as the reporter changes the status filter — on **Open**,
    where nothing has been triaged yet, the table would silently lose a
    column.

    Two ways to be true, because the configuration alone answers the wrong
    question: it says whether a category can arrive NEXT, not whether one is
    already stored. An operator who retires the tracker turns the push off,
    and every category it wrote stays on its rows — hiding the column then
    would take real, still-true data off the page. So: a tracker can still
    push, OR something already has one. Read live, same reasoning as
    ``_issue_reporting_available``.
    """
    try:
        from app import support_config

        if support_config.configured():
            return True
    except Exception:
        # Fall through rather than answering "no": a config read that failed
        # says nothing about what is already stored on the rows, and the
        # second question can still be answered.
        pass
    try:
        from src.repositories import issue_reports_repo

        return bool(issue_reports_repo().any_external_category())
    except Exception:
        # Unreadable app state is not a reason to render a broken table; the
        # column is the smaller loss, and the per-row badge in the detail
        # drawer still shows a category this page could not.
        return False


def _support_mirror_gap() -> list[tuple[str, str]]:
    """Which ``AGNES_SUPPORT_*`` settings stop this instance mirroring reports
    outbound, but ONLY while that is actually confusing.

    Empty means either the mirror works or nothing is ambiguous. The
    ambiguous state — and the only one worth a line on this page — is reports
    piling up locally on an instance that forwards none of them: an admin
    reading the queue then sees every row unmirrored and nothing saying why
    (#2655). An instance nobody has reported anything on is not confusing and
    gets nothing, which is also what keeps this from nagging an operator who
    deliberately mirrors nowhere.

    Reports still WAITING to be mirrored, not reports in general
    (``has_unmirrored``): an instance that mirrored for months and then
    retired its tracker has a key on every row, and telling that admin
    "nothing here is mirrored" over a queue full of tracker links is simply
    false. Reports a configured cutover excludes for ever do not count
    either, for the same reason — repairing the named variables would not
    move them.

    Deliberately an INSTANCE-WIDE answer, like ``_support_tracker_categorizes``
    above, rather than a property of the rows on screen: deciding it from the
    current page would make the notice appear and vanish as the admin changes
    the status filter.

    Unreadable config or app state answers "nothing to say" rather than
    guessing: this is a notice, and a notice nobody can act on is worse than
    silence. Read live for the same reason the two helpers above are:
    ``support`` is an editable /admin/server-config section, ``instance.yaml``
    is re-read when the file changes on disk, and the secrets are read from
    the vault on every call, so a save can clear this notice without a
    restart.
    """
    try:
        from app import support_config
        from src.repositories import issue_reports_repo

        gap = support_config.outbound_gap()
        # Short-circuited, so an instance whose mirror works never pays for
        # the read: the cheap question (config plus, at most, one vault row
        # per secret) is asked first and only its answer can make the second
        # one matter.
        #
        # The cutover goes in because a report older than a configured one is
        # excluded for ever — naming variables whose repair could not drain
        # it would be the same misdirection this notice exists to end.
        return gap if gap and issue_reports_repo().has_unmirrored(cutover_at=support_config.cutover_at()) else []
    except Exception:
        return []


def _admin_setup_rail() -> object:
    """The admin's setup chain for the rail, or None.

    Registered as a Jinja global for the same reason as `data_apps_enabled`
    above: `_app_rail.html` is shared by both context builders, and the chain
    now has to reach EVERY page rather than only `/chat`. Threading it through
    every route would have meant touching each one and forgetting the next.

    The admin gate is the TEMPLATE's (`session.user.is_admin and dev_preview
    != 'member'`), not this function's: the rail already holds that fact, and
    the same expression is what decides the Admin badge two rows down, so
    reading it in one place keeps a member-preview from showing the chain
    while the badge beside it says member. This returns instance state — the
    chain is identical for every admin — and None when it cannot be resolved,
    which leaves the analyst row rendering exactly as before rather than a
    chain claiming zero progress.
    """
    try:
        from app.services.admin_dashboard import resolve_setup_rail

        return resolve_setup_rail()
    except Exception:
        logger.warning("rail: admin setup chain unavailable", exc_info=True)
        return None


templates.env.globals["admin_setup_rail"] = _admin_setup_rail


def _journey_rail(user_id: object) -> object:
    """The caller's onboarding-checklist progress for the rail's card, or None.

    A Jinja global for the same reason `admin_setup_rail` above is: the card
    renders on every rail page from a partial both context builders share,
    and it has to paint in its RESOLVED state — retired at 6/6, otherwise the
    real count — or the rows above it jump on every navigation while
    chat_onboarding.js catches up (see `resolve_journey_rail`). Called from
    the template only where the card renders (`can_chat and not
    _admin_page`), so an admin page never spends the read. None on any
    failure leaves the card blank for the script to resolve.
    """
    try:
        from app.services.journey import resolve_journey_rail

        return resolve_journey_rail(str(user_id) if user_id else None)
    except Exception:
        logger.warning("rail: onboarding journey unavailable", exc_info=True)
        return None


templates.env.globals["journey_rail"] = _journey_rail
templates.env.globals["data_apps_enabled"] = _data_apps_nav_enabled


def _onboarding_enabled() -> bool:
    """Whether the unattended onboarding layer renders at all
    (``features.onboarding_enabled``, the ``onboarding`` switch).

    A Jinja global for the same reason `data_apps_enabled` above is: the three
    surfaces it gates live in `_app_rail.html` and `_app_scripts.html`, shared
    by both context builders (`_build_context` for `base.html`, `_chrome_ctx`
    for `base_ds.html`/`base_page.html`), so threading it per-route would gate
    one layout and miss the other.

    Off hides the checklist card, its popover, the profile menu's "Start over
    onboarding" entry, and stamps `window._agOnboardingEnabled = false` — which
    is what stops `tour.js` launching or resuming a tour and
    `chat_onboarding.js` painting the checklist. Nothing server-side is
    disabled: `/api/chat/journey` keeps recording steps, so flipping the switch
    back on resumes each user where they were.

    Delegates to `instance_config.get_onboarding_enabled` rather than reading
    the switch itself: `/api/admin/config-surface` resolves the same knob
    through that function, and a second read path here is how the pages and
    the operator-facing inventory come to disagree.

    Re-read per call (not cached at import) so an admin flipping it in
    /admin/server-config takes effect without a process restart — and so the
    env-var override the tests set applies immediately.

    True on any failure: onboarding is the pre-switch behaviour, and a config
    read that throws must not silently retire a surface every instance has.
    """
    try:
        return get_onboarding_enabled()
    except Exception:
        logger.warning("rail: onboarding switch unreadable — leaving onboarding on", exc_info=True)
        return True


templates.env.globals["onboarding_enabled"] = _onboarding_enabled


def _is_paper_theme() -> bool:
    """Whether the paper theme is active. Registered as a Jinja global for the
    same reason as `data_apps_enabled` above, plus one specific to the trust
    markers: the surfaces that render them live in MACRO files
    (`macros/_trustmark.html`, `_catalog_card.html`, `_stack_card.html`,
    `_detail.html`), and several are imported WITHOUT `with context`. Inside
    such a macro `instance_theme` resolves to Undefined — falsey, so a gate
    written against it would silently gate nothing. A global resolves
    everywhere regardless of import style.

    Re-read per call (not cached at import) so the env-var override the theme
    tests set takes effect without a process restart."""
    try:
        return get_instance_theme() == "paper"
    except Exception:
        return False


templates.env.globals["is_paper"] = _is_paper_theme


@jinja2.pass_context
def _view_as_state(ctx) -> dict | None:
    """Banner payload for a live read-only view-as, else ``None``.

    A Jinja GLOBAL rather than a context key, for the reason the mode exists:
    the banner has to appear on every page, and a key each route must remember
    to pass is a key some route will not pass — the one page where the admin
    then forgets which eyes they are looking through.

    Reads the same request-scoped ticket the read-only guard enforces
    (``app.auth.view_as.active_ticket``), so banner-visible and
    mutations-refused are the same condition, not two that can drift.

    ``pass_context`` for the request: the exit form needs the caller's own
    ``web_csrf`` token (double-submit, read server-side because the cookie is
    HttpOnly). It deliberately does NOT publish this page's path — the exit
    form used to post it back as ``next``, which is exactly why leaving landed
    the admin on whatever page they had wandered to instead of where they
    started. Where to return is the ticket's business
    (``app.auth.view_as.return_path``), and a banner rendered on page five of
    a browse has no way to know it.
    """
    from app.auth.view_as import active_ticket

    ticket = active_ticket()
    if ticket is None:
        return None
    request = ctx.get("request")
    csrf_token = ""
    if isinstance(request, Request):
        csrf_token = request.cookies.get(_WEB_CSRF_COOKIE, "")
    return {
        "viewer_email": ticket.viewer_email,
        "target_email": ticket.target_email,
        "target_user_id": ticket.target_user_id,
        "csrf_token": csrf_token,
    }


templates.env.globals["view_as_state"] = _view_as_state


# Grouped /admin sidebar (issue #896 follow-up mock) — data + active-state
# resolver registered as globals (like `static_url`/`is_paper` above) so
# `_admin_nav.html` (included from base_admin.html / base_admin_page.html)
# resolves them regardless of which context builder the enclosing page uses.
from app.web.admin_nav import (
    ADMIN_NAV_DOCS,
    ADMIN_NAV_HOME,
    ADMIN_NAV_SECTIONS,
    attention_counts,
    resolve_active_href,
    resolve_active_section_key,
    resolve_home_active,
    resolve_section_tabs,
    visible_sections,
)
from app.web.browse_destinations import DATA_PACKAGES, MARKETPLACE, MEMORY, Destination, section_owner

vocabulary.install(templates.env)
templates.env.globals["admin_nav_sections"] = ADMIN_NAV_SECTIONS
templates.env.globals["admin_nav_docs"] = ADMIN_NAV_DOCS
templates.env.globals["admin_nav_home"] = ADMIN_NAV_HOME
templates.env.globals["admin_nav_active_href"] = resolve_active_href
templates.env.globals["admin_nav_active_section_key"] = resolve_active_section_key
templates.env.globals["admin_nav_home_active"] = resolve_home_active


@jinja2.pass_context
def _admin_nav_visible_sections(ctx) -> list[dict]:
    return visible_sections(lambda flag: bool(ctx.get(flag)))


templates.env.globals["admin_nav_visible_sections"] = _admin_nav_visible_sections


@jinja2.pass_context
def _admin_nav_attention(ctx) -> dict[str, int]:
    try:
        from app.services.admin_dashboard import resolve_waiting_decisions

        resolved = ctx.get("needs_you")
        if resolved is None:
            resolved = resolve_waiting_decisions()
        return attention_counts(
            (urlsplit(item.signal.href).path, item.count)
            for item in resolved
            if item.signal is not None and not item.failed and item.severity == "action"
        )
    except Exception:
        logger.warning("rail: admin attention counts unavailable", exc_info=True)
        return {}


templates.env.globals["admin_nav_attention"] = _admin_nav_attention
# Tier two — the per-section tab strip (`_admin_tabs.html`). A global for the
# same reason the rest are: the partial is included from a page's own content
# block, so it must resolve regardless of which context builder that page uses.
templates.env.globals["admin_nav_tabs"] = resolve_section_tabs

# Nav state is derived from the request path, and a page flipped to React keeps
# its Jinja twin at `/_legacy<path>`: without this the mirror rendered with the
# navigation blanked out, so the parity comparison was between two different
# chromes. Strips the prefix for the nav only — the URL the browser shows is
# untouched.
from app.web.legacy_mirror import LEGACY_MIRROR_PREFIX, canonical_chrome_path, is_legacy_mirror_path

templates.env.globals["chrome_path"] = canonical_chrome_path


# The ONE default behind `library.show_unverified_trust`, read off the registry
# rather than restated at each read site. Three callsites resolve this flag (the
# Jinja global below plus /library and the store-item detail route), and each
# used to carry its own `default=False` literal — a comment asked them not to
# drift, which is not a mechanism. Flipping the registry entry then changed
# nothing, because all three overrode it. Sourcing the literal here means the
# registry entry is the default, and `tests/test_feature_flags.py` pins it.
_LIBRARY_TRUST_DEFAULT: bool = next(
    (f.default for f in FEATURE_FLAGS if f.name == "library_show_unverified_trust"),
    True,
)


def _show_unverified_trust() -> bool:
    """Whether the Community trust marker renders. Registered as a global for the
    same reason as `is_paper` above, and for one more that matters here: an
    instance-level switch resolved per template would let a stray literal
    default override the operator's setting either way — when this flag was
    briefly opt-out, exactly that happened.

    It briefly read `library_show_unverified_trust|default(true)` in
    `marketplace_item_detail.html`, to stop the marker vanishing on a route that
    forgot to pass the value. That fixed the disappearance and broke the off
    switch: any route omitting the variable rendered the marker on an instance
    that had explicitly disabled it — a silent failure, where the bug it replaced
    was at least visible. Resolving the flag here removes both failure modes,
    because there is no per-route value left to forget.

    Same keys and env var as the two per-route callsites, and all three now take
    their default from `_LIBRARY_TRUST_DEFAULT` (the registry entry) instead of
    each restating a literal, so they cannot drift. Re-read per call so an admin
    flipping it in /admin/server-config takes effect without a restart."""
    try:
        return feature_enabled(
            "library",
            "show_unverified_trust",
            env_var="AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST",
            default=_LIBRARY_TRUST_DEFAULT,
        )
    except Exception:
        # Fall back to the declared default, not to a hardcoded off: the only way
        # here is a malformed config, which is no reason to silently drop a
        # provenance level the instance never asked to hide.
        return _LIBRARY_TRUST_DEFAULT


templates.env.globals["show_unverified_trust_enabled"] = _show_unverified_trust


#: Where a detail page's back link goes in the RAIL layout, per Library
#: section key. The rail retired Marketplace (/catalog) as a destination —
#: it is not in the nav and a caller never arrives from it — so a detail
#: page that sent them "back" there dropped them on a surface they had
#: never seen. /library is the rail's one browse surface and lists every
#: one of these kinds, so that is where back goes; `?section=` opens the
#: matching band (library.html folds them by default). Keys are the
#: `type_key` vocabulary /library groups by (`_SECTION_LABELS`), plus
#: `semantics` — see below.
_RAIL_DETAIL_BACK: dict[str, tuple[str, str]] = {
    "data_package": ("/library?section=data_package", "All data packages"),
    # Memory folds into the Library under rail (spec 2026-08-12): the
    # standalone /corporate-memory page 302s to this section, so back links
    # point straight at the band rather than bouncing through the redirect.
    # Library arrivals still override via ?source=library
    # (memory_domain_detail.html).
    "memory_domain": ("/library?section=memory_domain", "All memory"),
    "recipe": ("/library?section=recipe", "All recipes"),
    # Same reasoning as memory_domain: /apps 302s into the Library under
    # rail. Apps USED to live in the Files band and this pointed there; they
    # have had their own band since, so back now opens the band the reader
    # actually came from.
    "data_app": ("/library?section=data_app", "All apps"),
    "plugin": ("/library?section=plugin", "All plugins"),
    "skill": ("/library?section=skill", "All skills"),
    # "All agents" pointed at the templates band — the one link most likely
    # to be read as "the agents I run", which live at /agents.
    "agent": ("/library?section=agent", "All agent templates"),
    "files": ("/library?section=files", "Library"),
    "mcp_source": ("/library?section=mcp_source", "All connections"),
    # The flat metric/glossary registries are not a `type_key`: they are a
    # destination the Library links OUT to, not one of its bands, so they have
    # no `?section=` to open. They get the Definitions strip's anchor instead.
    # `#lib-defs` exists exactly when that strip rendered (library.html emits
    # it under `if library_definitions`, set only when the caller can see at
    # least one metric or glossary term, or can read a model); when it did
    # not, the anchor is inert and the browser stays at the top, which is what
    # a bare /library did anyway. The strip sits ABOVE the inventory now, so
    # the anchor lands at the head of the page either way.
    "semantics": ("/library#lib-defs", "Library"),
}


def _detail_back(kind: str, href: str, label: str, marketplace_tab: str | None = None) -> dict[str, str]:
    """Resolve a detail page's back link.

    Always the /library section for the kind (see `_RAIL_DETAIL_BACK`),
    falling back to the Library itself for a kind with no mapping. The
    caller-supplied `href`/`label` are the PRE-RAIL destinations (the classic
    Catalog, Marketplace); they were honest while the topnav carried those
    rows, and this returned them unchanged on that chrome. Wave 0 (2026-08)
    retired it, so the branch that read them was unreachable — they are kept
    in the signature because every call site passes them positionally and
    they document where the page used to sit.

    Registered as a Jinja global rather than threaded through each route's
    context so every detail template resolves it the same way, including the
    ones rendered from a minimal context.
    """
    rail = _RAIL_DETAIL_BACK.get(kind)
    if not rail:
        return {"href": "/library", "label": "Library"}
    # Named browse destinations own their sections outright once the switch
    # is on: a detail page's "back" then goes to the destination's own URL
    # (/marketplace, /data-packages, /memory) instead of the Library band
    # that used to hold it — same label, since the LIST that link leads to
    # (every skill, every data package, ...) hasn't changed, only its page.
    if get_named_browse_destinations_enabled():
        if kind == "semantics":
            # Metrics and glossary terms describe governed data; the strip
            # that links here lives on the Data packages page, so back goes
            # there — not to a Library that no longer shows it.
            return {"href": "/data-packages", "label": "Data packages"}
        dest = section_owner(kind)
        if dest is not None:
            # A Marketplace item knows which trust tab lists it; a bare
            # /marketplace opens Verified, so a Community item's back link
            # must name its tab or it strands the reader on the other half.
            if marketplace_tab and marketplace_tab in dest.tabs:
                tab_label = dest.tab_labels.get(marketplace_tab, marketplace_tab).lower()
                return {
                    "href": f"{dest.href}?tab={marketplace_tab}",
                    "label": rail[1].replace("All ", f"All {tab_label} ", 1),
                }
            return {"href": dest.href, "label": rail[1]}
    return {"href": rail[0], "label": rail[1]}


templates.env.globals["detail_back"] = _detail_back
# The Keboola semantic-layer writer source(s) (`src.semantic.keboola_sources`)
# — pre- and post-flat-table-cutover — so a template badge/filter matches both
# without hard-coding the retired literal.
templates.env.globals["keboola_semantic_layer_sources"] = KEBOOLA_SEMANTIC_LAYER_SOURCES


class _FlexDict(dict):
    """Dict that returns empty _FlexDict for missing keys and attributes.
    Prevents Jinja2 UndefinedError when templates access missing nested values."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            return _FlexDict()

    def __bool__(self):
        return bool(dict.__len__(self))

    def __str__(self):
        return ""

    def __int__(self):
        return 0

    def __float__(self):
        return 0.0

    def __iter__(self):
        return iter(dict.values(self)) if dict.__len__(self) else iter([])

    def __len__(self):
        return dict.__len__(self)

    def __call__(self, *args, **kwargs):
        return ""

    def __add__(self, other):
        return other

    def __radd__(self, other):
        return other

    def __sub__(self, other):
        return 0 - other if isinstance(other, (int, float)) else self

    def __rsub__(self, other):
        return other

    def __mul__(self, other):
        return 0

    def __rmul__(self, other):
        return 0

    def __truediv__(self, other):
        return 0

    def __rtruediv__(self, other):
        return 0

    def __mod__(self, other):
        return 0

    def __eq__(self, other):
        return False if dict.__len__(self) == 0 else dict.__eq__(self, other)

    def __ne__(self, other):
        return True if dict.__len__(self) == 0 else dict.__ne__(self, other)

    def __lt__(self, other):
        return False

    def __gt__(self, other):
        return False

    def __le__(self, other):
        return True

    def __ge__(self, other):
        return True

    def __contains__(self, item):
        return dict.__contains__(self, item) if dict.__len__(self) else False


def _flex(d):
    """Recursively convert dicts to _FlexDict for template compatibility."""
    if isinstance(d, dict) and not isinstance(d, _FlexDict):
        return _FlexDict({k: _flex(v) for k, v in d.items()})
    if isinstance(d, list):
        return [_flex(i) for i in d]
    return d


_URL_MAP = {
    # Flask-style endpoint names → FastAPI URL paths
    "dashboard": "/dashboard",
    "catalog": "/catalog",
    "corporate_memory": "/corporate-memory",
    "corporate_memory_admin": "/admin/corporate-memory",
    "activity_center": "/activity-center",
    "admin_activity": "/admin/activity",
    "index": "/",
    "auth.login": "/login",
    "auth.logout": "/auth/logout",
    "password_auth.login_email": "/auth/password/login",
    "password_auth.reset_request": "/auth/password/reset",
    "password_auth.request_access": "/auth/password/setup",
    "email_auth.login_email_form": "/login/email",
    "email_auth.send_magic_link": "/auth/email/send-link",
    "email_auth.send_magic_link_web": "/auth/email/send-link/web",
    "register": "/auth/password/setup",
    "setup": "/first-time-setup",
}


def _url_for_shim(endpoint: str, **kw) -> str:
    """Flask url_for compatibility — maps endpoint names to FastAPI paths."""
    if endpoint == "static":
        filename = kw.get("filename", "")
        return f"/static/{filename}"
    return _URL_MAP.get(endpoint, f"/{endpoint}")


def _read_agnes_ca_pem() -> str | None:
    """Read the Agnes server's TLS fullchain for inlining into the setup prompt.

    Returns the PEM string when the cert needs trust-bootstrapping —
    self-signed (leaf issuer == subject), private-CA chain that doesn't
    terminate in a `certifi`-known root, or any case where we can't
    cheaply prove the OS would trust it. Returns None when the chain in
    the served fullchain.pem terminates in a publicly-trusted root that
    `certifi` already ships (Let's Encrypt's ISRG Root X1, DigiCert,
    etc.) — clients (Bun-compiled `claude.exe`, system git, Python with
    certifi) all accept the chain without help.

    Chain validation walks every cert in the served fullchain and
    succeeds the first time any cert's issuer matches a `certifi` root
    subject. That captures the standard fullchain shape (leaf +
    intermediate(s)) where `intermediate.issuer == publicly_trusted_root`,
    even though the leaf's *immediate* issuer is the intermediate (which
    is rarely shipped in trust stores — only roots are).

    Inlining a publicly-trusted cert is harmless (clients already trust
    it via OS roots), but it bloats the prompt and steers users into
    setting SSL_CERT_FILE unnecessarily, which narrows their Python TLS
    trust to just this host. So skip when we can confirm broad trust.

    Path is configurable via AGNES_TLS_FULLCHAIN_PATH (defaults to
    `/data/state/certs/fullchain.pem`, the location `agnes-tls-rotate.sh`
    writes on every VM and `docker-compose.host-mount.yml` rbinds into
    the app container). Missing / unreadable / unparseable → None, and
    the setup prompt falls back to its pre-cert behavior.
    """
    path = Path(os.environ.get("AGNES_TLS_FULLCHAIN_PATH", "/data/state/certs/fullchain.pem"))
    try:
        if not path.is_file():
            return None
        pem = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if "-----BEGIN CERTIFICATE-----" not in pem:
        return None

    try:
        from cryptography import x509

        chain = x509.load_pem_x509_certificates(pem.encode("utf-8"))
        if not chain:
            return None
        leaf = chain[0]

        if leaf.issuer == leaf.subject:
            # Self-signed — definitely needs bootstrap on the client.
            return pem

        # CA-signed leaf: walk every cert in the served fullchain (leaf +
        # intermediates) and check whether ANY of their issuers is in
        # `certifi`'s trust store. The first match means the chain
        # terminates in a publicly-trusted root, so the client OS / Bun
        # bundle / certifi already accept it.
        try:
            import certifi

            with open(certifi.where(), "rb") as fh:
                trust_pem = fh.read()
        except Exception:
            return pem  # can't enumerate trust → assume bootstrap needed

        trusted_subjects = {ca.subject.rfc4514_string() for ca in x509.load_pem_x509_certificates(trust_pem)}
        for cert in chain:
            if cert.issuer.rfc4514_string() in trusted_subjects:
                return None  # publicly trusted; client OS already accepts
        return pem
    except Exception:  # pragma: no cover — defensive: bad PEM / x509 error
        logger.exception("Failed to evaluate Agnes TLS cert; skipping inline")
        return None


# Sentinel distinguishing "caller omitted conn" from "caller passed conn=None".
# On Postgres a supplied request conn is ALWAYS None (the system DuckDB is never
# opened), so None cannot tell an authenticated DB-backed caller (conn=Depends(
# _get_db) → None on PG) apart from an anonymous page that passed no conn at all.
# The sentinel captures that intent so the two stay distinguishable on Postgres.
_CONN_UNSET: Any = object()


def _compute_can_chat(request: Request, user: dict | None) -> bool:
    """Cloud-chat nav visibility, shared by every page-context builder.

    The /chat link is shown only when chat is enabled AND one of the viewer's
    groups holds an explicit chat grant. We deliberately use
    `has_explicit_grant` (NOT `can_access`) so the link tracks actual rollout
    state, not effective access: admins do NOT see it until chat is granted to
    a group they're in, even though god-mode still lets them reach /chat by
    URL (the route guard uses can_access). This is UX only — the hard gate is
    on the route + API.

    Computed on EVERY page — both `_build_context` and `_chrome_ctx` must set
    it, otherwise the link flickers out on the pages using the other builder
    (the studio pages regressed on exactly this). `has_explicit_grant` is
    backend-aware (it routes through the repo factory), so no connection is
    threaded here — it reads the active backend itself. Defaults False when
    chat is disabled or there's no user.
    """
    try:
        _cc = getattr(request.app.state, "chat_config", None)
        if user and _cc is not None and _cc.enabled:
            from app.auth.access import has_explicit_grant
            from app.resource_types import ResourceType

            return bool(has_explicit_grant(user["id"], ResourceType.CHAT.value, "chat"))
    except Exception:
        return False
    return False


def _config_proxy() -> type:
    """Template-facing ``config`` object, shared by every page-context builder.

    Defined as a class built at call time so every attribute is re-read per
    request (operators can flip env vars / instance.yaml without a restart).
    Both `_build_context` and `_chrome_ctx` must expose it as ``config`` —
    templates read e.g. ``config.INSTANCE_NAME`` in ``<title>`` blocks and
    the shared header logo, which rendered empty on the pages whose builder
    skipped it (the studio pages regressed on exactly this).
    """

    class ConfigProxy:
        INSTANCE_NAME = get_instance_name()
        INSTANCE_SUBTITLE = get_instance_subtitle()
        # Was hardcoded "" here, which made the documented `instance.copyright`
        # key inert: every footer reads `config.INSTANCE_COPYRIGHT or 'AI
        # Harness'`, so all six chromes rendered the fallback literal instead
        # of the operator's credit. Empty stays meaningful — `_footer.html`
        # omits the attribution line rather than inventing one.
        INSTANCE_COPYRIGHT = get_instance_copyright()
        # The footer's left side names the PRODUCT (not the deployment) and
        # reads it off `config` rather than the `instance_brand` context key,
        # because the partial renders on chromes whose builders don't set it.
        INSTANCE_BRAND = get_instance_brand()
        # Empty unless the operator set instance.privacy_policy_url — the
        # footer/pre-auth privacy link renders a plain external link to it
        # (never our in-app modal, see _privacy_modal.html) when set.
        PRIVACY_POLICY_URL = get_privacy_policy_url()
        LOGO_SVG = get_instance_logo_svg()
        # The mark for slots a lockup does not fit (the rail's collapsed
        # strip). Only read where LOGO_SVG is set — see the resolver.
        LOGO_MARK_SVG = get_instance_logo_mark_svg()
        INSTANCE_OVERVIEW = get_instance_overview()
        INSTANCE_SUPPORT = get_instance_support()
        HIDE_LOGIN_FEATURES = get_hidden_login_features()
        TELEGRAM_BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "")
        SSH_ALIAS = "data-analyst"
        SERVER_HOST = os.environ.get("SERVER_HOST", "")
        PROJECT_DIR = "data-analyst"
        # Drives whether the user dropdown renders the "Auth debug" link.
        # Same env var the route guard checks — keep them in lock-step so
        # the link never appears when the route would 404, and vice versa.
        DEBUG_AUTH_ENABLED = os.environ.get("AGNES_DEBUG_AUTH", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        # Google Workspace prefix-mapping config — surfaced into templates
        # so client-side JS can derive a friendly display name from the
        # full Workspace email stored as the group's `name` (admin UI
        # strips the prefix and `@domain` for the big line, keeps the
        # full email as subtitle). Read at template render time so an
        # operator can flip these via env without an image rebuild.
        AGNES_GOOGLE_GROUP_PREFIX = os.environ.get("AGNES_GOOGLE_GROUP_PREFIX", "")
        AGNES_GROUP_ADMIN_EMAIL = os.environ.get("AGNES_GROUP_ADMIN_EMAIL", "")

        @staticmethod
        def theme_overrides():
            # CSS variable overrides for the operator `theme:` block — both
            # the legacy `--*` family and the matching `--ds-*` design-system
            # tokens. See app.instance_config.get_theme_css_overrides.
            return get_theme_css_overrides()

    return ConfigProxy


def _build_context(
    request: Request,
    user: dict | None = None,
    conn: Any = _CONN_UNSET,
    **extra,
) -> dict:
    """Build template context with config, user, and theme.

    Composes `_chrome_ctx` — the single owner of every chrome-level key (nav,
    branding, theme, feature toggles, …; see its docstring) — then layers on
    the heavier, page-specific payloads only `_build_context` callers need:
    the setup-prompt clipboard script and `server_url`. A chrome key added to
    `_chrome_ctx` therefore reaches both builders automatically; add a key
    HERE only if it is genuinely specific to the heavy payload, not shared
    chrome (#996).

    `conn` is optional: when supplied alongside a logged-in `user`, the
    setup-prompt preview/clipboard payload is rendered with that user's
    RBAC-allowed Claude Code marketplace plugins inlined as install
    commands. Routes that don't render the env-setup-cta block can omit it.
    """
    ctx_server_url = str(request.base_url).rstrip("/")

    # Lines for the "Setup a new Claude Code" preview/clipboard partial.
    #
    # When a DB connection is available, we go through render_agent_prompt_banner
    # which checks for an admin override first (stored in welcome_template) and
    # falls back to the live default from setup_instructions.resolve_lines().
    # This guarantees that both /setup and /dashboard clipboard CTA always reflect
    # the same content — the override is honoured everywhere.
    #
    # When no conn is supplied (e.g. public pages that don't need a DB round-trip)
    # we fall back to resolve_lines() directly with anonymous/no-plugin context.
    #
    # On Postgres the request conn is None (the system DuckDB must never be
    # opened), but render_agent_prompt_banner → resolve_prompt routes through
    # the repository factory with conn=None, so the admin-override path must
    # still run under use_pg() to stay at parity with DuckDB — but ONLY for
    # callers that actually opted into the DB-backed prompt by supplying the
    # `conn` kwarg. Unauthenticated pages (/login, /first-time-setup,
    # /login/password) omit conn entirely and must get the anonymous default on
    # BOTH backends; gating the use_pg() branch on `conn is not None` alone would
    # leak the admin install-prompt override to anonymous visitors on Postgres
    # (where a supplied conn is always None). See PR #878 review.
    from src.repositories import use_pg as _use_pg_banner

    conn_supplied = conn is not _CONN_UNSET
    conn = None if not conn_supplied else conn

    if conn is not None or (conn_supplied and _use_pg_banner()):
        from src.welcome_template import render_agent_prompt_banner

        _script_text = render_agent_prompt_banner(conn, user=user, server_url=ctx_server_url)
        setup_instructions_lines = _script_text.split("\n")
    else:
        # No DB connection — use the unauthenticated default (no override
        # possible). The thin prompt has no per-caller inputs left: plugins
        # and connectors are resolved by `agnes onboard` at run time, so the
        # anonymous render is identical to the signed-in default.
        from app.web.setup_instructions import resolve_lines

        server_host = request.url.netloc
        ca_pem = _read_agnes_ca_pem()

        setup_instructions_lines = resolve_lines(
            "agnes.whl",
            server_host=server_host,
            ca_pem=ca_pem,
            instance_brand=get_instance_brand(),
            workspace_dir=get_workspace_dir_name(),
            custom_preamble=get_instance_custom_preamble(),
        )

    ctx = {
        **_chrome_ctx(request, user),
        "static_url": _static_url,
        "setup_instructions_lines": setup_instructions_lines,
        "server_url": ctx_server_url,
    }
    # Flex all extra context values for template compatibility
    # (but skip ones we just populated — extras with the same key win)
    for k, v in extra.items():
        ctx[k] = _flex(v) if isinstance(v, (dict, list)) else v
    return ctx


# ---- Navigation ----


@router.get("/", response_class=HTMLResponse)
async def index(request: Request, user: dict | None = Depends(get_optional_user)):
    if user:
        from app.auth._common import resolve_post_login_redirect

        return RedirectResponse(url=resolve_post_login_redirect(user["id"]), status_code=302)
    return RedirectResponse(url="/login", status_code=302)


@router.get("/first-time-setup", response_class=HTMLResponse)
async def setup_wizard(request: Request):
    """First-time setup wizard. Redirects to login if users already exist.

    Counts users through the repo factory, not a raw ``_get_db`` connection:
    on a Postgres instance the users live in PG, so a raw DuckDB count returned
    0 and the wizard stayed open forever even on a fully-provisioned instance.
    """
    try:
        from src.repositories import users_repo

        if users_repo().count_all() > 0:
            return RedirectResponse(url="/login", status_code=302)
    except Exception:
        pass  # No users table yet — show setup
    return templates.TemplateResponse(request, "setup.html", _build_context(request))


@router.get("/privacy", response_class=HTMLResponse)
async def privacy_page(request: Request):
    """What this instance does with data — deliberately UNAUTHENTICATED.

    Every connector directory asks for a privacy policy URL and fetches it
    without credentials; an unreachable one is an automatic rejection. The
    same content already existed as ``/how-it-works#privacy``, but that route
    requires a signed-in session, so handing out that anchor produced a
    login redirect rather than a policy.

    Two shapes, one URL. When the operator has published their own policy
    (``instance.privacy_policy_url``) this redirects there, because on a
    self-hosted deployment *they* are the data controller and their document
    is the authoritative one. Otherwise it renders the built-in page, which
    states that plainly and describes only what the software itself does —
    the honest limit of what a vendor can say about someone else's instance.

    No auth, no DB read: it must answer for a reviewer, a crawler, and a
    logged-out user on an instance whose database is down.
    """
    policy_url = get_privacy_policy_url()
    if policy_url:
        return RedirectResponse(url=policy_url, status_code=302)
    return templates.TemplateResponse(request, "privacy.html", _build_context(request))


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    from app.auth.dependencies import _get_local_dev_user, is_local_dev_mode

    if is_local_dev_mode():
        # Only short-circuit to the home route if the dev user is actually
        # seeded. Otherwise a 401 there would bounce back to /login and loop.
        from src.db import get_system_db
        from src.repositories import use_pg

        # _get_local_dev_user is factory-routed and ignores conn; on Postgres
        # pass None so the system DuckDB is never opened (forbidden invariant).
        conn = None if use_pg() else get_system_db()
        try:
            dev_user = _get_local_dev_user(conn)
            if dev_user:
                from app.auth._common import resolve_post_login_redirect

                return RedirectResponse(url=resolve_post_login_redirect(dev_user["id"]), status_code=302)
        finally:
            if conn is not None:
                conn.close()
        # Fall through to the normal login form so the missing-seed error is visible.

    from app.auth._common import safe_next_path

    next_path = safe_next_path(request.query_params.get("next", ""), default="")

    from app.auth.provider_registry import provider_allowed

    providers = []
    try:
        from app.auth.providers.google import is_available as google_available

        if google_available() and provider_allowed("google"):
            providers.append({"name": "google", "display_name": "Google", "icon": "google"})
    except Exception:
        pass
    if provider_allowed("password"):
        providers.append({"name": "password", "display_name": "Email & Password", "icon": "key"})
    try:
        from app.auth.providers.email import is_available as email_available

        if email_available() and provider_allowed("email"):
            providers.append({"name": "email", "display_name": "Email Link", "icon": "mail"})
    except Exception:
        pass
    try:
        from app.auth.providers.keboola import is_available as keboola_available

        if keboola_available() and provider_allowed("keboola"):
            providers.append({"name": "keboola", "display_name": "Keboola", "icon": "keboola"})
    except Exception:
        pass
    try:
        from app.auth.providers.microsoft import is_available as microsoft_available

        if microsoft_available() and provider_allowed("microsoft"):
            providers.append({"name": "microsoft", "display_name": "Microsoft", "icon": "microsoft"})
    except Exception:
        pass
    try:
        from app.auth.providers.sso import login_offering as sso_login_offering

        # One DB read answers availability AND the admin-configured button
        # label; the allowlist check runs first so an excluded provider
        # never costs the read.
        if provider_allowed("sso"):
            _sso_label = sso_login_offering()
            if _sso_label:
                providers.append({"name": "sso", "display_name": _sso_label, "icon": "sso"})
    except Exception:
        pass

    # Convert to login_buttons format expected by template
    login_buttons = []
    for p in providers:
        if p["name"] == "google":
            _url = "/auth/google/login"
            if next_path:
                _url += f"?next={quote(next_path, safe='')}"
            login_buttons.append(
                {"url": _url, "text": "Sign in with Google", "css_class": "btn-primary", "icon_html": ""}
            )
        elif p["name"] == "password":
            _url = "/login/password"
            if next_path:
                _url += f"?next={quote(next_path, safe='')}"
            login_buttons.append(
                {"url": _url, "text": "Sign in with Email & Password", "css_class": "btn-secondary", "icon_html": ""}
            )
        elif p["name"] == "email":
            _url = "/login/email"
            if next_path:
                _url += f"?next={quote(next_path, safe='')}"
            login_buttons.append(
                {"url": _url, "text": "Sign in with Email Link", "css_class": "btn-secondary", "icon_html": ""}
            )
        elif p["name"] == "keboola":
            _url = "/auth/keboola/login"
            if next_path:
                _url += f"?next={quote(next_path, safe='')}"
            login_buttons.append(
                {"url": _url, "text": "Sign in with Keboola", "css_class": "btn-primary", "icon_html": ""}
            )
        elif p["name"] == "microsoft":
            _url = "/auth/microsoft/login"
            if next_path:
                _url += f"?next={quote(next_path, safe='')}"
            login_buttons.append(
                {"url": _url, "text": "Sign in with Microsoft", "css_class": "btn-primary", "icon_html": ""}
            )
        elif p["name"] == "sso":
            _url = "/auth/sso/login"
            if next_path:
                _url += f"?next={quote(next_path, safe='')}"
            # display_name is admin-entered; Jinja autoescape on the template
            # side renders it inert.
            login_buttons.append(
                {
                    "url": _url,
                    "text": f"Sign in with {p['display_name']}",
                    "css_class": "btn-primary",
                    "icon_html": "",
                }
            )

    keboola_expected_project = ""
    if request.query_params.get("error") == "keboola_project_mismatch":
        try:
            from app.auth.providers import keboola_verify as _kv

            keboola_expected_project = _kv.configured_project_id() or ""
        except Exception:
            pass

    ctx = _build_context(
        request,
        providers=providers,
        login_buttons=login_buttons,
        next_path=next_path,
        keboola_expected_project=keboola_expected_project,
    )
    return templates.TemplateResponse(request, "login.html", ctx)


@router.get("/login/password", response_class=HTMLResponse)
async def login_password_page(request: Request):
    """Password login form (email + password)."""
    from app.auth.provider_registry import provider_allowed

    if not provider_allowed("password"):
        raise HTTPException(status_code=404, detail="Not Found")
    from app.auth._common import safe_next_path

    next_path = safe_next_path(request.query_params.get("next", ""), default="")
    google_ok = False
    try:
        from app.auth.providers.google import is_available as google_available

        google_ok = google_available() and provider_allowed("google")
    except Exception:
        pass
    ctx = _build_context(request, google_available=google_ok, next_path=next_path)
    return templates.TemplateResponse(request, "login_email.html", ctx)


@router.get("/login/email", response_class=HTMLResponse)
async def login_email_page(request: Request):
    """Email magic link login form.

    Renders `login_magic_link.html` — the actual magic-link form, whose
    "Send Sign-In Link" button posts to `/auth/email/send-link/web`. This
    route used to render `login_email.html` (the password form, which posts
    to `/auth/password/*`) by mistake: with `auth.providers: [email]`, the
    entire `/auth/password` router 404s, so the wrong template locked out
    the web UI end to end.
    """
    from app.auth.provider_registry import provider_allowed

    if not provider_allowed("email"):
        raise HTTPException(status_code=404, detail="Not Found")
    # Don't render a "send me a link" form when no mail transport is configured
    # — it would take the email and claim a link was sent that can never arrive.
    # is_available() is True in local-dev (the link is logged), so dev still works.
    from app.auth.providers.email import is_available as email_available

    if not email_available():
        return RedirectResponse(url="/login?error=email_not_configured", status_code=302)
    from app.auth._common import safe_next_path

    next_path = safe_next_path(request.query_params.get("next", ""), default="")
    google_ok = False
    try:
        from app.auth.providers.google import is_available as google_available

        google_ok = google_available() and provider_allowed("google")
    except Exception:
        pass
    from app.instance_config import get_allowed_domains

    ctx = _build_context(
        request,
        google_available=google_ok,
        next_path=next_path,
        allowed_domains=get_allowed_domains(),
    )
    return templates.TemplateResponse(request, "login_magic_link.html", ctx)


def _compute_data_stats() -> dict:
    """Headline data-estate stats shared by /dashboard and /stack.

    `tables` counts REGISTERED non-internal business tables (not synced
    ones — a registry of 30 with 0 synced would otherwise read as "0").
    Columns / rows / size come from sync_state, the canonical record of
    what is actually on disk locally. Extracted so the two surfaces that
    render this strip can never drift apart.
    """
    all_states = sync_state_repo().get_all_states()
    total_tables = table_registry_repo().count_non_internal()
    total_rows = sum(s.get("rows", 0) or 0 for s in all_states)
    total_columns = sum(s.get("columns", 0) or 0 for s in all_states)
    total_size_bytes = sum(s.get("file_size_bytes", 0) or 0 for s in all_states)
    last_updated = max(
        (s.get("last_sync") for s in all_states if s.get("last_sync")),
        default=None,
    )
    # Trim microseconds for display — "2026-07-21 09:11:30" reads cleaner than
    # the raw "...:30.466650". Defensive against str or datetime inputs.
    last_updated_display = str(last_updated).split(".")[0] if last_updated else None
    return {
        "tables": total_tables,
        "total_tables": total_tables,
        "columns": total_columns,
        "rows_display": f"{total_rows:,}" if total_rows else "0",
        "size_display": _humanbytes(total_size_bytes, precision=1) if total_size_bytes else "0 MB",
        "total_rows": total_rows,
        "size_bytes": total_size_bytes,
        "last_updated": last_updated,
        "last_updated_display": last_updated_display,
        "remote_tables": 0,
        "local_tables": total_tables,
    }


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    user: dict = Depends(get_current_user),
):
    # A REDIRECT, not a page. Deliberately a comment and not a docstring: a
    # handler docstring becomes the endpoint's public OpenAPI `description`
    # (tests/snapshots/openapi.json), and this is internal rationale.
    #
    # The Dashboard IS Chat's pre-conversation state — /chat with no active
    # conversation renders the greeting, composer, activity panels and guided
    # task starters (chat.html's empty-state blocks) — so this 302s there and
    # the two surfaces can never drift apart.
    #
    # It used to fall through to a historical table-inventory render for the
    # topnav chrome. That chrome was retired in Wave 0 (2026-08), which made
    # the layout test above it unconditionally true and the 53-line body below
    # it unreachable; both are gone, along with the `dashboard.html` template
    # that had no other renderer.
    #
    # `can_chat` mirrors the rail nav's own predicate exactly (see
    # _build_context: chat enabled AND has_explicit_grant) so the LANDING and
    # the NAV agree. The dashboard exists to start Agnes conversations, so
    # without a chat grant it would be a dead shell — those users 302 to the
    # Library instead. That landing used to be My Stack, but /stack is no
    # longer a rail destination (#1088), so grant-less callers would have
    # landed on a surface the rail neither links to nor highlights, with the
    # rail logo (href = home_route = /dashboard) bouncing them right back to
    # it. The Library is the nearest thing to a data-estate home that IS in
    # the nav. has_explicit_grant is stricter than /chat's own can_access
    # guard, so the /chat redirect is loop-safe. 302 (not 308) so a later
    # grant flip isn't cached permanently by the browser.
    from app.auth.access import has_explicit_grant
    from app.resource_types import ResourceType

    chat_cfg = getattr(request.app.state, "chat_config", None)
    can_chat = bool(chat_cfg and chat_cfg.enabled and has_explicit_grant(user["id"], ResourceType.CHAT.value, "chat"))
    return RedirectResponse(url="/chat" if can_chat else "/library", status_code=302)


def _time_of_day_greeting(hour: int | None = None) -> str:
    """Salutation for the rail chat-dashboard greeting ("Good morning" /
    "Good afternoon" / "Good evening"). Server-clock based; chat_dashboard.js
    re-derives it from the browser clock after load so users in a different
    timezone than the server see the right salutation."""
    h = datetime.now().hour if hour is None else hour
    if 5 <= h < 12:
        return "Good morning"
    if 12 <= h < 18:
        return "Good afternoon"
    return "Good evening"


@router.get("/home", response_class=HTMLResponse)
async def home_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """State-aware /home — full inline install for not-onboarded users,
    clean nav hub once onboarded. The boolean drives template selection;
    no auto-transition (manual reload picks up the flip after
    ``agnes init`` POSTs ``/api/me/onboarded``).

    See origin: docs/brainstorms/home-page-requirements.md.
    """
    # Read onboarded through the backend-aware repo factory, NOT the raw
    # `conn` (which is always DuckDB via `_get_db`). On a Postgres-backed
    # instance the source of truth is Postgres: POST /api/me/onboarded
    # writes there via `users_repo()`, but a raw DuckDB read here returns the
    # stale pre-migration value — so the "Mark me as onboarded" button (and
    # `agnes init`) would flip the flag in Postgres yet /home keeps rendering
    # the setup view forever. Routing the read through `users_repo()` keeps
    # write and read on the same backend.
    urow = users_repo().get_by_id(user["id"])
    onboarded = bool(urow.get("onboarded")) if urow else False

    # Pull the latest published news intro for the bottom-of-page section.
    # Template renders the section only when intro is non-empty, so an
    # instance that has never published news shows nothing extra — and with
    # the news surface hidden (features.news_enabled, off by default since the
    # admin cleanup) we skip the read entirely rather than render a strip whose
    # "Read more" link redirects home.
    if get_news_enabled():
        news = news_template_repo().get_current_published()
        news_intro = news["intro"] if (news and news.get("intro")) else ""
    else:
        news_intro = ""

    # Homepage status frame (Last sync, Sessions, Prompts, Tokens, Projects).
    # Gated on (a) operator flag instance.home.show_status_frame /
    # AGNES_HOME_SHOW_STATUS_FRAME (default on), AND (b) the user being
    # onboarded — first-day users see a clean install-hero before zero-value
    # stat cards. When either gate is closed we skip the DB read entirely.
    from app.api.me import compute_home_stats
    from app.instance_config import get_home_status_frame_visibility

    status_frame_enabled = get_home_status_frame_visibility()
    home_stats = compute_home_stats(user, "24h") if (status_frame_enabled and onboarded) else None

    # Universal setup prompt ("which agent are you using?") — the agent
    # tile registry plus RBAC-filtered "try it out" example prompts, built
    # from the same helpers GET /api/welcome renders its tables/metrics
    # context from (src/claude_md.py), so an example never names something
    # this caller can't actually query.
    from app.web.agent_registry import AGENTS, build_example_prompts

    agent_example_prompts = build_example_prompts(conn, user, get_instance_brand_short())

    # Single template renders both states. The post-onboarding view does
    # NOT keep the install hero: `{% if not onboarded %}` hides the whole
    # thing, steps and token included (this comment used to claim the
    # opposite — #2328 called out the contradiction). The second-machine
    # case that justified keeping it is served by /how-it-works#connect,
    # which carries the same login-token step and never branches on
    # `onboarded`; the offboard strip below points there. Hero copy + the
    # self-mark control branch on the boolean.
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        onboarded=onboarded,
        is_admin=is_user_admin(user["id"], conn),
        news_intro=news_intro,
        home_stats=home_stats,
        status_frame_enabled=status_frame_enabled,
        agent_setup_agents=list(AGENTS),
        agent_example_prompts=agent_example_prompts,
    )
    return templates.TemplateResponse(request, "home_not_onboarded.html", ctx)


@router.get("/how-it-works", response_class=HTMLResponse)
def how_it_works_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The single orientation page: what {brand} is, what it knows for you,
    where you can use it, how to connect each surface, and where your data
    goes — one scroll with a sticky table of contents.

    Consolidates what used to be split across /home's "Four places, one
    workspace" + first-session narrative and the standalone AI Connector
    page. The connector content is not summarized here, it LIVES here
    (``#connect`` / ``#cli`` / ``#reference``), so there is exactly one
    source of truth for "how do I connect" — the two pages had already
    drifted ("four places" vs. six tool tabs). ``#connect`` is one section
    with two large tabs, the MCP connector and the CLI; ``#cli`` is the
    anchor of the second tab, which the page's script opens on arrival.
    ``/me/ai-connector`` and its legacy aliases redirect to ``#connect``.

    Any authenticated user; nothing on the page is admin-gated.
    """
    from app.api.mcp_passthrough import _visible_passthrough_tools
    from app.api.v2_marketplace import _accessible_plugins, _skills_for_plugin
    from app.services.journey import mark_journey
    from src.repositories import mcp_sources_repo

    # "Take Agnes to your tools" is earned by ARRIVING here — this page is where
    # every connector lives, and it is the checklist row's own destination. The
    # row used to tick itself the instant it was clicked, before the reader had
    # seen anything; the tour's closing button already marks it the same way
    # (tour.js::markUseAnywhereDone). Best-effort and swallowed (see
    # app/services/journey.py) — a bookkeeping write must never fail a render.
    mark_journey(user.get("id"), use_anywhere=True)

    # Backend-aware reads (mcp_sources / tool grants live in Postgres on a PG
    # instance) — a raw DuckDB conn here showed no MCP tools on Cowork.
    source_names = {s["id"]: s["name"] for s in mcp_sources_repo().list_all(enabled_only=True)}
    raw_tools = _visible_passthrough_tools(user)
    passthrough_tools = []
    for t in raw_tools:
        sname = source_names.get(t["source_id"])
        if sname:
            passthrough_tools.append(
                {
                    "exposed_name": t["exposed_name"],
                    "description": t.get("description"),
                    "source_name": sname,
                }
            )

    skills = []
    for plugin in _accessible_plugins(user):
        skills.extend(_skills_for_plugin(plugin["marketplace_id"], plugin["name"]))

    _brand = get_instance_brand()
    static_tools = [
        {"name": "server_info", "description": f"Check {_brand} connectivity and whether you are an admin."},
        {"name": "catalog", "description": "List all tables available to you — name, query_mode, row count."},
        {"name": "schema", "description": "Show column names and types for a table."},
        {"name": "describe", "description": "Schema + sample rows for a table in one call."},
        {"name": "query", "description": f"Execute SQL against {_brand} data (DuckDB or BigQuery dialect)."},
        {"name": "skills", "description": "List marketplace skills you can access — includes full SKILL.md body."},
    ]

    from app.web.agent_registry import connect_agents

    server_url = str(request.base_url).rstrip("/")
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_user_admin(user["id"], conn),
        static_tools=static_tools,
        passthrough_tools=passthrough_tools,
        skills=skills,
        server_url=server_url,
        connect_agents=connect_agents(),
    )
    return templates.TemplateResponse(request, "how_it_works.html", ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/connections/{{source_id}}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/connections/{source_id}", response_class=HTMLResponse)
async def connection_detail_page(
    source_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """One MCP source the caller's agents can reach: its tools and, for a
    personal connection, whether the caller is signed in. 404 for a source
    the caller has no visible tool on."""
    from app.api.mcp_passthrough import source_detail_payload

    source = source_detail_payload(source_id, user)
    if source is None:
        raise HTTPException(status_code=404, detail="connection_not_found")
    ctx = _build_context(request, user=user, source=source)
    return templates.TemplateResponse(request, "connection_detail.html", ctx)


@router.get("/me/ai-connector", response_class=HTMLResponse)
async def me_ai_connector_page(
    user: dict = Depends(get_current_user),
):
    """AI Connector — consolidated into /how-it-works#connect.

    Redirects there unconditionally (302, not 301: a permanent redirect is
    cached by the browser forever, so it would be very hard to walk back if
    the consolidation is revisited).

    Checked first (#1024): with the MCP connector UI hidden
    (``mcp.connector_ui_enabled: false`` — a VPN/intranet-only instance whose
    cloud-side MCP clients can never reach the endpoint), this whole page IS
    the surface being hidden, so it bounces home instead."""
    from fastapi.responses import RedirectResponse

    if not get_mcp_connector_ui_enabled():
        return RedirectResponse("/", status_code=302)

    return RedirectResponse("/how-it-works#connect", status_code=302)


@router.get("/me/mcp", response_class=HTMLResponse)
@router.get("/me/cowork", response_class=HTMLResponse)
async def me_mcp_redirect(request: Request):
    """Legacy aliases → /me/ai-connector.

    302, not 301: a permanent redirect is cached by the browser forever, so
    it would be very hard to walk back if the routing is revisited.
    """
    from fastapi.responses import RedirectResponse

    return RedirectResponse("/me/ai-connector", status_code=302)


@router.get("/mcp-connect", response_class=HTMLResponse)
async def mcp_connect_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Headless MCP editor connect page — generates a PAT + config snippets
    for Cursor, VS Code / GitHub Copilot, and any client accepting a URL.

    Any authenticated user (not admin-only) can reach this page.
    """
    # Entry points: the AI Connector page (`/me/ai-connector`) links here as the
    # token fallback to its OAuth flow, plus a Cmd/Ctrl-K palette entry. It is
    # deliberately NOT a nav item — "connect an AI client" is one job and
    # `/me/ai-connector` owns it. Both links are guarded by
    # `tests/test_web_nav_agents.py`; don't drop them. (Comment, not docstring:
    # FastAPI copies docstrings into the OpenAPI description.)
    #
    # Same #1024 gate as /me/ai-connector — this page IS install instructions
    # for the surface being hidden.
    if not get_mcp_connector_ui_enabled():
        from fastapi.responses import RedirectResponse

        return RedirectResponse("/", status_code=302)

    from app.web.agent_registry import token_snippet_agents

    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_user_admin(user["id"], conn),
        token_snippet_agents=token_snippet_agents(),
    )
    return templates.TemplateResponse(request, "mcp_connect.html", ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/me/connections",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/me/connections", response_class=HTMLResponse)
async def me_connections_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Self-service page: connect / replace / test / remove your own credential
    for the per_user MCP sources you are granted. Any authenticated user.

    ``auth_method='oauth'`` sources (2026-07-30 outbound MCP OAuth sources
    spec §3) report against ``mcp_user_oauth_tokens`` instead of the
    vault-backed per-user secrets table — same card, a Connect/Disconnect
    button in place of the paste-field (template branches on
    ``s.auth_kind``)."""
    from app.services.per_user_connections import connect_banner, connection_statuses

    caller_is_admin = is_user_admin(user["id"], conn)
    sources = connection_statuses(user, is_admin=caller_is_admin)
    from app.api.source_credentials import apply_source_banner, connection_cards

    source_cards = connection_cards(user)
    connected_param = request.query_params.get("connected") or ""
    error_code = request.query_params.get("connect_error") or ""
    banner = connect_banner(
        user,
        sources,
        is_admin=caller_is_admin,
        connected=connected_param,
        connect_error=error_code,
        retry=request.query_params.get("retry") or "",
    )
    apply_source_banner(banner, source_cards, connected=connected_param, connect_error=error_code)
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=caller_is_admin,
        connect_sources=sources,
        highlight_source=request.query_params.get("source") or "",
        source_cards=source_cards,
        **banner,
    )
    return templates.TemplateResponse(request, "me_connections.html", ctx)


@router.get("/me/activity", response_class=HTMLResponse)
async def me_activity_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Unified personal-activity page — consolidated replacement for
    the old ``/me/stats`` + ``/profile/sessions`` split.  Four tabs
    (Sessions / Token usage / Data access / Sync activity) backed by
    ``/api/me/stats/*`` endpoints.  The Sessions tab merges usage
    metrics with verification-pipeline status and download links.

    ``last_session_upload_at`` is the only server-rendered datum: the Token
    usage tab's empty state needs to distinguish "this account has never
    pushed a session HERE" (usually a workspace pointed at another instance)
    from "pushed, not processed yet", and the tokens API cannot see the audit
    trail. Best-effort — a failing audit read must not take the page down.
    """
    # Kept out of the docstring above deliberately: FastAPI folds a route's
    # docstring into its OpenAPI `description`, and this comment's content
    # would make tests/snapshots/openapi.json stale for no schema change —
    # the strip and leaderboard are template-only additions, not new fields
    # on this response.
    #
    # The "Your activity" strip and the (switch-gated) community leaderboard
    # are server-rendered too, from ``app.services.activity_summary`` — no
    # new ``/api/*`` endpoint backs them (design 2026-09-23 §3.6): both read
    # data the existing tabs already read for this user (sessions, query
    # events) or a per-user aggregate mirrored on both repository backends.
    last_session_upload_at = None
    try:
        rows, _ = audit_repo().query(user_id=user["id"], action="session.upload", limit=1)
        stamp = rows[0].get("timestamp") if rows else None
        if stamp is not None:
            last_session_upload_at = stamp.strftime("%Y-%m-%d %H:%M UTC") if hasattr(stamp, "strftime") else str(stamp)
    except Exception:
        logger.debug("could not read last session.upload for %s", user["id"], exc_info=True)

    period_days = resolve_period_days(request.query_params.get("days"))
    activity_strip = build_activity_strip(
        user["id"], period_days, username=(user.get("email") or "").split("@")[0] or None
    )
    activity_leaderboard = build_activity_leaderboard(user["id"], period_days)
    if activity_leaderboard and activity_leaderboard.get("state") == "ready":
        # Other people's names, teams and activity counts left the server —
        # a cross-user read, so it is audited like `usage.chat_cost` is. The
        # self-scoped strip and tabs alone (switch off, or nothing to rank)
        # write nothing.
        from src.audit_helpers import log_safe

        log_safe(
            user_id=str(user["id"]),
            action="usage.leaderboard_view",
            resource="activity_leaderboard",
            params={"days": period_days, "people": len(activity_leaderboard.get("rows") or [])},
            result="success",
        )

    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_user_admin(user["id"], conn),
        last_session_upload_at=last_session_upload_at,
        activity_strip=activity_strip,
        activity_leaderboard=activity_leaderboard,
        period_days=period_days,
        period_days_choices=PERIOD_DAYS_CHOICES,
        # Which detail view opens — `?view=` (or the older `?tab=`), validated
        # against the closed set so what reaches the template is never caller text.
        activity_view=resolve_activity_view(request.query_params.get("view") or request.query_params.get("tab")),
        activity_views=ACTIVITY_VIEWS,
    )
    return templates.TemplateResponse(request, "me_activity.html", ctx)


@router.get("/me/stats", response_class=HTMLResponse)
async def me_stats_redirect(request: Request):
    """Legacy redirect — ``/me/stats`` → ``/me/activity``."""
    return RedirectResponse(url="/me/activity", status_code=301)


@router.get("/activity", response_class=HTMLResponse)
async def activity_alias(request: Request):
    """``/activity`` → ``/me/activity`` — a plain alias for whoever types the
    rail's label rather than following its link, in EITHER
    `named_browse_destinations` state (design doc §3.6). The route stays
    distinct from `/me/stats` (a legacy rename, 301) because this one is not
    correcting an old URL, only meeting a guess; 302 either way, so it is
    never cached against a page this module might one day want to render at
    this path instead.

    Deliberately NOT `/activity-center`: that path is a permanently-cached
    308 to `/admin/activity` (see that route's own docstring) and repointing
    it would strand everyone who has ever followed it — this is a new path
    precisely to avoid touching that one.
    """
    return RedirectResponse(url="/me/activity", status_code=302)


@router.get("/news", response_class=HTMLResponse)
async def news_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Permalink page for the latest published news. Renders empty-state
    copy when no version is published. Authed-only (same as /home).
    """
    # Hidden with the rest of the news surface (features.news_enabled, off by
    # default since the admin cleanup). Redirect rather than 404: this page's
    # entry points are a rail item and a palette row, and a bookmarked link
    # from before the flip should land somewhere useful. Same shape as the
    # /me/ai-connector gate above.
    if not get_news_enabled():
        return RedirectResponse("/", status_code=302)

    news = news_template_repo().get_current_published()
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_user_admin(user["id"], conn),
        news=news,
    )
    return templates.TemplateResponse(request, "news.html", ctx)


@router.get("/whats-new", response_class=HTMLResponse)
async def whats_new_page(
    request: Request,
    page: int = 1,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Product changelog of the running build, read from the bundled
    ``CHANGELOG.md`` (``app/whats_new.py``). Any authenticated user. When the
    admin-authored news surface is on, its published version is pinned on top
    so there is one "what's new" destination, not two."""
    from app import whats_new

    versions, total_pages = whats_new.page(page)
    running = os.environ.get("AGNES_VERSION", "dev")
    news = news_template_repo().get_current_published() if get_news_enabled() and page <= 1 else None
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_user_admin(user["id"], conn),
        versions=versions,
        page_no=min(max(1, page), total_pages),
        total_pages=total_pages,
        news=news,
        running_version=whats_new.base_version(running),
        running_build=running.partition("+")[2],
        has_build=bool(versions) and versions[0].is_build,
        preview=whats_new.PREVIEW_ENTRIES,
    )
    return templates.TemplateResponse(request, "whats_new.html", ctx)


@router.get("/admin/news", response_class=HTMLResponse)
async def admin_news_editor(
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Admin authoring surface — current published banner, draft editor,
    versions table. JS hits the /api/admin/news/* endpoints for the
    write paths."""
    if not get_news_enabled():
        return RedirectResponse("/", status_code=302)

    repo = news_template_repo()
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=True,
        news_current=repo.get_current_published(),
        news_draft=repo.get_active_draft(),
        news_versions=repo.list_versions(limit=50),
    )
    return templates.TemplateResponse(request, "admin/news_editor.html", ctx)


@router.get("/setup-advanced", response_class=HTMLResponse)
async def setup_advanced_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Advanced setup reference — VS Code layout, recommended plugins,
    multi-model second opinions, custom skills, cost guidance.

    Pulls the deeper Chief-of-Stuff guide content out of /home so /home
    stays scannable for first-hour onboarding. Linked from /home's
    "Want to look around first?" explore card and from any deep-link
    anchors emitted by other pages (e.g. /home's auto-mode block points
    at #yolo).
    """
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_user_admin(user["id"], conn),
    )
    return templates.TemplateResponse(request, "setup_advanced.html", ctx)


def _resolve_in_stack_is_local(explicit: bool | None) -> bool:
    """Whether `in_stack` on these cards means "a local copy exists".

    True only under auto-membership, where membership follows from the grant
    and the subscribe control is left governing the download alone. Under the
    classic subscribe model the key means membership again, so the wording and
    the removal semantics keyed off this flag (#1206) must stay off: "Remove
    local copy" on a control that unsubscribes tells the user they are freeing
    disk while they are giving up access.

    Callers may pass an explicit value; ``None`` asks the instance.
    """
    if explicit is not None:
        return explicit
    from app.instance_config import get_stack_auto_membership

    return get_stack_auto_membership()


def _data_package_entry_dict(
    entry,
    drilldown_url: str,
    table_count: int = 0,
    source_types: list | None = None,
    is_admin_view: bool = False,
    in_stack_is_local: bool | None = None,
) -> dict:
    """Adapt a ResourceEntry → template entry dict for the _stack_card macro.

    Always renders a meta line (`N tables` — even `0 tables`) and a
    description fallback so packages without an admin-authored
    description don't render as half-empty cards.

    Empty-package CTA: when ``table_count == 0`` AND the viewer is admin,
    the meta line becomes an inline link to ``/admin/tables?assign_to=<id>``
    so admins can jump straight into the bulk-assign flow without first
    having to discover the chip-input hidden in each table's edit modal.

    Auto-membership: every entry reaching this adapter is already granted
    (in the caller's stack), so the dict's ``in_stack`` key is sourced from
    ``entry.materialized`` rather than ``entry.in_stack`` (always True post
    auto-membership) — this keeps the legacy ``_stack_card`` macro's
    Add/Remove toggle meaningful: it now drives the LOCAL DOWNLOAD state
    (subscribe = keep a local copy), not stack membership.
    """
    description = package_description(entry.description, table_count)
    out = {
        "id": entry.id,
        "name": entry.name,
        "description": description,
        "icon": entry.icon or "📦",
        "color": entry.color or "#e0f2fe",
        # v50: cover image (admin-uploaded JPG/PNG/WebP). _stack_card.html
        # renders it as <img> when set, falling back to the flat-color +
        # initials banner when None. Closes the visual gap with
        # /marketplace cards that have always shown real cover photos.
        "cover_image_url": getattr(entry, "cover_image_url", None),
        # v51: lifecycle status + classification category. Drive the
        # cover-corner status pill and the eyebrow line above the title.
        "status": getattr(entry, "status", None) or "prod",
        "category": getattr(entry, "category", None),
        "requirement": entry.requirement,
        "in_stack": getattr(entry, "materialized", False),
        # #1206: says OUT LOUD what the line above did quietly. Under
        # auto-membership `in_stack` no longer means "in the caller's
        # stack" — every granted resource already is — it means "a local
        # copy exists". The card macro cannot infer that from the key
        # name, so it read the old meaning and invited you to "Add to
        # stack" a package listed under My Stack.
        #
        # Gated on the membership mode rather than hardcoded True. Under the
        # classic subscribe model `in_stack` means membership again, and the
        # flag would have the card offer "Remove local copy" for a control
        # that actually unsubscribes — the user loses ACCESS believing they
        # are freeing disk. Consumers that do not re-point the key omit the
        # flag and keep the old wording; classic is one of them.
        "in_stack_is_local": _resolve_in_stack_is_local(in_stack_is_local),
        "meta": f"{table_count} table{'s' if table_count != 1 else ''}",
        # The same fact as a NUMBER, for callers that compose their own meta
        # line (the admin index card reads "3 tables · Finance · Data Team")
        # or that flag the empty package as the state it is.
        "table_count": table_count,
        # v56: source-type pills (auto-derived) come first per the spec
        # convention; admin-authored category tags follow. Concatenated
        # into the single ``tags`` field the macro renders. Duplicates
        # collapsed via dict-order-preserving filter.
        "tags": list(dict.fromkeys(list(source_types or []) + list(getattr(entry, "tags", None) or []))),
        # v56: extended attribution + derived badges. Macro reads these
        # via class hooks (data-card-owner, data-badge="...").
        "owner_name": getattr(entry, "owner_name", None),
        "owner_team": getattr(entry, "owner_team", None),
        "badges": getattr(entry, "badges", None) or [],
        # v113: the stored trust claim, so the card renders the SAME shared
        # marker as the Library row and the detail hero. It replaced a derived
        # `curated` badge that read the creator's current Admin-group
        # membership, which is how a card and its own detail page could
        # disagree. None for resource types with no publisher axis.
        "publisher_kind": getattr(entry, "publisher_kind", None),
        "drilldown_url": drilldown_url,
        "footer_left": (f"View {table_count} table{'s' if table_count != 1 else ''} →" if table_count else "Open →"),
    }
    if table_count == 0 and is_admin_view:
        # `entry.id` is a server-generated uuid (data_packages.id), safe to
        # inline. `assign_to` is read by admin_tables.html on load to auto-
        # open the Bulk Assign modal with this package pre-selected.
        out["meta_html"] = (
            f'0 tables — <a href="/admin/tables?assign_to={entry.id}" '
            f'style="color:var(--ds-primary);">assign some →</a>'
        )
    return out


def _facts_repo_if_available() -> Any | None:
    """The facts repo when the ``facts`` feature flag is on AND the active
    backend is Postgres, else ``None`` — the single "is the facts UI even
    reachable" gate every facts-aware web surface uses (spec §13.2: "flag
    off / DuckDB backend / zero facts -> the section simply absent, no
    error, no empty shell"). Swallows ``RequiresPostgresBackend`` (frozen
    DuckDB app-state) and any other resolution error so a facts-adjacent
    page never 500s over what is, this round, an optional surface."""
    from app.instance_config import feature_enabled_with_legacy

    if not feature_enabled_with_legacy("graph", "enabled", env_var="AGNES_GRAPH_ENABLED", default=False):
        return None
    try:
        from src.repositories import graph_repo

        return graph_repo()
    except Exception:
        return None


# ── Unified catalog-card normalizers ─────────────────────────────────
# Adapt an entry dict -> the single `c` contract consumed by the reusable
# catalog_card() macro (templates/macros/_catalog_card.html) and its JS
# twin. The data-package and memory adapters died with the /catalog browse
# shell (folded into /library); the upload adapter below is the survivor
# (the Library's Artifacts band renders through it).


def _catalog_card_upload(c: dict) -> dict:
    """Private artifact → catalog_card `c`. An artifact is a `file_corpora`
    container, but its presentation ADAPTS to how many files it holds:

    - exactly one file → it reads as **that file** (title = filename, single-
      document glyph, ``TYPE · size`` meta, label "File"). A lone dropped file
      never looks like "a collection with 1 file".
    - two or more → it reads as a **Collection** (title = name, two-sheet glyph,
      ``N files`` meta, label "Collection").

    Artifacts aren't stack-toggled (they're owned files); the action opens the
    detail page, where adding a second file promotes a File into a Collection.

    ``fact_count`` (spec §13.2 "Library" — a collection card reads "N files ·
    M facts"), when > 0, is appended to the meta line on both branches. It is
    the caller-scoped `facts` count the route already computed via
    `count_visible_nodes_for_collection` (feature-flagged, PG-only, absent
    entirely when there are no facts) — never re-derived here."""
    n = c.get("file_count", 0) or 0
    fact_count = c.get("fact_count", 0) or 0
    fact_suffix = f" · {fact_count} fact{'s' if fact_count != 1 else ''}" if fact_count else ""
    ff = c.get("first_file") or None
    if n == 1 and ff:
        size = _human_size(ff.get("size_bytes") or 0)
        fname = ff.get("filename")
        # Title is the artifact's NAME (what the caller typed), not the
        # filename — otherwise several single-file artifacts with distinct
        # names all render as the same filename. The filename + size move to
        # the meta line so the file's identity stays visible.
        meta = (f"{fname} · {size}" if fname else size) + fact_suffix
        return {
            "kind": "library",
            "glyph": "doc",  # single-document glyph — see kind_glyph()
            "kind_label": "File",
            "title": c["name"] or fname,
            "href": f"/library/{c['slug']}",
            "curator": None,
            "category": None,
            "description": c.get("description") or "A private file — searchable by your agents.",
            "tags": [],
            "meta_icon": "doc",
            "meta_text": meta,
            "action": {"mode": "link", "href": f"/library/{c['slug']}", "label": "Open"},
        }
    return {
        "kind": "library",
        "glyph": "library",  # two-sheet "collection of files" glyph
        "kind_label": "Collection",
        "title": c["name"],
        "href": f"/library/{c['slug']}",
        "curator": None,
        "category": None,
        "description": c.get("description") or "A private collection of files — searchable by your agents.",
        "tags": [],
        "meta_icon": "doc",
        "meta_text": f"{n} file{'s' if n != 1 else ''}" + fact_suffix,
        "action": {"mode": "link", "href": f"/library/{c['slug']}", "label": "Open"},
    }


def _catalog_card_stack_artefact(
    col: dict,
    *,
    visibility: str,
    visibility_label: str,
    owner_label: str,
    accessible: bool,
) -> dict:
    """Artefact-in-My-Stack → catalog_card `c`. Modeled on
    `_catalog_card_upload` for the file-vs-collection title/glyph/meta_text
    logic, but the action is Remove-from-Stack (never Delete — removing a
    Stack membership must never touch the underlying artifact) instead of a
    plain "Open" link, and it carries the visibility/owner metadata the
    `stack_row` macro's Source column needs.

    ``accessible=False`` means the artifact is still IN the caller's Stack
    (a membership row is never dropped silently just because access
    changed — see requirement 7) but the caller can no longer reach the
    underlying collection; the row's description is overridden to explain
    that and the caller-facing card sets ``unavailable`` so the template can
    render the badge. Remove-from-Stack stays available either way.
    """
    n = col.get("file_count", 0) or 0
    ff = col.get("first_file") or None
    rid = col["id"]
    if n == 1 and ff:
        size = _human_size(ff.get("size_bytes") or 0)
        fname = ff.get("filename")
        meta_text = f"{fname} · {size}" if fname else size
        kind_label = "File"
        title = col.get("name") or fname
        glyph = "doc"
    else:
        meta_text = f"{n} file{'s' if n != 1 else ''}"
        kind_label = "Collection"
        title = col.get("name")
        glyph = "library"

    description = col.get("description") or ""
    if not accessible:
        description = "You no longer have access to this artifact."

    c: dict = {
        "kind": "library",
        "glyph": glyph,
        "kind_label": kind_label,
        "title": title,
        "href": f"/library/{col.get('slug')}",
        "curator": None,
        "category": None,
        "shared_by": None,
        "description": description,
        "tags": [],
        "meta_icon": "doc",
        "meta_text": meta_text,
        "unavailable": not accessible,
        "action": {"mode": "stack", "remove_url": f"/api/stack/artefacts/{rid}"},
    }
    # Drives the stack_row macro's Source column (stack_source()): the scope
    # words are a category label; "shared with me" names the owner; "shared by
    # me" (caller owns it, shared to a non-Everyone group) sets category too,
    # since shared_by would resolve to "You" and fall through to the macro's
    # em-dash branch.
    #
    # Same words as the Library, off the same map: this column and the Library's
    # Sharing badge state the same fact about the same item, so an item cannot be
    # "Everyone" on one page and "Workspace" on the other.
    from app.services.artefact_access import VISIBILITY_LABELS

    if visibility in ("workspace", "private"):
        c["category"] = VISIBILITY_LABELS[visibility]
    elif owner_label == "You":
        c["category"] = VISIBILITY_LABELS["shared"]
    else:
        c["shared_by"] = owner_label
    return c


@router.get("/catalog", response_class=HTMLResponse)
async def catalog(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The Catalog is folded into the Library.

    It browsed the same rows the Library already renders — data packages,
    memory domains, marketplace plugins and recipes, off the same
    ``StackResolver.browse()`` — sliced by kind tabs where the Library groups
    by type into collapsible sections. Two destinations for one list, which is
    the split the Library/Memory/Data-apps merge already named as the problem
    (spec 2026-08-12) and never got round to closing here.

    The one thing this page had that the list did not is the "what could I
    add" question, which is now the Library's "Not in stack yet" filter —
    the `?scope=available` this sends arrives with that toggle applied.

    302, not 308, so a reversal is not cached permanently — same reasoning as
    the /corporate-memory, /apps and /stack retirements. The route stays
    registered so bookmarks and old links do not 404, and every detail route
    under it (``/catalog/p/{slug}``, ``/catalog/t/{id}``, ``/catalog/r/{slug}``,
    ``/catalog/semantics``) is untouched: this folds the browse SHELL only.

    With ``named_browse_destinations`` on, the browse the Library used to
    absorb is now Data packages' own page, so this 302s there instead
    (design doc §3.7) — the recipe rows this route also carried moved with
    it (Data packages holds ``data_package`` and ``recipe`` both).
    """
    if get_named_browse_destinations_enabled():
        return RedirectResponse(url="/data-packages", status_code=302)
    return RedirectResponse(url="/library?scope=available", status_code=302)


@router.get("/stack", response_class=HTMLResponse)
async def my_stack_page(user: dict = Depends(get_current_user)):
    """My Stack is retired — folded into the Library (#1088).

    Direction (a) from the issue thread: "the Library absorbs the Stack. No
    migration of functionality is required — it is already there." /library
    already renders every kind My Stack did (data packages, memory domains,
    marketplace plugins, uploads) off the same ``StackResolver.browse()``
    call, with per-row ``stack_state`` membership controls, and its "In
    stack only" toggle (the ``?stack=in_stack`` preset this redirect targets)
    answers the exact question this page existed to answer.

    302, not 308, so a later reversal is not cached permanently — same
    reasoning as the /corporate-memory and /apps retirements (#1278). Route
    kept registered (not removed) so old links, bookmarks and the onboarding
    tour's stored history don't 404.
    """
    return RedirectResponse(url="/library?stack=in_stack", status_code=302)


# ---------------------------------------------------------------------------
# Library — the caller's own things: artifacts (files/images/documents) and
# skills. Agents live on /agents. See ``library_page``.
# ---------------------------------------------------------------------------

#: What the ITEM is doing, for the review queue's "Item state" column
#: (TCRD-276). Deliberately NOT `_SKILL_VISIBILITY`: that map answers a
#: member's "who can see this?" on their own Library row, where "Everyone" is
#: the audience and the right word. A reviewer is asking a different question
#: — "did we block this, or did the author just not publish it?" — and
#: "Everyone" is not an answer to it. `hidden` is absent on purpose: it needs
#: the submission history to disambiguate, so the route resolves it.
#: `pending` and `hidden` are deliberately absent: both are written by more
#: than one path and need the submission history to disambiguate, so the route
#: resolves them off `entity_has_adverse_verdict`.
_QUEUE_ITEM_STATE: dict[str, str] = {
    "approved": "Published",
    "archived": "Archived",
}

#: What the SUBMISSION's own review status means, for the review queue's
#: "Status" column (TCRD-347 item 14). Distinct from `_QUEUE_ITEM_STATE`
#: above (#2356's "Item state" column) — that one answers what the ENTITY
#: currently shows the world; this one answers where this one submitted
#: version sits in the automated-review pipeline (`src.store` /
#: `app.api.store`'s status machine). A status this map does not cover
#: (a future addition to that machine) falls back to the raw value rather
#: than hiding it.
_SUBMISSION_STATUS_LABEL: dict[str, str] = {
    "pending_inline": "In review",
    "pending_llm": "In review",
    "approved": "Approved",
    "blocked_inline": "Blocked",
    "blocked_llm": "Blocked",
    "review_error": "Review error",
    "overridden": "Overridden",
    "archived": "Archived",
    "deleted": "Deleted",
    # `UNPUBLISHED_SUBMISSION_STATUS` (src/repositories/store_submissions.py) —
    # a draft held back from review, not yet in the pipeline this map
    # otherwise describes. Named here so it reads like every other status
    # instead of falling back to the raw enum (Devin review, #2732).
    "unpublished": "Unpublished",
}


def _library_entry_tab(
    *,
    requested_tab: str | None,
    requested_section: str | None,
    scope: str,
    section_tab: dict[str, str],
    available_by_tab: dict[str, int],
    default: str,
) -> str:
    """Which Library tab opens, in precedence order.

    1. ``?tab=`` — the caller said so explicitly, and nothing outranks that.
    2. ``?section=`` — a detail page's back link (``router._detail_back``)
       must land on the tab that HOLDS that section, or "back" goes to a page
       where the reader's row is filtered out.
    3. ``?scope=available`` — the Marketplace entry. Its filter is "not added
       yet", so a tab holding nothing addable cannot answer it. When the
       default tab has no addable rows and the other one does, open there.
    4. Otherwise the default.

    Rule 3 exists because the product's front door opened on Knowledge while
    every addable plugin sat in Capabilities, so a fully-stocked instance
    greeted the reader with "Nothing matches these filters". It is deliberately
    the narrowest possible rescue: it fires only for the acquisition entry,
    only when the tab it would have picked is empty *of addable rows*, and
    only when the other tab is not — so it can never override a real choice or
    move a reader whose tab has something to show.
    """
    if requested_tab in available_by_tab:
        return requested_tab  # type: ignore[return-value]
    if requested_section in section_tab:
        return section_tab[requested_section]  # type: ignore[index]
    if scope == "available" and not available_by_tab.get(default, 0):
        for key, n in available_by_tab.items():
            if key != default and n:
                return key
    return default


def _has_readable_semantic_model(user: dict, conn, *, surface: str, rows: list[dict] | None = None) -> bool:
    """Whether to offer this caller the ``/semantic-layer`` browse pages.

    The same ``_can_read_model`` gate those pages apply, so a caller who can
    read nothing is never sent to an empty page. Deliberately NOT gated on the
    flat projection's counts: a model with no metrics or glossary terms
    projected yet — the default state of an upstream document that declares
    datasets and relationships but no aggregations — still counts, because
    those objects are the one thing the browse UI exists to show.

    Best-effort by contract: every caller renders a LINK off this, so a
    ``semantic_models`` read failure must degrade to "no link" and leave the
    rest of the page intact rather than 500 it. ``surface`` only labels the log.

    Shared by ``/library``'s Definitions strip and the model list's own
    empty states. One reader, because the two disagreeing is exactly how the
    flat page came to claim "no metrics registered yet" on an instance whose
    Library was already offering the document next door.

    ``rows`` passes in a sweep the caller already did this request (see
    :func:`readable_semantic_model_rows`) — same answer, no second sweep.
    """
    if rows is None:
        rows = readable_semantic_model_rows(user, conn, surface=surface)
    return bool(rows)


#: The four entity types the Library's filter menu slices rows by, each
#: mapped to the ``data-`` attribute its facet reads and the label the menu
#: shows. The fact types come from ``app.api.graph.DEFAULT_FACET_TYPES``
#: rather than being restated here, so the page and the API can never offer
#: different vocabularies for the same question.
#:
#: This is what "filter by tags" should have meant on this page: the
#: vocabulary the extraction pass already produces, instead of a `Tags`
#: category that has been empty for every row since it shipped, because
#: ``file_corpora`` has no tags column and nobody maintains hand-entered
#: tags anyway (TCRD-250 piece 4).
_ENTITY_FACET_LABELS = {
    "client": ("client", "Client"),
    "industry": ("industry", "Industry"),
    "service_offering": ("offering", "Offering"),
    "doc_type": ("doctype", "Document type"),
}


def _entity_facet_token(value: str) -> str:
    """A graph label, made safe to carry in a multi-valued row attribute.

    ``|`` is the filter engine's separator for a `multi` facet
    (``data-client="a|b"``, see ``filter_toolbar.js``'s ``facetMatch``). A
    label containing one would split into two junk values on the row while
    the menu offered the label whole — a filter that matches nothing, on
    data nobody controls, failing silently. Replacing it keeps the value
    filterable and costs one character of fidelity; the menu reads the same
    token, so the two can never disagree.
    """
    return value.replace("|", " ")


def _entity_facet_spec() -> list[tuple[str, str, str]]:
    """``(fact_type, facet_key, label)`` for each entity facet, in menu order.

    Reads the API's own default facet list so a type added there reaches the
    Library too; a type with no label mapped here is skipped rather than
    rendered under its raw key, which is the honest failure — a menu heading
    reading ``service_offering`` is worse than one fewer heading.
    """
    from app.api.graph import DEFAULT_FACET_TYPES

    out: list[tuple[str, str, str]] = []
    for fact_type in DEFAULT_FACET_TYPES:
        mapped = _ENTITY_FACET_LABELS.get(fact_type)
        if mapped:
            out.append((fact_type, mapped[0], mapped[1]))
    return out


def _has_connected_tools(user) -> bool:
    """Whether this reader has already connected Agnes to a tool of theirs.

    True when the connect page has been reached (``user_journey_state.
    use_anywhere``) OR the caller holds a live personal access token — the
    credential `agnes init` writes, so its existence is the connection.
    "Live" means unrevoked AND unexpired: the repository filters only the
    first, so expiry is asked separately through the resolver's own helper.
    Best-effort: a bookkeeping read must never fail the Library, and a false
    here only means the invitation is shown one more time.
    """
    uid = user.get("id") if isinstance(user, dict) else None
    if not uid:
        return False
    # Imports inside the guard with the calls they serve. Outside it, a wrong
    # name or a PG-only repo on a DuckDB instance raises past the handler and
    # takes the whole Library down — over a banner.
    try:
        from src.repositories import user_journey_repo

        if (user_journey_repo().get(uid) or {}).get("use_anywhere"):
            return True
    except Exception as e:
        logger.warning("/library: could not read journey state: %s", e)
    try:
        from app.auth.pat_resolver import pat_is_expired
        from src.repositories import access_token_repo

        # `include_revoked=False` filters revoked_at only — the repository has
        # no expiry predicate — so an expired token would otherwise read as a
        # connection and withhold the invitation from a user who has nothing
        # usable (Devin Review on #1998). Expiry is asked through the same
        # helper the PAT resolver uses, so "live" means one thing.
        return any(not pat_is_expired(row) for row in access_token_repo().list_for_user(uid, include_revoked=False))
    except Exception as e:
        logger.warning("/library: could not read access tokens: %s", e)
        return False


#: How many files a Library folder row reveals when it is expanded inline.
#: Deliberately a PEEK: the expansion carries no search, filter or pager, so
#: past a dozen rows it is a wall rather than an answer — and the collection
#: page it links on to has all three (#2141 item 2). Round 2 (incident
#: follow-up, 2026-09-03): a folder's peek rows are now fetched on first
#: expand (`GET /library/{slug}/peek`) rather than pre-rendered hidden in the
#: index response — see that route and `_library_child_row`. The FIRST cut
#: of the peek (#2141) rendered it inline for every folder at or under a
#: separate size cap, which fixed the everything-visible-at-once byte blowup
#: but not the cost of listing (and embedding a `data-search` value built
#: from) a folder's files at INDEX render time at all: on a live instance
#: (~392 collections, active SharePoint crawls) that alone was 19.6 MB for a
#: page whose live DOM, after the browser discarded the raw markup's
#: indentation, was 1.09 MB — the index card is now the count/name/
#: description alone (`_catalog_card_upload`, `_library_row_base`'s own
#: `c.search`), never a per-file fetch, however small the folder.
_LIBRARY_FOLDER_PEEK = 10

#: How many collections `library_page` reads in its one flat
#: `file_corpora_repo().list()` call. NOT a render cap — round 4 of the
#: 2026-09-03 incident removed the render cap (`_LIBRARY_SECTION_PAGE_CAP`,
#: `?files_limit=`, the "Show more collections" link) entirely: it applied
#: to the RAW fetch, before the caller's owned-or-granted filter ran, so
#: "Show more" appeared whenever the INSTANCE had more than the cap's worth
#: of collections, never whether the CALLER could see more than that — on a
#: live instance where one admin owned/was granted only 2 of 397
#: collections, the link "led nowhere" no matter how far `?files_limit=` was
#: raised, because raising it only fetched more of the same ~395 invisible
#: rows. Every collection the caller may see now renders, in one list — no
#: other Library section paginates either, and a collection's own render
#: cost is bounded regardless of count now that its peek is fetched lazily
#: (round 2) and its facet menu is capped server-side (round 3). This
#: constant exists only so the ONE flat query has an explicit ceiling
#: instead of `file_corpora_repo().list()`'s own default (200), which would
#: otherwise silently truncate the visible-set computation on a large
#: instance before ownership/grants are even checked.
_LIBRARY_COLLECTIONS_FETCH_CAP = 5000

#: How many values EACH entity facet (client/industry/offering/document
#: type) offers in the Filter menu — round 3 of the 2026-09-03 incident.
#: `facet_top_values_for_collections` picks the top this-many by document
#: count, in SQL; `GET /library/facets/{facet}` (below) is the "search
#: facets" typeahead for reaching a value past this cap without ever
#: inlining the full vocabulary.
_LIBRARY_ENTITY_FACET_LIMIT = 25


def _library_redirect_when_named(request: Request) -> RedirectResponse | None:
    """`/library`'s own query-string bands, once `named_browse_destinations`
    is on: each of these now has its own page (design doc §3.7), so a
    caller who followed one of these query strings (or a bookmark, or a
    detail page's back link, since `_detail_back` and `_RAIL_DETAIL_BACK`
    resolve through the same destination table) is sent to it instead of
    the folded band. ``files``/``data_app`` and ``?stack=in_stack`` are
    deliberately absent — they stay Library sections even when the switch
    is on. 302, not 308, so a later flip of the switch is not cached.
    """
    qp = request.query_params
    section = qp.get("section")
    if section == "data_package":
        return RedirectResponse(url="/data-packages", status_code=302)
    if section == "recipe":
        return RedirectResponse(url="/data-packages#recipes", status_code=302)
    if section == "memory_domain":
        return RedirectResponse(url="/memory", status_code=302)
    if section in ("skill", "plugin", "agent"):
        # Marketplace renders through the same `_render_library`, which reads
        # `?section=` to open and scroll to that band — so carry it across
        # rather than landing the reader on the whole shelf.
        return RedirectResponse(url=f"/marketplace?section={section}", status_code=302)
    if (qp.get("scope") or "") == "available":
        return RedirectResponse(url="/marketplace", status_code=302)
    # The skill/plugin builders hand off to `/library?new=<id>` to reveal the
    # item just saved. Under the switch that page no longer holds skills,
    # plugins or agent templates, so resolve the id to its owning destination
    # (review of #2756) — the builders keep one hand-off in both states.
    new_id = (qp.get("new") or "").strip()
    if new_id:
        try:
            from src.repositories import store_entities_repo

            entity = store_entities_repo().get(new_id)
        except Exception:
            logger.debug("could not resolve /library?new=%s to a store entity", new_id, exc_info=True)
            entity = None
        dest = section_owner((entity or {}).get("type") or "") if entity else None
        if dest is not None:
            from urllib.parse import urlencode

            return RedirectResponse(url=f"{dest.href}?{urlencode({'new': new_id})}", status_code=302)
    return None


@router.get("/library", response_class=HTMLResponse)
async def library_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """`/library` itself — see `_render_library` for the shared renderer
    every named destination (`/marketplace`, `/data-packages`, `/memory`)
    also calls. `destination=None` here is what keeps this route's own
    behavior EXACTLY what it was before named destinations existed when the
    `named_browse_destinations` switch is off — `_render_library` only
    substitutes the narrowed on-state Library destination, or 302s away,
    when that switch is on (see its own docstring)."""

    return await _render_library(request, user, conn, destination=None)


async def _render_library(
    request: Request,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    destination: Destination | None = None,
):
    """Library — everything the caller has: artifacts, skills, and agents.

    This is the renamed and widened former ``/artefacts`` surface. It answers
    "what do I have?" across every kind Agnes governs — the caller's own things
    plus everything shared with them:

      - **Artifacts** — ``file_corpora`` uploads: images, documents, data
        files, and multi-file collections, whether *uploaded* by a person or
        *generated* by an agent (the Source facet).
      - **Skills** — the caller's own store entities of type ``skill``, i.e.
        what the Skill builder (/skills) publishes.
      - **Granted resources** — governed **data packages**, **memory
        domains**, **recipes** and curated **marketplace plugins** granted to
        one of the caller's groups, plus the community-store items they have
        **installed**. These are not the caller's to re-share, so they carry no
        Share action; the grant belongs to an admin.

    Agents are deliberately NOT here — they have their own home at ``/agents``
    (they are still real server-side rows in the v103 ``agents`` registry, and
    ``/api/v1/agents`` reads honour agent grants; the Library just isn't their
    listing surface).

    Scope is grant-aware: items you OWN plus anything shared into a group you
    belong to, tagged ``mine`` / ``shared_with_me`` / ``shared_by_me`` so the
    toolbar can slice by ownership. The grant-backed kinds — data packages,
    memory domains, recipes, marketplace plugins — stay grant-scoped even for
    an admin: an admin's OWN Library still only lists what an admin (possibly
    themselves) has granted a group of theirs, matching ``/admin/access``'s
    grant model.

    Artefacts are the one exception, matching ``can_access_collection``
    (``app/auth/access.py``): an admin sees every live collection here, not
    just the ones they own or were granted, so a live instance where 395 of
    397 collections sat ungranted no longer reads as "1238 files" to the one
    person who could actually reach all of them via URL. A collection an
    admin can only see through admin authority — no ownership, no grant — is
    tagged ``ownership="admin_visible"`` and carries a "Not shared with you"
    note in its meta line, so the admin can tell at a glance what an ordinary
    user in this same Library would NOT see.

    Every row carries its real visibility (Private / Shared / Workspace) and,
    for the grant-backed kinds, a Share action writing through
    ``PUT /api/sharing/{resource_type}/{resource_id}``. Skills are the
    exception: an approved store entity is already readable by every
    authenticated user, so the row reports that state rather than offering a
    group grant nothing would read.

    Rendering is server-side; the toolbar (search, ownership segments, Type +
    Source facets, sort, and the table ⇄ grid switch) is client-side over
    those rows.
    """
    from app.auth_context import CREDENTIAL_SESSION, build_auth_context
    from app.instance_config import get_named_browse_destinations_enabled
    from app.library_model import _SECTION_LABELS, _SECTION_TAB, _TAB_KNOWLEDGE, LibraryQuery, build_library_model
    from app.services.journey import mark_journey
    from app.web.browse_destinations import LIBRARY_NARROW

    # `destination is None` means "this call is a bare /library hit" (every
    # other caller — /marketplace, /data-packages, /memory — passes its own
    # destination in). With the switch on, a bare /library hit either 302s
    # to the destination that now owns the query string it arrived with
    # (`_library_redirect_when_named`), or renders the NARROWED Library —
    # never the unnarrowed one, which is what keeps a Marketplace/Data-
    # packages/Memory row from also showing up here once each has its own
    # page. With the switch off this whole branch is skipped, so `/library`
    # with no destination argument renders exactly as it always has.
    if destination is None and get_named_browse_destinations_enabled():
        _redirect = _library_redirect_when_named(request)
        if _redirect is not None:
            return _redirect
        destination = LIBRARY_NARROW

    auth = build_auth_context(user, request=request, conn=conn)

    # The onboarding step is literally "Explore your Library" — so looking at
    # it completes it. It used to need a click on the checklist row instead,
    # which made the row a box to tick rather than a thing to do: someone who
    # had spent ten minutes in here still had it listed as outstanding.
    # Best-effort and swallowed (see app/services/journey.py) — a bookkeeping
    # write must never fail a page render. Gated on an actual interactive
    # session: `build_library_model` is shared with a read-only CLI listing
    # and an API poll (Task 2), neither of which is "looking at the page".
    if auth.credential == CREDENTIAL_SESSION:
        mark_journey(auth.account_id, explored_stack=True)

    model = build_library_model(
        auth, LibraryQuery(sections=destination.sections if destination is not None else ()), conn
    )

    # Everything below is page-only chrome (facets, age buckets, ownership
    # tallies, query-param presets) derived from the model's rows — the
    # actual row-gathering, grouping into `library_sections` / `library_tabs`
    # and the "is there anything grantable at all" empty-state aggregate all
    # live in `build_library_model` now (see its own docstring and the
    # comment beside `library_grantable_exists` there for the full rationale
    # this used to carry inline here).
    items = model["library_items"]
    if destination is not None and destination.sections:
        # Every facet/count computed BELOW this line reads `items`, so
        # narrowing it here — once — is what keeps a destination page's
        # toolbar (Owner, Tags, ages, formats, entity facets, the stack
        # counts) from offering options that belong to a section this page
        # does not even render. `library_sections`/`library_tabs` are
        # already narrowed the same way, inside `build_library_model`
        # (`LibraryQuery.sections`), so both agree on one scope.
        items = [c for c in items if c.get("type_key") in destination.sections]
    library_sections = model["library_sections"]
    library_tabs = model["library_tabs"]
    library_definitions = model["library_definitions"]
    library_grantable_exists = model["library_grantable_exists"]
    _load_errors = model["load_errors"]

    _entity_facets = _entity_facet_spec()

    # ── Facets ────────────────────────────────────────────────────────────
    # Only values actually present are offered, so the Filter menu never shows
    # an option that matches nothing. Type is NOT a facet any more — items are
    # GROUPED by type into collapsible sections instead, which is both the
    # filter and the navigation.
    def _present(attr_key: str, label_key: str) -> list:
        counts: dict = {}
        labels: dict = {}
        for c in items:
            k = c.get(attr_key)
            if not k:
                continue
            counts[k] = counts.get(k, 0) + 1
            labels[k] = c.get(label_key) or k
        return sorted(((k, labels[k], n) for k, n in counts.items()), key=lambda x: x[1])

    def _present_multi(attr_key: str) -> list:
        """Tally a list-valued key. The count is top-level ROWS, not files:
        it must equal what clicking the option leaves on screen, and the
        engine returns rows."""
        counts: dict = {}
        for c in items:
            for k in c.get(attr_key) or []:
                counts[k] = counts.get(k, 0) + 1
        return sorted(((k, k, n) for k, n in counts.items()), key=lambda x: x[1])

    library_origins = _present("origin", "origin_label")
    library_requirements = _present("requirement", "requirement_label")
    library_owners = _present("owner_key", "owner_label")
    #: Which registered marketplace a curated plugin came from — the filter an
    #: organization with one marketplace per business domain browses by. Rows
    #: built inside Agnes come from no marketplace and carry no value.
    library_marketplaces = _present("marketplace_key", "marketplace_label")
    # The marketplace Agnes bundles is not a domain; it trails the ones an
    # admin registered rather than sorting among them by name.
    _builtin_keys = {c.get("marketplace_key") for c in items if c.get("marketplace_builtin")}
    library_marketplaces.sort(key=lambda o: o[0] in _builtin_keys)

    # Stack is a single "In stack only" TOGGLE, not a category: its two states
    # are complementary, so an Available/In-Stack submenu was a longer way to
    # say "everything" — picking both equals picking neither, and picking
    # "Available" is the unfiltered page minus what the toggle keeps. The count
    # is what the toggle leaves standing, locked admin-required memberships
    # included: a locked membership IS a membership (its tier is filterable on
    # its own Optional/Required category).
    # Read from the model's own `counts.in_stack` rather than re-deriving it
    # here (task-13 final-review M-1): `app/library_model.py`'s
    # `counts["in_stack"]` is already this exact tally (the spec's "Agents
    # use it" number) — a second, page-local computation of the same figure
    # is a second source of truth for one number the toolbar and the API
    # both show.
    # A destination page's own count, not the caller's WHOLE library — the
    # model's `counts.in_stack` documents the opposite contract on purpose
    # (it is the unfiltered "Agents use it" tally `/library` itself renders),
    # which would read as a bug next to a `len(items)` already narrowed above.
    library_in_stack_count = (
        model["counts"]["in_stack"]
        if destination is None
        else sum(1 for c in items if c.get("stack_state") == "in_stack")
    )
    # What the Filter menu's "Not in stack yet" toggle can act on — strictly
    # the rows whose Add control would do something (stack_state 'available');
    # rows with no stack membership at all (files, apps) are neither in nor
    # addable. Zero means the toggle doesn't render: no dead filters.
    library_available_count = sum(1 for c in items if c.get("stack_state") == "available")

    #: Recency, as a facet rather than only a sort. "What arrived this week" is
    #: the question a growing library gets asked most, and `data-added` could
    #: only ever answer it by sorting — which shows you the newest row but not
    #: how many are new. The buckets are CUMULATIVE and stored as a set on the
    #: row (`7d|30d|90d`), so picking "Last 30 days" matches everything inside
    #: 30 days rather than a 23-day slice; the engine's `multi` mode does the
    #: containment test. A row with no date carries nothing and is simply never
    #: matched, which is honest — we do not know when it arrived.
    from datetime import datetime as _dt
    from datetime import timedelta as _td

    _now = _dt.now(UTC)
    _age_labels = [("7d", "Last 7 days", 7), ("30d", "Last 30 days", 30), ("90d", "Last 90 days", 90)]
    _age_counts: dict = {}
    for c in items:
        iso = c.get("added_iso")
        buckets = []
        if iso:
            try:
                when = _dt.fromisoformat(iso)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=UTC)
                age = _now - when
                buckets = [key for key, _lbl, days in _age_labels if age <= _td(days=days)]
            except ValueError:
                buckets = []
        c["age_buckets"] = buckets
        for b in buckets:
            _age_counts[b] = _age_counts.get(b, 0) + 1
    library_ages = [(k, lbl, _age_counts[k]) for k, lbl, _d in _age_labels if _age_counts.get(k)]

    #: How the caller relates to the row, which is a different question from
    #: Owner (a *who*). Retired with the three-way Scope segment; it was the one
    #: part of that control worth keeping, because "things I made" and "things
    #: shared with me" are separate piles in everyone's head.
    _OWNERSHIP_LABELS = {
        "mine": "Created by you",
        "shared_by_me": "Shared by you",
        "shared_with_me": "Shared with you",
    }
    _own_counts: dict = {}
    for c in items:
        k = c.get("ownership")
        if k in _OWNERSHIP_LABELS:
            _own_counts[k] = _own_counts.get(k, 0) + 1
    library_ownerships = [(k, lbl, _own_counts[k]) for k, lbl in _OWNERSHIP_LABELS.items() if _own_counts.get(k)]

    # Tags are multi-valued per row, so they need their own tally.
    tag_counts: dict = {}
    for c in items:
        for tag in c.get("tags") or []:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1
    library_tags = sorted(((k, k, n) for k, n in tag_counts.items()), key=lambda x: x[1].lower())

    #: Entity facets — Client / Industry / Offering / Document type, tallied
    #: off the ROWS rather than fetched as a second list, so an option can
    #: never offer a value no row carries and its count is what clicking it
    #: leaves on screen. Same reason `library_tags` is built this way.
    #:
    #: Not subject to the "<2 values is dead weight" rule below, which is
    #: about facets EVERY row carries: a lone client still splits the page
    #: into "about them" and "everything else", because a skill or a data
    #: package carries no client at all.
    library_entity_cats = [
        (facet_key, label, _present_multi(f"entity_{facet_key}")) for _node_type, facet_key, label in _entity_facets
    ]
    library_entity_cats = [(k, lbl, opts) for k, lbl, opts in library_entity_cats if opts]

    # A single-valued facet is dead weight (every row matches), so drop it.
    if len(library_requirements) < 2:
        library_requirements = []
    if len(library_owners) < 2:
        library_owners = []
    # One marketplace cannot be filtered BY: it would read as a choice with a
    # single answer, and "everything not from a marketplace" is the Community
    # tab's job, not this facet's.
    if len(library_marketplaces) < 2:
        library_marketplaces = []
    # Same rule for the Stack toggle: it renders only when flipping it would
    # actually change the page — something is in the Stack, and something isn't.
    # Unnarrowed Library: offer the toggle only when it would change the list.
    # A destination page: offer it whenever there is anything in the stack —
    # a control that comes and goes between pages reads as a bug, not a
    # kindness, to a reader who is learning where things are.
    library_stack_toggle = (
        (0 < library_in_stack_count < len(items)) if destination is None else library_in_stack_count > 0
    )

    _tab_counts = {t["key"]: t["count"] for t in library_tabs}

    # Which tab opens. `?tab=` is the explicit form; a detail page's back link
    # arrives as `?section=<type_key>` instead (router._detail_back) and must
    # land on the tab that HOLDS that section, or the reader follows "back" to
    # a page where their row is filtered out. Validated against our own keys,
    # so what reaches the page's JS is never caller text.
    _requested_tab = request.query_params.get("tab")
    _requested_section = request.query_params.get("section")
    #: The entry filter, validated against the two legal values so what
    #: reaches the page's JS is one of ours and never caller text. Read here
    #: rather than only in the context call below, because the tab choice
    #: needs it too (see :func:`_library_entry_tab`).
    _library_scope = request.query_params.get("scope") or ""
    if _library_scope not in ("mine", "available"):
        _library_scope = ""
    #: Addable rows per tab — what the Marketplace entry's "not added yet"
    #: filter can actually act on, which is NOT the same as the tab's
    #: inventory: a tab can hold fifty rows and none of them addable.
    _avail_by_tab: dict[str, int] = dict.fromkeys(_tab_counts, 0)
    for _row in items:
        if _row.get("stack_state") == "available":
            _t = _SECTION_TAB.get(_row.get("type_key") or "")
            if _t in _avail_by_tab:
                _avail_by_tab[_t] += 1
    library_active_tab = _library_entry_tab(
        requested_tab=_requested_tab,
        requested_section=_requested_section,
        scope=_library_scope,
        section_tab=_SECTION_TAB,
        available_by_tab=_avail_by_tab,
        default=_TAB_KNOWLEDGE,
    )
    # A destination's sections all share ONE Knowledge/Capabilities bucket
    # (`Destination.library_tab`) — overridden here rather than fed through
    # `_library_entry_tab` above, which knows nothing about destinations and
    # would otherwise leave a Marketplace page's sections (all Capabilities)
    # SSR-hidden behind a "knowledge" default. The destination itself renders
    # no Knowledge/Capabilities strip (see library.html), so nothing reads
    # this as a tab choice — only as which bucket its sections must match to
    # avoid the pre-JS hide.
    if destination is not None:
        library_active_tab = destination.library_tab

    #: The Marketplace's own Verified/Community strip — real URLs
    #: (`?tab=verified|community`), not the shared segmented-control engine,
    #: same "every tab stays a URL" rule `app/web/admin_nav.py` documents.
    #: `None` for every other destination (and for `/library` itself), which
    #: is what keeps the template from rendering a strip at all.
    destination_tabs: list[dict] = []
    if destination is not None and destination.tabs:
        _all_dest_rows = [c for sec in library_sections for c in sec["rows"]]
        _verified_rows = [c for c in _all_dest_rows if (c.get("trust_level") or "") in ("org", "verified")]
        _community_rows = [c for c in _all_dest_rows if c not in _verified_rows]
        _trust_tab = request.query_params.get("tab") or destination.tabs[0]
        if _trust_tab not in destination.tabs:
            _trust_tab = destination.tabs[0]
        _by_trust_tab = {"verified": _verified_rows, "community": _community_rows}
        # An arrival (`?new=<id>`, the builders' hand-off) opens the tab that
        # holds the new row — an author's fresh skill is Community, and the
        # reveal below cannot flash a row the other tab keeps hidden.
        _new_id = request.query_params.get("new") or ""
        if _new_id and not request.query_params.get("tab"):
            for _tab_key, _rows in _by_trust_tab.items():
                if any(c.get("id") == _new_id for c in _rows):
                    _trust_tab = _tab_key
                    break
        # Same for a band hand-off (`?section=skill`, e.g. the old Library
        # band's redirect): that band showed BOTH halves, so land on a tab
        # that actually has rows of it — Verified first, Community when only
        # Community does — rather than on an empty Verified band.
        _sec = request.query_params.get("section") or ""
        if _sec and not _new_id and not request.query_params.get("tab"):
            for _tab_key, _rows in _by_trust_tab.items():
                if any(c.get("type_key") == _sec for c in _rows):
                    _trust_tab = _tab_key
                    break
        destination_tabs = [
            {
                "key": key,
                "label": destination.tab_labels.get(key, key),
                "href": f"{destination.href}?tab={key}",
                "count": len(_by_trust_tab.get(key, [])),
                "active": key == _trust_tab,
            }
            for key in destination.tabs
        ]
        # EVERY row renders, tagged with its trust tab; the page's filter
        # engine hides the other tab's rows client-side (`data-tab`, the same
        # `#lib-tabs` segment path the Knowledge/Capabilities split uses).
        # Server-side narrowing to the open tab was what made a search blind
        # to the other half: a query with no hit on Verified said "nothing"
        # while three Community rows matched, and nothing on the page could
        # count rows it had never been sent. With both halves in the
        # document, the existing "N more in <other tab>" notice and the
        # badge counts speak for the Marketplace too. Rows of the other tab
        # arrive `hidden` so first paint already shows the open tab alone.
        _verified_ids = {id(c) for c in _verified_rows}
        for c in _all_dest_rows:
            c["tab"] = "verified" if id(c) in _verified_ids else "community"
            c["prehidden"] = c["tab"] != _trust_tab
        library_sections = [
            {**sec, "count": len([c for c in sec["rows"] if c["tab"] == _trust_tab])}
            for sec in library_sections
            if sec["rows"]
        ]

    destination_ctx: dict | None = None
    if destination is not None:
        destination_ctx = {
            "key": destination.key,
            "label": destination.label,
            "h1": destination.h1,
            "lede": destination.lede,
            "eyebrow": "",
            "sections": destination.sections,
            "tabs": destination_tabs,
            "empty": (
                {
                    "title": destination.empty_title,
                    "body": destination.empty_body,
                    "body_admin": destination.empty_body_admin,
                    "actions": destination.empty_actions,
                }
                if destination.empty_title
                else None
            ),
            "add_menu": destination.add_menu,
            "add_label": destination.add_label,
            "show_definitions": destination.show_definitions,
            "default_view": destination.default_view,
        }

    from app.instance_config import feature_enabled

    ctx = _build_context(
        request,
        user=user,
        library_items=items,
        library_sections=library_sections,
        library_tabs=library_tabs,
        library_active_tab=library_active_tab,
        # The count the page's own `refreshItemCount` will compute on its first
        # apply(): the ACTIVE tab's total, not the whole inventory. Rendered
        # server-side so the line does not change its number a beat after
        # first paint — the tabs are a partition, and "17 items" swapping to
        # "10 items" reads as something the reader did (#2141 item 1).
        #
        # A destination has no Knowledge/Capabilities split to read off
        # `_tab_counts` (its sections all share one bucket, and its OWN trust
        # tabs — Marketplace's Verified/Community — already narrowed
        # `library_sections` above), so its count is what actually renders.
        library_active_count=(
            _tab_counts.get(library_active_tab, 0)
            if destination is None
            else sum(sec["count"] for sec in library_sections)
        ),
        destination=destination_ctx,
        library_definitions=library_definitions,
        library_origins=library_origins,
        library_requirements=library_requirements,
        library_in_stack_count=library_in_stack_count,
        library_available_count=library_available_count,
        library_stack_toggle=library_stack_toggle,
        library_owners=library_owners,
        library_marketplaces=library_marketplaces,
        library_tags=library_tags,
        library_entity_cats=library_entity_cats,
        #: The kind. Left out for a long time because "the list is already
        #: GROUPED by type into these very sections" — true of one flat list of
        #: eight kinds, but a tab now holds several and grouping is not
        #: filtering: it tells you where a kind is, not how to see only it.
        #: File formats, from the rows that have one. Rendered on every file row
        #: already and filterable by nothing until now.
        library_formats=_present_multi("format_keys"),
        library_ownerships=library_ownerships,
        library_load_errors=_load_errors,
        # Which empty state is the honest one — see where this is computed.
        # Read only by the `{% else %}` branch, and only after
        # `library_load_errors`: a failed read outranks both claims.
        library_grantable_exists=library_grantable_exists,
        library_ages=library_ages,
        # Highlight target after "Save to Library" (see the builders).
        library_new_id=request.query_params.get("new") or "",
        # Folder to expand on arrival — `/library?open=<collection_id>`. Back
        # from a file's own page returns here, and the row the reader clicked
        # only exists inside an expanded folder, so without this "back" landed
        # on a list that did not contain the thing they came from (#2141 item
        # 3). Passed to the page as a JS string and only ever compared against
        # ids already in the DOM, exactly like `library_new_id` above.
        library_open_folder=request.query_params.get("open") or "",
        # Band to open on arrival — a detail page's back link returns here as
        # /library?section=<type_key> (router._detail_back) and the bands are
        # folded by default, so without this the caller lands on a closed
        # list. Validated against the real section keys so the value reaching
        # the page's JS is always one of ours.
        library_open_section=(
            request.query_params.get("section") if request.query_params.get("section") in _SECTION_LABELS else ""
        ),
        # Arrive with "In stack only" already pressed — /library?stack=in_stack.
        # The chat empty state's Stack status line ("Using N knowledge sources
        # and M capabilities from your stack") points here instead of at
        # the de-railed /stack page (#1088); this list spans every kind that
        # page did, and the toggle narrows it to what the line counts. The value
        # is compared against the facet's one legal value, so what reaches the
        # page's JS is a boolean, never caller text.
        library_stack_only=request.query_params.get("stack") == "in_stack",
        # Scope preset — `/library?scope=mine|available`. This is where the
        # retired Catalog and Marketplace browse pages land: they were the
        # "what could I add" and "what have I got" halves of one list. The
        # page's JS maps `mine` onto the In stack segment and `available`
        # onto the Filter menu's "Not in stack yet" toggle (the acquisition
        # question was demoted off the bar when the segment went two-state).
        # Validated against the two legal values, so what reaches the page's
        # JS is one of ours and never caller text; anything else falls back
        # to `all`, which is what the Library opens on.
        library_scope=_library_scope,
        #: What the named entry the reader came through is CALLED, so the page
        #: can confirm the arrival. Resolved here from `_SECTION_LABELS` — the
        #: same map the bands themselves are labelled from — rather than a
        #: second copy in the template, so the eyebrow and the band it points
        #: at can never disagree about a section's name. Empty for an
        #: unrecognised value, so caller text never reaches the page.
        library_section_label=_SECTION_LABELS.get(_requested_section or "", ""),
        # Default OFF (upgrade parity): an unverified Store item is marked by
        # the absence of a marker unless the instance opts into the positive
        # trust vocabulary. Must stay in step with the FEATURE_FLAGS registry
        # default — `feature_enabled` takes the CALLSITE default, so the
        # registry entry is display metadata only (guarded by
        # tests/test_feature_flags.py).
        show_unverified_trust=feature_enabled(
            "library",
            "show_unverified_trust",
            env_var="AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST",
            default=_LIBRARY_TRUST_DEFAULT,
        ),
        # Has this reader already taken Agnes to their tools? The foot banner
        # asked everyone forever, including the people who had finished
        # (#1956 item 2). Two signals, because either one alone misses a real
        # case: `use_anywhere` is set by ARRIVING at the connect page, which
        # is the product's own model of that step but never fires for someone
        # who set the CLI up without visiting it; a live PAT is what `agnes
        # init` actually authenticates with, so holding one IS being
        # connected, however they got there.
        library_connected=_has_connected_tools(user),
    )
    return templates.TemplateResponse(request, "library.html", ctx)


#: Result cap for the facet typeahead below — the caller-supplied `limit` is
#: clamped into this range so a copy-pasted URL can never turn the route
#: back into an unbounded dump.
_LIBRARY_FACET_SEARCH_MAX = 200


@router.get("/library/facets/{facet}")
def library_facet_search(
    facet: str,
    q: str = "",
    limit: int = 50,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """ "Search facets" typeahead for one entity facet (client / industry /
    offering / document type) — the way to reach a value past the index's
    own top-`_LIBRARY_ENTITY_FACET_LIMIT` menu (round 3 of the 2026-09-03
    incident) without ever inlining the full vocabulary. Bounded, ranked by
    document count exactly like the menu itself, through the SAME
    `facet_top_values_for_collections` query.

    RBAC: the same boundary `/library` itself uses — every value returned is
    scoped to collections `accessible_collection_ids` says this caller can
    see (`None` for an admin, meaning no filter), never the whole graph.
    An unknown `facet` name is a 404: the four legal keys come from
    `_entity_facet_spec()`, the same source the index's own menu columns do,
    so this route can never offer a category the page does not have.

    Plain ``def``, not ``async def`` — purely blocking `graph_pg` /
    `accessible_collection_ids` DB work, zero ``await``s (Tier-1
    convention, `tests/test_event_loop_offload_guard.py`).
    """
    facts_repo_ = _facts_repo_if_available()
    if facts_repo_ is None:
        return {"values": []}
    _spec = {k: t for t, k, _lbl in _entity_facet_spec()}
    fact_type = _spec.get(facet)
    if fact_type is None:
        raise HTTPException(status_code=404, detail="unknown_facet")

    from app.auth.access import accessible_collection_ids

    readable = accessible_collection_ids(user, conn)
    corpus_ids = list(readable) if readable is not None else None
    limit_norm = max(1, min(limit, _LIBRARY_FACET_SEARCH_MAX))
    try:
        top = facts_repo_.facet_top_values_for_collections(
            corpus_ids, types=[fact_type], limit_per_type=limit_norm, q=q
        )
    except Exception as e:
        logger.warning("/library/facets/%s: search failed: %s", facet, e)
        return {"values": []}
    return {
        "values": [
            {"value": v["label"], "label": v["label"], "count": v["document_count"]} for v in top.get(fact_type, [])
        ]
    }


@router.get("/artefacts", include_in_schema=False)
async def artefacts_redirect():
    """``/artefacts`` was renamed to ``/library``.

    Kept as a temporary (307, not 308) redirect so existing links, bookmarks
    and the onboarding tour keep working without pinning the old path in
    browser caches.
    """
    return RedirectResponse(url="/library", status_code=307)


# Entry points: "My agents" in the user dropdown
# (`app/web/templates/_app_rail.html`) plus a Cmd/Ctrl-K palette entry — a
# per-user resource list, so deliberately not primary nav and not the admin
# mega-menu (instance-level agent authoring is Studio's /admin/studio/agent).
# Both links are guarded by `tests/test_web_nav_agents.py`; don't drop them.
# Kept as a comment rather than a docstring: FastAPI copies docstrings into the
# OpenAPI description, and internal nav notes don't belong in the public schema.
@router.get("/agents", response_class=HTMLResponse)
async def agents_page(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Agents — build a focused assistant out of the caller's own stack.

    Two panes: a conversation that fills the configuration in
    (``POST /api/agents/{id}/builder/turn``) and the configuration itself,
    hand-editable throughout. Agents persist server-side in the ``agents``
    registry behind ``/api/agents``.

    The builder's ingredient lists are REAL and RBAC-scoped:
    ``knowledge_sources_for`` resolves the caller's own data packages, memory
    domains and artifact collections — the same list the builder assistant is
    given as its candidate set, so it can never offer access the picker does
    not — and capabilities hydrate client-side from
    ``/api/marketplace/items?tab=my`` (the caller's subscribed plugins)."""
    if not get_agent_profiles_enabled():
        return RedirectResponse("/", status_code=302)

    from app.auth.access import can_access
    from app.resource_types import ResourceType
    from app.services.agent_ingredients import knowledge_sources_for

    knowledge_sources = knowledge_sources_for(user)
    # The same predicate `require_agent_runtime_principal` answers 403
    # `chat_access_denied` with (`app/api/agent_runtime.py`) — `can_access`,
    # not the rail's stricter `has_explicit_grant` — so the page warns exactly
    # the people the runtime would refuse, and no one else.
    # "Enabled" is not "running": startup can leave `chat_config.enabled` true
    # while `chat_manager` is None after a provider/secret/runtime failure, and
    # every chat call then answers 503 `chat_disabled` (`app/api/chat.py::
    # _get_manager`). But the manager is only expected HERE when this process
    # holds the gateway role: in a role-split deployment the API replicas serve
    # this page while the reverse proxy sends `/api/chat/*` to the gateway
    # (deploy/caddy/Caddyfile.mtier), so an absent local manager there means
    # "chat lives elsewhere", not "chat is down". Same split `app/main.py`
    # applies when it decides whether to start the manager at all.
    from app.api.chat import chat_is_available

    chat_enabled = chat_is_available(request.app)
    can_chat_here = chat_enabled and can_access(user["id"], ResourceType.CHAT.value, "chat")

    # The builder's Triggers section warns when the public fire route is off:
    # no API reports the flag (the management routes work either way), and
    # without the warning an owner would hand a sender a URL that 404s.
    from app.instance_config import get_agent_inbound_triggers_enabled
    from app.services.agent_activity import attention_by_agent

    ctx = _build_context(
        request,
        user=user,
        knowledge_sources=knowledge_sources,
        chat_enabled=chat_enabled,
        can_chat_here=can_chat_here,
        active_tab="agents",
        inbound_triggers_enabled=get_agent_inbound_triggers_enabled(),
        # Which cards to mark "N schedules need you" — the rail badge's number,
        # split by agent (decision D2 of the scheduled-agents UX plan: the
        # badge lands here, so this page has to show where the problem is).
        agent_attention_by_agent=attention_by_agent(user["id"]) if get_agent_profiles_enabled() else {},
        daily_spend_limit=_daily_spend_limit(request, user.get("email") or ""),
        wallet_spending=_wallet_spending(user["id"]),
    )
    return templates.TemplateResponse(request, "agents.html", ctx)


def _wallet_spending(user_id: str) -> dict[str, Any] | None:
    from app.switches import switch_value

    if not switch_value("wallet"):
        return None
    from src.repositories import RequiresPostgresBackend, wallet_repo
    from src.wallet.limits import day_bounds, month_bounds
    from src.wallet.units import atomic_to_usd

    try:
        repo = wallet_repo()
        allowance = repo.get_allowance(user_id)
        now = datetime.now(UTC)
        day_start, day_end = day_bounds(now)
        month_start, month_end = month_bounds(now)
        today = repo.usage_for(funding_user_id=user_id, since=day_start, until=day_end)
        month = repo.usage_for(funding_user_id=user_id, since=month_start, until=month_end)
    except RequiresPostgresBackend:
        return {"allowance": None, "available": False}
    except Exception:
        logger.warning("agents page: wallet allowance read failed for %s", user_id, exc_info=True)
        return {"allowance": None, "available": True}
    if allowance is None:
        return {"allowance": None, "available": True}
    return {
        "available": True,
        "allowance": {
            "daily_usd": atomic_to_usd(allowance["daily_atomic"]),
            "monthly_usd": atomic_to_usd(allowance["monthly_atomic"]),
            "frozen": bool(allowance["frozen"]),
            "spent_today_usd": atomic_to_usd(today.settled + today.outstanding),
            "spent_month_usd": atomic_to_usd(month.settled + month.outstanding),
        },
    }


def _daily_spend_limit(request: Request, email: str) -> dict[str, Any] | None:
    """The per-person daily spend cap and the viewer's spend against it, for
    the builder's Boundaries section.

    That cap (`chat.daily_anthropic_spend_usd`) is what stops a person
    building an agent — the builder's preview and conversation are chat turns
    keyed on them — yet no page named it, so a refusal read as coming from a
    limit the page said was "No cap". The value is the RUNNING config the
    send gate enforces (read once at boot, like the gate's), not the overlay
    an admin may have saved since. `None` when this process has no readable
    chat config; a cap of `0` is off and is not metered, exactly as the gate
    skips it; a failed read keeps the cap and drops the figure, because a
    courtesy readout must not take the page down. The figure is a page-load
    snapshot: the page redraws it as reached when the gate refuses a turn
    (`agnes:daily-limit-reached`, js/components/builder_preview.js).
    """
    raw_cap = getattr(getattr(request.app.state, "chat_config", None), "daily_anthropic_spend_usd", None)
    try:
        cap = float(raw_cap)
    except (TypeError, ValueError):
        return None
    if cap <= 0:
        return {"daily_cap_usd": 0.0, "spent_today_usd": None, "limit_reached": False, "as_of": None}
    spent: float | None = None
    # Taken BEFORE the read: the counter is keyed on the UTC date at read
    # time, so a read that straddles midnight must be dated to the earlier
    # day — the page then drops it as stale — never to the new day, which
    # would pass yesterday's balance off as today's for the rest of the day.
    as_of = datetime.now(UTC)
    repo = getattr(request.app.state, "chat_repo", None)
    if repo is not None and email:
        from app.chat import manager as chat_manager

        try:
            spent = chat_manager.daily_spend_usd(repo, email)
        except Exception:
            logger.warning("agents page: daily spend read failed for %s", email, exc_info=True)
    if spent is None:
        return {"daily_cap_usd": cap, "spent_today_usd": None, "limit_reached": None, "as_of": None}
    return {
        "daily_cap_usd": cap,
        # Cents are for display only. Whether the limit is reached is decided
        # on the unrounded figure with the gate's own comparison: $7.496 of a
        # $7.50 cap reads "$7.50" and is still admitted.
        "spent_today_usd": round(spent, 2),
        "limit_reached": spent >= cap,
        # The day the figure belongs to — the counter clears at midnight UTC,
        # so a tab left open past it must stop showing yesterday's spend.
        "as_of": as_of.isoformat(timespec="seconds"),
    }


def _connection_statuses_or_none(user: dict) -> list[dict] | None:
    """The owner's per-user connections for the schedules view's lapsed-
    connection warning — or None when that read fails, so a broken
    connections read costs the warning and never the page."""
    try:
        from app.services.per_user_connections import connection_statuses

        return connection_statuses(user)
    except Exception:
        logger.exception("/agents/schedules: reading per-user connections failed")
        return None


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/agents/schedules",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/agents/schedules", response_class=HTMLResponse)
async def agents_activity_page(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Schedules — what the caller has scheduled, and how it has been going.

    The second tab on /agents. The builder answers "what should this agent
    be"; this answers "what has been happening", which is a different question
    asked at a different time, and — unlike the builder — one that spans every
    agent at once. Someone arriving in the morning asks "did anything break
    overnight", not "how is agent number four".

    SERVER-RENDERED from `app.services.agent_activity.owner_schedules`, the
    same assembly `GET /api/v1/agent-schedules` serves, so the first paint is
    already the answer rather than a spinner over a fetch. Run history for one
    schedule loads on demand when a row is opened (`agent_schedules.js`), which
    is the only part that is worth a round trip.

    A React build exists for this page (`web/src/routes/agents/schedules.tsx`)
    but its `web/spa-routes.json` entry stays `spa: false`, so this Jinja
    handler is still what answers `/agents/schedules` in production; the
    `/_legacy` mirror above is the pre-flip parity target every other route in
    the manifest already carries (`test_spa_role_parity.py` forces every
    manifest entry to `spa: True` and diffs it against this same handler).
    Redirect is an explicit 302, matching the SPA shell's own guard
    (`GUARDS["agent_profiles"]`, `app/web/spa.py`) rather than
    `RedirectResponse`'s 307 default, so the two twins' status codes agree.
    """
    if not get_agent_profiles_enabled():
        return RedirectResponse("/", status_code=302)

    from app.services.agent_activity import owner_agents, owner_schedules

    owner_agent_rows: list[dict] = []
    try:
        activity = owner_schedules(user["id"], connections=_connection_statuses_or_none(user))
        rows, runs_available, failed = activity.rows, activity.runs_available, False
        lapsed_connections = activity.lapsed_connections
        attention_total = activity.attention_total
        # Which agent a schedule can go on: the empty state's door, and the
        # toolbar's "New schedule" once there are rows. One small read.
        owner_agent_rows = owner_agents(user["id"])
    except Exception:
        # The page still renders — as the `failed` state, never as an empty
        # one. Collapsing a failed read into "you have nothing scheduled" is
        # the exact confusion `macros/_state.html` exists to prevent.
        logger.exception("/agents/schedules: assembling the schedule list failed")
        rows, runs_available, failed = [], False, True
        attention_total = 0
        lapsed_connections = []

    ctx = _build_context(
        request,
        user=user,
        schedules=rows,
        runs_available=runs_available,
        # The page's own count of what it lists — the same predicate the rail
        # badge reads, taken from the same assembly as the rows, so the
        # sentence and the table cannot disagree.
        attention_total=attention_total,
        # Connections that used to work and no longer do — a warning BEFORE
        # the next run fails on them, with Reconnect one click away.
        lapsed_connections=lapsed_connections,
        owner_agents=owner_agent_rows,
        load_failed=failed,
        active_tab="schedules",
    )
    return templates.TemplateResponse(request, "agents_schedules.html", ctx)


@router.get("/skills", response_class=HTMLResponse)
async def skills_page(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Builder — one authoring surface for skills, plugins and agent templates.

    Formerly the single-type Skill Builder. Two in-page steps: a TYPE PICKER,
    then a type-adapted BUILDER that keeps one shell (identity, access,
    numbered sections, live preview, advisory check) and swaps only the
    content section and its validation.

    Markdown types (skill, agent) publish to
    ``POST /api/store/entities/from-markdown``; plugins are real ZIP bundles
    and publish to the multipart ``POST /api/store/entities``. Both honour the
    builder's private/everyone ``access`` choice, and both run the same quota,
    guardrail and review pipeline. Category options come from the shared store
    taxonomy.

    The route keeps its ``/skills`` path: it is the target of the Marketplace
    "submit" CTA, the ``?from=skills`` detail back-link and the tour anchors.
    ``?type=skill|plugin|agent`` deep-links past the picker."""
    from app.instance_config import get_guardrails_enabled, get_guardrails_llm_provider_ready
    from src.store_categories import STORE_CATEGORIES
    from src.store_naming import sanitize_username

    # The name an author types is not the name their item answers to — the
    # store appends `-by-<owner>`. /store/new has always shown that; the
    # builder replaced that page without carrying it over, so the preview
    # promised a handle the save then changed.
    try:
        owner_username = sanitize_username(user.get("email") or "")
    except ValueError:
        owner_username = ""
    _guardrails_enabled = get_guardrails_enabled()
    ctx = _build_context(
        request,
        user=user,
        store_categories=list(STORE_CATEGORIES),
        owner_username=owner_username,
        # The floors Check and Save actually enforce, so the form can state
        # them instead of letting the author discover them in a refusal.
        guardrail=_guardrail_thresholds(),
        guardrails_enabled=_guardrails_enabled,
        guardrails_llm_ready=_guardrails_enabled and get_guardrails_llm_provider_ready(),
        # Whether the BUILDER's assistant can answer at all — a different
        # question from the guardrail reviewer's provider above. Resolved
        # here so the page opens in the right state: it used to find out by
        # dispatching a turn, which meant greeting the author, taking their
        # message, and only then withdrawing the offer and discarding what
        # they wrote. Worse on the edit path, which fires no opening turn, so
        # the notice waited until they had typed.
        builder_llm_ready=_builder_llm_ready(),
    )
    return templates.TemplateResponse(request, "skills.html", ctx)


#: The Model facet's value for a row no document declares. A real option, not
#: an absence: "which of these did nobody write a model for" is a question a
#: reader genuinely asks, and it is how the flat registries stay legible next
#: to the documents.
_DIRECT_KEY = "direct"
#: Imported, not restated: the chat citation panel says the same thing about
#: the same rows, and two spellings of it would be two products.
_DIRECT_LABEL = DIRECT_LABEL


def _flat_facet(key: str, label: str, rows: list[dict], attr: str, labels: dict | None = None) -> tuple:
    """One filter category for a flat registry, tallied off the ROWS.

    Counting the rows rather than fetching a second list is what makes an
    option's number the number of rows clicking it leaves on screen — the same
    reason the Library builds its facets this way.

    A row whose value is empty is in NO option: it is not a hidden "other"
    bucket, it simply carries nothing on this axis (a metric declared by no
    document has no Model, and one projected from a document has no Domain of
    its own — its category IS the model's name).

    Returns ``()`` for a facet with fewer than two values, because every row
    then matches it and the control cannot change what is on screen. That rule
    is why the glossary's provenance nav no longer renders on an instance where
    no document declares a term: it was offering "All 12 / Defined directly 12".
    """
    counts: dict[str, int] = {}
    for r in rows:
        v = str(r.get(attr) or "")
        if v:
            counts[v] = counts.get(v, 0) + 1
    if len(counts) < 2:
        return ()
    opts = sorted(
        ((v, (labels or {}).get(v, v), n) for v, n in counts.items()),
        key=lambda o: str(o[1]).lower(),
    )
    return (key, label, opts)


def _definition_is_rich(html: str) -> bool:
    """Whether a definition's rendered markdown carries markup its plain-text
    preview cannot show — a link, emphasis, a list, code.

    Tested by looking for residual markup, NOT by diffing the rendered text
    against the plain projection: a link's visible text is identical either way
    ("See the policy…"), so a diff would call the one case most worth expanding
    — a definition imported verbatim from an external catalog, often rich HTML
    — plain. Paragraph wrappers and line breaks do not count; they are how the
    renderer returns a single sentence.
    """
    import re as _re

    body = _re.sub(r"</?(?:p|br)\s*/?>", "", html or "", flags=_re.IGNORECASE)
    return "<" in body


def _document_metric_hrefs(readable_rows: list[dict]) -> dict[str, str]:
    """``{metric_definitions id: object-page URL}`` for every metric of every
    semantic model the caller can read (#1707).

    The two views of one metric — the flat registry (the model list's "All
    metrics" tab) and the document object at
    ``/semantic-layer/{slug}/metric:{name}`` — had
    no link between them. The join is the projector's own id formula
    (``app/web/semantic_layer_view.py::projected_metric_ids`` →
    ``src/semantic/projection.py::projected_metric_id``): a row whose id is a
    key here came out of a document object and gets the link, a hand-authored
    or ``yaml_import`` row has no object and gets none.

    ``readable_rows`` is the caller's own ``_readable_semantic_model_rows``
    sweep — taken as an argument rather than re-swept here, because the pages
    that want these links also want the browse-link gate off the same list.

    Built from the NEWEST readable row per slug — the row
    ``_readable_model_by_slug`` resolves the link to — so a link this map
    offers cannot land on a different row than the one it was computed from
    (the same same-slug hazard the model list dedupes for, Devin #1398).

    Best-effort by contract, like ``_has_readable_semantic_model``: every
    caller renders LINKS off this, so a document that will not parse must
    degrade to "no links" rather than 500 the page.
    """
    from urllib.parse import quote

    try:
        from app.web.semantic_layer_view import object_id, projected_metric_ids

        newest_by_slug = newest_rows_by_slug(readable_rows)

        hrefs: dict[str, str] = {}
        for slug, row in newest_by_slug.items():
            for metric_id, metric_name in projected_metric_ids(row).items():
                # The NAME is percent-encoded, the `<type>:` prefix is not —
                # the route splits `object_id` on its first literal colon, so
                # encoding the composed segment whole would 404.
                hrefs[metric_id] = f"/semantic-layer/{quote(slug)}/{object_id('metric', quote(metric_name))}"
        return hrefs
    except Exception as e:  # noqa: BLE001 - the links are best-effort
        logger.warning("/semantic-layer: metric → document link resolution failed: %s", e)
        return {}


def _registry_href_for_metric(row: dict, metric_name: str, user: dict, conn) -> str | None:
    """The flat-registry URL that lands on this document metric's projected
    row — the model list's "All metrics" tab — or ``None`` when the metric
    has no row this caller would see there (#1707).

    The return leg of ``_document_metric_hrefs``, resolved the same way: the
    id the projector would have written for this ``(row, metric)`` either
    exists in ``metric_definitions`` or it does not. Skipped metrics (no
    usable expression, unresolvable binding) legitimately have no row, and a
    link into a filter that matches nothing is worse than no link.

    The row must also survive the metric RBAC filter that page applies
    (``_first_inaccessible_table``, #953) — a caller whose Data Package stack
    hides the projected metric's tables would land on an empty filter.
    Nothing is leaked either way: they are already reading the metric's own
    object page.

    Best-effort for the same reason as the forward map: a repository failure
    must cost the link, not the page.
    """
    from urllib.parse import quote

    try:
        from app.api.metrics import _first_inaccessible_table
        from app.web.semantic_layer_view import projected_metric_ids
        from src.rbac import get_accessible_tables

        expected = sorted(mid for mid, name in projected_metric_ids(row).items() if name == metric_name)
        rows = [r for r in (metric_repo().get(mid) for mid in expected) if r]
        if not rows:
            return None
        accessible_ids = get_accessible_tables(user, conn)
        allowed = None if accessible_ids is None else set(accessible_ids)
        visible = [r for r in rows if _first_inaccessible_table(r, allowed) is None]
        if not visible:
            return None
        # The filter term is the REGISTRY row's own `name`, not the document's
        # — identical today (the projector writes one from the other), but the
        # row can be renamed through `POST /api/admin/metrics` under the same
        # id, and this link has to match what the All-metrics tab indexes.
        # `expected` is sorted so a document declaring the same metric name in
        # two models resolves to the same row on every render.
        #
        # The CANONICAL target since the fold (#1707 N5): the flat registry is
        # the model list's "All metrics" tab, and the term rides `q` in the
        # query string rather than a `#metrics` fragment — a fragment never
        # reaches the server, so it could never have chosen the tab. The old
        # `/catalog/semantics?q=…#metrics` shape still lands, through the 308
        # on that route; this emitter names where the page now IS.
        return f"/semantic-layer?tab=all_metrics&q={quote(str(visible[0].get('name') or metric_name))}"
    except Exception as e:  # noqa: BLE001 - the link is best-effort
        logger.warning("/semantic-layer: registry back-link resolution failed: %s", e)
        return None


@router.get("/catalog/semantics", response_class=HTMLResponse)
async def catalog_semantics(request: Request, user: dict = Depends(get_current_user)):
    """Retired page — a 308 onto the model list's "All metrics" tab (#1707 N5).

    Agnes shipped two pages over one semantic layer: this flat
    ``metric_definitions`` / ``glossary_terms`` projection, and
    ``/semantic-layer``'s stored documents. The split was never a distinction
    a reader could make BEFORE arriving — "metrics" lived here, "the model
    those metrics came from" lived there, and each page's way to the other
    was one line of prose. The projection is now two tabs of the model list
    (``?tab=all_metrics`` / ``?tab=all_glossary``), rendered from the same two
    tables this page read.

    A 308 rather than a deletion, and a 308 rather than a 302: the method and
    body must not be rewritten, and every bookmark, chat citation, skill
    reference and #1850 back link keeps landing. The redirect PRESERVES the
    query string, which is what makes the old deep links survive — they carry
    the filter term as ``?q=<name>`` and the tab as a ``#metrics`` fragment,
    and a fragment never reaches the server. So the tab is supplied here (the
    metrics one, which is where every `q`-carrying link meant to go) and the
    caller's own ``tab`` wins when they named one. The stale fragment rides
    along untouched — the browser re-appends it — and the destination page
    reads it only to correct ``#glossary`` onto the glossary tab.

    Still behind ``get_current_user``: the destination is authenticated, and
    an anonymous 308 into it would only move the login bounce one hop later.
    """
    params: list[tuple[str, str]] = [("tab", request.query_params.get("tab") or "all_metrics")]
    params += [(k, v) for k, v in request.query_params.multi_items() if k != "tab"]
    return RedirectResponse(url="/semantic-layer?" + urlencode(params), status_code=308)


# ---------------------------------------------------------------------------
# Semantic layer browse UI (wave 4.2 of the 2026-08-14 UI/agent-parity
# design) — read-only rendering of the stored Ossie document itself, three
# levels: model list, model detail (one tab per object type), object detail.
# Deliberately separate from /catalog/semantics (the flat metric_definitions
# projection) and /admin/semantic-layer (the sync-ops view) — neither is
# touched by this feature. RBAC tier matches the rest of the read surface in
# app/api/semantic_models.py: any authenticated user, filtered through
# `_can_read_model` (a Data Package grant or a direct `semantic_model` grant
# — never admin-only). These three pages still render the stored document
# read-only, with no INLINE editor anywhere on them — but the model detail
# page does now offer a real write affordance: the F3 "detach & override"
# escape hatch (commit 52d52e772), a `Detach to edit` button available to an
# admin on Postgres (see semantic_layer_detail.html). It detaches the model
# from its source's provenance and hands it to the manual editor rather than
# editing in place, which is why the list and object-detail pages below
# still carry none of it.
# ---------------------------------------------------------------------------

_SEMANTIC_LAYER_TABS = ("datasets", "metrics", "constraints", "relationships", "glossary")


def _semantic_layer_tab_label(tab: str) -> str:
    return {
        "datasets": "Datasets",
        "metrics": "Metrics",
        "constraints": "Constraints",
        "relationships": "Relationships",
        "glossary": "Glossary",
    }[tab]


def _readable_model_for_link(slug: str, model_id: str, user: dict, conn) -> dict | None:
    """Resolve the row a detail link MEANT, preferring an explicit ``model_id``.

    ``_readable_model_by_slug`` below is the BROWSE resolver: a slug is unique
    only per ``(source, source_ref)``, so it picks the newest row the caller
    can read and two same-slug rows collapse onto one URL. That is right for a
    card in a list of rows the caller was just shown — but wrong for a link
    that names ONE row. The Health tab's orphaned/invalid findings carry
    ``model_id`` precisely because the slug does not identify them, so a link
    built from the slug alone can open the other row.

    When a caller passes that id, resolve THAT row: still behind
    ``_can_read_model``, and only when its slug matches the path, so the id
    can never reach a row the URL does not name. A mismatched, deleted or
    unreadable id is a 404 rather than a fall back to the slug — silently
    serving a different model is the defect this exists to close.

    The deeper object drill-down (``/semantic-layer/{slug}/{type}:{name}``)
    is still slug-resolved; pinning it too is the unique-per-row URL this
    resolver's own fallback still waits on.
    """
    from app.api.semantic_models import _can_read_model

    wanted = (model_id or "").strip()
    if not wanted:
        return _readable_model_by_slug(slug, user, conn)
    row = semantic_model_repo().get(wanted)
    if row is None or str(row.get("slug") or "") != slug:
        return None
    return row if _can_read_model(user, row, conn) else None


def _readable_model_by_slug(slug: str, user: dict, conn) -> dict | None:
    """Resolve a slug to the newest ``semantic_models`` row the CALLER CAN READ.

    Slugs are unique only per ``(source, source_ref)`` (``upsert`` prunes only
    within that scope), so two models can share one — a hand-authored
    ``manual`` and an imported ``ossie_git``, say. The repo's ``get_by_slug``
    returns the newest row OVERALL, which for this browse UI means a card the
    caller can read could resolve to a *different* row: a 404 when they lack a
    grant on the newest, or the wrong document when they can read both. Picking
    the newest row THIS caller can read keeps the click on a model they were
    actually shown (Devin #1398); RBAC stays applied to the row finally served.
    The residual — a caller who can read two same-slug rows still reaches only
    the newer from either card — needs a unique-per-row URL and is left with
    the pre-existing export endpoint that shares the slug-only resolution.
    """
    from app.api.semantic_models import _can_read_model

    candidates = [
        r for r in semantic_model_repo().list_all() if r.get("slug") == slug and _can_read_model(user, r, conn)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    return candidates[0]


#: The model-list level's tabs (#1707 N5). ``models`` is the card view this
#: page has always been; ``all_metrics`` and ``all_glossary`` are the flat
#: ``metric_definitions`` / ``glossary_terms`` projections folded in from the
#: retired ``/catalog/semantics``.
#:
#: "All", not "Metrics"/"Glossary": ONE model's tabs already carry those two
#: names a level down (``_SEMANTIC_LAYER_TABS``), and these are a different
#: collection — every row in the instance, including the many written by hand,
#: by ``yaml_import`` or by a connector with no Ossie document behind them.
#: Those rows appear on no model card, which is why folding the page in could
#: not be deleting it.
_SEMANTIC_LAYER_LIST_TABS = ("models", "all_metrics", "all_glossary")

#: The tab KEYS stay `models` / `all_metrics` / `all_glossary` — they are in
#: bookmarks, in the 308 from the retired /catalog/semantics, and in skill
#: references. Only the labels changed.
#:
#: "All" went because it did no work beside a count badge that already says how
#: many, and read as a filter state on tabs that have none. "Models" became
#: "Semantic models" for the opposite reason — it was too little, not too much:
#: on a page called Definitions, a bare "Models" names no particular kind of
#: thing, while "semantic model" is the actual name of the document type this
#: tab lists and the one piece of the old vocabulary worth keeping.
_SEMANTIC_LAYER_LIST_TAB_LABELS = {
    "models": "Semantic models",
    "all_metrics": "All metrics",
    "all_glossary": "All glossary",
}


#: The bound every glossary count reads under — the `/semantic-layer` tab
#: strip, the list it heads, and `/library`'s Definitions card. 500 is
#: `GET /api/glossary`'s own max `limit` and the repo has no unbounded mode
#: (it bounds a full-table scan), comfortably above the tens-to-low-hundreds
#: scale this feature targets — so an exact count in practice rather than a
#: true cap. Named because those numbers are shown to the same caller one
#: click apart: two literals that agree today are two literals that can
#: disagree later. "In practice" is not "always", which is what
#: :func:`_glossary_count_label` is for: a registry at or past the limit
#: renders ``500+`` rather than stating this cap as an exact total.
_GLOSSARY_COUNT_LIMIT = 500


def _glossary_terms_count() -> int:
    return len(glossary_repo().list(limit=_GLOSSARY_COUNT_LIMIT))


def _glossary_count_label(count: int) -> str:
    """The count as the page should SAY it — ``500+`` once it saturates.

    The number itself stays an int for every caller that does arithmetic or a
    truthiness check on it; only the rendered label changes."""
    return f"{_GLOSSARY_COUNT_LIMIT}+" if count >= _GLOSSARY_COUNT_LIMIT else str(count)


def _can_author_semantic_model(user: dict, conn: duckdb.DuckDBPyConnection) -> bool:
    """Whether authoring a semantic model can actually SUCCEED for this caller.

    One flag behind three affordances — the **+ New model** card, the empty
    state's authoring CTA, and the builder page itself — so they can never
    disagree about who is invited. The list's own empty state already holds
    this rule for its import CTA ("the CTA must be a path that can actually
    succeed"); this extends it to the authoring door.

    The asymmetry it encodes is `POST /api/semantic-models/apply`'s: the admin
    branch is a plain admin write and always available, while the non-admin
    branch queues an `authoring_suggestions` row and therefore answers
    `403 studio_disabled` while the Studio surface is off — which it is by
    default. So a non-admin on a default instance is not offered a door that
    would 403 on Save.

    The Studio dependency is worth calling out as a seam rather than a design:
    a moderation queue is not conceptually part of the retired Studio surface,
    and if that gate is ever moved off the Studio flag this function is the one
    place that has to change.
    """
    if is_user_admin(user["id"], conn):
        return True
    return get_studio_enabled()


@router.get("/semantic-layer", response_class=HTMLResponse)
async def semantic_layer_list(
    request: Request,
    tab: str = Query("models"),
    source_ref: str | None = Query(None),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Level 1 — the semantic layer's front door, in three tabs.

    **Models** (default) — every semantic model the caller can read, with its
    object counts, SQL dialect(s) and validation status. A ``status='invalid'``
    row still lists (an invalid import must be visible, not silent) and renders
    its stored ``validation_errors`` instead of object counts, since an invalid
    document's ``document_json`` may be stale or absent.

    **All metrics** / **All glossary** — the flat ``metric_definitions`` and
    ``glossary_terms`` projections, folded in from ``/catalog/semantics``
    (#1707 N5, which is now a 308 onto this page). They are the SAME two
    tables that page read, filtered by the SAME row predicate, and they hold
    rows no model card can show.

    ``q`` is the deep link's filter term, carried in the query string because
    the fragment the old links used (``#metrics``) never reaches the server.
    It is applied client-side over the rendered rows, exactly as it was on the
    flat page — the scale is tens-to-low-hundreds and there is no search
    endpoint to add.

    ONE ``_can_read_model`` sweep serves all three tabs (the #1850 memo): the
    model cards, the per-metric "Open in the model" links and the browse gate
    are three answers off one list. The check resolves a model's Data Packages
    per row, so a second sweep doubles the page's cost for an answer it has.
    """
    from app.web.semantic_layer_view import is_imported, model_dialects, model_of, object_counts, source_label

    active_tab = tab if tab in _SEMANTIC_LAYER_LIST_TABS else "models"

    # One card per slug — the newest readable row, matching what the
    # drill-down (`_readable_model_by_slug`) resolves to. Two models can share
    # a slug (unique only per source/source_ref); listing both would render a
    # second card that silently opens the first, since every card links to the
    # same `/semantic-layer/{slug}` (Devin #1398). Deduping loses no
    # reachability — the older row is unreachable from this UI either way — and
    # removes the misleading card. Full disambiguation (both reachable) needs a
    # unique-per-row URL, the follow-up noted on `_readable_model_by_slug`.
    readable_rows = readable_semantic_model_rows(user, conn, surface="/semantic-layer")
    #: Unfiltered — every registry below (the flat metric/glossary tabs, and
    #: the Model facet's labels) needs the FULL declaring-model index
    #: regardless of `source_ref`, since a metric or term declared by a model
    #: from a different source still has to attribute and link correctly even
    #: while the Models tab itself is narrowed (Devin #2534: filtering this
    #: set fed a half-populated index to `DeclaringModels`, so a metric from
    #: the OTHER source silently lost its model link and read as "Defined
    #: directly").
    newest_by_slug = newest_rows_by_slug(readable_rows)

    # `source_ref` (#2534) narrows the Models tab to one CONFIGURED semantic
    # source — the admin's `/admin/semantic-sources` "N models" link, which
    # otherwise lands on every source's models with no way to tell them apart.
    # Applied strictly on top of the RBAC-filtered rows above: it can only
    # narrow what the caller could already read, never widen it. An unknown
    # or empty-provenance value simply matches nothing, rendering the page's
    # existing empty state rather than erroring.
    #
    # Filtered BEFORE the slug dedupe, not after (Devin #2534): a slug is
    # unique only per (source, source_ref), so two different sources can own
    # a same-slug model. Deduping first and filtering second would let a
    # NEWER row from another source win the slug and then get discarded by
    # the filter, silently hiding the requested source's own (older) row even
    # though its own count on `/admin/semantic-sources` says it owns one.
    source_ref_filter = (source_ref or "").strip() or None
    #: Looked up once, reused below for both the fallback match and the
    #: banner's display name — a source whose id happens to equal the
    #: filter value, which is the common (non-legacy) case.
    src_row = None
    if source_ref_filter:
        try:
            src_row = semantic_source_repo().get(source_ref_filter)
        except Exception:
            src_row = None

    if source_ref_filter:
        # Ownership is the FULL `(source, source_ref)` pair
        # (`counts_by_provenance`) — `source_ref` alone is not a safe filter
        # key once `source_ref_filter` names a CONFIGURED source, because a
        # different provenance label can legitimately reuse the same ref (a
        # migrated legacy source's own resolved ref, in particular, is
        # whatever `config.provenance.source_ref` claims — a Keboola
        # connection id, say — which nothing stops a different adapter from
        # also using). When `source_ref_filter` resolves to a configured
        # source, match its FULL resolved pair; only fall back to a bare
        # `source_ref` match when it does not name one at all — the
        # `TestSourceRefFilter` cases that filter directly by a model's own
        # stored `source_ref`, with no `semantic_sources` row behind it
        # (Devin review, #2534: a ref-only match here also mishandled a
        # legacy source's own resolved `None` source_ref, which no request
        # can name directly as a query value — the pair match folds that
        # case in too, since `resolve_provenance` returns it verbatim).
        pair = None
        if src_row:
            try:
                from src.semantic.transports import resolve_provenance

                pair = resolve_provenance(src_row)
            except (ValueError, KeyError):
                pair = None
        if pair is not None:
            label, ref = pair
            filtered_rows = [
                row for row in readable_rows if row.get("source") == label and row.get("source_ref") == ref
            ]
        else:
            filtered_rows = [row for row in readable_rows if row.get("source_ref") == source_ref_filter]
        models_by_slug = newest_rows_by_slug(filtered_rows)
    else:
        models_by_slug = newest_by_slug

    #: The banner's display name — the source's own name when `source_ref`
    #: still names a configured source, the raw value otherwise (the legacy
    #: `config.provenance` override case, where `source_ref` is not a source
    #: id at all).
    source_ref_name = source_ref_filter
    if source_ref_filter and src_row and src_row.get("name"):
        source_ref_name = str(src_row["name"])

    models = []
    for row in models_by_slug.values():
        model = model_of(row)
        models.append(
            {
                "id": row.get("id"),
                "slug": row["slug"],
                "name": row.get("name") or model.get("name") or row["slug"],
                "description": row.get("description") or model.get("description"),
                "dialects": model_dialects(model),
                "source": row.get("source"),
                "source_label": source_label(row.get("source")),
                # Through the shared helper, not a raw `!= 'manual'` in the
                # template: `is_imported` treats a falsy source as NATIVE
                # (`(source or "manual") != "manual"`), and the detail and object
                # pages already route the decision through it. A raw comparison
                # called an empty source imported and then labelled it
                # "Imported from Native", contradicting the detail page for the
                # same row.
                "is_imported": is_imported(row.get("source")),
                "status": row.get("status"),
                "validation_errors": row.get("validation_errors") or [],
                "counts": object_counts(model),
            }
        )

    # Both flat counts are resolved on EVERY tab, because they are the tab
    # strip's own labels: a tab that only knows its size once you are standing
    # on it cannot tell you whether it is worth opening. Two bounded reads, the
    # same pair the Library's own semantic section pays for.
    #
    # ``_first_inaccessible_table`` (#953) is the SAME predicate the retired
    # ``/catalog/semantics`` applied and the same one ``GET /api/metrics``
    # applies — reused, never re-derived: a metric bound to a table outside
    # the caller's Data Package stack is dropped before anything is grouped
    # or counted, so a category left with zero visible metrics never renders
    # a header either. The glossary is deliberately NOT gated this way
    # (business vocabulary, not data), so its count is instance-wide.
    from app.api.metrics import _first_inaccessible_table
    from src.rbac import get_accessible_tables

    accessible_ids = get_accessible_tables(user, conn)
    allowed = None if accessible_ids is None else set(accessible_ids)
    visible_metrics = [m for m in metric_repo().list() if _first_inaccessible_table(m, allowed) is None]
    #: Read ONCE. `_glossary_terms_count()` fetched these rows and threw them
    #: away to return a length; the cross-tab index below needs the rows, and
    #: the glossary tab needs them again. One read, three uses.
    glossary_all = glossary_repo().list(limit=_GLOSSARY_COUNT_LIMIT)
    glossary_count = len(glossary_all)

    #: Which document declares what — read ONCE, for both registries and for
    #: the Model facet's labels. It used to be two passes over the same
    #: documents, one inside each tab's block, which quietly disagreed: the
    #: glossary pass titled a model from its DOCUMENT while the metrics pass
    #: titled it from the stored row, so the same model could be labelled two
    #: ways depending on which tab you were looking at. Now one walk, shared
    #: with the chat's citation panel (#2258), which asks the same question
    #: about one row.
    declaring = DeclaringModels(newest_by_slug.values())
    model_titles = {slug: declaring.title(slug) for slug in declaring.slugs()}

    #: The glossary, SERVER-rendered like the metrics beside it. It used to be
    #: fetched on tab-open and drawn by a JS card builder — which is why the two
    #: halves of one registry looked like different products (cards vs rows) and
    #: why the glossary sidebar could only ever hold a search box: the server did
    #: not know the terms at render time, so it had nothing to build a nav from.
    #: One shape, one filter, one place that knows what a source badge looks
    #: like (#1956 item 1).
    glossary_terms: list[dict] = []
    #: Every registry, every time — the tabs are BUCKETS of one filtered set
    #: now, not three separate pages, so one search has to be able to see all
    #: of it. The metrics tab already rendered its whole (unbounded) list, so
    #: the marginal cost is the glossary (capped at 500) and the model cards
    #: beside it, not three times anything.
    if True:
        from app.markdown_render import render_plain, render_safe

        # NOTE: `model_title` is the #1955 branch's resolver (display_name →
        # document-declared title → identifier) and does not exist here yet.
        # Same fallback chain this page already uses for its model cards, so
        # the two agree until that branch lands.

        #: Which model DECLARES each term. The glossary projector does not stamp
        #: `model_uuid`, so the document is the only place that knows — the same
        #: join the metrics side gets for free from `category`, which the
        #: projector sets to the model name.

        for t in glossary_all:
            term = str(t.get("term") or "")
            slugs = declaring.slugs_for_term(term)
            slug = slugs[0] if slugs else None
            glossary_terms.append(
                {
                    **t,
                    "letter": (term[:1] or "?").upper(),
                    "definition_html": render_safe(t.get("definition")),
                    "definition_text": render_plain(t.get("definition")),
                    "facet_model": slug or _DIRECT_KEY,
                    "facet_source": str(t.get("source") or "manual"),
                    #: Names the first model alphabetically and SAYS when there
                    #: are more, rather than presenting one of several as the
                    #: only answer. The facet value stays single (the toolbar
                    #: facet is single-valued here) but is now deterministic.
                    "defined_in_label": (
                        _DIRECT_LABEL
                        if not slug
                        else model_titles.get(slug, slug)
                        if len(slugs) == 1
                        else f"{model_titles.get(slug, slug)} +{len(slugs) - 1} more"
                    ),
                    #: Whether the rendered definition shows anything its
                    #: plain-text preview cannot — a link, emphasis, a list.
                    #: This is the ONLY thing that puts the definition inside
                    #: the expansion panel too, because the row above it
                    #: already carries the same sentence, wrapped and
                    #: unclipped. Repeating it there was the duplication a
                    #: reader has no reason to click twice for.
                    "definition_rich": _definition_is_rich(render_safe(t.get("definition"))),
                }
            )
        glossary_terms.sort(key=lambda t: (t.get("term") or "").lower())

        #: Resolve every cross-reference against BOTH registries before drawing
        #: it. A `see_also` value names another definition, and a definition is
        #: as often a metric as a term — "Credit note → Net revenue" points at a
        #: metric, which lives on the other tab. Three outcomes, and the third
        #: is why this is resolved at all:
        #:   term   → filters this list, no page load
        #:   metric → the metrics tab, carrying the name as `?q=`
        #:   neither→ rendered as plain text, NOT a link. A reference to
        #:            something that no longer exists must not look clickable;
        #:            a dead link is worse than an unlinked word.
        _term_names = {(t.get("term") or "").casefold() for t in glossary_terms}
        _metric_names = {n.casefold() for m in visible_metrics for n in (m.get("display_name"), m.get("name")) if n}
        for t in glossary_terms:
            refs = []
            for ref in t.get("see_also") or []:
                label = str(ref).strip()
                if not label:
                    continue
                key = label.casefold()
                kind = "term" if key in _term_names else ("metric" if key in _metric_names else "")
                refs.append({"label": label, "kind": kind})
            t["see_also_refs"] = refs
            #: A row opens only when opening adds something: cross-references
            #: to follow, or markup the preview flattened away. LENGTH is
            #: deliberately not a third reason — it was, and it meant a
            #: definition two words too long for the row's clamp opened a panel
            #: repeating that same sentence. The clamp was the bug; a term's
            #: definition wraps on the row now. (A metric row keeps its
            #: one-line preview: its panel holds SQL, grain and tables, so
            #: there is always something behind it.)
            t["has_more"] = bool(refs) or bool(t.get("definition_rich"))

    # The per-row rendering (markdown, SQL variants, document links) is paid
    # for only by the tab that shows the rows.
    metric_rows: list[dict] = []
    if True:  # see the note on the glossary block above
        from app.api.metrics import stores_html
        from app.markdown_render import render_plain, render_safe

        def _variants(raw) -> dict:
            """``sql_variants`` as a mapping the template can iterate.

            The repository serializes this column on write but does not
            deserialize on read, so it arrives as a JSON *string* — on which
            ``.items()`` silently yields nothing in Jinja, which is how the
            variants stayed invisible. Parsed here rather than in the repo:
            changing the read shape there would ripple through both backends
            and their contract tests. Anything that is not an object is
            dropped, since the template renders one labelled block per key.
            """
            if isinstance(raw, str):
                try:
                    raw = _json.loads(raw)
                except ValueError:
                    return {}
            return raw if isinstance(raw, dict) else {}

        # Two projections of the description: sanitized HTML for the expanded
        # detail, plain text for the one-line row preview and the client-side
        # filter index. Metric descriptions carry the business definition; the
        # detail must show it, not just the SQL.
        #
        # This column holds two dialects, and ``stores_html`` decides per row
        # which renderer applies (keyed on the writer recorded in ``source``,
        # never on what the text looks like — see its docstring). Rendered as
        # pure markdown, an HTML-dialect description escaped into entities and
        # then unescaped back into visible `<p><strong>` characters in both
        # projections.
        #
        # `model_href` is the per-row door into the document browser: set only
        # for a row projected from a document object this caller can read,
        # absent for a hand-authored or yaml_import metric that has no such
        # object.
        document_hrefs = _document_metric_hrefs(readable_rows)
        rendered = [
            {
                **m,
                "description_html": render_safe(m.get("description"), html_source=stores_html(m)),
                "description_text": render_plain(m.get("description"), html_source=stores_html(m)),
                #: Whether the panel's copy carries markup the row's plain
                #: preview cannot show. `trimRedundantDescriptions` hides a
                #: panel that only repeats the row, and it compares TEXT — so
                #: without this a description whose markdown is a link would
                #: match ("See the policy…" either way) and the link would be
                #: hidden with it. `_definition_is_rich`'s own docstring names
                #: that trap; the glossary side has carried the flag since, and
                #: this is the metric half it was missing.
                "description_rich": _definition_is_rich(render_safe(m.get("description"), html_source=stores_html(m))),
                "sql_variants": _variants(m.get("sql_variants")),
                "model_href": document_hrefs.get(m.get("id")),
            }
            for m in visible_metrics
        ]
        #: Which model DECLARES each metric, keyed on the id the PROJECTOR

        #: The two axes `category` was carrying at once. A metric projected from
        #: a document has `category` set to the MODEL's name; a hand-authored one
        #: has it set to a business domain. One control offering
        #: "commercial · delivery · finance · people · sales" therefore mixed
        #: two kinds of thing under one unlabelled heading, and a reader could
        #: not tell which was which. Split, each says one thing:
        #:   Model  — which document declares it (or nothing)
        #:   Domain — what its author filed it under, for the rows no document
        #:            declares; a projected row has no domain of its own.
        for m in rendered:
            slug = declaring.slug_for_metric(str(m.get("id") or ""))
            m["facet_model"] = slug or _DIRECT_KEY
            #: Stated on the ROW, not only filterable. The glossary rows beside
            #: these have carried it since they were built; a metric row that
            #: hid it meant you could narrow by Model and still not see the
            #: answer without opening something. It also separates the pairs
            #: that share a display name — the same concept defined once in a
            #: document and once by hand is a real state, and the row was giving
            #: a reader nothing to tell them apart with.
            m["defined_in_label"] = model_titles.get(slug, "") if slug else _DIRECT_LABEL
            m["facet_domain"] = "" if slug else str(m.get("category") or "")
            m["facet_source"] = str(m.get("source") or "manual")

        #: One flat, alphabetical list. It used to be grouped by `category`
        #: into `.sl-cat-group` wrappers with no heading of their own — the
        #: grouping was invisible, existing only so the sidebar could show and
        #: hide whole blocks. With the sidebar replaced by facets there is
        #: nothing left for a group to be, and a reader scanning for a name
        #: gets one A-Z list instead of five.
        metric_rows = sorted(rendered, key=lambda m: str(m.get("display_name") or m.get("name") or "").lower())

    #: ONE set of facets over every row on the page, because the tabs are
    #: buckets of one filtered set rather than three pages. A facet a whole
    #: bucket has no value for simply never matches those rows — a model card
    #: has no Domain, a metric projected from a document has no Domain of its
    #: own — which is the engine's existing behaviour for an empty attribute,
    #: not a special case.
    #: A model contributes its OWN values here, not a placeholder row. Every
    #: model used to be tallied as `_DIRECT_KEY` with an empty source, while
    #: the card markup declared neither attribute — so the menu and the rows
    #: disagreed in both directions at once: "Defined directly" counted every
    #: model into a slice none of them could match, and selecting ANY model
    #: emptied the Semantic models tab, including the option naming that very
    #: model. A model IS its model on this axis, and its `source` is real,
    #: which is why models were absent from the Source facet entirely. Keep in
    #: step with the card's own `data-*` in semantic_layer_list.html.
    _all_rows = (
        [dict(m, facet_kind="metric") for m in metric_rows]
        + [dict(t, facet_kind="term") for t in glossary_terms]
        + [
            {
                "facet_model": str(m.get("slug") or ""),
                "facet_domain": "",
                "facet_source": str(m.get("source") or "manual"),
                "facet_kind": "model",
            }
            for m in models
        ]
    )
    page_facets = [
        f
        for f in (
            _flat_facet(
                "model",
                "Model",
                _all_rows,
                "facet_model",
                {**model_titles, _DIRECT_KEY: _DIRECT_LABEL},
            ),
            _flat_facet("domain", "Domain", _all_rows, "facet_domain"),
            _flat_facet("source", "Source", _all_rows, "facet_source"),
        )
        if f
    ]

    # NOTE (#1956 item 1): main's first pass at this bucketed the glossary by
    # `source` and said so — "true per-model glossary attribution is tracked as
    # a #1956 follow-up, not invented here". That follow-up is what the Model
    # facet above now does: the term's owning model is read from the DOCUMENT
    # (`model_glossary`), which is the one place that knows, rather than from a
    # column the projector never stamps. So the source bucketing is gone with
    # the sidebar it fed — `source` survives as its own facet, beside Model,
    # where it is one axis rather than a stand-in for another.

    tab_counts = {
        "models": len(models),
        "all_metrics": len(visible_metrics),
        "all_glossary": glossary_count,
    }
    #: Buckets, not pages. The label and the count are separate now because the
    #: count MOVES: everything in the toolbar narrows the whole page, and each
    #: tab's badge reports what it would hold under the current search and
    #: filters (`refreshTabCounts` in the template). `active` seeds the engine's
    #: opening segment, so `?tab=` deep links and the 308 from the retired
    #: /catalog/semantics still land where they name.
    tabs = [
        {
            "key": key,
            "label": _SEMANTIC_LAYER_LIST_TAB_LABELS[key],
            "count": tab_counts[key],
            "active": key == active_tab,
        }
        for key in _SEMANTIC_LAYER_LIST_TABS
    ]

    ctx = _build_context(
        request,
        user=user,
        models=models,
        active_tab=active_tab,
        tabs=tabs,
        metric_rows=metric_rows,
        page_facets=page_facets,
        glossary_terms=glossary_terms,
        metric_count=len(visible_metrics),
        glossary_count=glossary_count,
        glossary_count_label=_glossary_count_label(glossary_count),
        can_author_model=_can_author_semantic_model(user, conn),
        source_ref_filter=source_ref_filter,
        source_ref_name=source_ref_name,
    )
    return templates.TemplateResponse(request, "semantic_layer_list.html", ctx)


#: Registered BEFORE ``/semantic-layer/{slug}`` so the static ``new`` segment
#: is not swallowed by the model-detail route — the same ordering
#: ``/admin/studio/suggestions`` needs above, and
#: ``tests/test_web_semantic_model_builder.py`` is what notices a reorder.
@router.get("/semantic-layer/new", response_class=HTMLResponse)
async def semantic_model_builder_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Author one Ossie document — the Definitions page's **+ New model** card.

    Not admin-only, because ``POST /api/semantic-models/apply`` is not: an
    admin's document is published, anyone else's is queued for moderation.
    What *is* conditional is whether authoring can succeed at all — see
    :func:`_can_author_semantic_model` — and a caller for whom it cannot gets
    this page explaining why rather than a 404 (the feature exists) or a
    redirect home (which loses the reason). Same posture as ``/admin/ontology``
    with the ``facts`` flag off.
    """
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        can_author_model=_can_author_semantic_model(user, conn),
        is_admin=is_user_admin(user["id"], conn),
    )
    return templates.TemplateResponse(request, "semantic_model_builder.html", ctx)


@router.get("/semantic-layer/{slug}", response_class=HTMLResponse)
async def semantic_layer_detail(
    slug: str,
    request: Request,
    tab: str = Query("datasets"),
    q: str = Query(""),
    model_id: str = Query(""),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Level 2 — one model, one tab per object type (datasets default).

    ``q`` is the cross-link prefilter carried from another tab (a metric
    row links to its constraints with ``?tab=constraints&q=<metric name>``,
    a dataset row links to its metrics with ``?tab=metrics&q=<dataset
    name>``) — a plain case-insensitive substring match scoped to whichever
    tab is active, not a new search endpoint.
    """
    from app.web.semantic_layer_view import (
        agnes_extension_payload,
        is_imported,
        model_constraints,
        model_glossary,
        model_of,
        object_counts,
        source_label,
        warehouse_only_metric_count,
    )
    from src.repositories import use_pg

    row = _readable_model_for_link(slug, model_id, user, conn)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Semantic model '{slug}' not found")

    active_tab = tab if tab in _SEMANTIC_LAYER_TABS else "datasets"
    model = model_of(row)

    datasets = [d for d in model.get("datasets") or [] if isinstance(d, dict)]
    metrics = [m for m in model.get("metrics") or [] if isinstance(m, dict)]
    constraints = model_constraints(model)
    relationships = [r for r in model.get("relationships") or [] if isinstance(r, dict)]
    glossary = model_glossary(model)

    needle = q.strip().lower()
    if needle:
        if active_tab == "datasets":
            datasets = [d for d in datasets if needle in str(d.get("name") or "").lower()]
        elif active_tab == "metrics":
            # A metric's Agnes payload binds it to a dataset by that dataset's
            # source id, not its friendly name (the Keboola metastore adapter
            # stores the raw tableId there — connectors/keboola/semantic_ossie.py).
            # The per-dataset cross-link and the search box both pass the
            # friendly `name`, so resolve name → source: a needle that names a
            # dataset also matches every metric bound to that dataset's source.
            # Read the binding through the view's `agnes_extension_payload`,
            # which casefolds the vendor tag like the query validator, the
            # projector and the rest of this browse module — so any casing of
            # the `agnes`/`AGNES` tag resolves (Devin #1398).
            def _metric_dataset(m: dict) -> str:
                return str(agnes_extension_payload(m).get("dataset") or "").lower()

            _needle_dataset_sources = {
                str(d.get("source") or "").lower()
                for d in datasets
                if needle in str(d.get("name") or "").lower() or needle in str(d.get("source") or "").lower()
            }
            _needle_dataset_sources.discard("")
            metrics = [
                m
                for m in metrics
                if needle in str(m.get("name") or "").lower()
                or needle in _metric_dataset(m)
                or _metric_dataset(m) in _needle_dataset_sources
            ]
        elif active_tab == "constraints":
            # Match the constraint's own name (the first, linked column) as well
            # as the metrics it applies to. `metrics` rides the opaque Agnes
            # custom_extensions payload the Ossie schema does not validate, so a
            # non-string element must be coerced, not `" ".join`ed into a 500.
            constraints = [
                c
                for c in constraints
                if needle in str(c.get("name") or "").lower()
                or needle in " ".join(str(m) for m in (c.get("metrics") or [])).lower()
            ]
        elif active_tab == "relationships":
            relationships = [
                r
                for r in relationships
                if needle in str(r.get("name") or "").lower()
                or needle in str(r.get("from") or "").lower()
                or needle in str(r.get("to") or "").lower()
            ]
        elif active_tab == "glossary":
            glossary = [g for g in glossary if needle in str(g.get("term") or "").lower()]

    # A relationship's from/to name a dataset, but the Ossie schema validates
    # only that they are strings — and `model_of` may aggregate models whose
    # relationships reference a dataset declared in a sibling. So resolve each
    # side against the document's dataset names (case-insensitively, matching
    # find_object) and let the template link only the resolvable ones; an
    # undeclared side renders as plain text instead of a link that 404s, the
    # same guard the object-detail page already applies (Devin #1398).
    _dataset_names_cf = {
        str(d.get("name") or "").casefold() for d in (model.get("datasets") or []) if isinstance(d, dict)
    }
    relationships = [
        {
            **r,
            "from_linkable": str(r.get("from") or "").casefold() in _dataset_names_cf,
            "to_linkable": str(r.get("to") or "").casefold() in _dataset_names_cf,
        }
        for r in relationships
    ]

    #: The validated session id behind `chat_return`, for the in-page links
    #: below — `_chat_return` builds the href, this is the id it accepted.
    _return = _chat_return(request)
    _return_id = _return["href"].split("session=", 1)[1] if _return else ""
    tabs = [
        {
            "key": t,
            "label": _semantic_layer_tab_label(t),
            # Two independent pins ride every in-page tab link, either or
            # both present:
            # - model_id: carries the row pin so the first tab click doesn't
            #   fall back to slug-only resolution and land on the other
            #   same-slug row.
            # - from_chat: the conversation a citation came from (#2258),
            #   built from the SERVER-validated value, never the raw query
            #   parameter — `_chat_return` already rejected anything that is
            #   not a session id, and re-reading the parameter here would
            #   hand that rejection back. Without it, clicking a tab on a
            #   model opened from a citation drops the way back.
            "href": f"/semantic-layer/{slug}?tab={t}"
            + (f"&model_id={quote(model_id)}" if model_id else "")
            + (f"&from_chat={quote(_return_id)}" if _return_id else ""),
            "active": t == active_tab,
        }
        for t in _SEMANTIC_LAYER_TABS
    ]

    ctx = _build_context(
        request,
        user=user,
        slug=slug,
        model_name=row.get("name") or model.get("name") or slug,
        model_description=row.get("description") or model.get("description"),
        source=row.get("source"),
        source_label=source_label(row.get("source")),
        is_imported=is_imported(row.get("source")),
        # F3: detach/re-attach toolbar. `.get()` — these columns don't exist
        # on a DuckDB-backed instance (A3 ratchet), so every row reads back
        # as "synced" there, which is the correct fail-quiet UI state (the
        # detach/reattach endpoints themselves 501 on that backend).
        sync_mode=row.get("sync_mode") or "synced",
        detached_at=row.get("detached_at"),
        source_missing_since=row.get("source_missing_since"),
        # NULL source_content_hash means no sync has run since detach yet —
        # "unknown", not "changed" (a bare `!=` would misreport that).
        source_changed_since_detach=row.get("source_content_hash") is not None
        and row.get("source_content_hash") != row.get("detach_base_hash"),
        status=row.get("status"),
        validation_errors=row.get("validation_errors") or [],
        pg_backend=use_pg(),
        active_tab=active_tab,
        tabs=tabs,
        q=q,
        datasets=datasets,
        metrics=metrics,
        constraints=constraints,
        relationships=relationships,
        glossary=glossary,
        counts=object_counts(model),
        warehouse_only_metric_count=warehouse_only_metric_count(model),
        # The ACTUAL resolved row's id (never the raw `model_id` query
        # param — an empty pin resolves through `_readable_model_by_slug`
        # instead, and this must still name that row). Detach/reattach POST
        # a `model_ref` that `_resolve_model` (app/api/semantic_models.py)
        # accepts as either an id or a slug; a slug-only request on a
        # duplicate-slug model can mutate the newest same-slug row instead
        # of the one on screen (Devin Review on #2467). Passing the id here
        # closes that for the toolbar.
        resolved_model_id=row.get("id"),
        # The RAW query param, for every other in-page link (object rows,
        # cross-links, the filter form, the filter chip's clear link). Devin
        # review on #2534 closed the broader "every cross-link on this page
        # loses the pin" finding this comment used to defer: additive only
        # — a page reached without a pin keeps building plain links, since
        # there is nothing to preserve — never invented from
        # `resolved_model_id`, which is always set and would otherwise pin
        # EVERY link even where the slug already identifies one row.
        model_id=model_id,
    )
    # F3: the detach/re-attach toolbar buttons POST via fetch(). Their
    # targets are `/api/admin/**` JSON routes, so the CSRF defense that
    # actually applies to them is the global `CsrfOriginMiddleware`
    # (app/middleware/csrf_origin.py), which refuses a cookie-authenticated
    # unsafe-method request that reports itself cross-origin — NOT the
    # `_web_csrf_ok` double-submit check, which only the `/admin/**` Form
    # handlers call. The token is minted and sent as `X-CSRF-Token` anyway so
    # the pair keeps working if either button is ever re-pointed at a Form
    # handler; nothing on the `/api` side reads it today.
    csrf_token = _get_or_mint_web_csrf(request)
    ctx["csrf_token"] = csrf_token
    response = templates.TemplateResponse(request, "semantic_layer_detail.html", ctx)
    _set_web_csrf_cookie(response, request, csrf_token)
    return response


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/semantic-layer/{{slug}}/{{object_id:path}}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/semantic-layer/{slug}/{object_id:path}", response_class=HTMLResponse)
async def semantic_layer_object(
    slug: str,
    object_id: str,
    request: Request,
    model_id: str = Query(""),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Level 3 — one object, rendering everything the flat projection drops:
    a dataset's ``fields[]`` as a Name/Type/Role/Description table, the
    ``ai_context`` block in five groups (keywords, synonyms, anti_keywords,
    hints, warnings), a metric's SQL fragment(s) with their dialect, a
    relationship with both sides linked.

    ``object_id`` is ``"<type>:<name>"`` — a ``:path`` parameter, not a single
    segment, so a ``name``/``term`` carrying a ``/`` (a glossary phrase like
    "ARR/MRR") is captured whole instead of 404ing; ``partition(":")`` splits
    on the FIRST colon, so a colon in the name survives too. ``type`` one of
    dataset/metric/relationship/constraint/ glossary, ``name`` the object's
    ``name`` (``term`` for glossary),
    case-insensitively matched.

    ``model_id`` (Devin review, #2534): the same pin the level-2 detail page
    accepts, via the same ``_readable_model_for_link`` resolver. That page's
    own object links now carry it forward whenever the row they resolved
    was not simply "the newest for this slug" — without it, a model reached
    by pinning an OLDER same-slug row (two sources sharing a slug, one
    narrowed via `source_ref`) would have every one of its object links
    silently resolve back to the NEWEST row instead, opening a different
    source's document or 404ing.
    """
    try:
        detail = build_semantic_object_detail(slug, object_id, model_id=model_id, user=user, conn=conn)
    except SemanticObjectNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e

    obj = {
        "description": detail.description,
        "source": detail.dataset.source if detail.dataset else None,
        "from": detail.relationship.from_name if detail.relationship else None,
        "to": detail.relationship.to_name if detail.relationship else None,
        "from_columns": detail.relationship.from_columns if detail.relationship else [],
        "to_columns": detail.relationship.to_columns if detail.relationship else [],
        "severity": detail.constraint.severity if detail.constraint else None,
        "constraint_type": detail.constraint.constraint_type if detail.constraint else None,
        "rule": detail.constraint.rule if detail.constraint else None,
        "metrics": detail.constraint.metrics if detail.constraint else [],
        "definition": detail.glossary.definition if detail.glossary else None,
        "see_also": detail.glossary.see_also if detail.glossary else [],
    }

    ctx = _build_context(
        request,
        user=user,
        slug=detail.slug,
        model_name=detail.model_name,
        is_imported=detail.is_imported,
        source_label=detail.source_label,
        source_ref=detail.source_ref,
        sync_mode=detail.sync_mode,
        object_type=detail.object_type,
        object_type_label=detail.object_type_label,
        back_tab=detail.back_tab,
        model_id=model_id,
        obj=obj,
        object_name=detail.object_name,
        fields=[f.model_dump() for f in detail.dataset.fields] if detail.dataset else None,
        ai=detail.ai.model_dump() if detail.ai else None,
        ai_instructions=detail.ai.instructions if detail.ai else None,
        ai_examples=detail.ai.examples if detail.ai else [],
        expressions=[e.model_dump() for e in detail.metric.expressions] if detail.metric else None,
        registry_href=detail.registry_href,
        from_dataset=detail.relationship.from_linked if detail.relationship else None,
        to_dataset=detail.relationship.to_linked if detail.relationship else None,
    )
    return templates.TemplateResponse(request, "semantic_layer_object.html", ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/catalog/p/{{slug}}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/catalog/p/{slug}", response_class=HTMLResponse)
async def catalog_package_detail(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Per-package drill-down — header + table list (Task 8.3 of v49 plan).

    RBAC: admin god-mode or grant on this package. The page mirrors the
    surface of ``GET /api/data-packages/{slug}`` (which carries the
    telemetry emit + audit-log path) — the JS side also issues GET on
    that endpoint so behavior is identical regardless of entry point.
    """
    from app.api.stack_views import package_stack_state, require_readable_package

    pkg_repo = data_packages_repo()
    pkg = pkg_repo.get_by_slug(slug)
    if not pkg:
        raise HTTPException(status_code=404, detail="data_package_not_found")

    # A draft is hidden from every member-facing list (StackResolver's
    # HIDDEN_STATUSES, applied in _fetch_entries), so its detail page has to be
    # hidden too — otherwise the page an admin has not published yet is one
    # guessed slug away from any member with a grant, and it reads as shipped.
    # 404, not 403: browse behaves as though it does not exist, and a 403 would
    # confirm the name of an unpublished package. Admins author drafts, so
    # theirs still opens.
    require_readable_package(user, pkg, conn)

    # Telemetry: emit data_package.view (Section 9.2). source=browse|my-stack
    # passed as ?source=…; default 'direct' for typed/bookmarked navigation.
    source_hint = request.query_params.get("source", "direct")
    try:
        usage_repo().emit_server_event(
            event_type="data_package.view",
            user_id=user["id"],
            username=user.get("email") or user["id"],
            props={"slug": slug, "source": source_hint},
        )
    except Exception:
        logger.warning("usage_events emit failed for data_package.view")

    effective_required, _, materialized = package_stack_state(user, pkg["id"], conn)

    # Hydrate tables with query_mode + last_sync + v56 extended docs.
    # The extended fields (grain, platforms, partition_col, history,
    # gotchas) feed the collapsible per-table extended-detail section
    # on the package page; description carries the ≤200 char card-line.
    table_rows = pkg_repo.list_tables(pkg["id"])
    table_repo = table_registry_repo()
    sync_states = {s["table_id"]: s for s in sync_state_repo().get_all_states()}
    tables = []
    for tr in table_rows:
        full = table_repo.get(tr["id"]) or {}
        # #2606: through the shared resolver, so an orphan keyed by the NAME
        # of an unregistered table is not reported as this table's state.
        st = sync_state_row_for_registry_row(full or tr, sync_states) or {}
        size = st.get("file_size_bytes") or 0
        tables.append(
            {
                "id": tr["id"],
                "name": tr["name"],
                "description": full.get("description"),
                "query_mode": full.get("query_mode") or "local",
                "source_type": full.get("source_type"),
                "last_sync_display": (str(st.get("last_sync"))[:19] if st.get("last_sync") else None),
                "size_display": _human_size(size) if size else None,
                "size_bytes": size,
                # v56 extended per-table docs for the package-detail expand.
                "grain": full.get("grain"),
                "platforms": full.get("platforms") or [],
                "partition_col": full.get("partition_col"),
                "history": full.get("history"),
                "gotchas": full.get("gotchas") or [],
                "sample_questions": full.get("sample_questions") or [],
            }
        )

    # v56 virtual badges, v113: ONE badge left. The router still owns the policy
    # (a 30-day window) and the template stays presentational.
    #
    # `curated` used to be derived right here from "is the creator currently in
    # the Admin group" — a second copy of the same derivation in
    # data_packages._badges_for, which is precisely how the two could disagree.
    # Both are gone: the trust claim is now the STORED publisher_kind, read off
    # the row like any other column, and rendered by the shared trust marker
    # every other surface uses (the amber `pkg-badge--curated` chip lived only
    # on the frozen pre-redesign page, retired with it).
    from datetime import datetime, timedelta

    badges: list[str] = []

    created_at = pkg.get("created_at")
    if isinstance(created_at, datetime):
        ts = created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
        if (datetime.now(UTC) - ts) < timedelta(days=30):
            badges.append("new")

    total_size = sum(t["size_bytes"] for t in tables)
    ctx = _build_context(
        request,
        user=user,
        pkg=pkg,
        tables=tables,
        effective_requirement="required" if effective_required else "available",
        in_stack=materialized,
        deliverable=(pkg.get("status") or "prod") not in UNDELIVERABLE_STATUSES,
        total_size_bytes=total_size,
        total_size_display=_human_size(total_size) if total_size else None,
        badges=badges,
    )
    return templates.TemplateResponse(request, "catalog_package_detail.html", ctx)


def _refuse_restricted_principal(user: Any, detail: str) -> None:
    """404 for a restricted principal (a live agent or co-session token).
    It is not a user dict, and the Library's collection and file pages are a
    person's view: it gets the same answer as no access instead of a 500 on
    `user["id"]`."""
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=404, detail=detail)


def _resolve_library_file(
    slug: str, file_id: str, user: dict, conn: duckdb.DuckDBPyConnection
) -> tuple[dict, dict, bool, bool]:
    """``(collection, file, is_admin, can_parent)`` for one file page, or a
    404 — for a missing file AND for one the caller cannot open, so the URL
    space cannot be probed. Open to anyone who can reach the parent
    collection OR holds a grant on the file itself (per-file sharing).
    ``can_parent`` False therefore means "reached through the file's own
    share", which the graph card needs to know (TEAG-237). Shared by the page
    and its lazy fragments so they can never disagree about who may look."""
    from app.auth.access import can_access_collection
    from app.resource_types import ResourceType

    _refuse_restricted_principal(user, "file_not_found")

    col = file_corpora_repo().get_by_slug(slug)
    if not col:
        raise HTTPException(status_code=404, detail="collection_not_found")
    row = corpus_files_repo().get(file_id)
    if not row or row.get("corpus_id") != col["id"]:
        raise HTTPException(status_code=404, detail="file_not_found")

    is_admin = is_user_admin(user["id"], conn)
    can_parent = is_admin or can_access_collection(user["id"], col["id"], conn)
    file_granted = False
    if not can_parent:
        try:
            file_granted = file_id in set(
                resource_grants_repo().list_resource_ids_for_user(user["id"], ResourceType.CORPUS_FILE.value)
            )
        except Exception:
            file_granted = False
    if not (can_parent or file_granted):
        raise HTTPException(status_code=404, detail="file_not_found")
    return col, row, is_admin, can_parent


@router.get("/library/{slug}/f/{file_id}", response_class=HTMLResponse)
async def library_file_detail(
    slug: str,
    file_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """One file inside a collection — its own detail page.

    A single-file artifact IS its collection, so it keeps using
    ``/library/{slug}``; this route serves the files *inside* a folder, which
    previously had no page of their own. Reachable by anyone who can reach the
    parent collection OR who holds a grant on the file itself (per-file
    sharing), so a file shared out of a folder is actually openable.

    404 for missing AND for no-access, matching the collection contract, so the
    URL space can't be probed.
    """
    from app.resource_types import ResourceType
    from app.services.library_sharing import visibility_for

    col, row, is_admin, _can_parent = _resolve_library_file(slug, file_id, user, conn)

    size = row.get("size_bytes")
    # A file inside a source-managed collection is a mirror of something at the
    # source: deleting it here would be undone by the next crawl, so the page
    # says who manages it instead of offering a control that cannot stick.
    from app.api.collections import source_managing_connection

    # A GET page: choose controls, never refuse the page — the API keeps
    # the fail-closed default for the write itself.
    managing = source_managing_connection(col["id"], fail_soft=True)
    managing_name = (managing.get("name") or managing.get("id")) if managing else None
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_admin,
        collection=col,
        file=row,
        file_size_display=_human_size(size) if size else None,
        file_visibility=visibility_for(ResourceType.CORPUS_FILE.value, file_id),
        # An owner (or admin) may change this one file's sharing from here.
        can_share=is_admin or col.get("created_by") == user["id"],
        # …and remove the file. `DELETE /api/collections/{id}/files/{fid}`
        # gates on collection ACCESS, which is wider than this: a page that
        # offered the control to every grant-holder would invite one reader to
        # delete another's upload, so the CONTROL is owner-or-admin even where
        # the endpoint is more permissive. (Narrowing the endpoint itself is a
        # separate change with its own callers — the producer path included.)
        can_manage=is_admin or col.get("created_by") == user["id"],
        source_managed_by=managing_name,
        # The graph card (TEAG-237) is fetched after paint, like the
        # collection page's Facts section; unset when the graph is off or the
        # backend is DuckDB, so there is no placeholder either.
        facts_lazy_url=(
            f"/library/{quote(col['slug'], safe='')}/f/{quote(file_id, safe='')}/facts"
            if _facts_repo_if_available() is not None
            else None
        ),
        # Publish button (plan Task 11, spec §13/§19) — only for the file
        # types an Artifact accepts, and only when the feature is on;
        # the endpoint itself (`POST /api/collections/{id}/files/{fid}/
        # publish`) re-checks read access, this only decides whether the
        # button is worth drawing.
        artifacts_enabled=_artifacts_nav_enabled(),
    )
    return templates.TemplateResponse(request, "library_file_detail.html", ctx)


@router.get("/library/{slug}/f/{file_id}/facts", response_class=HTMLResponse)
def library_file_graph_section(
    slug: str,
    file_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The file page's "Knowledge graph" card (what the graph learned from
    this file), fetched after paint (TEAG-237). The file-scoped twin of
    `library_graph_section`, with the same contract: an EMPTY body when the
    graph is off, the backend is DuckDB, the read fails, or there is nothing
    to say about this file (an uploaded file the graph never looks at), so
    the client removes the placeholder and no empty shell is left behind.

    Same gate as the page (`_resolve_library_file`). A caller who reached the
    file through its own share rather than its collection is told so to the
    repository, which then reads this file's evidence (and only this file's)
    for them — the decision recorded on TEAG-237.

    Plain `def`: blocking DB work, no awaits — it belongs in the thread pool
    (`tests/test_event_loop_offload_guard.py`).
    """
    from app.web.file_graph_view import build_view, extraction_status

    col, row, is_admin, can_parent = _resolve_library_file(slug, file_id, user, conn)
    graph_repo_ = _facts_repo_if_available()
    if graph_repo_ is None:
        return HTMLResponse("")
    try:
        summary = graph_repo_.file_graph_summary(user, file_id, corpus_id=col["id"], via_file_grant=not can_parent)
    except Exception as e:
        # A read-out on a page that already rendered: a graph that cannot
        # answer costs the reader this card, never the page.
        logger.warning("/library/%s/f/%s/facts: file graph summary failed: %s", slug, file_id, e)
        return HTMLResponse("")

    has_facts = (summary.get("total_nodes") or 0) + (summary.get("total_edges") or 0) > 0
    status = extraction_status(collection_id=col["id"], file_id=file_id, has_facts=has_facts, is_admin=is_admin)
    if status is None:
        return HTMLResponse("")

    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_admin,
        collection=col,
        file=row,
        graph=build_view(summary, status=status),
    )
    template = (
        "library_file_graph_section.html"
        if request.headers.get("X-Requested-With") == "fetch"
        else "library_file_graph_standalone.html"
    )
    return templates.TemplateResponse(request, template, ctx)


# Facts section page size (spec §13.2 "Collection detail" — a paged per-fact
# row list). Small on purpose: each row can carry a conflict block, so the
# page stays a state read-out, not a data dump.
_FACTS_SECTION_PAGE_SIZE = 20

# TCRD-296 gap #78: `collection_graph_summary` is the single most expensive
# call this route makes, and the Files section's OWN pager (`?files_page=`)
# re-renders the WHOLE page without ever touching `facts_page` — so without
# this cache, clicking through a large collection's file list re-paid the
# facts query on every click for Facts content that had not changed at all.
# A short, unconfigurable TTL (no settings knob — this is a presentation-
# layer smoothing cache, not a correctness contract, same posture as
# `src.distribution.cached_mirror_index`'s 45s window). The Facts section
# IS now a lazy fragment, like `/library/{slug}/peek` — this cache predates
# that split and survives it for a different reason: the Files section's own
# pager re-renders the page (and so re-requests the fragment) without
# changing `facts_page`. Deferring the section is also what made the
# single-flight guard below necessary. Keyed by
# ``(corpus_id, caller_user_id, facts_page, write_version)`` — NEVER shared
# across callers, so a grant change is visible again within one TTL window
# at most, not "until the process restarts"; the write-version component
# (`GraphPgRepository.corpus_graph_version`, bumped by every write path
# that can change a corpus's fact graph) makes a real write visible on the
# VERY NEXT read regardless of the TTL — Devin Review on #2273 caught a
# live conflict-review item still reading as present after its second
# claim was deleted, because the 30s window alone had no way to tell a
# genuinely stale entry from a merely old-but-still-correct one.
_FACTS_SUMMARY_CACHE_TTL_S = 30.0
_facts_summary_cache_lock = threading.Lock()
_facts_summary_cache: dict[tuple[str, str, int, int], tuple[float, dict]] = {}

# One in-flight computation per key. Devin Review on #2433: moving the section
# behind a fragment means every open tab issues its OWN request for it, and on
# a cold key they all miss the cache and all run the same multi-second graph
# query — six tabs on one uncached collection cost six queries and six pooled
# Postgres connections where one would do, which is exactly the pile-up this
# PR set out to remove. The first caller to miss becomes the leader and
# computes; peers wait on its event and then re-read the cache.
_facts_summary_inflight: dict[tuple[str, str, int, int], threading.Event] = {}
# A peer never waits forever: if the leader is slower than this (or dies), the
# peer computes for itself. Slightly above the route's own 20s statement guard,
# so in practice the leader has either stored a result or failed by then.
_FACTS_SUMMARY_WAIT_S = 25.0


def _cached_collection_facts_summary(facts_repo_, user: dict, corpus_id: str, *, limit: int, offset: int) -> dict:
    """TTL-cached wrapper around ``facts_repo_.collection_graph_summary`` —
    see the cache's own docstring above for why and the key shape. A cache
    miss (or an expired entry) still calls straight through, so a cold
    process or an empty cache degrades to today's per-request cost, never
    an error. ``corpus_graph_version`` is read via ``getattr`` rather than
    called directly — a stub facts repo in a route-level test (e.g.
    ``tests/test_web_library_files_pagination.py``'s ``_FakeFactsRepo``)
    need not implement it, and simply never benefits from write-visible
    invalidation, which does not matter to what that test asserts."""
    version = getattr(facts_repo_, "corpus_graph_version", lambda _cid: 0)(corpus_id)
    key = (corpus_id, user.get("id") or "", offset, version)
    deadline = time.monotonic() + _FACTS_SUMMARY_WAIT_S
    ours: threading.Event | None = None
    while True:
        now = time.monotonic()
        with _facts_summary_cache_lock:
            cached = _facts_summary_cache.get(key)
            if cached is not None and now - cached[0] < _FACTS_SUMMARY_CACHE_TTL_S:
                return cached[1]
            leader = _facts_summary_inflight.get(key)
            if leader is None:
                ours = threading.Event()
                _facts_summary_inflight[key] = ours
                break
        # Someone else is already computing this exact key. Wait for them and
        # loop back to read what they stored; on timeout, fall through and
        # compute it ourselves rather than hang the request.
        if not leader.wait(timeout=max(0.0, deadline - time.monotonic())):
            break

    try:
        summary = facts_repo_.collection_graph_summary(user, corpus_id, limit=limit, offset=offset)
    finally:
        # Wake peers whether we succeeded or raised — a failure must never be
        # cached, and must never leave peers waiting on a leader that is gone.
        if ours is not None:
            with _facts_summary_cache_lock:
                _facts_summary_inflight.pop(key, None)
            ours.set()

    now = time.monotonic()
    with _facts_summary_cache_lock:
        # Timestamped on COMPLETION, not on entry: a slow query used to be
        # stored already several seconds old, silently shortening its own TTL.
        _facts_summary_cache[key] = (now, summary)
        # Opportunistic sweep on write so a long-lived process doesn't
        # accumulate one entry per (corpus, caller, page) forever — cheap
        # relative to the query it replaces, and never on the hot
        # (cache-hit) path above.
        expired = [k for k, (ts, _v) in _facts_summary_cache.items() if now - ts >= _FACTS_SUMMARY_CACHE_TTL_S]
        for k in expired:
            _facts_summary_cache.pop(k, None)
    return summary


def _reset_facts_summary_cache() -> None:
    """Drop every cached facts summary. Test-facing invalidation hook —
    mirrors ``src.distribution.reset_mirror_index_cache``."""
    with _facts_summary_cache_lock:
        _facts_summary_cache.clear()


# Files section page size. A collection with a bulk upload or a crawled
# source can easily hold hundreds of rows; rendering (and animating) every
# one of them made the page itself the slow part, not the query.
_FILES_SECTION_PAGE_SIZE = 25

# The five-state `processing_status` lifecycle (see `src/ingest/runner.py`),
# in the order the status filter offers them — the order a file is most
# likely to actually be in, not alphabetical.
_CORPUS_FILE_STATUSES = ("indexed", "processing", "pending", "needs_review", "rejected")


#: How many matched files one folder reveals inline under a Library search.
#: Higher than the unfiltered peek: there the ten rows are an arbitrary
#: sample, here every row is an answer to what the reader typed.
_LIBRARY_MATCH_LIMIT = 25


def _library_child_row_context(col: dict, uid: str) -> dict:
    """The folder-level facts every child row of ``col`` inherits, resolved
    once per fragment request — shared by ``library_folder_peek_rows`` and
    ``library_matching_file_rows`` so the two child-row fragment endpoints
    cannot derive ownership/sharing/stack state differently. Each failure
    falls to the conservative value rather than taking the fragment down — a
    row that says "Private" when it cannot prove otherwise is safe; the
    opposite is not.

    Returns ``owned``, ``ownership``, ``owner_label``, ``in_stack``, and a
    ``visibility(file_id)`` callable for that file's OWN (independent)
    sharing state.
    """
    from app.resource_types import ResourceType
    from src.db import SYSTEM_EVERYONE_GROUP

    owned = col.get("created_by") == uid
    try:
        shared_ids = set(resource_grants_repo().list_resource_ids_for_user(uid, ResourceType.COLLECTION.value))
    except Exception:
        shared_ids = set()
    ownership = "mine" if owned and col["id"] not in shared_ids else ("shared_by_me" if owned else "shared_with_me")
    owner_label = "You"
    if not owned:
        try:
            from app.api.store import _resolve_owner_display

            owner_label = _resolve_owner_display(col.get("created_by")) or "Someone"
        except Exception:
            owner_label = "Someone"
    try:
        in_stack = col["id"] in set(user_stack_subscriptions_repo().list_for_user(uid, ResourceType.COLLECTION.value))
    except Exception:
        in_stack = False

    # Each file's OWN sharing, batched — one grant read for the whole
    # fragment rather than one per row.
    file_groups: dict[str, set] = {}
    try:
        for g in resource_grants_repo().list_all(resource_type=ResourceType.CORPUS_FILE.value):
            file_groups.setdefault(g["resource_id"], set()).add(g["group_id"])
    except Exception:
        file_groups = {}
    try:
        _everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
        everyone_id = _everyone["id"] if _everyone else None
    except Exception:
        everyone_id = None

    def visibility(file_id: str) -> str:
        groups = file_groups.get(file_id)
        if not groups:
            return "private"
        if everyone_id and everyone_id in groups:
            return "workspace"
        return "shared"

    return {
        "owned": owned,
        "ownership": ownership,
        "owner_label": owner_label,
        "in_stack": in_stack,
        "visibility": visibility,
    }


def _library_child_rows_response(request: Request, user: dict, conn, col: dict, files: list) -> HTMLResponse:
    """``files`` (raw ``corpus_files`` rows) -> the rendered child-row
    fragment, through the SAME ``library_row`` macro and ``_library_child_row``
    dict the full page uses — one source for a file row's markup and sharing
    vocabulary, never a second copy. Shared tail of both child-row fragment
    routes below."""
    uid = user["id"]
    ctx_facts = _library_child_row_context(col, uid)
    rows = [
        _library_child_row(
            f,
            col,
            origin=col.get("origin") or "uploaded",
            owner_label=ctx_facts["owner_label"],
            ownership=ctx_facts["ownership"],
            owner_key="me" if ctx_facts["owned"] else (col.get("created_by") or ""),
            visibility=ctx_facts["visibility"](f["id"]),
            stack_state="in_stack" if ctx_facts["in_stack"] else "available",
            stack_title=_AGENT_HAS_TOOLTIP if ctx_facts["in_stack"] else _AGENT_ADD_TOOLTIP,
            stack_pill=_AGENT_HAS,
        )
        for f in files
    ]
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_user_admin(uid, conn),
        rows=rows,
        # The page-level values `library_row` reads off the context. Empty
        # here on purpose: the entity facets are a MENU the fragment has no
        # part in, and a row carrying facet attributes the live menu never
        # offered would be filtered out by a category it cannot satisfy.
        library_entity_cats=[],
        library_active_tab="knowledge",
    )
    return templates.TemplateResponse(request, "library_matching_file_rows.html", ctx)


@router.get("/library/{slug}/peek", response_class=HTMLResponse)
def library_folder_peek_rows(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The first ``_LIBRARY_FOLDER_PEEK`` files of one collection, as Library
    child rows — fetched lazily the first time the Library expands a folder
    row.

    Round 2 of the incident fix (2026-09-03): the index used to render this
    same peek inline, hidden, for every folder at or under a size cap — which
    bounded what RENDERED but not what the index FETCHED (a `list_for_corpus`
    call per non-empty collection, however small) or embedded into the
    folder's own row (a `data-search` value built from every one of those
    filenames). On a live instance (~392 collections, active crawls) that
    alone cost 19.6 MB of HTML whose live DOM, after the browser discarded
    the markup's indentation, was 1.09 MB. The index card is now the
    count/name/description alone (`library_page`); this route is the ONLY
    place a folder's own files are read, and only on demand.

    Same shape as `library_matching_file_rows` (renders through the same
    macro and dict, same RBAC, same 404-for-missing-and-no-access contract)
    — the two share `_library_child_row_context` and
    `_library_child_rows_response` rather than a third copy of either.

    Plain ``def``, not ``async def``: the body is purely blocking
    ``file_corpora_repo``/`corpus_files_repo`` DB work with zero ``await``s,
    so FastAPI dispatches it to the thread pool instead of running it on the
    single event loop (Tier-1 convention, `tests/test_event_loop_offload_
    guard.py`; Devin Review on #2173).
    """
    from app.auth.access import can_access_collection

    col = file_corpora_repo().get_by_slug(slug)
    if not col:
        raise HTTPException(status_code=404, detail="collection_not_found")
    is_admin = is_user_admin(user["id"], conn)
    if not is_admin and not can_access_collection(user["id"], col["id"], conn):
        raise HTTPException(status_code=404, detail="collection_not_found")

    files = corpus_files_repo().list_for_corpus(col["id"], limit=_LIBRARY_FOLDER_PEEK)
    if not files:
        return HTMLResponse("")
    return _library_child_rows_response(request, user, conn, col, files)


@router.get("/library/{slug}/matching-files", response_class=HTMLResponse)
async def library_matching_file_rows(
    slug: str,
    request: Request,
    q: str = "",
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The file rows of one collection that match ``q`` — as Library child rows.

    Why this exists: the Library expands a folder to a PEEK of its files
    (``_LIBRARY_FOLDER_PEEK``, fetched by `library_folder_peek_rows` above),
    and its search box is live and client-side. A capped folder's peek is not
    its whole contents, so a search naming a file outside the peek would
    otherwise find the folder (its name/description matched, or an earlier
    peek fetch is already in the DOM) and show nothing for it — the reader
    had named a file and was handed a folder with no sign of it (#2141 item 2,
    review). This route asks the SERVER for the matching rows instead, so the
    match is the answer rather than a signpost to it.

    RBAC: collection access, admins exempt — the same gate as
    ``/library/{slug}``, because that is what this lists. Deliberately NOT the
    wider per-file rule ``library_file_detail`` uses: a caller holding a grant
    on one file inside a folder may open that file, and must not be able to
    enumerate its siblings. 404 for missing AND for no-access, matching the
    collection contract.

    An empty ``q`` returns nothing: this route answers a search, and a blank
    search is what the peek endpoint already answers.
    """
    from app.auth.access import can_access_collection

    q_norm = (q or "").strip()
    if not q_norm:
        return HTMLResponse("")

    col = file_corpora_repo().get_by_slug(slug)
    if not col:
        raise HTTPException(status_code=404, detail="collection_not_found")
    is_admin = is_user_admin(user["id"], conn)
    if not is_admin and not can_access_collection(user["id"], col["id"], conn):
        raise HTTPException(status_code=404, detail="collection_not_found")

    files = corpus_files_repo().list_for_corpus(col["id"], limit=_LIBRARY_MATCH_LIMIT, q=q_norm, order="newest")
    if not files:
        return HTMLResponse("")
    return _library_child_rows_response(request, user, conn, col, files)


@router.get("/library/{slug}", response_class=HTMLResponse)
def library_detail(
    slug: str,
    request: Request,
    facts_page: int = 1,
    files_page: int = 1,
    q: str | None = None,
    status: str | None = None,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Collection detail — files + per-file processing status + search box."""
    from app.api.store import _resolve_owner_display
    from app.auth.access import can_access_collection
    from app.resource_types import ResourceType
    from app.services.library_sharing import visibility_for

    _refuse_restricted_principal(user, "collection_not_found")
    col = file_corpora_repo().get_by_slug(slug)
    # Return 404 for both "missing" and "access denied" so an unprivileged
    # caller can't distinguish the two and probe for collection existence
    # (matches the GET /api/collections/{id} contract).
    if not col:
        raise HTTPException(status_code=404, detail="collection_not_found")
    is_admin = is_user_admin(user["id"], conn)
    # Owner-aware: the creator can open their private upload without a grant.
    if not is_admin and not can_access_collection(user["id"], col["id"], conn):
        raise HTTPException(status_code=404, detail="collection_not_found")

    cf_repo = corpus_files_repo()
    q_norm = (q or "").strip() or None
    status_norm = (status or "").strip() or None

    # The collection's TRUE size, ignoring `q`/`status` — this is what drives
    # the page's identity (one-file artifact vs. collection, the hero glyph,
    # the noun, the "Searchable" fraction): a search that narrows the visible
    # rows to one, or a page slice that happens to land on the last lone row,
    # must never make a 26-file collection LOOK like a single file. Only the
    # Files section itself — the count line and its own pager — reacts to the
    # active filter (`files_total` below).
    files_total_all = cf_repo.count_for_corpus(col["id"])
    files_indexed_total = cf_repo.count_for_corpus(col["id"], status="indexed") if files_total_all else 0
    single_file = None
    if files_total_all == 1:
        # Fetch the one true row directly, unfiltered and unpaginated: a
        # `?q=`/`?status=`/`?files_page=` that happens to not match it must
        # not turn a genuine one-file artifact into a blank single-file page.
        _rows = cf_repo.list_for_corpus(col["id"], limit=1)
        single_file = _rows[0] if _rows else None

    # How many files carry each status, over the WHOLE collection — the
    # filter chip row needs this to show counts, and it has to ignore the
    # filter itself (a chip's own count must not change just because it is
    # the one currently selected). Skipped entirely for an empty collection:
    # five COUNT queries against nothing is five queries too many.
    status_counts: dict[str, int] = {}
    if files_total_all:
        status_counts = {s: cf_repo.count_for_corpus(col["id"], status=s) for s in _CORPUS_FILE_STATUSES}

    # The Files section's own total: matches `q`/`status`, drives its count
    # line and its pager. Clamped the same way the Facts pager below always
    # should have been — `?files_page=999` lands on the last real page
    # instead of an empty list under a page number nothing links back from.
    files_total = cf_repo.count_for_corpus(col["id"], q=q_norm, status=status_norm)
    files_last_page = max(1, -(-files_total // _FILES_SECTION_PAGE_SIZE)) if files_total else 1
    files_page_clamped = max(1, min(files_page, files_last_page))
    # Plain `def`, not `async def`: every call below is blocking
    # `corpus_files_repo`/`file_corpora_repo` DB work with zero `await`s, so
    # FastAPI dispatches this to the thread pool. As an `async def` it ran ON
    # the single event loop, and a slow render froze the whole process —
    # measured 2026-09-08 on a 292k-file collection: six concurrent loads of
    # this page took 35s each (6 x 5.85s, perfectly serialized) while six
    # concurrent loads of a small one stayed under 0.7s. Same Tier-1
    # convention as `library_folder_peek_rows`, pinned by
    # `tests/test_event_loop_offload_guard.py`.
    files = cf_repo.list_for_corpus(
        col["id"],
        limit=_FILES_SECTION_PAGE_SIZE,
        offset=(files_page_clamped - 1) * _FILES_SECTION_PAGE_SIZE,
        q=q_norm,
        status=status_norm,
        order="newest",
    )

    # Owner + sharing are rail facts on every resource detail page (see the page
    # contract in macros/_detail.html); the collection page was the one artifact
    # surface that stated neither, so "who can see this folder?" was only
    # answerable from the Library table it was opened from.
    owner_id = col.get("created_by")

    # Facts section (spec §13.2 "Collection detail" — state, not settings).
    # Deliberately NOT derived here any more: `collection_graph_summary` was
    # 4.9s of this route's 6.2s render on a 292k-file / 805k-fact collection
    # (production measurement, 2026-09-08, caught mid-render in
    # `pg_stat_activity`), and it stood between the reader and a page whose
    # every other part was already resolved. The template renders a
    # placeholder and `GET /library/{slug}/facts` fills it in after paint —
    # the same lazy shape `/library/{slug}/peek` uses for a folder's rows.
    #
    # The URL carries the CURRENT Files-section state so the Facts pager it
    # renders links back to this page as the reader left it, rather than
    # dropping an active search or file page.
    #
    # Clamping `facts_page` against the real last page needs the total, which
    # needs the query — so it happens in the fragment route now. `max(1, ...)`
    # is all this route can honestly do, and all `pager_qs` needs.
    facts_page_clamped = max(1, facts_page)
    facts_lazy_url = None
    if _facts_repo_if_available() is not None:
        _facts_qs = {"facts_page": facts_page_clamped, "files_page": files_page_clamped}
        if q_norm:
            _facts_qs["q"] = q_norm
        if status_norm:
            _facts_qs["status"] = status_norm
        facts_lazy_url = f"/library/{quote(slug, safe='')}/facts?{urlencode(_facts_qs)}"

    # A scope-referenced collection refuses manual uploads (409
    # collection_source_managed on POST .../files) — tell the reader up
    # front instead of rendering a drop zone that can only fail.
    from app.api.collections import source_managing_connection
    from src.collection_sources import collection_source

    # A GET page: choose controls, never refuse the page — the API keeps
    # the fail-closed default for the write itself.
    managing = source_managing_connection(col["id"], fail_soft=True)

    # SharePoint permissions captured as METADATA (TCRD-296 gap #79) — "in
    # SharePoint, this folder is visible to: <names>", admin-only (Agnes's
    # own access for this collection may differ — the Sharing rail fact
    # above is the authority for that; this is purely informational). Fails
    # SILENTLY closed on anything short of a full match — no snapshot, no
    # backend, no scope row — the page must never break because a Graph
    # read hasn't happened yet.
    sharepoint_permissions_visible_to: list[str] | None = None
    if is_admin and managing is not None and managing.get("source_type") == "sharepoint":
        scope_row = next(
            (
                s
                for s in (managing.get("config") or {}).get("scopes") or []
                if isinstance(s, dict) and s.get("collection_id") == col["id"]
            ),
            None,
        )
        if scope_row is not None and scope_row.get("source_scope_id"):
            from src.repositories import use_pg

            if use_pg():
                from connectors.sharepoint.acl_sync import acl_snapshot_kind
                from src.repositories import sharepoint_state_repo

                try:
                    snap = sharepoint_state_repo().get(managing["id"], acl_snapshot_kind(scope_row["source_scope_id"]))
                except Exception as e:  # noqa: BLE001 — informational only, never breaks the page
                    logger.warning("/library/%s: ACL snapshot read failed: %s", slug, e)
                    snap = None
                if snap:
                    names = [p.get("display_name") for p in (snap.get("principals") or []) if p.get("display_name")]
                    if names:
                        sharepoint_permissions_visible_to = names

    # The one set of "other active query params" every paginated section's
    # pager shares — see `_pager_href` above. Built once here so a Files
    # "Next" link can never drop an active Facts page (or vice versa), and a
    # new search never silently loses the reader's place in Facts.
    pager_qs = {
        "q": q_norm,
        "status": status_norm,
        "files_page": files_page_clamped,
        "facts_page": facts_page_clamped,
    }

    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_admin,
        collection=col,
        files=files,
        files_total=files_total,
        files_total_all=files_total_all,
        files_indexed_total=files_indexed_total,
        files_page=files_page_clamped,
        files_page_size=_FILES_SECTION_PAGE_SIZE,
        files_total_pages=files_last_page,
        single_file=single_file,
        files_q=q_norm or "",
        files_status=status_norm or "",
        files_status_counts=status_counts,
        pager_qs=pager_qs,
        owner_name=(_resolve_owner_display(owner_id) if owner_id else None),
        collection_visibility=visibility_for(ResourceType.COLLECTION.value, col["id"]),
        can_share=is_admin or owner_id == user["id"],
        # Same value as `can_share`, deliberately a SECOND name: sharing and
        # editing/deleting are different authorities that happen to share a
        # predicate today (owner-or-admin, exactly what PATCH and DELETE
        # /api/collections/{id} enforce). A template gating a rename on
        # `can_share` would silently follow sharing if that predicate ever
        # widens — e.g. to a group an admin delegated re-sharing to.
        can_manage=is_admin or owner_id == user["id"],
        facts_lazy_url=facts_lazy_url,
        source_managed_by=(managing.get("name") or managing.get("id")) if managing else None,
        # The same descriptor the API and the agent see (`source` on
        # /api/collections) — built from EVERY connection feeding this
        # collection, not just the managing one `managing` names: a site
        # split's siblings share one collection, and a page built from the
        # first sibling alone would drop the others' folders and disagree
        # with the API and the Library index (Devin Review on #2577).
        collection_source=collection_source(col["id"]) if managing else None,
        sharepoint_permissions_visible_to=sharepoint_permissions_visible_to,
    )
    return templates.TemplateResponse(request, "library_detail.html", ctx)


@router.get("/library/{slug}/facts", response_class=HTMLResponse)
def library_graph_section(
    slug: str,
    request: Request,
    facts_page: int = 1,
    files_page: int = 1,
    q: str | None = None,
    status: str | None = None,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The Facts section of one collection's detail page, on its own.

    Split out of `library_detail` because deriving it was 4.9s of that
    route's 6.2s render on a 292k-file / 805k-fact collection (production
    measurement, 2026-09-08, caught mid-render in `pg_stat_activity`) — the
    page now paints without it and this fills it in, the same lazy shape
    `/library/{slug}/peek` uses for a folder's file rows.

    Returns an EMPTY body — never a heading with nothing under it — when the
    facts flag is off, the backend is DuckDB, the caller can read no facts
    here, or the read fails. The client removes the placeholder in that
    case, so the resulting DOM matches what the inline version rendered:
    no section at all.

    `files_page`/`q`/`status` are carried only so the Facts pager this
    renders links back to the page as the reader left it; they select
    nothing here.

    Same 404-for-missing-and-for-forbidden contract as `library_detail`, so
    this route cannot be used to probe which collections exist.

    Plain `def` for the same reason as `library_detail` and
    `library_folder_peek_rows`: blocking DB work, no `await`s, so it belongs
    in the thread pool rather than on the single event loop.
    """
    from app.auth.access import can_access_collection

    _refuse_restricted_principal(user, "collection_not_found")
    col = file_corpora_repo().get_by_slug(slug)
    if not col:
        raise HTTPException(status_code=404, detail="collection_not_found")
    is_admin = is_user_admin(user["id"], conn)
    if not is_admin and not can_access_collection(user["id"], col["id"], conn):
        raise HTTPException(status_code=404, detail="collection_not_found")

    facts_repo_ = _facts_repo_if_available()
    if facts_repo_ is None:
        return HTMLResponse("")

    q_norm = (q or "").strip() or None
    status_norm = (status or "").strip() or None
    facts_page_clamped = max(1, facts_page)
    try:
        # Cached (see `_cached_collection_facts_summary`) so the Files
        # section's own pager — which re-renders the page and re-requests
        # this fragment without ever changing `facts_page` — reuses the same
        # read instead of re-running it on every click.
        summary = _cached_collection_facts_summary(
            facts_repo_,
            user,
            col["id"],
            limit=_FACTS_SECTION_PAGE_SIZE,
            offset=(facts_page_clamped - 1) * _FACTS_SECTION_PAGE_SIZE,
        )
        if summary["total"] <= 0:
            return HTMLResponse("")
        # `?facts_page=999` used to render an empty list under "Page 999 of
        # 3" with no way back — the total (always computed in full by
        # `collection_graph_summary`, independent of the requested offset)
        # is what lets us catch that and re-fetch the real last page.
        last_page = max(1, -(-summary["total"] // _FACTS_SECTION_PAGE_SIZE))
        if facts_page_clamped > last_page:
            facts_page_clamped = last_page
            summary = _cached_collection_facts_summary(
                facts_repo_,
                user,
                col["id"],
                limit=_FACTS_SECTION_PAGE_SIZE,
                offset=(facts_page_clamped - 1) * _FACTS_SECTION_PAGE_SIZE,
            )
    except Exception as e:
        # The section is a read-out on a page that already rendered; a graph
        # that cannot answer costs the reader this block, never the page.
        logger.warning("/library/%s/facts: facts summary failed: %s", slug, e)
        return HTMLResponse("")

    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        is_admin=is_admin,
        collection=col,
        facts_summary={**summary, "page": facts_page_clamped, "page_size": _FACTS_SECTION_PAGE_SIZE},
        pager_qs={
            "q": q_norm,
            "status": status_norm,
            "files_page": max(1, files_page),
            "facts_page": facts_page_clamped,
        },
    )
    # `library_graph_section.js` asks with `X-Requested-With: fetch`; anything
    # else is a top-level navigation — the detail page's `<noscript>` link.
    # That reader gets the same fragment inside the page shell rather than a
    # styleless partial with no way back (Devin Review on #2433).
    template = (
        "library_graph_section.html"
        if request.headers.get("X-Requested-With") == "fetch"
        else "library_graph_standalone.html"
    )
    return templates.TemplateResponse(request, template, ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/catalog/t/{{table_id}}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/catalog/t/{table_id}", response_class=HTMLResponse)
async def catalog_table_detail(
    table_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Per-table drill-down — sample questions, columns, things to know,
    pairs-well-with. Closes the "/catalog detail bounces into /admin"
    UX gap: this is the user-facing surface for table docs, and admins
    edit those docs inline on the same page instead of round-tripping
    through /admin/tables.

    RBAC: admin god-mode or grant on ANY data package containing this
    table. Falls back to 403 otherwise — analysts only see tables that
    belong to packages they're granted on.
    """
    from app.resource_types import ResourceType
    from src.rbac import can_access_table, get_accessible_ids

    table_repo = table_registry_repo()
    table = table_repo.get(table_id)
    if not table:
        raise HTTPException(status_code=404, detail="table_not_found")

    # Display healing: rows written by the pre-fix Data-sources wizard carry
    # the full `bucket.table` id in source_table; the template renders
    # `bucket`.`source_table`, which would double the bucket prefix. The sync
    # path strips the prefix at use (normalize_source_table) — mirror it here
    # so the page shows the id the export actually targets.
    if table.get("bucket") and table.get("source_table"):
        from connectors.keboola.storage_api import normalize_source_table

        table = {**table, "source_table": normalize_source_table(table["bucket"], table["source_table"])}

    # Find every package that includes this table; gate access on
    # admin god-mode OR a grant on ANY of those packages. Resolve the
    # caller's accessible DATA_PACKAGE set ONCE (was a per-package
    # `can_access` call) and the {package_id -> [table_id, ...]} member
    # map in one bulk query (was a `list_tables(pkg_id)` call per
    # package — the worst N+1 in this file).
    pkg_repo = data_packages_repo()
    accessible_pkg_ids = get_accessible_ids(user, ResourceType.DATA_PACKAGE.value, conn)  # None => admin/all
    is_admin = accessible_pkg_ids is None
    parent_packages = []
    has_grant = False
    try:
        # Bulk {package_id -> [table_id, ...]} membership map in one query
        # (was a `list_tables(pkg_id)` call per package). Kept INSIDE the
        # try/except so a bulk-query failure degrades gracefully (logged +
        # fail-closed below) instead of 500ing the route — same contract as
        # the per-package lookup it replaced.
        member_map = pkg_repo.list_member_ids_bulk()
        # Walk packages (instances are small enough that this is fine) —
        # only to preserve name-ordering of `parent_packages` and find the
        # ones that contain this table; membership itself is now a dict
        # lookup, not a query.
        for p in pkg_repo.list(limit=10000):
            mem_ids = member_map.get(p["id"], [])
            if table_id not in mem_ids:
                continue
            parent_packages.append({"slug": p["slug"], "name": p["name"]})
            if not has_grant and not is_admin:
                if p["id"] in accessible_pkg_ids:
                    has_grant = True
    except Exception:
        logger.warning("could not enumerate parent packages for %s", table_id, exc_info=True)
    if not (is_admin or has_grant or can_access_table(user, table_id, conn)):
        # Same door the package 403 opens, same reason: the route 404s a table
        # that does not exist, so a 403 already confirms existence and naming
        # it leaks nothing while making the request-access copy worth sending.
        # can_access_table also covers an app-owned (source_type='data_app')
        # table's owner (or admin, already short-circuited above), same as
        # any other read path — see src/rbac.py.
        raise HTTPException(status_code=403, detail=f"not_shared:table:{table.get('name') or table_id}")

    # Resolve any pairs_well_with ids to (id, name) pairs the template
    # can render as links. Unknown ids (deleted tables) silently dropped.
    pairs = []
    for related_id in table.get("pairs_well_with") or []:
        related = table_repo.get(related_id)
        if related:
            pairs.append({"id": related["id"], "name": related["name"]})

    # Columns, exactly as this caller may see them — profile row, then
    # schema introspection, then the access policy's own filter. Shared
    # with the chat citation panel so the two can never list different
    # columns for one table (app/web/catalog_view.py).
    columns = table_columns(conn, user, table_id, table)

    # #2606: same rule as the citation panel — the row this page shows must
    # be one whose own provenance admits it belongs to this table.
    last_sync_state = fetch_sync_state_row_for_registry_row(table, sync_state_repo().get_table_state) or {}

    def _fmt_bytes(n):
        if n is None or n <= 0:
            return None
        for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
            if n < 1024:
                return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} {unit}"
            n /= 1024
        return f"{n:.1f} PiB"

    rows_count = last_sync_state.get("rows")
    size_bytes = last_sync_state.get("file_size_bytes") or last_sync_state.get("uncompressed_size_bytes")

    ctx = _build_context(
        request,
        user=user,
        table=table,
        parent_packages=parent_packages,
        pairs_well_with=pairs,
        columns=columns,
        last_sync_display=(str(last_sync_state.get("last_sync"))[:19] if last_sync_state.get("last_sync") else None),
        rows_display=(f"{rows_count:,}" if rows_count else None),
        size_display=_fmt_bytes(size_bytes),
        sample_questions=(table.get("sample_questions") or []),
        things_to_know=table.get("things_to_know") or "",
    )
    return templates.TemplateResponse(request, "catalog_table_detail.html", ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/catalog/r/{{slug}}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/catalog/r/{slug}", response_class=HTMLResponse)
async def catalog_recipe_detail(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Per-recipe drill-down — title, description, SQL template, related
    tables. Admins see every recipe (incl. drafts); non-admins see only
    ``prod`` recipes their groups have a ``resource_grants`` row for.
    Returns 404 (not 403) so unprivileged callers can't probe for the
    existence of a recipe they aren't allowed to know about.
    """
    from app.api.recipes import visible_recipe_by_slug

    recipe = visible_recipe_by_slug(slug, user, conn)
    if recipe is None:
        raise HTTPException(status_code=404, detail="recipe_not_found")

    table_repo = table_registry_repo()
    related_tables = []
    for tid in recipe.get("related_table_ids") or []:
        full = table_repo.get(tid)
        if full:
            related_tables.append({"id": full["id"], "name": full["name"]})

    ctx = _build_context(
        request,
        user=user,
        recipe=recipe,
        related_tables=related_tables,
    )
    return templates.TemplateResponse(request, "catalog_recipe_detail.html", ctx)


def _memory_domain_entry_dict(
    entry,
    drilldown_url: str,
    items_count: int = 0,
    required_count: int = 0,
    in_stack_is_local: bool | None = None,
) -> dict:
    """Adapt a ResourceEntry (memory_domain) → template entry dict.

    Always renders a meta line (`N items · K required` — even `0 items`)
    and a description fallback so seeded canonical domains without an
    admin-authored description don't render as half-empty cards.

    Auto-membership: see ``_data_package_entry_dict``'s docstring — this
    dict's ``in_stack`` key mirrors ``entry.materialized`` (local-download
    state), not raw stack membership (always True post auto-membership).
    """
    meta = f"{items_count} item{'s' if items_count != 1 else ''}"
    if required_count:
        meta += f" · {required_count} required"
    description = domain_description(entry.description, entry.name)
    return {
        "id": entry.id,
        "name": entry.name,
        "description": description,
        "icon": entry.icon or "🎯",
        "color": entry.color or "#e0f2fe",
        # v50: see _data_package_entry_dict for the cover_image_url contract.
        "cover_image_url": getattr(entry, "cover_image_url", None),
        # v51: status surfaces as the cover-corner pill. Memory Domains
        # have no per-card category (the domain IS the category).
        "status": getattr(entry, "status", None) or "prod",
        "category": None,
        "requirement": entry.requirement,
        "in_stack": getattr(entry, "materialized", False),
        # #1206: says OUT LOUD what the line above did quietly. Under
        # auto-membership `in_stack` no longer means "in the caller's
        # stack" — every granted resource already is — it means "a local
        # copy exists". The card macro cannot infer that from the key
        # name, so it read the old meaning and invited you to "Add to
        # stack" a package listed under My Stack.
        #
        # Gated on the membership mode rather than hardcoded True. Under the
        # classic subscribe model `in_stack` means membership again, and the
        # flag would have the card offer "Remove local copy" for a control
        # that actually unsubscribes — the user loses ACCESS believing they
        # are freeing disk. Consumers that do not re-point the key omit the
        # flag and keep the old wording; classic is one of them.
        "in_stack_is_local": _resolve_in_stack_is_local(in_stack_is_local),
        "meta": meta,
        # The same fact as a NUMBER — see `table_count` on the package dict.
        "items_count": items_count,
        "tags": [],
        "drilldown_url": drilldown_url,
        "footer_left": (f"View {items_count} item{'s' if items_count != 1 else ''} →" if items_count else "Open →"),
    }


@router.get("/corporate-memory", response_class=HTMLResponse)
async def corporate_memory(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Curated Memory web view — any authenticated user.

    v49 (Task 8.4): the top-level page is a Browse of memory domains
    using the shared `_stack_card.html` macro; the per-item richness
    (votes, contributors, tags, edit, dismiss) moves to /memory/d/<slug>
    (Task 8.5). The admin review queue lives separately at
    /admin/corporate-memory behind require_admin.

    Gating matches the underlying ``/api/memory/*`` endpoints, which
    already run on ``get_current_user`` — CLI / agent flows that POST a
    knowledge item or read ``/api/memory`` work for any authenticated
    user, so the web view does too. Admin-only affordances on this page
    (the pending-review banner) stay gated server-side: ``is_admin_view``
    zeroes ``pending_review_count`` for non-admins.
    """
    from app.resource_types import ResourceType
    from app.services.stack_resolver import StackResolver

    # Memory has its own named page once the switch is on — unconditionally,
    # unlike the Library-band redirect below: that one only fires when the
    # band would hold a row, because an EMPTY band disappears and would
    # otherwise strand the caller here with nothing saying where the page
    # went. /memory has its own empty state for exactly that case, so the
    # guard the band redirect needs is not needed here (design doc §3.4).
    if get_named_browse_destinations_enabled():
        return RedirectResponse(url="/memory", status_code=302)

    # Rail: the Library's Memory band IS this page now (counts, add-to-stack,
    # the empty-domain rule all moved there — spec 2026-08-12). 302, not 308,
    # so a later layout flip is not cached permanently. Topnav serves the
    # frozen pre-redesign page below, untouched.
    if get_ui_layout() == "rail":
        # ...but ONLY when that band will actually contain a row for this
        # caller. The band drops a granted domain whose known item count is
        # zero unless the mandate is `required`, so a caller with no grants —
        # or only empty optional ones — would land on a Library with no Memory
        # band and nothing saying where the page went. `/apps` already guards
        # its twin redirect this way; asymmetry there was the finding.
        # Anything unreadable counts as "redirect" rather than stranding the
        # caller here: the band renders rows without counts when the count
        # read fails, so it is the surface with more to say, not less.
        try:
            _c = memory_domains_repo().count_items_by_domain()
        except Exception:
            _c = None
        try:
            _band_has_row = any(
                _c is None or _c.get(e.id, (0, 0))[0] > 0 or e.requirement == "required"
                for e in StackResolver(conn).browse(user["id"], ResourceType.MEMORY_DOMAIN)
            )
        except Exception:
            _band_has_row = True
        if _band_has_row:
            return RedirectResponse(url="/library?section=memory_domain", status_code=302)

    resolver = StackResolver(conn)
    domains_repo = memory_domains_repo()
    repo = knowledge_repo()

    # Per-domain counts (items + required) computed once and indexed by id.
    dom_meta: dict[str, dict] = {}
    try:
        from app.api.memory import _is_privileged_viewer

        counts = domains_repo.count_items_by_domain(
            privileged=bool(_is_privileged_viewer(user, conn)),
            viewer_email=user.get("email"),
        )
        for d in domains_repo.list(limit=10000):
            items_count, required_count = counts.get(d["id"], (0, 0))
            dom_meta[d["id"]] = {
                "items_count": items_count,
                "required_count": required_count,
                "slug": d["slug"],
            }
    except Exception as e:
        logger.warning("could not enumerate memory_domains: %s", e)

    is_admin_view = is_user_admin(user["id"], conn)

    # Stack-membership mode — same fork as /catalog (spec
    # 2026-08-07-default-chrome-ux-parity): classic (default) restores the
    # pre-redesign behavior verbatim (admin god-mode Browse, full granted
    # list); auto-membership browses grant-scoped for everyone (auditing
    # lives at /admin/data-packages) and reshapes Browse to addable-only.
    # For MY STACK we always call the resolver — admins who POST
    # /api/stack/subscribe expect to see those subscriptions in their
    # stack tab.
    from app.instance_config import get_stack_auto_membership

    auto_membership = get_stack_auto_membership()
    if is_admin_view and not auto_membership:
        browse_entries = resolver.browse_admin(user["id"], ResourceType.MEMORY_DOMAIN)
    else:
        browse_entries = resolver.browse(user["id"], ResourceType.MEMORY_DOMAIN)
    stack_entries = resolver.stack(user["id"], ResourceType.MEMORY_DOMAIN)

    # Required-first grouping mirrors /catalog (first-demo feedback);
    # under auto-membership it applies to BOTH grids — see /catalog's
    # ``_req_first_key`` comment — while classic keeps the pre-redesign
    # contract (Browse only).
    def _req_first_key(e):
        return (0 if e.requirement == "required" else 1, e.name or "")

    browse_entries = sorted(browse_entries, key=_req_first_key)
    if auto_membership:
        stack_entries = sorted(stack_entries, key=_req_first_key)

    # Catalog reshape (auto-membership only): every granted domain is
    # already in_stack=True there, so the Browse grid — "things you can
    # ADD" — only shows entries NOT already in the caller's stack. Classic
    # renders the full granted set, pre-redesign style.
    addable_entries = [e for e in browse_entries if not e.in_stack] if auto_membership else browse_entries

    def _adapt(e):
        meta = dom_meta.get(e.id, {})
        slug = meta.get("slug")
        return _memory_domain_entry_dict(
            e,
            drilldown_url=f"/memory/d/{slug}" if slug else f"/corporate-memory#{e.id}",
            items_count=meta.get("items_count", 0),
            required_count=meta.get("required_count", 0),
        )

    # Hide empty domains from the user-facing browse list — a domain with
    # zero items has nothing for an analyst to opt-into. Admins manage
    # empty placeholders from /admin/corporate-memory#domains. Required
    # domains (items_count == 0 but still mandated) stay visible so the
    # mandate is honored even if the items were just deleted.
    def _has_content(e):
        meta = dom_meta.get(e.id, {})
        return meta.get("items_count", 0) > 0 or e.requirement == "required"

    entries = [_adapt(e) for e in addable_entries if _has_content(e)]
    stack_entries_adapted = [_adapt(e) for e in stack_entries if _has_content(e)]

    # Pending banner contract (issue #176) — admin-only, counts items in
    # status='pending'. Kept identical to the legacy route so the page test
    # (test_corporate_memory_page.py) keeps passing.
    pending_count = 0
    if is_admin_view:
        try:
            pending_count = repo.count_items(statuses=["pending"])
        except Exception:
            pending_count = 0

    ctx = _build_context(
        request,
        user=user,
        entries=entries,
        stack_entries=stack_entries_adapted,
        pending_review_count=pending_count,
        is_km_admin=is_admin_view,
    )
    return templates.TemplateResponse(request, "corporate_memory.html", ctx)


@router.get("/memory/d/{slug}", response_class=HTMLResponse)
async def memory_domain_detail(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Per-domain drill-down — header + per-item richness (Task 8.5).

    Preserves the full per-item affordance set from the legacy /corporate-
    memory page: votes, contributors, tags, category/source/required
    badges, dismiss/undismiss, mark-personal toggle, admin edit link.
    """
    from app.auth.access import can_access
    from app.resource_types import ResourceType
    from app.services.stack_resolver import StackResolver

    domains_repo = memory_domains_repo()
    repo = knowledge_repo()
    domain = domains_repo.get_by_slug(slug)
    if not domain:
        raise HTTPException(status_code=404, detail="memory_domain_not_found")
    if not (
        is_user_admin(user["id"], conn) or can_access(user["id"], ResourceType.MEMORY_DOMAIN.value, domain["id"], conn)
    ):
        raise HTTPException(status_code=403, detail=f"not_shared:memory domain:{domain['name']}")

    source_hint = request.query_params.get("source", "direct")
    try:
        usage_repo().emit_server_event(
            event_type="memory_domain.view",
            user_id=user["id"],
            username=user.get("email") or user["id"],
            props={"slug": slug, "source": source_hint},
        )
    except Exception:
        logger.warning("usage_events emit failed for memory_domain.view")

    resolver = StackResolver(conn)
    effective_required = resolver.is_required(user["id"], ResourceType.MEMORY_DOMAIN, domain["id"])
    in_stack = effective_required or user_stack_subscriptions_repo().is_subscribed(
        user["id"], ResourceType.MEMORY_DOMAIN.value, domain["id"]
    )

    # Hydrate items with votes + contributors + dismissed-by-me + tags.
    summaries = domains_repo.list_items_of_domain(domain["id"], limit=10000)
    dismissed_set = set(repo.list_dismissed_ids(user["id"])) if user.get("id") else set()
    items: list[dict] = []
    required_count = 0
    for s in summaries:
        it = repo.get_by_id(s["id"])
        if not it:
            continue
        if it.get("is_required"):
            required_count += 1
        votes = repo.get_votes(it["id"])
        it["upvotes"] = votes["upvotes"]
        it["downvotes"] = votes["downvotes"]
        it["dismissed_by_me"] = it["id"] in dismissed_set
        # Contributor avatars from source_user (single contributor today).
        su = (it.get("source_user") or "").strip()
        if su:
            name = su.split("@", 1)[0]
            parts = [p for p in name.replace(".", " ").replace("_", " ").split() if p]
            if len(parts) >= 2:
                initials = (parts[0][0] + parts[1][0]).upper()
            elif parts:
                initials = parts[0][:2].upper()
            else:
                initials = name[:2].upper()
            it["contributors_display"] = [{"name": name, "initials": initials}]
        else:
            it["contributors_display"] = []
        items.append(it)

    # Sort: required first, then by created_at desc (stable + predictable).
    items.sort(
        key=lambda r: (
            not r.get("is_required"),
            -((r.get("created_at") or 0).timestamp() if hasattr(r.get("created_at") or 0, "timestamp") else 0),
        )
    )
    # Tag user with is_admin flag for template-side admin affordances.
    user_render = dict(user)
    user_render["is_admin"] = is_user_admin(user["id"], conn)

    # Follow-up prompts (spec 2026-09-16 §2.2) — one bulk read, `[]` per item
    # on a DuckDB-backed instance; a mined row's evidence counts only for admins.
    from app.api.memory import _attach_follow_ups

    _attach_follow_ups(items, include_evidence=bool(user_render["is_admin"]))

    ctx = _build_context(
        request,
        user=user_render,
        domain=domain,
        items=items,
        required_count=required_count,
        effective_requirement="required" if effective_required else "available",
        in_stack=in_stack,
        # Where the visitor came from, so the hero's back link returns THERE
        # rather than always to the memory listing (the Library links in with
        # ?source=library). Same value the view event already carries.
        source=source_hint,
    )
    return templates.TemplateResponse(request, "memory_domain_detail.html", ctx)


#: The three audiences the local-dev switch can render as. `None` is the
#: caller's real one — an admin looking at their own instance.
#: Every dimension of the landing that the local-dev switch can force, plus
#: ``admin`` — which is the REAL view and therefore inert, kept because it is a
#: legible thing to type and the switch used to emit it.
#:
#: These COMPOSE: ``?preview=`` takes a comma-separated list, because the
#: states worth reviewing are combinations. A single-value switch could show
#: "member" or "first visit" but never a member's first visit, and never a
#: member on an instance with nothing registered — eight distinct states behind
#: four names, with the useful half unreachable.
DEV_PREVIEW_MODES = ("member", "admin", "empty", "newcomer", "tools")

#: Rendered in this order whatever order they arrive in, so one state has one
#: URL and the switch can highlight itself.
_DEV_PREVIEW_ORDER = ("empty", "member", "newcomer", "tools")


def _dev_preview_tokens(value: str | None) -> tuple[str, ...]:
    """The forced dimensions in ``value``, canonically ordered.

    Templates get this as ``dev_preview_on`` and test it with ``in``, which is
    an exact match — a substring test against the joined string would be one
    rename away from ``"member" in "remembered"``.
    """
    if not value:
        return ()
    parts = {p.strip() for p in value.split(",")}
    return tuple(t for t in _DEV_PREVIEW_ORDER if t in parts)


def _dev_preview_enabled() -> bool:
    """Whether the audience switch may render at all.

    Gated on LOCAL_DEV_MODE, under which the whole auth layer is already
    bypassed — so this adds no reachable surface to a real deployment, and on
    any instance without it the parameter is inert rather than half-honoured.
    """
    from app.auth.dependencies import is_local_dev_mode

    return is_local_dev_mode()


def _resolve_dev_preview(request: Request) -> str | None:
    """Which state this render is pretending to be in, or None.

    A canonical comma-joined string of the recognized tokens — unrecognized
    ones are dropped rather than half-honoured, so a typo renders the real
    view instead of a state nobody designed. Read it with
    ``_dev_preview_tokens`` (or the templates' ``dev_preview_on``); the string
    itself is for the switch's own labels and URLs.

    Changes only what is RENDERED. No authority, no grant and no repo read is
    faked, which is why it must never be read as a role-switcher: an admin
    previewing `member` still has every permission they had.
    """
    if not _dev_preview_enabled():
        return None
    raw = request.query_params.get("preview")
    if not raw:
        return None
    known = {p.strip() for p in raw.split(",")} & set(DEV_PREVIEW_MODES)
    # `admin` is the real view; it forces nothing, so it normalizes away.
    forced = _dev_preview_tokens(",".join(known))
    return ",".join(forced) or None


#: A chat session id as the citation panel's door writes it — the shape
#: `chat_sessions.id` actually takes, and nothing else. This is the whole
#: sanitisation of `?from_chat=`, and it is a whitelist for a reason: the
#: parameter decides where a Back link points, so anything looser is an
#: open-redirect surface on every detail page at once. Nothing about a URL is
#: accepted here — not a path, not a host, not a scheme — only an id, which
#: the server then builds the one link out of itself.
_CHAT_RETURN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _chat_return(request: Request) -> dict[str, str] | None:
    """Where a detail page opened FROM the chat's citation panel goes Back to.

    A citation chip opens the thing it names beside the answer (#2258); the
    panel's foot is a door to that thing's own page. Landing there and
    pressing Back used to drop the reader in the Library — a place they had
    never been, in a session they were in the middle of. The door carries
    `?from_chat=<session id>` and this turns it into the one link that means
    "the conversation I came from".

    ``None`` for every other visit, which leaves the page's own back link
    exactly as it was.
    """
    # `getattr`, because `_chrome_ctx` is documented as serving pages
    # "rendered from a minimal context" and is called with request stubs that
    # carry only what the page under test needs (see
    # tests/test_prompts_divergence.py's `_FakeRequest`). A chrome key that
    # demands a full Request turns every such caller into a 500.
    params = getattr(request, "query_params", None)
    raw = (params.get("from_chat") if params else None) or ""
    if not _CHAT_RETURN_ID_RE.match(raw):
        return None
    return {"href": f"/chat?session={quote(raw)}", "label": "Back to the conversation"}


def _wallet_nav_enabled(user: dict | None) -> bool:
    try:
        from app.auth.access import wallet_page_visible

        return wallet_page_visible(user)
    except Exception:
        logger.warning("wallet nav visibility could not be resolved", exc_info=True)
        return False


def _chrome_ctx(request: Request, user: dict | None) -> dict:
    """Single owner of every chrome-level template-context key (#996).

    Routes that render ``base_ds.html``/``base_page.html`` MUST spread this
    in — otherwise the navbar, theme, branding, and url helpers render empty
    (the studio pages regressed on exactly this: no top menu, no styling).
    ``_build_context`` composes this same dict for its (heavier) pages, so a
    chrome key only ever needs to be added HERE to reach both — see its
    docstring. ``is_admin`` is deliberately NOT a chrome key: unlike the keys
    below, it isn't needed by the shared header/rail (which reads
    ``session.user.is_admin`` instead) and most ``_build_context`` callers
    compute it themselves (often reusing a request-scoped ``conn``); adding
    it here would silently grant it to every page and cost an extra,
    cache-less ``is_user_admin()`` lookup none of them asked for. The one
    ``_chrome_ctx`` page whose *own* template reads top-level ``is_admin``
    (``/admin/studio/{domain}``) sets it explicitly, the same way
    ``_build_context`` callers do.
    """
    # Local-dev audience preview, resolved ONCE for every page that renders
    # chrome. It used to live in the /chat route, which is why the switch only
    # worked there — the parameter was inert everywhere else, so following a
    # link out of /chat silently dropped you back to the admin view.
    _preview = _resolve_dev_preview(request)
    return {
        "request": request,
        "user": _flex(user) if user else _FlexDict(),
        # Chrome, because every detail page's back link reads it and none of
        # them should have to ask for it.
        "chat_return": _chat_return(request),
        "dev_preview": _preview,
        # The same answer as a list, for `in` tests in templates. The rail used
        # to compare `dev_preview != 'member'`, which silently stopped
        # suppressing the admin surfaces the moment the switch learned to
        # compose ("member,newcomer" is != "member").
        "dev_preview_on": list(_dev_preview_tokens(_preview)),
        # The switch is chrome, so whether to render it is chrome's business.
        # LOCAL-DEV-ONLY here; the admin half of the rule is enforced in
        # `_dev_preview.html`, against the `session.user.is_admin` this dict
        # already carries — `_chrome_ctx` deliberately does not compute
        # `is_admin` (see the docstring above: an uncached lookup on every
        # page nobody asked for), and the partial gets the answer for free.
        #
        # This used to read `_preview is not None or _dev_preview_enabled()`,
        # whose first clause cannot be true without the second —
        # `_resolve_dev_preview` returns None unless dev mode is on — so it
        # was dead, and it made the expression look like it had a second way
        # to become available.
        "dev_preview_available": _dev_preview_enabled(),
        "now": datetime.now,
        "get_flashed_messages": lambda **kw: [],
        "url_for": lambda endpoint, **kw: _url_for_shim(endpoint, **kw),
        "session": _FlexDict({"user": user}) if user else _FlexDict(),
        "home_route": _resolved_home_route(),
        "instance_name": get_instance_name(),
        "instance_brand": get_instance_brand(),
        "instance_brand_short": get_instance_brand_short(),
        "workspace_dir": get_workspace_dir_name(),
        "workspace_launcher_word": get_workspace_launcher_word(),
        "instance_theme": get_instance_theme(),
        # Nav-chrome variant ("rail" default | "topbar") — independent of the
        # frozen `ui_layout` knob (see get_ui_layout()'s docstring). Set here,
        # not only in _build_context, same reasoning as instance_theme above:
        # this dict is composed into _build_context's context too (#996), so
        # a chrome-consuming template gets the key on every page that renders
        # chrome, not only the heavier _build_context ones.
        "nav_style": get_nav_style(),
        # Resolved to a ready-to-use `<link rel="icon">` href (env/YAML
        # value as-is for a data:/absolute URL, otherwise static_url()-
        # wrapped) — see get_instance_favicon(). Set here, not duplicated in
        # _build_context, same as instance_brand/instance_theme above: this
        # dict is composed into _build_context's context too (#996).
        "instance_favicon": get_instance_favicon(),
        "home_automode": {"show": get_home_automode_visibility()},
        "custom_scripts": get_custom_scripts(),
        # Set here too (not only in _build_context) so the Studio nav link
        # survives on pages that render via _chrome_ctx — including the studio
        # pages themselves and the command palette.
        "can_studio": get_studio_enabled(),
        # The three surfaces retired alongside Studio in the admin cleanup.
        # Same rule as can_studio: the hard gate is on each route, these only
        # decide whether an ENTRY POINT is drawn (the admin sidebar's `when`
        # rows, the rail's News item, the palette). Set here rather than only
        # in _build_context so the palette on a _chrome_ctx page agrees with
        # the palette everywhere else.
        "can_news": get_news_enabled(),
        "can_knowledge_digests": get_knowledge_digests_ui_enabled(),
        "can_contribute_skill": get_contribute_skill_enabled(),
        # The Moderation & Trust hub, retired on the same pattern: its three
        # zones each have a better door already in the column (Submissions,
        # Marketplaces, and verification's own switch), so the page was a
        # landing spot for links you can reach directly.
        "can_store_moderation": get_store_moderation_enabled(),
        # Publishing external apps — off by default, and its page 404s when it
        # is off, so the row goes with it.
        "can_data_apps": _data_apps_nav_enabled(),
        # "Artifacts" rail entry visibility (plan Task 11) — same
        # read-live-not-cached rule as can_data_apps above; the hard gate is
        # each `/artifacts*` page route's own redirect-to-`/` when the
        # switch is off.
        "can_artifacts": _artifacts_nav_enabled(),
        "can_wallet": _wallet_nav_enabled(user),
        # "Report a problem" rail/user-menu entry + dialog — issue reports
        # are a Postgres-only table pair (A3 PG-first ratchet), so a
        # DuckDB-backed instance shows no button rather than one that 501s.
        "can_report_issue": _issue_reporting_available(),
        "can_user_memory": _chat_user_memory_nav_enabled(user),
        # "My agents" nav entry visibility — instance-level toggle, mirrors
        # can_studio (the hard gate lives on the /agents route + the API
        # routers, this only hides the entry point).
        "can_agent_profiles": get_agent_profiles_enabled(),
        # How many of this caller's agent runs are waiting on them — a failed
        # run, or (later) one that asked a question. Server-rendered onto the
        # rail's Agents row so it is right in the FIRST paint: the whole point
        # of the badge is that a nightly failure finds you, and a badge that
        # only appears after a fetch settles is one you can miss on the way
        # past. `agent_activity_attention` is 0 whenever it cannot be answered
        # (agent profiles off, `agent_runs` unavailable, or the read failing) —
        # a badge that cannot be trusted to be right is worse than none.
        "agent_attention_count": _agent_attention_count(user),
        "can_notifications": _notifications_nav_enabled(user),
        "notifications_unread_count": _notifications_unread_count(user),
        # MCP connector surface visibility (#1024), same reason as
        # can_agent_profiles above — set independently here so it survives on
        # every _chrome_ctx page too.
        "can_mcp_connector_ui": get_mcp_connector_ui_enabled(),
        # Marketplace / Data Packages / Memory rail rows — off by default:
        # the three sections are Library bands, not separate destinations,
        # and were rendering unconditionally for every signed-in caller.
        # Set here (not only in _build_context) so a _chrome_ctx-only page
        # agrees with every other rail render.
        "rail_library_bands": get_rail_library_bands_enabled(),
        # Named browse destinations — Marketplace, Data Packages, Memory and
        # Activity center as their own rail rows/pages instead of Library
        # bands (or a hidden profile-menu page). Wins over `rail_library_
        # bands` in the template: with both on, the band rows would just
        # duplicate these. Set here (not only in _build_context), same
        # reasoning as `rail_library_bands` above.
        "named_browse_destinations": get_named_browse_destinations_enabled(),
        # Same `config` object as _build_context — templates read
        # config.INSTANCE_NAME in <title> blocks and the header logo, which
        # rendered empty on _chrome_ctx pages ("Studio — " title).
        "config": _config_proxy(),
        # Same visibility rule as _build_context — the shared header hides
        # the Chat nav link when this key is missing/False, so skipping it
        # here made the link vanish on every _chrome_ctx page (/admin/studio*).
        "can_chat": _compute_can_chat(request, user),
    }


# ---------------------------------------------------------------------------
# Hosted data apps — /apps web UI (Task 12)
# ---------------------------------------------------------------------------
#
# A DEDICATED router, not routes on the main ``router`` above. The ingress
# proxy (``app/api/data_apps_proxy.py``) registers
# ``GET /apps/{slug}`` (redirect to trailing slash) and
# ``GET/POST/... /apps/{slug}/{path:path}`` (the actual proxy), and
# ``app/main.py`` includes ``data_apps_proxy_router`` BEFORE the main
# ``web_router``. Starlette matches routes in registration-list order, not
# by specificity, so a literal ``/apps/detail/{slug}`` living on the main
# ``router`` would never be reached: the proxy's ``{path:path}`` catch-all
# matches ``/apps/detail/<slug>`` first (slug="detail", path="<slug>").
# ``apps_web_router`` is included in ``app/main.py`` BEFORE
# ``data_apps_proxy_router`` specifically so these two literal routes win
# that match race; the bare ``GET /apps`` (list page) route doesn't
# actually collide with anything (both proxy routes require at least one
# path segment after ``apps``), but it lives here too for locality.
apps_web_router = APIRouter(tags=["web-data-apps"])

# State -> `.badge--*` accent modifier (design-system vocabulary, see
# style-custom.css's "Badges — accent vocabulary" block). `created` and
# `stopped` get the neutral base `.badge` (no modifier) — nothing to
# highlight, they're just "not currently running".
_STATE_BADGE_CLASS = {
    "running": "badge--success",
    "deploying": "badge--info",
    "sleeping": "badge--warn",
    "error": "badge--danger",
}


def _state_badge_class(state: str) -> str:
    return _STATE_BADGE_CLASS.get(state, "")


@apps_web_router.get(
    f"{LEGACY_MIRROR_PREFIX}/apps",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@apps_web_router.get("/apps", response_class=HTMLResponse)
async def data_apps_list_page(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """List the hosted data apps the caller may view.

    Reuses ``app.api.data_apps``'s own serializer/visibility helpers (no
    parallel RBAC/shape logic) — server-rendered, matching the other
    inventory-style pages (``studio_index``, ``admin_marketplaces``) rather
    than a client-side ``fetch('/api/data-apps')``.

    When the feature is disabled, renders an empty-state note instead of
    404ing — the nav item is already hidden via ``data_apps_enabled()``, so
    a direct hit here (bookmark, typed URL) should explain why nothing is
    here rather than look like a broken link.
    """
    from app.api.data_apps import _can_view, _serialize
    from src.repositories import data_apps_repo, users_repo

    enabled = feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False)
    # Rail: the apps inventory lives in the Library's Artifacts band now —
    # data apps sit among the caller's artifacts (spec 2026-08-12, revised:
    # rows keep type_key=data_app for the Type facet, but Files is their
    # home). Redirect ONLY when the Library will actually show the caller an
    # app row (the same grant-scoped visibility the Library band applies —
    # owner or granted, no admin god-mode): a caller with nothing visible
    # would land on a Library whose band never rendered, with nothing
    # explaining where the inventory went, so they keep this page's
    # explicit empty state instead (Devin review on this PR). Feature off →
    # same reasoning, page renders its explanatory note. 302, not 308
    # (layout/visibility flips must not be cached).
    if enabled and get_ui_layout() == "rail" and not is_legacy_mirror_path(request.url.path):
        from app.resource_types import ResourceType

        # Same grant-scoped visibility as the Library band (owner or explicit
        # grant, no admin god-mode) — the redirect must predict exactly what
        # the band will render, or an admin with nothing of their own would
        # bounce onto a Library with no app rows. The grant set is fetched
        # ONCE, exactly as the band fetches it (`_granted_ids` in
        # `library_page`) — a per-row `has_explicit_grant` call here was one
        # grant lookup per registered app on every /apps hit (Devin review
        # on PR #1278).
        try:
            _app_grants = set(
                resource_grants_repo().list_resource_ids_for_user(user["id"], ResourceType.DATA_APP.value)
            )
        except Exception as e:
            logger.warning("/apps: could not resolve data-app grants: %s", e)
            _app_grants = set()
        _visible_any = any(
            r.get("state") != "linked_hidden" and (r["owner_user_id"] == user["id"] or r["slug"] in _app_grants)
            # `limit=100000`, matching the Library band. The repo's default
            # cap is 1000 and it is applied in SQL BEFORE the ownership/grant
            # filter, so on a large instance an owner's older app drops out of
            # this predicate while the band would still list it — the redirect
            # would strand exactly the person it exists to forward.
            for r in data_apps_repo().list(include_drafts=False, limit=100000)
        )
        if _visible_any:
            # ``data_app`` is its own band (see `_SECTION_LABELS`); apps only
            # lived in Files before that split. Pointing here at Files sent an
            # Apps caller to a section that is not theirs — invisible while
            # the page named nothing, and wrong the moment it names the entry.
            return RedirectResponse(url="/library?section=data_app", status_code=302)

    cfg = get_data_apps_config()
    apps: list[dict] = []
    if enabled:
        u_repo = users_repo()
        # `linked_hidden` = a linked app that disappeared upstream (row +
        # grants kept for lossless re-link). The API list/detail/PATCH
        # surfaces already exclude it — mirror that here so a granted user
        # doesn't keep seeing an "Open ↗" onto a dead external URL.
        rows = [
            r
            for r in data_apps_repo().list(include_drafts=False)
            if r.get("state") != "linked_hidden" and _can_view(user, r)
        ]
        for row in rows:
            serialized = _serialize(row, cfg)
            owner = u_repo.get_by_id(row["owner_user_id"])
            serialized["owner_email"] = (owner or {}).get("email") or row["owner_user_id"]
            serialized["badge_class"] = _state_badge_class(row["state"])
            apps.append(serialized)

    return templates.TemplateResponse(
        request,
        "data_apps.html",
        {**_chrome_ctx(request, user), "apps": apps, "data_apps_feature_enabled": enabled},
    )


@apps_web_router.get(
    f"{LEGACY_MIRROR_PREFIX}/apps/detail/{{slug}}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@apps_web_router.get("/apps/detail/{slug}", response_class=HTMLResponse)
async def data_app_detail_page(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Detail page for a single hosted data app.

    Metadata + state render server-side; the logs `<pre>` and the
    Deploy/Stop buttons are client-side ``fetch`` calls against the existing
    control-plane API (``app/api/data_apps.py``) — this route only decides
    what to SHOW (``can_manage`` gates the mutating controls + the logs
    section, since ``GET .../logs`` is owner/Admin-only server-side too;
    hiding it for a viewer avoids a page-load fetch that would 403).
    """
    from app.api.data_apps import _can_view, _serialize
    from app.resource_types import ResourceType
    from app.services.library_sharing import visibility_for
    from src.repositories import data_apps_repo, users_repo

    row = data_apps_repo().get_by_slug(slug)
    # Same hidden-state 404 as the API's _get_row_or_404: a soft-deleted
    # linked row (gone upstream) must not render a detail page with a live
    # link onto a dead external URL.
    if not row or row.get("state") == "linked_hidden":
        raise HTTPException(status_code=404, detail="data_app_not_found")
    if not _can_view(user, row):
        raise HTTPException(status_code=403, detail=f"not_shared:data app:{row.get('name') or slug}")

    is_admin = is_user_admin(user["id"])
    is_owner = user["id"] == row["owner_user_id"]
    can_manage = is_owner or is_admin
    # A linked app's owner_user_id is a synthetic `system` row that never
    # matches a real visitor, so only Admin (never a "linked app owner")
    # gets the sharing control there — the same predicate `can_manage`
    # already encodes.
    can_share = can_manage

    owner = users_repo().get_by_id(row["owner_user_id"])
    serialized = _serialize(row)
    serialized["owner_email"] = (owner or {}).get("email") or row["owner_user_id"]
    serialized["badge_class"] = _state_badge_class(row["state"])

    return templates.TemplateResponse(
        request,
        "data_app_detail.html",
        {
            **_chrome_ctx(request, user),
            "app": serialized,
            "is_owner": is_owner,
            "is_admin": is_admin,
            "can_manage": can_manage,
            "can_share": can_share,
            "visibility": visibility_for(ResourceType.DATA_APP.value, slug),
        },
    )


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/me/memory-mining",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/me/memory-mining", response_class=HTMLResponse)
async def me_memory_mining(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """User-facing privacy control: opt in/out of having one's own session
    transcripts mined into shared corporate memory (design spec §4.4)."""
    return templates.TemplateResponse(request, "me_memory_mining.html", _chrome_ctx(request, user))


@router.get("/me/artifact-watches", response_class=HTMLResponse)
async def me_artifact_watches_page(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """A reader's artifact watches: their channels (Test, Pause, Remove),
    every artifact they watch, and a form for a new channel. A static shell —
    js/artifact_watch.js fetches everything from
    ``/api/me/artifact-watch-channels`` and ``/api/me/artifact-watches``."""
    if not _artifacts_nav_enabled():
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse(request, "me_artifact_watches.html", _chrome_ctx(request, user))


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/me/issues",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/me/issues", response_class=HTMLResponse)
async def me_issues_page(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """A reporter's own "Report a problem" filings — step 3 of the issue-
    reporting design, pulled forward on its own (see
    docs/superpowers/specs/2026-09-09-issue-reporting-step1-design.md).

    The page itself is a static shell: list, filter and detail are all
    fetched client-side from the EXISTING JSON API (``GET /api/issues/mine``,
    ``GET /api/issues/{id}``, ``POST /api/issues/{id}/comments``) by
    ``issue_pages.js`` — no new REST surface. Gated the same way the rail's
    "Report a problem" button and dialog are: issue reports are a
    Postgres-only table pair (A3 PG-first ratchet), so a DuckDB-backed
    instance redirects home rather than rendering a page that fetches a
    501 on load. Also answers at ``/_legacy/me/issues`` — same mirror
    pattern as ``admin_issues_page`` below.
    """
    if not _issue_reporting_available():
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        request,
        "me_issues.html",
        {**_chrome_ctx(request, user), "support_tracker_categorizes": _support_tracker_categorizes()},
    )


#
# /admin/store/lint itself is flipped to the React shell (web/spa-routes.json,
# "spa": true); ``spa_router`` is registered before ``web_router`` (app/main.py)
# so it wins that path and this Jinja handler now only actually answers at
# /_legacy/admin/store/lint, the parity gates' reference rendering — same
# pattern as admin_mcp_sources_page above.
@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/store/lint",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/store/lint", response_class=HTMLResponse)
async def store_lint_admin_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Curator view of advisory skill-lint findings (#687).

    Findings are rendered server-side (grouped per entity); the page's JS only
    drives the "Audit now" and per-row Dismiss mutations against the admin lint
    API. Dismissed findings are hidden unless ``?include_dismissed=true``.
    """
    include_dismissed = request.query_params.get("include_dismissed") == "true"
    repo = store_lint_repo()
    findings = repo.all_latest_findings(include_dismissed=include_dismissed)
    entities = store_entities_repo()
    groups: list[dict] = []
    by_entity: dict[str, dict] = {}
    for f in findings:
        eid = f["entity_id"]
        group = by_entity.get(eid)
        if group is None:
            ent = entities.get(eid)
            group = {
                "entity_id": eid,
                "name": (ent or {}).get("name") or eid,
                "type": (ent or {}).get("type") or "skill",
                "findings": [],
            }
            by_entity[eid] = group
            groups.append(group)
        group["findings"].append(f)
    return templates.TemplateResponse(
        request,
        "admin_store_lint.html",
        {
            **_chrome_ctx(request, user),
            "groups": groups,
            "last_run": repo.last_run(),
            "include_dismissed": include_dismissed,
        },
    )


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/issues",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/issues", response_class=HTMLResponse)
async def admin_issues_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """The issue-report queue across every reporter — step 3 of the issue-
    reporting design, pulled forward on its own (see ``/me/issues`` above and
    docs/superpowers/specs/2026-09-09-issue-reporting-step1-design.md).

    Same static-shell shape as ``/me/issues``: list, filter, detail, reply,
    resolve and clearing a report's external-tracker link all run against the
    EXISTING JSON API (``GET /api/admin/issues``, ``GET /api/issues/{id}``,
    ``POST /api/issues/{id}/comments``, ``POST
    /api/admin/issues/{id}/resolve``, ``POST
    /api/admin/issues/{id}/unlink-external``) via ``issue_pages.js`` in its
    admin mode — no new REST surface. Same Postgres-only gate as
    ``/me/issues``: a DuckDB-backed instance redirects home rather than
    rendering a queue that would 501 on load.
    """
    if not _issue_reporting_available():
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        request,
        "admin_issues.html",
        {
            **_chrome_ctx(request, user),
            "support_tracker_categorizes": _support_tracker_categorizes(),
            "support_mirror_gap": _support_mirror_gap(),
        },
    )


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/studio",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/studio", response_class=HTMLResponse)
async def studio_index(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Studio landing page — a card grid linking to every authoring domain.

    When Studio is enabled, available to all signed-in users (same gate as
    ``/admin/studio/{domain}``, not admin-only — most domains route non-admins
    through the suggestions queue instead of blocking them outright); when the
    instance-level toggle is off, every viewer is redirected home.
    Registered as a static path
    alongside (and before) ``/admin/studio/{domain}`` so it does not fall
    through to the dynamic domain matcher.
    """
    if not get_studio_enabled():
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        request,
        "admin_studio_index.html",
        {
            **_chrome_ctx(request, user),
            "domains": list(STUDIO_DOMAINS.values()),
            "is_admin": is_user_admin(user["id"], conn),
        },
    )


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/studio/suggestions",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/studio/suggestions", response_class=HTMLResponse)
async def studio_suggestions_admin(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Admin moderation queue for authoring-studio suggestions.

    Registered BEFORE ``/admin/studio/{domain}`` so the static ``suggestions``
    path wins over the dynamic domain matcher. A React build exists for this
    page (``web/src/routes/admin/studio/suggestions.tsx``) but its
    ``web/spa-routes.json`` entry stays ``spa: false``, so this Jinja handler
    is still what answers `/admin/studio/suggestions` in production; the
    ``/_legacy`` mirror above is the pre-flip parity target every other route
    in the manifest already carries (`test_spa_role_parity.py` forces every
    manifest entry to ``spa: True`` and diffs it against this same handler).
    Redirect is an explicit 302, matching the SPA shell's own guard
    (`GUARDS["studio"]`, `app/web/spa.py`) rather than `RedirectResponse`'s
    307 default, so the two twins' status codes agree.
    """
    if not get_studio_enabled():
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(request, "admin_studio_suggestions.html", _chrome_ctx(request, user))


@router.get("/admin/studio/{domain}", response_class=HTMLResponse)
async def studio(
    domain: str,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Authoring-agent studio — available to all signed-in users while the
    instance-level Studio toggle is on (off → redirect home).

    A generic form-based builder with an embedded assistant panel. The domain
    config (``app/web/studio.py``) drives the fields, the chat profile, and the
    create endpoint, so all five authoring agents share one surface. Most
    domains: admins create directly, non-admins submit a suggestion to the
    moderation queue (the page renders the right action via ``is_admin``).
    Domains with ``submit_directly=True`` (e.g. the Skill Builder) skip the
    queue entirely — everyone posts straight to ``endpoint``, which runs its
    own guardrail/review pipeline instead.
    """
    if not get_studio_enabled():
        return RedirectResponse("/")
    spec = get_studio_domain(domain)
    if spec is None:
        raise HTTPException(status_code=404, detail="unknown studio domain")
    return templates.TemplateResponse(
        request,
        "admin_studio.html",
        {
            **_chrome_ctx(request, user),
            "domain": spec,
            "profile_slug": spec.profile,
            # Not a chrome key (see _chrome_ctx's docstring) — this page's own
            # template is the one place that needs it, so it's set here.
            "is_admin": is_user_admin(user["id"]),
        },
    )


def _simulate_preview_ctx(request: Request) -> dict | None:
    """Who the admin came here to fix, when they arrived from the person lens.

    The Access page's person lens links out with `?from=simulate&user=<id>`,
    and a page that understands it can show "← Back to preview: Jane" and a
    "Re-check Jane →" return link — a closed loop, instead of dropping the
    person the moment you leave the audit.

    This lived inline in the data-package route, so the package page was the
    only destination that closed the loop; the memory link was a one-way exit
    with no way back at all. Resolved server-side to a name plus their groups
    so the banner can say "Jane — Everyone, product-team" rather than echoing
    a uuid. An unknown or garbage id resolves to None and the page renders
    normally — the banner is chrome, never a 500.

    Also backs `/admin/corporate-memory`'s own arrival banner, which is why
    this Request-coupled wrapper stays here rather than moving whole into
    `app.services.package_overview` — the pure lookup
    (`resolve_simulate_preview_ctx`) lives there and both callers share it.
    """
    if request.query_params.get("from") != "simulate":
        return None
    return resolve_simulate_preview_ctx(request.query_params.get("user") or "")


def _access_group_ctx(request: Request) -> dict | None:
    """Which group the admin was reading, when they arrived from Access.

    The sibling of :func:`_simulate_preview_ctx` for the *group* lens. That
    one closes the loop for a person — "← Back to preview: Jane" plus a
    "Re-check Jane →" return link — and the group lens had no equivalent, so
    a package opened while filtered to one group fell through to the
    hard-coded "← Packages" back link and rendered its Sharing block for
    every group the package reaches. The admin had narrowed to one group and
    the page showed them three.

    Same contract as its sibling: resolved server-side to a name so the
    banner can say "Finance" rather than echoing a uuid, and an unknown or
    garbage id resolves to None so the page renders normally — the banner is
    chrome, never a 500. The pure lookup is
    `app.services.package_overview.resolve_access_group_ctx`.
    """
    if request.query_params.get("from") != "access":
        return None
    return resolve_access_group_ctx(request.query_params.get("group") or "")


@router.get("/admin/corporate-memory", response_class=HTMLResponse)
async def corporate_memory_admin(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Curated Memory review queue — admin-only.

    The governance surface paired with the user-facing ``/corporate-memory``
    page: pending items awaiting review, contradictions, duplicate
    candidates, and the audit trail. Reached from the Admin nav dropdown.
    """
    repo = knowledge_repo()
    pending = repo.list_items(statuses=["pending"], limit=100)
    all_items = repo.list_items(limit=10000)
    status_counts = {}
    for item in all_items:
        s = item.get("status", "unknown")
        status_counts[s] = status_counts.get(s, 0) + 1

    # Contradictions tab is server-rendered (no JS fetch on this tab — see
    # admin_corporate_memory.html). Fetch the unresolved set and enrich each
    # entry with the title/sensitivity of both sides so the template doesn't
    # need to re-query per row.
    contradictions = repo.list_contradictions(resolved=False)
    item_lookup = {it["id"]: it for it in all_items}
    for c in contradictions:
        for side in ("item_a_id", "item_b_id"):
            base = item_lookup.get(c.get(side)) or {}
            target = "item_a" if side == "item_a_id" else "item_b"
            c[target] = {
                "title": base.get("title", ""),
                "content": base.get("content", ""),
                "domain": base.get("domain"),
                "sensitivity": base.get("sensitivity"),
                "status": base.get("status"),
                "hidden": base.get("is_personal", False),
            }

    # Duplicate-candidate badge count (issue #62) — unresolved relations only.
    duplicates_count = repo.count_relations(relation_type="likely_duplicate", resolved=False)

    # Mandate-form audience picker needs RBAC user_groups, not the
    # `corporate_memory.groups` YAML section — those are unrelated.
    # Template expects an array of {name, members_count} so it can render
    # `<option value="group:<name>">` rows in the per-item mandate form;
    # the previous shape (`{}` from the YAML config) crashed renderItemCard
    # with "GROUPS.map is not a function" the moment any pending item rendered.
    _groups_repo = user_groups_repo()
    _members_repo = user_group_members_repo()
    user_groups_for_ui = [
        {"name": g["name"], "members_count": _members_repo.count_members(g["id"])} for g in _groups_repo.list_all()
    ]

    # Existing-value pools for the per-item edit form pickers. Before, Category /
    # Audience / Tags were free-text required inputs — admins had to remember the
    # exact category slug or audience expression, and tags couldn't be discovered.
    # We surface what's already in the store as `<datalist>` suggestions (Category
    # / Tags) and a `<select>` (Audience built from RBAC groups) without losing
    # free-text entry for fresh values.
    edit_categories = sorted({i.get("category") for i in all_items if i.get("category")})
    edit_tags = sorted({t for i in all_items for t in (i.get("tags") or []) if t})

    knowledge_json_exists = (
        Path(os.environ.get("DATA_DIR", "./data")) / "corporate-memory" / "knowledge.json"
    ).exists()

    # "How detection works" panel (#1957 interim hotfix): read live so the
    # panel names the two kill-switches' CURRENT state, the same
    # corporate_memory.sources.session_transcripts config
    # VerificationProcessor.process_session reads fresh on every run.
    from app.instance_config import get_corporate_memory_config

    _cm_config = get_corporate_memory_config() or {}
    session_transcripts_config = (_cm_config.get("sources") or {}).get("session_transcripts") or {}

    ctx = _build_context(
        request,
        user=user,
        pending_items=pending,
        session_transcripts_config=session_transcripts_config,
        stats={
            "total": len(all_items),
            "by_status": status_counts,
            "pending": len(pending),
            "pending_count": status_counts.get("pending", 0),
            "approved_count": status_counts.get("approved", 0),
            # v49: 'mandatory' as a status is gone — count items with the
            # ``is_required`` flag set instead. ``status_counts`` is built off
            # the status column so it can never produce a 'mandatory' bucket
            # again; project from the items list directly.
            "mandatory_count": sum(1 for i in all_items if i.get("is_required") is True),
            "knowledge_count": len(all_items),
            "contradictions": len(contradictions),
            "duplicates": duplicates_count,
        },
        groups=user_groups_for_ui,
        edit_categories=edit_categories,
        edit_tags=edit_tags,
        contradictions=contradictions,
        audit_entries=[],
        knowledge_json_exists=knowledge_json_exists,
        preview_ctx=_simulate_preview_ctx(request),
    )
    return templates.TemplateResponse(request, "admin_corporate_memory.html", ctx)


@router.get("/activity-center")
async def activity_center_redirect():
    """Legacy URL — redirect to /admin/activity."""
    return RedirectResponse(url="/admin/activity", status_code=308)


@router.get("/admin/activity", response_class=HTMLResponse)
async def admin_activity(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Unified observability page — KPI cards, faceted filter bar, full
    audit_log table with sort/search/saved-views. All data loads
    client-side from /api/admin/observability/* + /api/admin/activity."""
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "activity_center.html", ctx)


@router.get("/setup", response_class=HTMLResponse)
async def setup_page(
    request: Request,
    user: dict | None = Depends(get_optional_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Setup instructions for the local agent (CLI + Claude Code).

    Single unified flow for everyone — admin-vs-analyst is no longer a
    layout branch. The marketplace + plugins block appears iff the
    caller has plugin grants in `resource_grants` (resolved inside
    `compute_default_agent_prompt`).

    When an admin override is saved, the override replaces the
    auto-generated setup_instructions output everywhere (both the
    /setup page display and the dashboard clipboard CTA). When no
    override is set, the live default from
    setup_instructions.resolve_lines() is used.
    """
    from jinja2 import TemplateError

    from src.prompt_render import make_prompt_env
    from src.welcome_template import _sanitize_banner_html, compute_default_agent_prompt

    base_url = str(request.base_url).rstrip("/")

    # Determine the script text: override (Jinja2-rendered) or live default.
    # The override is per-instance, applies to every caller — admins who set
    # an override are opting into the exact text they wrote. #622: resolution
    # honors the install prompt's source_mode toggle (editor DB override vs a
    # git-bound IWT file).
    from src.initial_workspace import resolve_prompt

    override_content, _mode = resolve_prompt("install", conn)
    if override_content:
        # Admin override — render Jinja2 placeholders server-side.
        # {server_url} and {token} survive because Jinja2 only processes
        # double-brace {{ }} syntax; single-brace {x} pass through unchanged.
        try:
            from src.welcome_template import build_context as _build_banner_ctx

            # Security audit F4: a non-sandboxed Environment lets an app-Admin's
            # install-prompt override execute arbitrary Python at render time
            # (SSTI → RCE on the FastAPI host). make_prompt_env() returns a
            # SandboxedEnvironment that blocks unsafe attribute/builtin access so
            # a payload like {{ cycler.__init__.__globals__[...] }} raises. The
            # SAME override is rendered by src/welcome_template.py and the
            # welcome/prompts preview endpoints — all route through the shared
            # factory so no sibling path is left unsandboxed.
            env = make_prompt_env()
            template = env.from_string(override_content)
            ctx_vars = _build_banner_ctx(user=user, server_url=base_url)
            setup_script_text = _sanitize_banner_html(template.render(**ctx_vars))
        except (TemplateError, Exception) as exc:
            logger.warning("setup_page: override render failed (%s); falling back to default", exc)
            setup_script_text = compute_default_agent_prompt(
                conn,
                user=user,
                server_url=base_url,
            )
    else:
        setup_script_text = compute_default_agent_prompt(
            conn,
            user=user,
            server_url=base_url,
        )

    # Split for the legacy setup_instructions_lines list variable that the
    # Jinja2 partial (_claude_setup_instructions.jinja) uses.
    setup_instructions_lines = setup_script_text.split("\n")

    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        server_url=base_url,
        agnes_version=os.environ.get("AGNES_VERSION", "dev"),
        banner_html="",  # no separate banner — the script IS the content
        # Override both variables so the partial and the JS array stay in sync.
        setup_instructions_lines=setup_instructions_lines,
        setup_script_text=setup_script_text,
    )
    return templates.TemplateResponse(request, "install.html", ctx)


_WEB_CSRF_COOKIE = "web_csrf"


def _get_or_mint_web_csrf(request: Request) -> str:
    """Double-submit CSRF token for state-changing web form POSTs (F2).

    Reuses the caller's existing ``web_csrf`` cookie value when present so
    several open tabs keep working; otherwise mints a fresh random token. The
    issuing page must set the cookie via :func:`_set_web_csrf_cookie` on the
    same response that embeds the token in the form / page JS.
    """
    return request.cookies.get(_WEB_CSRF_COOKIE) or secrets.token_urlsafe(32)


def _set_web_csrf_cookie(response: Response, request: Request, token: str) -> None:
    """Set the ``web_csrf`` double-submit cookie (HttpOnly, SameSite=Strict)."""
    response.set_cookie(
        _WEB_CSRF_COOKIE,
        token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/",
    )


def _refresh_web_csrf_cookie(response: Response, request: Request, token: str) -> None:
    """Set the cookie only when the caller did not already have one.

    Used on REJECTION paths. Because the cookie is ``SameSite=Strict`` a
    cross-site POST arrives without it, so unconditionally setting it there
    would let any site rotate a signed-in admin's token and break the tabs
    they already have open — a nuisance the CSRF check itself is supposed to
    prevent, not create (review finding on #1142).
    """
    if request.cookies.get(_WEB_CSRF_COOKIE):
        return
    _set_web_csrf_cookie(response, request, token)


def _web_csrf_ok(request: Request, supplied: str) -> bool:
    """True when the supplied token matches the ``web_csrf`` cookie (F2).

    A cross-site attacker cannot read the cookie, so cannot forge a matching
    hidden form field / ``X-CSRF-Token`` header; ``compare_digest`` keeps the
    comparison timing-safe. Compared as UTF-8 bytes: the str overload raises
    TypeError on non-ASCII input, and both values are caller-controlled.
    """
    cookie_token = request.cookies.get(_WEB_CSRF_COOKIE, "")
    return (
        bool(supplied)
        and bool(cookie_token)
        and secrets.compare_digest(supplied.encode("utf-8"), cookie_token.encode("utf-8"))
    )


@router.get("/auth/logout", response_class=HTMLResponse)
async def logout_page(request: Request, user: dict | None = Depends(get_optional_user)):
    """Logout CONFIRMATION page (no state change) — issue #1675.

    The Logout menu item used to be a plain ``GET`` link to ``/login``,
    which neither cleared the ``access_token`` cookie nor ended the session
    — it just LOOKED like sign-out (the app happily reopened on the next
    visit). Ending a session is a mutation, so it cannot happen on a GET
    (security playbook #10, F2); this route only renders a confirm form
    with a double-submit CSRF token. The actual cookie-clear + server-side
    revocation is :func:`logout_submit` (POST) — same GET-confirms /
    POST-mutates shape this codebase already uses for :func:`slack_bind` /
    :func:`slack_bind_confirm`.

    An already-signed-out visitor has nothing to confirm — straight to
    ``/login``.
    """
    if user is None:
        return RedirectResponse(url="/login", status_code=302)

    csrf_token = _get_or_mint_web_csrf(request)
    ctx = _build_context(request, user=user, csrf_token=csrf_token)
    response = templates.TemplateResponse(request, "logout.html", ctx)
    _set_web_csrf_cookie(response, request, csrf_token)
    return response


@router.post("/auth/logout", response_class=HTMLResponse)
async def logout_submit(
    request: Request,
    csrf_token: str = Form(""),
    user: dict | None = Depends(get_optional_user),
):
    """End the session — clear the cookie AND revoke it server-side.

    Issue #1675 (clear the browser's ``access_token`` cookie) and #1676
    (revoke the token so a copy captured before logout — a synced browser
    profile, host malware, a shared machine — stops working too, not only
    the browser that clicked Logout) land together: a client-side-only fix
    leaves every other copy of the token valid for the rest of its 30-day
    ``exp``.

    Requires the double-submit ``web_csrf`` token minted by the GET
    confirmation above (F2) — a state-changing action reachable from a menu
    item on every page must not fire on ambient cookie auth alone, the same
    reasoning the F2 security review applied to :func:`slack_bind_confirm`.
    """
    if not _web_csrf_ok(request, csrf_token):
        raise HTTPException(status_code=403, detail="csrf_check_failed")

    if user is not None:
        try:
            from src.repositories import users_repo

            users_repo().revoke_sessions(user["id"])
        except Exception:
            # Best-effort: clearing the browser's own cookie below is the
            # primary contract of "logout" and must complete even if the
            # DB-backed revocation write fails (e.g. a brief outage).
            logger.exception("session revocation failed on logout for user %s", user.get("id"))

    from app.auth.public_url import cookie_secure
    from app.instance_config import session_cookie_domain

    response = RedirectResponse(url="/login", status_code=303)
    # Must match the attributes every provider sets the cookie with
    # (google.py / microsoft.py / email.py / password.py / keboola.py) —
    # `domain` in particular, since session_cookie_domain() returns a
    # `.<parent-domain>` when data_apps.subdomain_base is configured and a
    # mismatched Domain attribute makes the deletion a silent no-op (#1675).
    response.delete_cookie(
        key="access_token",
        path="/",
        domain=session_cookie_domain(),
        secure=cookie_secure(request),
        httponly=True,
        samesite="lax",
    )
    return response


_SLACK_BIND_CSRF_COOKIE = "slack_bind_csrf"


@router.get("/slack/bind", response_class=HTMLResponse)
async def slack_bind(
    request: Request,
    code: str = "",
    user: dict | None = Depends(get_optional_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Render the Slack-identity binding CONFIRMATION page (no state change).

    Security audit F2: the actual bind used to happen on this GET, gated only by
    a ``SameSite=Lax`` auth cookie — a classic CSRF sink. An attacker who owns a
    Slack identity could DM the bot for a code, then send a logged-in victim
    ``/slack/bind?code=<attacker_code>``; the top-level GET rode the victim's
    cookie and bound the ATTACKER's Slack to the VICTIM's Agnes account
    (cross-user impersonation). This GET now only shows a confirm button that
    POSTs back with a per-request double-submit CSRF token; the redeem lives in
    :func:`slack_bind_confirm`.

    An unauthenticated visitor is bounced to sign-in and lands back here (``next=``).
    """
    if user is None:
        nxt = quote(f"/slack/bind?code={code}", safe="")
        return RedirectResponse(url=f"/login?next={nxt}", status_code=302)

    if not code:
        ctx = _build_context(request, user=user, conn=conn, bind_status="missing")
        return templates.TemplateResponse(request, "slack_bind.html", ctx)

    # Mint a double-submit CSRF token: same value in a cookie and the form. A
    # cross-site attacker cannot read the cookie, so cannot forge a matching
    # form field. The cookie is short-lived + SameSite=Strict.
    csrf_token = secrets.token_urlsafe(32)
    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        bind_status="confirm",
        bind_code=code.strip(),
        csrf_token=csrf_token,
    )
    response = templates.TemplateResponse(request, "slack_bind.html", ctx)
    response.set_cookie(
        _SLACK_BIND_CSRF_COOKIE,
        csrf_token,
        max_age=600,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/slack/bind",
    )
    return response


@router.post("/slack/bind", response_class=HTMLResponse)
async def slack_bind_confirm(
    request: Request,
    code: str = Form(""),
    csrf_token: str = Form(""),
    user: dict | None = Depends(get_optional_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Redeem a Slack binding code — the only state-changing bind path (F2).

    Requires a valid double-submit CSRF token (form field must equal the
    ``slack_bind_csrf`` cookie set by the GET confirmation page). Auth-gated so
    the bind completes only for the signed-in Agnes account.
    """
    if user is None:
        return RedirectResponse(url="/login", status_code=302)

    cookie_token = request.cookies.get(_SLACK_BIND_CSRF_COOKIE, "")
    if (
        not code
        or not csrf_token
        or not cookie_token
        # UTF-8 bytes: the str overload of compare_digest raises TypeError on
        # non-ASCII input, and the form field is caller-controlled.
        or not secrets.compare_digest(csrf_token.encode("utf-8"), cookie_token.encode("utf-8"))
    ):
        ctx = _build_context(request, user=user, conn=conn, bind_status="csrf")
        resp = templates.TemplateResponse(request, "slack_bind.html", ctx, status_code=400)
        resp.delete_cookie(_SLACK_BIND_CSRF_COOKIE, path="/slack/bind")
        return resp

    from services.slack_bot.binding import (
        BindingThrottled,
        redeem_verification_code,
    )

    status = "missing"
    try:
        ok = redeem_verification_code(conn, user_email=user["email"], code=code.strip())
        status = "ok" if ok else "invalid"
    except BindingThrottled:
        status = "throttled"
    except Exception:
        logger.exception("slack bind redeem failed")
        status = "error"

    ctx = _build_context(request, user=user, conn=conn, bind_status=status)
    resp = templates.TemplateResponse(request, "slack_bind.html", ctx)
    resp.delete_cookie(_SLACK_BIND_CSRF_COOKIE, path="/slack/bind")
    return resp


# ---------------------------------------------------------------------------
# Read-only view-as — see app/auth/view_as.py for the mechanism and its threat
# model, and app/middleware/view_as_readonly.py for the read-only guard.
#
# Deliberately web routes, not `/api/*`: this is browser chrome that needs an
# interactive session and a CSRF token, and the REST×CLI×MCP coverage rule
# would otherwise push it toward an agent-invokable tool. An MCP tool that can
# re-point whose eyes the caller is looking through is the same class of
# privilege-escalation seam the standing exemptions in CONTRIBUTING.md name for
# credential provisioning — so there is no CLI command and no MCP tool for it,
# by design rather than by omission.
# ---------------------------------------------------------------------------


@router.post("/admin/view-as")
async def view_as_enter(
    request: Request,
    user_id: str = Form(""),
    csrf_token: str = Form(""),
    next: str = Form(""),
    return_to: str = Form(""),
    user: dict = Depends(require_admin),
):
    """Begin a read-only view-as session for ``user_id``.

    POST-only and CSRF-gated (``web_csrf`` double-submit, the
    :func:`slack_bind_confirm` shape): a mode change reachable from a menu
    item must not fire on ambient cookie auth alone — security playbook §10,
    which this repo learned from a GET that bound an attacker's Slack identity
    to a victim's account.

    ``Depends(require_admin)`` is the gate. It also makes the mode
    non-nestable for free: while a view-as is active the caller is not an
    admin (``app.auth.access.is_user_admin`` answers False for the narrowed
    subject), so re-entering requires exiting first — and the read-only guard
    refuses this very POST anyway.
    """
    if not _web_csrf_ok(request, csrf_token):
        raise HTTPException(status_code=403, detail="csrf_check_failed")

    from app.auth.dependencies import non_interactive_credential_kind

    credential = non_interactive_credential_kind(request)
    if credential is not None:
        # A PAT/service token has no browser to show a banner in and no
        # cookie jar to exit with — the mode would be invisible state on an
        # automation credential.
        raise HTTPException(status_code=403, detail="view_as_requires_interactive_session")

    from app.auth.view_as import binding_is_possible

    if not binding_is_possible(request.cookies.get("access_token")):
        # Every consumer binds the ticket to the caller's own credential, so a
        # request with no bindable credential would get a cookie that is inert
        # for its whole lifetime — and the mode's only exit control lives in
        # the banner that inert cookie never renders. The failure mode was not
        # "the mode does not start": it was a button that set a cookie,
        # redirected to the Library, and left the admin looking at an ordinary
        # page with no banner and no way back. Refuse before setting anything.
        raise HTTPException(status_code=403, detail="view_as_requires_interactive_session")

    target_id = (user_id or "").strip()
    if not target_id:
        raise HTTPException(status_code=400, detail="user_id is required")
    if target_id == str(user["id"]):
        raise HTTPException(status_code=400, detail="view_as_self")

    target = users_repo().get_by_id(target_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if not bool(target.get("active", True)):
        raise HTTPException(status_code=400, detail="view_as_inactive_user")

    from app.auth.public_url import cookie_secure
    from app.auth.view_as import VIEW_AS_COOKIE, safe_internal_path, sign_ticket
    from src.audit_helpers import log_safe

    # `next` is where the mode OPENS (the page whose answer differs most
    # between two people); `return_to` is where exiting comes BACK to. Two
    # fields because they are two different pages, and collapsing them is the
    # bug this pair replaced: the banner's exit form could only ever offer the
    # page it was rendering on, so leaving dropped the admin wherever they had
    # stopped browsing — as themselves, with the person they were
    # investigating forgotten. The origin rides the signed ticket instead.
    ticket = sign_ticket(
        viewer_user_id=str(user["id"]),
        viewer_email=str(user.get("email") or ""),
        target_user_id=str(target["id"]),
        target_email=str(target.get("email") or ""),
        return_to=return_to,
    )

    log_safe(
        user_id=str(user["id"]),
        action="view_as.start",
        resource=f"user:{target['id']}",
        params={"target_user_id": str(target["id"])},
        result="success",
    )
    # The artifacts reader host keeps its own session and cannot see this
    # mode start; tell it, so a reader session this admin already holds is
    # re-issued (as the viewed-as person) instead of answering as the admin.
    from app.artifacts.reader_auth import note_view_as_change

    note_view_as_change(str(user["id"]))

    destination = safe_internal_path(next, "/")
    response = RedirectResponse(url=destination, status_code=303)
    response.set_cookie(
        VIEW_AS_COOKIE,
        ticket,
        httponly=True,
        secure=cookie_secure(request),
        samesite="strict",
        path="/",
        # No max_age/expires on purpose: the ticket dies with the browser
        # session, and its own signed timestamp expires it well before that.
    )
    # Guarantee the banner's exit form has a token to submit even if the
    # caller reached here without one in their jar.
    _refresh_web_csrf_cookie(response, request, _get_or_mint_web_csrf(request))
    return response


@router.post("/admin/view-as/exit")
async def view_as_exit(
    request: Request,
    csrf_token: str = Form(""),
):
    """End a read-only view-as session — clear the ticket cookie, nothing else.

    The one path ``ViewAsReadOnlyMiddleware`` lets through as a non-GET while
    the mode is active, so it is deliberately the smallest handler in the
    file: it reads no target, writes no state, and touches exactly one cookie.

    It mounts **no auth dependency**, and that is the point rather than an
    oversight. ``get_current_user`` resolves to the TARGET while the mode is
    on, so ``require_admin`` would 403 the very person trying to leave and
    ``get_optional_user`` would hand back an identity that is not the actor's.
    The caller is instead identified by the HttpOnly, server-signed ticket
    itself, and the action is gated by the same ``web_csrf`` double-submit
    token as every other state-changing web POST — a cross-site page can read
    neither.
    """
    from app.auth.public_url import cookie_secure
    from app.auth.view_as import (
        VIEW_AS_COOKIE,
        return_path,
        session_matches_viewer,
        verify_ticket,
    )
    from src.audit_helpers import log_safe

    if not _web_csrf_ok(request, csrf_token):
        raise HTTPException(status_code=403, detail="csrf_check_failed")

    # The ticket alone is a BEARER string — `verify_ticket` checks signature
    # and expiry, nothing about who is holding it. Writing the audit row off
    # that alone let anyone with a leaked ticket value forge a `view_as.end`
    # entry against the real admin: `active_ticket()` is never stamped for
    # such a request (the middleware's own binding check refuses to engage),
    # so `apply_view_as_attribution` sees no active ticket and leaves the
    # forged `user_id` in place. Bind it to the caller's own session, the same
    # check the middleware and the auth layer each already make — now one
    # shared definition rather than a rule kept in three places.
    ticket = verify_ticket(request.cookies.get(VIEW_AS_COOKIE))
    if ticket is not None and session_matches_viewer(request.cookies.get("access_token"), ticket):
        log_safe(
            user_id=ticket.viewer_user_id,
            action="view_as.end",
            resource=f"user:{ticket.target_user_id}",
            params={"target_user_id": ticket.target_user_id},
            result="success",
        )
    if ticket is not None:
        # Same as on entry: the reader-host session minted during the mode
        # must not outlive it. Only a validly signed ticket reaches here, and
        # the only effect is a fresh sign-in on the reader host.
        from app.artifacts.reader_auth import note_view_as_change

        note_view_as_change(ticket.viewer_user_id)

    # Back to where the admin STARTED, not to the page they happened to stop
    # on: they left the Access page to answer a question about one person, so
    # returning them to that page with that person still picked is the only
    # landing that finishes the errand. The destination comes from the signed
    # ticket (`return_path`), which is also why this route no longer takes a
    # `next` field — it mounts no auth dependency, so a form-supplied redirect
    # target was the one attacker-influenced value it had.
    destination = return_path(ticket)
    response = RedirectResponse(url=destination, status_code=303)
    response.delete_cookie(
        VIEW_AS_COOKIE,
        path="/",
        secure=cookie_secure(request),
        httponly=True,
        samesite="strict",
    )
    return response


@router.get("/install", response_class=HTMLResponse)
async def install_redirect(request: Request):
    """Backwards-compat redirect: /install → /setup (302).

    Using 302 (temporary) rather than 301 (permanent) so browsers/proxies
    don't cache indefinitely — if the path ever changes again, cached 301s
    require manual cache clearing to recover.
    """
    return RedirectResponse(url="/setup", status_code=302)


# ---------------------------------------------------------------------------
# Store + My AI Stack — community marketplace + per-user composition page.
# ---------------------------------------------------------------------------


def _builder_llm_ready() -> bool:
    """Whether a builder turn could reach a model, without building a client.

    ``stub_enabled()`` counts as ready: the stub answers every turn, which is
    what the page needs to know. Never raises — a page must render whatever
    the config says.
    """
    try:
        from app.api.builder_core import stub_enabled

        if stub_enabled():
            return True
        from connectors.llm import llm_configured

        return llm_configured()
    except Exception:  # noqa: BLE001 - any failure here means "assume not configured"
        return False


def _guardrail_thresholds() -> dict[str, int]:
    """Live admin-configurable thresholds surfaced into the upload UI.

    Each render reads the current value so the disclosure / counter /
    examples-table copy stays in lock-step with the
    /admin/server-config patch — no app restart required.
    """
    from app.instance_config import (
        get_guardrails_min_body_chars,
        get_guardrails_min_command_description_chars,
        get_guardrails_min_description_chars,
        get_guardrails_min_distinct_words,
    )

    return {
        "min_description_chars": get_guardrails_min_description_chars(),
        "min_command_description_chars": get_guardrails_min_command_description_chars(),
        "min_distinct_words": get_guardrails_min_distinct_words(),
        "min_body_chars": get_guardrails_min_body_chars(),
    }


@router.get("/store/new", response_class=HTMLResponse)
async def store_new(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    from src.store_categories import STORE_CATEGORIES
    from src.store_naming import TITLE_ACRONYMS, sanitize_username

    try:
        owner_username = sanitize_username(user.get("email") or "")
    except ValueError:
        owner_username = ""
    from app.instance_config import get_guardrails_enabled, get_guardrails_llm_provider_ready

    _guardrails_enabled = get_guardrails_enabled()
    ctx = _build_context(
        request,
        user=user,
        categories=list(STORE_CATEGORIES),
        guardrail=_guardrail_thresholds(),
        title_acronyms=TITLE_ACRONYMS,
        owner_username=owner_username,
        guardrails_enabled=_guardrails_enabled,
        guardrails_llm_ready=_guardrails_enabled and get_guardrails_llm_provider_ready(),
    )
    return templates.TemplateResponse(request, "store_upload.html", ctx)


@router.get("/store/examples", response_class=HTMLResponse)
async def store_examples(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Examples of well-formed flea-market submissions.

    Linked from the content-guardrail rejection banner so a submitter
    whose bundle failed review can see what 'good' looks like
    side-by-side with the rule that bit them.
    """
    ctx = _build_context(request, user=user, guardrail=_guardrail_thresholds())
    return templates.TemplateResponse(request, "store_examples.html", ctx)


@router.get("/marketplace/flea/{entity_id}/edit", response_class=HTMLResponse)
async def store_edit(
    entity_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Edit page for a flea-market entity (v37 edit feature).

    Owner or admin only. Pre-fills metadata + lets the submitter
    optionally upload a new bundle (creates v<N+1>). Skipping the
    bundle field updates only metadata. Edit is blocked while a
    prior version is under review — the form surfaces a banner and
    disables Save in that case (the API gate also enforces 409
    server-side).
    """
    from app.auth.access import is_user_admin
    from src.store_categories import STORE_CATEGORIES

    entity = store_entities_repo().get(entity_id)
    if not entity:
        raise HTTPException(status_code=404, detail="entity_not_found")
    is_admin = is_user_admin(user["id"], conn)
    if entity["owner_user_id"] != user["id"] and not is_admin:
        # Same 404-no-leak as _enforce_visibility — strangers don't
        # learn of the entity's existence.
        raise HTTPException(status_code=404, detail="entity_not_found")

    pending_sub = None
    if entity.get("visibility_status") == "pending":
        latest = store_submissions_repo().latest_for_entity(entity_id)
        if latest and latest.get("status") in ("pending_inline", "pending_llm"):
            pending_sub = latest

    from src.store_naming import TITLE_ACRONYMS

    ctx = _build_context(
        request,
        user=user,
        entity=entity,
        is_admin=is_admin,
        is_owner=entity["owner_user_id"] == user["id"],
        categories=list(STORE_CATEGORIES),
        pending_sub=pending_sub,
        title_acronyms=TITLE_ACRONYMS,
        owner_username=entity.get("owner_username") or "",
        lint_findings=store_lint_repo().latest_findings(entity_id, include_dismissed=False),
    )
    return templates.TemplateResponse(request, "store_edit.html", ctx)


# Legacy /store/{id}, /store, and /my-ai-stack page surfaces all
# removed. The unified /marketplace?tab=flea + /marketplace?tab=my views
# replaced the listing pages, /marketplace/flea/{id} is the canonical
# detail surface, and /store/new (the upload wizard) survives as the
# only /store/* page route. Stale external bookmarks to the deleted
# pages 404 — accepted in dev-mode cleanup.


# ---------------------------------------------------------------------------
# Marketplace — unified browse + detail pages.
# ---------------------------------------------------------------------------


@router.get("/marketplace", response_class=HTMLResponse)
async def marketplace_listing(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The Marketplace — its own named destination when
    `named_browse_destinations` is on (design doc §3.2), folded into the
    Library when it is off.

    On: renders `library.html` narrowed to the `skill`/`plugin`/`agent`
    sections, with its own Verified/Community tab strip (real URLs,
    `?tab=verified|community` — see `_render_library`). `?tab=my`, the old
    My Stack tab, 302s onto this page's own "In stack only" toggle
    (`?stack=in_stack`) rather than being read as a trust tab, so an old
    link still lands on the equivalent state.

    Off: its two tabs were Browse and My Stack — "everything there is" and
    "what I have" — over store entities and curated plugins the Library
    already lists in full (`store_entities_repo().list(visibility_status=
    ['approved'])`, plus every granted `marketplace_plugin`). That is the
    same list under a second roof, and the tab pair is the same question
    the Library now asks of one list: `?tab=my` maps to `scope=mine` (the
    In stack segment) and the default browse tab to `scope=available` (the
    "Not in stack yet" filter), so an old link lands where it meant to.

    302 and the route stays registered, per the /corporate-memory, /apps and
    /stack retirements. Every detail and sub-route is untouched —
    `/marketplace/curated/{...}`, `/marketplace/flea/{id}`, the edit pages —
    because this folds the browse SHELL, not the store.
    """
    tab = (request.query_params.get("tab") or "").strip()
    if get_named_browse_destinations_enabled():
        if tab == "my":
            return RedirectResponse(url="/marketplace?stack=in_stack", status_code=302)
        return await _render_library(request, user, conn, destination=MARKETPLACE)
    target = "/library?scope=mine" if tab == "my" else "/library?scope=available"
    return RedirectResponse(url=target, status_code=302)


@router.get("/data-packages", response_class=HTMLResponse)
async def data_packages_listing(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Data packages — its own named destination when
    `named_browse_destinations` is on (design doc §3.3): governed
    `data_package` rows plus the `recipe` rows that run on them, narrowed
    out of the Library the same way Marketplace is. 302 to the equivalent
    Library band when the switch is off, matching /corporate-memory and
    /apps's own conditional-retirement shape — except unconditional, since
    this route did not exist before the switch and so carries no bookmark
    to preserve.
    """
    if get_named_browse_destinations_enabled():
        return await _render_library(request, user, conn, destination=DATA_PACKAGES)
    return RedirectResponse(url="/library?section=data_package", status_code=302)


@router.get("/memory", response_class=HTMLResponse)
async def memory_listing(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Memory — its own named destination when `named_browse_destinations`
    is on (design doc §3.4): the `memory_domain` section, narrowed out of
    the Library the same way Marketplace and Data packages are. Distinct
    from `/corporate-memory`, the older per-item Memory browse, which now
    302s HERE (unconditionally) rather than to the Library band — see that
    route. Off: this route 302s to the Library band, same shape as the new
    `/data-packages` route above.
    """
    if get_named_browse_destinations_enabled():
        return await _render_library(request, user, conn, destination=MEMORY)
    return RedirectResponse(url="/library?section=memory_domain", status_code=302)


@router.get("/marketplace/flea/{entity_id}", response_class=HTMLResponse)
async def marketplace_flea_detail(
    request: Request,
    entity_id: str,
    from_source: str | None = Query(None, alias="from"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Pick the right detail template based on the entity type:
    plugins reuse the unified plugin layout; skills / agents render the
    item-detail layout (matches curated nested skill / agent).

    Visibility (v32+): non-owner non-admin gets 404 on any non-approved
    entity. Owner + admin see the page with a quarantine banner + the
    owner-actions strip (Edit / Delete with locked variants).
    """
    from app.api.store import _enforce_visibility
    from app.auth.access import is_user_admin

    repo = store_entities_repo()
    # Owner/admin get a version-status decorated entity so the versions
    # card can gate the Restore button on past-version approval state
    # (#316). Plain viewers don't see the versions card at all, so the
    # cheaper plain get() suffices.
    base_entity = repo.get(entity_id)
    if not base_entity:
        raise HTTPException(status_code=404, detail="Entity not found")

    # Refuse early — same gate as the API + the asset endpoints. 404
    # (not 403) so the entity's existence isn't leaked.
    _enforce_visibility(base_entity, user, conn)

    is_owner = base_entity.get("owner_user_id") == user.get("id")
    is_admin = is_user_admin(user["id"], conn)

    entity = repo.get_with_version_approvals(entity_id) if (is_owner or is_admin) else base_entity

    # Pull the latest submission so the quarantine banner can render
    # the most recent verdict (inline_checks + llm_findings). v37:
    # always load for owner/admin, even when the entity itself is
    # approved at a prior version — under deferred promotion, a v2+
    # edit can leave the latest submission in `review_error` /
    # `blocked_llm` while the entity row stays approved. The banner
    # partial's gates (in `_quarantine_banner.html`) decide whether to
    # render; the handler just has to supply the data. Gating the
    # fetch on `visibility_status != 'approved'` silently hid the
    # failure from the owner — that was the regression #316 fixed.
    quarantine_sub = None
    if is_owner or is_admin:
        quarantine_sub = store_submissions_repo().latest_for_entity(entity_id)

    # v37: the Edit button locks while a submission is under review.
    edit_in_flight = bool(quarantine_sub and quarantine_sub.get("status") in ("pending_inline", "pending_llm"))

    # #1177: `hidden` means either "the author chose Private" or "guardrails
    # quarantined this", and only the submission history separates them. The
    # owner-actions strip used to read `hidden` as quarantine and lock Archive
    # — permanently, because a Private row never promotes off `hidden`. Resolve
    # it with the same predicate the API gate uses so the button and the
    # endpoint can never disagree.
    from app.api.store import is_own_unflagged_private

    own_private = is_own_unflagged_private(entity, user.get("id") or "")

    # The same verdict the DELETE endpoint reaches: an owner may withdraw an
    # upload that review has not objected to (`pending`, `review_error`).
    # Leaving the button disabled while the API allows the call is the same
    # bug one layer up — and the button is the only surface the author sees.
    # (Devin Review on #1263.)
    from app.api.store import entity_has_adverse_verdict

    owner_may_withdraw = (
        bool(entity.get("owner_user_id") and entity.get("owner_user_id") == (user.get("id") or ""))
        and entity.get("visibility_status") not in ("approved", "archived")
        and not entity_has_adverse_verdict(entity.get("id") or "")
    )

    # Hero cover, server-side — same helper the page's own detail XHR
    # (``flea_detail`` in app/api/marketplace.py) resolves its cover URL
    # through, so the browser's preload scanner sees the LCP image in the
    # initial HTML instead of waiting on that follow-up request.
    from app.api.store import entity_cover_url

    cover_image_url = entity_cover_url(entity)

    # v104 trust strip. `entity_owner_label` resolves the byline the same way
    # the card does (display name → email → username) so the detail page never
    # shows a kebab-case username where the grid showed a real name.
    from app.api.store import _resolve_owner_display
    from app.instance_config import get_store_verification_enabled

    entity_owner_label = _resolve_owner_display(entity["owner_user_id"]) or entity.get("owner_username") or "Someone"

    # Which Marketplace trust tab lists this entity — the same split
    # `_render_library` draws (organization publisher or verified → Verified,
    # everything else → Community), so the back link returns to that tab.
    marketplace_tab = (
        "verified"
        if (entity.get("publisher_kind") or "user") == "organization"
        or (entity.get("verification_state") or "none") == "verified"
        else "community"
    )

    common = dict(
        source="flea",
        marketplace_tab=marketplace_tab,
        entity=entity,
        entity_id=entity_id,
        is_owner=is_owner,
        is_admin=is_admin,
        entity_owner_label=entity_owner_label,
        store_verification_enabled=get_store_verification_enabled(),
        # v113: the same flag /library resolves, so this entity's detail page and
        # its Library row agree about whether the Community marker shows. They
        # previously could not: the detail page rendered only the two positive
        # claims and had no notion of the third.
        library_show_unverified_trust=feature_enabled(
            "library",
            "show_unverified_trust",
            env_var="AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST",
            default=_LIBRARY_TRUST_DEFAULT,
        ),
        quarantine_sub=quarantine_sub,
        edit_in_flight=edit_in_flight,
        own_private=own_private,
        owner_may_withdraw=owner_may_withdraw,
        # Where the visitor came from, so the detail page's back link can point
        # home to the right surface (e.g. ?from=skills → the Skill builder).
        from_source=from_source,
        cover_image_url=cover_image_url,
    )

    if entity["type"] == "plugin":
        ctx = _build_context(
            request,
            user=user,
            plugin_name=entity["name"],
            **common,
        )
        return templates.TemplateResponse(
            request,
            "marketplace_plugin_detail.html",
            ctx,
        )

    ctx = _build_context(
        request,
        user=user,
        kind=entity["type"],
        item_name=entity["name"],
        **common,
    )
    return templates.TemplateResponse(
        request,
        "marketplace_item_detail.html",
        ctx,
    )


@router.get(
    "/marketplace/curated/{marketplace_id}/{plugin_name}",
    response_class=HTMLResponse,
)
async def marketplace_curated_detail(
    request: Request,
    marketplace_id: str,
    plugin_name: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Server-renders only the shell — the page hydrates via
    ``GET /api/marketplace/curated/{slug}/{plugin}`` which carries the
    real RBAC guard. Direct URL access for users without the grant lands on
    a shell that 403s on the first XHR; UX-level the page renders an empty
    state and a back link."""
    ctx = _build_context(
        request,
        user=user,
        source="curated",
        marketplace_id=marketplace_id,
        plugin_name=plugin_name,
    )
    return templates.TemplateResponse(
        request,
        "marketplace_plugin_detail.html",
        ctx,
    )


@router.get(
    "/marketplace/curated/{marketplace_id}/{plugin_name}/skill/{skill_name}",
    response_class=HTMLResponse,
)
async def marketplace_curated_skill_detail(
    request: Request,
    marketplace_id: str,
    plugin_name: str,
    skill_name: str,
    user: dict = Depends(get_current_user),
):
    ctx = _build_context(
        request,
        user=user,
        source="curated",
        kind="skill",
        marketplace_id=marketplace_id,
        plugin_name=plugin_name,
        inner_name=skill_name,
    )
    return templates.TemplateResponse(
        request,
        "marketplace_item_detail.html",
        ctx,
    )


@router.get(
    "/marketplace/curated/{marketplace_id}/{plugin_name}/agent/{agent_name}",
    response_class=HTMLResponse,
)
async def marketplace_curated_agent_detail(
    request: Request,
    marketplace_id: str,
    plugin_name: str,
    agent_name: str,
    user: dict = Depends(get_current_user),
):
    ctx = _build_context(
        request,
        user=user,
        source="curated",
        kind="agent",
        marketplace_id=marketplace_id,
        plugin_name=plugin_name,
        inner_name=agent_name,
    )
    return templates.TemplateResponse(
        request,
        "marketplace_item_detail.html",
        ctx,
    )


@router.get(
    "/marketplace/flea/{entity_id}/skill/{skill_name}",
    response_class=HTMLResponse,
)
async def marketplace_flea_skill_detail(
    request: Request,
    entity_id: str,
    skill_name: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Inner skill detail page for a skill nested inside a flea plugin.

    Mirrors ``marketplace_curated_skill_detail`` but uses the standalone
    flea visibility gate (``_enforce_visibility``) — owner / admin see
    quarantined entities, everyone else gets 404 (entity existence not
    leaked).
    """
    from app.api.store import _enforce_visibility
    from app.auth.access import is_user_admin

    entity = store_entities_repo().get(entity_id)
    if not entity:
        raise HTTPException(status_code=404, detail="Entity not found")
    _enforce_visibility(entity, user, conn)
    is_owner = entity.get("owner_user_id") == user.get("id")
    is_admin = is_user_admin(user["id"], conn)

    from app.api.store import entity_cover_url

    cover_image_url = entity_cover_url(entity)

    ctx = _build_context(
        request,
        user=user,
        source="flea",
        kind="skill",
        entity_id=entity_id,
        plugin_name=entity["name"],
        inner_name=skill_name,
        entity=entity,
        is_owner=is_owner,
        is_admin=is_admin,
        cover_image_url=cover_image_url,
    )
    return templates.TemplateResponse(
        request,
        "marketplace_item_detail.html",
        ctx,
    )


@router.get(
    "/marketplace/flea/{entity_id}/agent/{agent_name}",
    response_class=HTMLResponse,
)
async def marketplace_flea_agent_detail(
    request: Request,
    entity_id: str,
    agent_name: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Inner agent detail page for an agent nested inside a flea plugin.

    Mirrors ``marketplace_flea_skill_detail``; kind="agent".
    """
    from app.api.store import _enforce_visibility
    from app.auth.access import is_user_admin

    entity = store_entities_repo().get(entity_id)
    if not entity:
        raise HTTPException(status_code=404, detail="Entity not found")
    _enforce_visibility(entity, user, conn)
    is_owner = entity.get("owner_user_id") == user.get("id")
    is_admin = is_user_admin(user["id"], conn)

    from app.api.store import entity_cover_url

    cover_image_url = entity_cover_url(entity)

    ctx = _build_context(
        request,
        user=user,
        source="flea",
        kind="agent",
        entity_id=entity_id,
        plugin_name=entity["name"],
        inner_name=agent_name,
        entity=entity,
        is_owner=is_owner,
        is_admin=is_admin,
        cover_image_url=cover_image_url,
    )
    return templates.TemplateResponse(
        request,
        "marketplace_item_detail.html",
        ctx,
    )


@router.get("/marketplace/guide/curated", response_class=HTMLResponse)
async def marketplace_guide_curated(
    request: Request,
    user: dict = Depends(get_current_user),
):
    ctx = _build_context(
        request,
        user=user,
        guide_title="Submit a skill or plugin to Curated Marketplace",
        guide_kind="curated",
    )
    return templates.TemplateResponse(request, "marketplace_guide.html", ctx)


@router.get("/marketplace/guide/flea", response_class=HTMLResponse)
async def marketplace_guide_flea(
    request: Request,
    user: dict = Depends(get_current_user),
):
    ctx = _build_context(
        request,
        user=user,
        guide_title="Upload to Flea Market",
        guide_kind="flea",
    )
    return templates.TemplateResponse(request, "marketplace_guide.html", ctx)


@router.get("/marketplace/format-guide", response_class=HTMLResponse)
async def marketplace_format_guide(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Render docs/curated-marketplace-format.md as a logged-in HTML page.

    The Markdown source is the canonical reference for upstream curators —
    living it next to docs/ in the repo means it's also discoverable on the
    public GitHub mirror, so an external maintainer can read it without
    needing an Agnes account. The web rendering exists for the in-product
    flow (link from /admin/marketplaces) and uses Python's ``markdown``
    library with the standard extensions for fenced code + tables.

    Auth: ``Depends(get_current_user)`` only — no admin requirement. The
    audience is "anyone authoring or reviewing a curated marketplace,"
    which is broader than admins and could include non-admin curators.
    """
    # markdown-it-py is already a transitive dep (rich → markdown-it-py),
    # so no new pinning is needed. Commonmark preset + the table extension
    # gives us fenced code blocks (rendered as <pre><code class="language-X">)
    # and GFM-style tables — enough to render the format guide cleanly.
    from pathlib import Path

    from markdown_it import MarkdownIt

    md_path = Path(__file__).resolve().parent.parent.parent / "docs" / "curated-marketplace-format.md"
    try:
        md_text = md_path.read_text(encoding="utf-8")
    except OSError:
        md_text = "# Format guide unavailable\n\nThe source markdown file is missing from this deployment."
    rendered = MarkdownIt("commonmark", {"breaks": False}).enable("table").render(md_text)
    ctx = _build_context(
        request,
        user=user,
        rendered_html=rendered,
    )
    return templates.TemplateResponse(
        request,
        "marketplace_format_guide.html",
        ctx,
    )


@router.get("/documentation/api", response_class=HTMLResponse)
async def documentation_api(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Render docs/api-reference.md as a logged-in HTML page.

    Same pattern and rationale as /marketplace/format-guide above: the
    Markdown source lives in docs/ so it's readable on the GitHub mirror;
    the web rendering is the in-product entry point (Admin menu →
    Documentation). Auth is ``get_current_user`` only — the audience is
    "anyone scripting against the API", which is broader than admins.
    Freshness is enforced by tests/test_api_docs_coverage.py, which fails
    CI when a public /api/* route is missing from the document.
    """
    from pathlib import Path

    from markdown_it import MarkdownIt

    from app.version import APP_VERSION

    md_path = Path(__file__).resolve().parent.parent.parent / "docs" / "api-reference.md"
    try:
        md_text = md_path.read_text(encoding="utf-8")
    except OSError:
        md_text = "# API reference unavailable\n\nThe source markdown file is missing from this deployment."
    rendered = MarkdownIt("commonmark", {"breaks": False}).enable("table").render(md_text)
    ctx = _build_context(
        request,
        user=user,
        rendered_html=rendered,
        app_version=APP_VERSION,
    )
    return templates.TemplateResponse(
        request,
        "documentation_api.html",
        ctx,
    )


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/documentation",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/documentation", response_class=HTMLResponse)
async def documentation_index(
    request: Request,
    q: str | None = None,
    user: dict = Depends(get_current_user),
):
    """The user guide shipped with this instance (``app/user_docs/``).

    Any authenticated user. Lists the pages whose feature is on here,
    grouped by section; ``?q=`` searches them with the same ranking as
    ``GET /api/documentation`` and ``agnes docs list TERM``. See
    ``app/documentation.py`` for the page format and the per-instance rules.
    Registered after ``/documentation/api`` so that page keeps its path.
    """
    from app import documentation

    brand = get_instance_brand_short()
    server_url = str(request.base_url).rstrip("/")

    def _card(page, snippet: str = "") -> dict:
        return {
            "slug": page.slug,
            "title": documentation.substitute(page.title, brand=brand, server_url=server_url),
            "summary": documentation.substitute(page.summary, brand=brand, server_url=server_url),
            "snippet": documentation.substitute(snippet, brand=brand, server_url=server_url),
        }

    query = (q or "").strip()[:200]
    results = (
        [_card(p, snip) for p, _score, snip in documentation.search(query, brand=brand, limit=50)] if query else []
    )
    sections = [
        (name, [_card(p) for p in pages]) for name, pages in documentation.sections(documentation.visible_pages())
    ]
    ctx = _build_context(request, user=user, query=query, results=results, sections=sections)
    return templates.TemplateResponse(request, "documentation.html", ctx)


@router.get("/documentation/{slug}", response_class=HTMLResponse)
async def documentation_page(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """One page of the user guide, rendered. 404 for an unknown slug or a
    page whose feature is switched off on this instance."""
    from app import documentation

    page = documentation.get_page(slug)
    if page is None:
        raise HTTPException(status_code=404, detail="Documentation page not found")
    brand = get_instance_brand_short()
    server_url = str(request.base_url).rstrip("/")

    def _sub(text: str) -> str:
        return documentation.substitute(text, brand=brand, server_url=server_url)

    sections = [
        (name, [{"slug": p.slug, "title": _sub(p.title)} for p in pages])
        for name, pages in documentation.sections(documentation.visible_pages())
    ]
    ctx = _build_context(
        request,
        user=user,
        doc_slug=page.slug,
        doc_title=_sub(page.title),
        doc_summary=_sub(page.summary),
        doc_section=page.section,
        rendered_html=documentation.render_html(documentation.page_markdown(page, brand=brand, server_url=server_url)),
        sections=sections,
    )
    return templates.TemplateResponse(request, "documentation_page.html", ctx)


@router.get("/admin", response_class=HTMLResponse)
async def admin_hub(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Admin dashboard — what needs the admin's attention, on landing.

    This page used to be a card grid of every /admin/* surface. Once the
    grouped sidebar shipped (`admin_nav.py`) the grid became a second copy of
    the navigation rendered beside the first, answering "where do I go" for a
    question the column already answered better. The sidebar is now the only
    admin navigation (the three API-doc links the grid carried moved into it
    as `ADMIN_NAV_DOCS`), and this page answers "what needs me?" instead.

    Only the "Needs you" zone — approval queues, all COUNT-shaped — resolves
    here. "Needs fixing" reads the unbounded audit/history tables and is
    fetched after first paint from /api/admin/dashboard/signals, so an
    instance with a large audit log doesn't pay for it on every render. Row
    inventory: `app/web/admin_signals.py`.
    """
    from app.services.admin_dashboard import resolve_journey, resolve_needs_you

    ctx = _build_context(
        request,
        user=user,
        needs_you=resolve_needs_you(),
        # Setup path + People/Data/Access gap cards — the "where am I, what's
        # next" layer in front of the two signal zones. Resolved inline: every
        # count is a cheap repo read (see resolve_journey's docstring).
        journey=resolve_journey(),
    )
    return templates.TemplateResponse(request, "admin_hub.html", ctx)


@router.get("/admin/linked-apps/new")
async def admin_linked_apps_builder(
    request: Request,
    user: dict = Depends(require_admin),
) -> RedirectResponse:
    """The old "new linked app" path. There is no separate create step any
    more — publishing apps is picking a connected server and reading its list
    — so this lands on the page that does it."""
    return RedirectResponse("/admin/linked-apps", status_code=302)


@router.get("/admin/mcp-sources/new", response_class=HTMLResponse)
async def admin_mcp_builder(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Connect a tool server, in the same builder shell the other four use.

    /admin/mcp-sources stays the LIST. What moved here is the create path,
    which was the least builder-shaped surface in the product: a modal with
    eleven fields, then a second page to introspect, curate the tools and grant
    them — an order the admin was expected to know, with no way to find out
    whether the server was even reachable until step three.

    It suits the shell better than it looks. The procedure is fixed, so the
    conversation sequences work and reports what the server said rather than
    inventing anything; the exact values still arrive by paste, into fields,
    because a URL and an env var name are values from another system.
    """
    return templates.TemplateResponse(request, "admin_mcp_builder.html", _build_context(request, user=user))


@router.get("/admin/mcp-sources/{source_id}/edit", response_class=HTMLResponse)
async def admin_mcp_builder_edit(
    source_id: str,
    request: Request,
    user: dict = Depends(require_admin),
):
    """The same builder, opened on a source that already exists.

    Registering used to be a builder and revising was a different surface —
    the detail page's own form — so the connection, the tool curation and the
    grants were entered in one vocabulary and changed in another. The detail
    page stays what it is (the operations console: secrets, per-user
    connections, OAuth registration, classification, materialize); what moved
    here is the part the builder created, so it is edited where it was made.
    """
    from app.api.mcp_policy import refuse_purchased_access_source
    from src.repositories import mcp_sources_repo

    refuse_purchased_access_source(source_id, user_id=user.get("id"), surface="admin_mcp_builder_edit")
    if mcp_sources_repo().get(source_id) is None:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    ctx = _build_context(request, user=user)
    ctx["edit_source_id"] = source_id
    return templates.TemplateResponse(request, "admin_mcp_builder.html", ctx)


# Where the builder page returns to when you leave it, keyed by the `from`
# query param the entry point set. A WHITELIST, not the raw value: `from` is
# untrusted request input and it lands in a `window.location.href`, so an
# open value here is an open redirect through the Cancel button.
_PKG_BUILDER_RETURN = {
    "admin": ("/admin/data-packages", "Data packages"),
    "library": ("/library", "Library"),
}


def _pkg_builder_return(from_: str | None, edit_pkg_id: str | None) -> tuple[str, str]:
    """Resolve (href, label) for the builder's back button.

    `from` names the lens that sent you, because the same builder is now the
    only write surface for a package and it is reached from three places. An
    unknown or absent value falls back to where the object itself lives: the
    package's own page when editing one, the Library when creating.
    """
    if from_ in _PKG_BUILDER_RETURN:
        return _PKG_BUILDER_RETURN[from_]
    if edit_pkg_id:
        return (f"/admin/data-packages/{quote(edit_pkg_id, safe='')}", "Package")
    return ("/library", "Library")


@router.get("/admin/data-packages/new", response_class=HTMLResponse)
async def admin_package_builder(
    request: Request,
    user: dict = Depends(require_admin),
    from_: str | None = Query(None, alias="from"),
):
    """Author a data package, in the same builder shell /agents and /skills use.

    A PAGE, not the drawer — and now the ONLY surface that writes a package.
    Create was a page opened from the Library, edit was a drawer over whatever
    lens you were standing on, and the Library's own detail page opened a third
    copy of the same form: three chromes for one object. The drawer keeps only
    the case it was built for — mid-sentence on /admin/tables, assigning a
    table to a package that does not exist yet — where losing the page you are
    on is the whole cost.

    The FORM is still the drawer component's; this route only gives it a page
    to render into (`mount`), so there is one implementation of a package's
    fields and grants rather than two that drift.
    """
    # _build_context, not a bare dict — it is what supplies the rail, the
    # theme and the rest of the app chrome. Without it the page renders as a
    # builder floating on nothing.
    ctx = _build_context(request, user=user)
    ctx["back_href"], ctx["back_label"] = _pkg_builder_return(from_, None)
    return templates.TemplateResponse(request, "admin_package_builder.html", ctx)


@router.get("/admin/data-packages/{pkg_id}/edit", response_class=HTMLResponse)
async def admin_package_builder_edit(
    pkg_id: str,
    request: Request,
    user: dict = Depends(require_admin),
    from_: str | None = Query(None, alias="from"),
):
    """The same builder page, opened on a package that already exists.

    Authoring one was a workspace and revising it was an overlay on top of
    whatever page you happened to be on — the same fields, the same component,
    at two sizes, so the edit read as a smaller and lesser thing than the
    create. The drawer keeps the case it was built for (mid-sentence on
    /admin/tables, assigning a table to a package that does not exist yet);
    editing on purpose gets the page.
    """
    from src.repositories import data_packages_repo

    if data_packages_repo().get(pkg_id) is None:
        raise HTTPException(status_code=404, detail="data_package_not_found")
    ctx = _build_context(request, user=user)
    ctx["edit_pkg_id"] = pkg_id
    ctx["back_href"], ctx["back_label"] = _pkg_builder_return(from_, pkg_id)
    return templates.TemplateResponse(request, "admin_package_builder.html", ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/data-packages",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/data-packages", response_class=HTMLResponse)
async def admin_data_packages(
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Admin audit view — every Data Package + Memory Domain, regardless of
    grant.

    The Catalog reshape (follow-up to auto-membership) removed
    ``browse_admin`` god-mode from the user-facing /catalog and
    /corporate-memory pages — both now show the same grant-scoped,
    addable-only view for every visitor. This page is where the old
    "see everything" audit affordance moved to: admins still need a full
    inventory (which packages/domains exist, how many tables they bundle,
    whether an empty package needs table assignment) independent of their
    own group grants.
    """
    # One computation for this page and GET /api/admin/data-packages/overview
    # (the React twin); only the card shaping below is Jinja's own.
    from app.services.data_packages_overview import collect_inventory

    inv = collect_inventory(conn, user)

    def _adapt_pkg(e):
        meta = inv.pkg_meta.get(e.id, {})
        return _data_package_entry_dict(
            e,
            drilldown_url=inv.package_drilldown(e.id),
            table_count=meta.get("table_count", 0),
            source_types=meta.get("source_types", []),
            is_admin_view=True,
        )

    def _adapt_domain(e):
        meta = inv.dom_meta.get(e.id, {})
        return _memory_domain_entry_dict(
            e,
            drilldown_url=inv.domain_drilldown(e.id),
            items_count=meta.get("items_count", 0),
            required_count=meta.get("required_count", 0),
        )

    package_cards = [_adapt_pkg(e) for e in inv.pkg_entries]
    domain_cards = [_adapt_domain(e) for e in inv.domain_entries]
    pkg_sharing, dom_sharing = inv.pkg_sharing, inv.dom_sharing
    unpackaged_tables = inv.unpackaged_tables

    ctx = _build_context(
        request,
        user=user,
        package_cards=package_cards,
        domain_cards=domain_cards,
        pkg_sharing=pkg_sharing,
        dom_sharing=dom_sharing,
        unpackaged_tables=unpackaged_tables,
    )
    return templates.TemplateResponse(request, "admin_data_packages.html", ctx)


# ── Plain language for `query_mode`, shared by every Data surface ──────────
#
# The label LEADS with what the mode does; the system word rides along as a
# mono chip so the CLI/API vocabulary (`agnes catalog`, `query_mode=remote`)
# stays learnable rather than being hidden behind a friendly synonym. One
# mapping, so the package detail page and the Tables lens can never word the
# same row differently. A blank `query_mode` reads as local — that is what the
# schema default and every consumer already assume (see the unpackaged-tray
# fold at `admin_data_packages` above).
# `_QUERY_MODE_WORDS` / `_mode_words` moved to `app.services.package_overview`
# (imported above) — this is the one call site left; the test suite imports
# `_mode_words` from this module by name, which the import above satisfies.


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/data-packages/{{package_id}}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/data-packages/{package_id}", response_class=HTMLResponse)
def admin_package_detail(
    request: Request,
    package_id: str,
    user: dict = Depends(require_admin),
):
    """ONE package, end to end — what is in it, who can use it, who has it.

    The package is the unit an analyst actually receives, and until this page
    existed it was the one object in the Data section with no home: its
    composition was edited inside the package-grouped layout on /admin/tables,
    its sharing on /admin/data-packages, and the card's own drilldown left the
    admin area entirely for the analyst-facing /catalog/p/<slug>. Three places,
    none of them about the package.

    Everything here rides EXISTING repositories and endpoints — the page adds
    no repo method, so there is no DuckDB↔Postgres parity sibling to write
    (CLAUDE.md). Composition writes through ``/api/admin/data-packages/{id}
    /tables``; sharing writes the same ``/api/admin/grants`` rows a group's
    Access tab does, so the two ends of one relationship can never disagree.

    The delivery read-out is the part the product could not draw anywhere:
    a grant is a PERMISSION, and the data only lands once `agnes pull` runs.
    ``users.last_pull_at`` (stamped by app/api/sync.py on every human pull) is
    what turns "shared with 14 people" into "11 of them actually have it".

    The computation itself lives in
    `app.services.package_overview.build_package_overview` — the same
    function `GET /api/admin/data-packages/{pkg_id}/overview` calls — so the
    two surfaces can never drift. This handler only resolves the query
    string, 404s on a missing package, and maps the typed result back onto
    the template's existing context keys (`pkg`, `preview_ctx`, `group_ctx`,
    …) so the Jinja template itself needed no change.
    """
    came_from = request.query_params.get("from")
    overview = build_package_overview(
        package_id,
        came_from=came_from,
        preview_user=request.query_params.get("user") if came_from == "simulate" else None,
        group_id=request.query_params.get("group") if came_from == "access" else None,
    )
    if overview is None:
        raise HTTPException(status_code=404, detail="data_package_not_found")

    ctx = _build_context(
        request,
        user=user,
        pkg=overview.package.model_dump(),
        tables=[t.model_dump() for t in overview.tables],
        source_types=overview.source_types,
        sharing=[s.model_dump() for s in overview.sharing],
        delivery=overview.delivery.model_dump(),
        # `preview_ctx` / `group_ctx`: at most one is set, and the template
        # prefers the person banner when somehow both are.
        preview_ctx=overview.preview.model_dump() if overview.preview else None,
        group_ctx=overview.group.model_dump() if overview.group else None,
        newest_sync=overview.newest_sync,
        newest_sync_age_minutes=overview.newest_sync_age_minutes,
    )
    return templates.TemplateResponse(request, "admin_package_detail.html", ctx)


def _table_delivery() -> dict[str, dict]:
    """Per table: the package(s) carrying it and how many people that reaches.

    The last two columns of the Tables lens, and the reason the lens is worth
    having. A table in no package reaches NOBODY — that is the product's
    central distribution rule, and before this it was stated only as a
    sentence in a page subtitle while every row stayed silent about whether
    it obeyed. Here each row carries its own answer.

    Mirrors the ``feeds`` cell of `_source_pipelines` deliberately: same
    packages → grants → groups → members walk, so a source card and a table
    row can never disagree about who is reached. ``people = -1`` is the same
    "Everyone" sentinel, worded by the template.

    Also carries ``last_sync`` (epoch ms), which the lens sorts by. That is
    here rather than read off the registry response for a real reason:
    ``/api/admin/registry`` joins sync_state on the table's NAME
    (app/api/admin.py, "table_id == name by convention") while the orchestrator
    and `_source_pipelines` key it by table ID — so on instances where those
    differ the registry's `last_sync` is null for every row, and a sort built
    on it would silently order nothing. This map uses the ID, like every other
    consumer.

    Returns ``{table_id: {"packages": [{id, name}], "people": int,
    "last_sync": int|None}}``; a table absent from the map is in no package
    and has never synced.
    """
    from src.repositories import (
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    out: dict[str, dict] = {}
    try:
        pkg_repo = data_packages_repo()
        packages = {p["id"]: p for p in pkg_repo.list()}
        members_by_pkg = pkg_repo.list_member_ids_bulk()
    except Exception as e:  # noqa: BLE001
        logger.warning("table delivery: could not enumerate packages: %s", e)
        return out

    try:
        pkg_grants: dict[str, list] = {}
        for g in resource_grants_repo().list_all(resource_type="data_package"):
            pkg_grants.setdefault(g["resource_id"], []).append(g)
        groups = {g["id"]: g for g in user_groups_repo().list_all()}
        members_repo = user_group_members_repo()
    except Exception as e:  # noqa: BLE001
        logger.warning("table delivery: could not enumerate grants: %s", e)
        pkg_grants, groups, members_repo = {}, {}, None

    everyone_ids = {g["id"] for g in groups.values() if g.get("is_system") and g.get("name") == "Everyone"}

    # People reached BY A PACKAGE, memoised — a table in three packages must
    # not pay for three identical membership walks, and instances routinely
    # have far more table→package rows than packages.
    reach_cache: dict[str, int] = {}

    def _reach(pkg_id: str) -> int:
        if pkg_id in reach_cache:
            return reach_cache[pkg_id]
        group_ids = {g["group_id"] for g in pkg_grants.get(pkg_id, [])}
        if group_ids & everyone_ids:
            reach_cache[pkg_id] = -1
        elif members_repo is None:
            reach_cache[pkg_id] = 0
        else:
            reached: set[str] = set()
            for gid in group_ids:
                try:
                    reached.update(m["id"] for m in members_repo.list_members_for_group(gid))
                except Exception:  # noqa: BLE001
                    pass
            reach_cache[pkg_id] = len(reached)
        return reach_cache[pkg_id]

    for pkg_id, table_ids in members_by_pkg.items():
        pkg = packages.get(pkg_id)
        if pkg is None:
            continue
        people = _reach(pkg_id)
        for tid in table_ids:
            row = out.setdefault(tid, {"packages": [], "people": 0, "last_sync": None})
            row["packages"].append({"id": pkg_id, "name": pkg.get("name") or pkg_id})
            # A table in two packages reaches the UNION, which we cannot take
            # from two counts. Everyone wins outright; otherwise the larger
            # count is the honest floor, and it is labelled "at least" when
            # more than one package carries the row.
            if row["people"] == -1 or people == -1:
                row["people"] = -1
            else:
                row["people"] = max(row["people"], people)

    # Freshness for EVERY table, packaged or not — a row's sync state is not a
    # function of whether anyone receives it.
    #
    # Driven from the REGISTRY, not from sync_state (#2606). Keying `out` off
    # the raw `sync_state.table_id` treated that string as a registry id, so
    # an orphan keyed by a bare table name minted a delivery row under it —
    # and when that name equalled a live table's id, overwrote the real
    # table's freshness with the orphan's. Every other key in this map comes
    # from the registry; this one now does too, and each table's row is the
    # one its own provenance admits.
    try:
        states = {st["table_id"]: st for st in sync_state_repo().get_all_states()}
        for treg in table_registry_repo().list_all():
            st = sync_state_row_for_registry_row(treg, states)
            ts = (st or {}).get("last_sync")
            if ts is None:
                continue
            row = out.setdefault(treg["id"], {"packages": [], "people": 0, "last_sync": None})
            row["last_sync"] = int(ts.timestamp() * 1000)
    except Exception as e:  # noqa: BLE001 — no freshness is a missing sort key, not a 500
        logger.warning("table delivery: could not read sync state: %s", e)
    return out


def _source_connection_names() -> dict[str, str]:
    """``{connection_id: display name}`` for every registered source project.

    The Tables lens hydrates from ``/api/admin/registry``, which carries a
    row's ``connection_id`` but not the project's NAME — so without this the
    Source cell could say "keboola" but never *which* Keboola project, and
    there would be nothing to build a Project filter out of. One map beats
    widening the registry response for one consumer.
    """
    from src.repositories import source_connections_repo

    try:
        return {c["id"]: (c.get("name") or c["id"]) for c in source_connections_repo().list()}
    except Exception as e:  # noqa: BLE001 — an unreadable list means no project labels, not a 500
        logger.warning("tables lens: could not list source connections: %s", e)
        return {}


def _connected_source_types() -> list[str]:
    """Every source type with at least one registered connection.

    The Tables lens decided "Keboola is not connected" from the legacy
    ``data_source.type`` scalar alone, which says nothing about the
    multi-connection registry. An instance whose default type is something else
    but which has Keboola projects connected was told — on the tab next to the
    one listing those projects — that Keboola is not connected and its tables
    cannot sync, sending the admin off to re-enter credentials it already had.
    Connectedness is a property of the registry, so it is read from there.
    """
    from src.repositories import source_connections_repo

    try:
        return sorted(
            {
                (c.get("source_type") or "").strip().lower()
                for c in source_connections_repo().list()
                if (c.get("source_type") or "").strip()
            }
        )
    except Exception as e:  # noqa: BLE001 — unreadable means "cannot claim connected", not a 500
        logger.warning("tables lens: could not list source connection types: %s", e)
        return []


def _connected_sources() -> list[str]:
    """Every source type this instance can prove is reachable — sorted,
    lowercased source-type names.

    "Is source type X connected?" has two stores and neither is correct
    alone. `_connected_source_types()` reads the `source_connections`
    registry, which is right for a project added through the multi-connection
    wizard (mainly Keboola) but says nothing about Snowflake or Databricks —
    those are credentialed once at the INSTANCE level and no registry row is
    ever seeded for them (`app/connections_seed.py` seeds keboola + bigquery
    only). The legacy `data_source.type` scalar (`get_data_source_type()`) is
    right for whatever an instance was first configured with, but `"local"`
    — and its CLI-facing alias `"csv"` — is that scalar's UNSET SENTINEL, not
    an assertion that local files are connected; treating it as a real value
    is exactly the bug class this closes (the next contributor's default
    assumption otherwise), so neither is ever added here.

    The union, in order:
    - every `source_type` already in the registry (`_connected_source_types`);
    - the legacy scalar, but only when it names a real source (not
      `local`/`csv`);
    - each of BigQuery/Snowflake/Databricks, proven credentialed at the
      instance level by this file's own `_bigquery_credentialed()` /
      `_snowflake_credentialed()` / `_databricks_credentialed()` — which the
      registry and the scalar both miss for a connector set up without ever
      registering a project.

    Every read degrades independently to "cannot claim connected" rather
    than a 500 — an unreadable registry, an unreadable legacy scalar, or a
    throwing credential probe must never break a page that is only asking
    this question.

    KNOWN OMISSION — Keboola is the one connector with an instance-level
    credential probe that this union does NOT call. `_keboola_credentialed()`
    exists in this module and the `/admin/data-sources` cards already use it,
    so an instance whose Keboola lives only in `data_source.keboola.*` +
    `KEBOOLA_STORAGE_TOKEN` — no registry row, and a legacy scalar naming some
    other source — still reads "Keboola is not connected" on `/admin/tables`.
    Adding the probe here is deliberately NOT done, because this one list
    drives two different decisions and only one of them would become correct:

    TODO: split the signal before adding it. The banner copy asks "should we
    tell the admin Keboola is unreachable?" (answer: no, it is credentialed),
    while the Discover / List-tables / Use-as-base buttons the same flag
    enables ask "is there a usable discover route for it?" — and
    `GET /api/admin/discover-tables` routes on the legacy
    `get_data_source_type()` scalar alone, so on such an instance it answers
    `{"tables": [], "error": "Discovery not implemented for source_type=..."}`.
    Probing Keboola here without a separate "usable discover route" flag would
    only trade a wrong banner for three buttons that silently return nothing.
    """
    types = set(_connected_source_types())

    try:
        from app.instance_config import get_data_source_type

        primary = (get_data_source_type() or "").strip().lower()
    except Exception as e:  # noqa: BLE001 — unreadable means "cannot claim connected", not a 500
        logger.warning("connected sources: could not read legacy data_source.type: %s", e)
        primary = ""
    if primary and primary not in ("local", "csv"):
        types.add(primary)

    for stype, probe in (
        ("bigquery", _bigquery_credentialed),
        ("snowflake", _snowflake_credentialed),
        ("databricks", _databricks_credentialed),
    ):
        try:
            if probe():
                types.add(stype)
        except Exception as e:  # noqa: BLE001 — a throwing probe is "not proven", not a 500
            logger.warning("connected sources: %s credential probe failed: %s", stype, e)

    return sorted(types)


#: How many pending auto-drafts the /admin/tables strip will count before it
#: stops counting and says "more". A badge does not need an exact number past
#: this point, and the page should not pay for one.
_DRAFT_BADGE_CAP = 99


def _pending_semantic_draft_count() -> tuple[int, bool]:
    """How many semantic models the auto-draft sweep has proposed and nobody
    has decided yet.

    ``POST /api/admin/semantic-auto-draft-sweep`` (scheduler-driven, every 55
    minutes) drafts a model for tables with no semantic-layer coverage and
    files each one in the shared ``authoring_suggestions`` moderation queue as
    the non-admin ``semantic-drafter`` identity. /admin/tables — the page whose
    tables those are — said nothing about it, so the sweep worked and was
    invisible unless the admin already knew the queue existed.

    Scoped to the DRAFTER's own pending ``semantic-layer`` rows: a person's
    proposal sitting in the same queue is not a table awaiting an
    automatically suggested model, and counting it would make the strip's
    sentence untrue.

    Counted by listing rather than by a new repo method — the sweep itself
    already reads this exact set the same way (``_pending_count`` in
    ``app/api/semantic_models.py``), and a filtered ``count_pending`` would be
    a new method on a frozen DuckDB↔PG pair for the sake of a strip.

    CAPPED at :data:`_DRAFT_BADGE_CAP`, because a list is not a count: the
    sweep's own call asks for 100k rows, which is fine for a job that is
    about to spawn a chat session per row and wrong for a page render that
    only needs a number. One row past the cap is enough to know there are
    "more than the cap", and the strip says so.

    Returns ``(count, overflowed)``. Never raises: an unreadable queue means
    the page says nothing, not a 500.
    """
    try:
        from app.auth.system_users import SEMANTIC_DRAFTER_USER_EMAIL
        from src.repositories import authoring_suggestions_repo

        rows = authoring_suggestions_repo().list(
            status="pending",
            domain="semantic-layer",
            created_by=SEMANTIC_DRAFTER_USER_EMAIL,
            # One past the cap: enough to distinguish "exactly the cap" from
            # "more than we are willing to load for a badge".
            limit=_DRAFT_BADGE_CAP + 1,
        )
    except Exception as e:  # noqa: BLE001 — an unreadable queue is not a page failure
        logger.warning("admin tables: could not count pending semantic auto-drafts: %s", e)
        return 0, False

    if len(rows) > _DRAFT_BADGE_CAP:
        return _DRAFT_BADGE_CAP, True
    return len(rows), False


@router.get("/admin/tables", response_class=HTMLResponse)
async def admin_tables(
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    from app.instance_config import feature_enabled, get_data_source_type

    # Branch the register-modal layout server-side so the JS doesn't have
    # to round-trip /api/admin/server-config to learn the source type.
    data_source_type = get_data_source_type() or "keboola"
    _draft_badge = _pending_semantic_draft_count()
    ctx = _build_context(
        request,
        user=user,
        data_source_type=data_source_type,
        # K1-sweep finding 4 (#1979): the Access Policy modal opened
        # regardless of this flag and only the server-side PUT 422'd —
        # branched here (same pattern as `facts_enabled`/`studio_enabled`
        # above) so the modal can show the notice + disable Save up front
        # instead of after a rejected save. The flag only gates ATTACHING a
        # policy; enforcement of an existing one always runs (see the
        # switch's own description in app/switches.py). Drafting and
        # previewing a policy stay fully usable either way.
        access_policies_enabled=feature_enabled(
            "access_policies", "enabled", env_var="AGNES_ACCESS_POLICIES_ENABLED", default=False
        ),
        # The end of each table's chain — which package carries it and how
        # many people that reaches. The page hydrates its rows client-side
        # from /api/admin/registry, but reach is a grants × group-membership
        # join no browser-side endpoint exposes, so it is resolved here and
        # handed over as one map.
        table_delivery=_table_delivery(),
        # {connection_id: name} — turns a row's `connection_id` into the
        # project it came from ("Keboola Test"), in the Source cell and in the
        # Project filter. The registry response carries the id but not the
        # name, and one lookup map is cheaper than widening that endpoint.
        source_connections=_source_connection_names(),
        # Which source types have a `source_connections` registry row —
        # SUPERSEDED by `connected_sources` below (registry-only, misses
        # instance-level-only Snowflake/Databricks/legacy-scalar). Kept
        # only until every template consumer migrates off this key.
        connected_source_types=_connected_source_types(),
        # Every source type this instance can prove is reachable — registry
        # rows + the legacy scalar (when not the `local`/`csv` unset
        # sentinel) + instance-level credential probes. See
        # `_connected_sources()`.
        connected_sources=_connected_sources(),
        # The auto-draft sweep's queued proposals, announced on the page whose
        # tables they describe. `studio_enabled` decides whether the strip may
        # LINK to the moderation queue: that page redirects home when the
        # Studio surface is off, and a call to action that bounces is worse
        # than the sentence alone. See `_pending_semantic_draft_count`.
        semantic_draft_pending_count=_draft_badge[0],
        semantic_draft_pending_overflow=_draft_badge[1],
        studio_enabled=get_studio_enabled(),
        # TEAG-45 Part 1c — the cadence sweep's own interval, so the "When
        # the data changes in Keboola" refresh-mode hint can say how often
        # Agnes actually checks Keboola Storage rather than a made-up
        # number. Display only — the scheduler reads the same env var
        # itself; see `services/scheduler/__main__.py`.
        sync_cycle_minutes=_sync_cycle_minutes_for_display(),
    )
    return templates.TemplateResponse(request, "admin_tables.html", ctx)


def _sync_cycle_minutes_for_display(default_seconds: int = 15 * 60) -> int:
    """Minutes between two cadence sweeps, for hint text only. The scheduler
    validates ``SCHEDULER_DATA_REFRESH_INTERVAL`` itself and falls back on a
    bad value; a malformed setting must not make this page 500 over a
    sentence, so it falls back the same way."""
    raw = os.environ.get("SCHEDULER_DATA_REFRESH_INTERVAL", "").strip()
    try:
        seconds = int(raw) if raw else default_seconds
    except ValueError:
        seconds = default_seconds
    if seconds <= 0:
        seconds = default_seconds
    return max(1, seconds // 60)


@router.get("/admin/extraction", response_class=HTMLResponse)
async def admin_extraction_fleet_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """The SharePoint extraction fleet dashboard (2026-09-02): one screen for
    an operator running several connections' crawl + facts passes at once —
    is it on pace, is anything stuck, what is it costing.

    Off-nav (see ``ADMIN_NAV_OFFNAV`` in ``app/web/admin_nav.py``), reached
    from a source card's extraction status on ``/admin/data-sources`` — the
    same posture ``/admin/sync`` and ``/admin/semantic-layer`` already take.
    Shell-only: the table is fetched client-side from
    ``GET /api/admin/sharepoint/extraction/runs`` (PG-only — a DuckDB-backed
    instance gets the typed ``501`` explained inline rather than a page that
    silently renders empty, the same posture ``/admin/semantic-layer`` takes
    for its own PG-only report).
    """
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_extraction.html", ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/sync",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/sync", response_class=HTMLResponse)
async def admin_sync_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Sync status dashboard — per-table extraction state + manual trigger."""
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_sync.html", ctx)


@router.get("/admin/server-config", response_class=HTMLResponse)
async def admin_server_config_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Server configuration editor — instance.yaml fields grouped by section.

    Shell-only page. The form is populated client-side from
    GET /api/admin/server-config (which redacts secrets) and submitted
    section-by-section to POST /api/admin/server-config. Auth/server
    sections require an explicit confirmation dialog before save (see
    ``_DANGER_SECTIONS`` in the API). Saves trigger the "restart required"
    banner — hot-reload is out of scope for #91.
    """
    from urllib.parse import urlsplit

    from app.auth.public_url import public_base_url
    from services.slack_bot.manifest import render_manifest

    ctx = _build_context(request, user=user)
    # The Slack and SSO setup help is rendered here, with this instance's
    # host filled in: the operator docs it comes from do not ship.
    host = urlsplit(public_base_url(request=request)).netloc
    # Built exactly as sso_login builds the redirect_uri it sends to Entra
    # (the request's own host), so a domain alias shows its own callback.
    ctx["sso_callback_url"] = str(request.url_for("sso_callback"))
    ctx["slack_manifest_http"] = render_manifest(host, transport="http")
    ctx["slack_manifest_socket"] = render_manifest(host, transport="socket")
    return templates.TemplateResponse(request, "admin_server_config.html", ctx)


@router.get("/admin/datasource-credentials", response_class=HTMLResponse)
async def admin_datasource_credentials_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Instance-level secrets (Google Workspace, BigQuery) via the server
    vault. Keboola project connect/browse/rotate lives on
    /admin/data-sources — this page carries a callout linking there.

    Passes ``vault_key_configured`` so the template can render a blocking
    banner when ``AGNES_VAULT_KEY`` is absent. Secret values are never read
    here — the JS loads presence/source status from
    ``GET /api/admin/datasource-secrets`` and writes via PUT/DELETE.
    """
    # `can_store_secrets()`, NOT `vault_key_configured()`: the write path
    # guards on the former (app/api/admin_source_connections.py), and the
    # latter is the narrower "is a real key set" question that answers False
    # in LOCAL_DEV_MODE where the write in fact succeeds. Using the narrow one
    # here rendered a blocking "Vault key not configured" banner and a
    # disabled "+ Add source" on an instance whose API would have accepted the
    # credential — the UI refusing what the server allows. `secrets_vault`'s
    # own docstring flags the distinction.
    from app.secrets_vault import can_store_secrets as vault_key_configured

    ctx = _build_context(request, user=user)
    ctx["vault_key_configured"] = vault_key_configured()
    return templates.TemplateResponse(request, "admin_datasource_credentials.html", ctx)


@router.get("/admin/data-sources", response_class=HTMLResponse)
def admin_data_sources_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """ "Add data source" wizard (#755): paste a Keboola project's connection
    URL + storage token, validate, then browse buckets/tables and register
    the ones you want — no SSH, no config-file edits. Also the home for
    per-project "Set as default" and "Rotate token" controls — the single
    place to manage a Keboola connection end to end.

    Distinct from /admin/mcp-sources (MCP tool servers Agnes calls at
    runtime) and from /admin/datasource-credentials (GWS/BQ instance
    secrets) — this page owns Keboola project connect/browse/register/
    default/rotate. Passes ``vault_key_configured`` so the template can
    render the same blocking banner as /admin/datasource-credentials when
    ``AGNES_VAULT_KEY`` is absent (the wizard can't store a secret without
    it).

    Plain ``def`` (not ``async def``, zero ``await``s below): every call
    this handler makes — ``_build_context``, ``_source_inventory`` and
    everything it fans out to — is blocking, synchronous SQLAlchemy I/O, so
    FastAPI dispatches it to the anyio thread pool instead of running it on
    the single event loop (Tier-1 convention,
    ``tests/test_event_loop_offload_guard.py``). On an instance with a large
    SharePoint corpus this handler alone could run for over ten seconds; as
    ``async def`` that monopolized the event loop for the whole duration,
    stalling every OTHER concurrent request in the process — including
    unrelated ones — for as long as it ran.
    """
    # `can_store_secrets()`, NOT `vault_key_configured()`: the write path
    # guards on the former (app/api/admin_source_connections.py), and the
    # latter is the narrower "is a real key set" question that answers False
    # in LOCAL_DEV_MODE where the write in fact succeeds. Using the narrow one
    # here rendered a blocking "Vault key not configured" banner and a
    # disabled "+ Add source" on an instance whose API would have accepted the
    # credential — the UI refusing what the server allows. `secrets_vault`'s
    # own docstring flags the distinction.
    from app.secrets_vault import can_store_secrets as vault_key_configured

    ctx = _build_context(request, user=user)
    ctx["vault_key_configured"] = vault_key_configured()

    # No semantic-layer status here: Semantic is its own tab, and each source
    # card carries its own semantic step (see `_source_pipelines`), so the
    # page-wide status strip this context fed was a third copy of the same
    # fact. Status lives at /admin/semantic-layer.
    # Per-connection pipeline strip: connected → synced → semantic → feeding
    # whom, in one glance on each source card. See `_source_pipelines`.
    # `user` is threaded through ONLY for the sharepoint file-source cell
    # (`_sharepoint_pipeline_cell`) — its facts/edges counts are genuinely
    # caller-scoped (spec §5), and this admin's own identity is what proves
    # them admin-omniscient; every other cell is caller-independent.
    inventory = _source_inventory(user=user)
    ctx["source_pipelines"] = inventory["pipelines"]
    # Connectors that are live on this instance but keep no connection row —
    # BigQuery, Jira, uploaded files. Rendered as cards in the SAME list, so
    # "Sources" is every source. See `_source_inventory`.
    ctx["derived_sources"] = inventory["derived"]
    return templates.TemplateResponse(request, "admin_data_sources.html", ctx)


def _gib(n: int) -> str:
    """A byte cap as the operator wrote it in `instance.yaml` — "5 GiB"."""
    if not n:
        return "off"
    gib = n / (1024**3)
    return f"{gib:.0f} GiB" if gib >= 1 and abs(gib - round(gib)) < 0.05 else f"{gib:.1f} GiB"


# Connectors that produce tables WITHOUT keeping a `source_connections` row:
# BigQuery / Snowflake / Databricks are credentialed once at instance level,
# Jira arrives over webhooks, and `local` is whatever an admin dropped in the
# extracts directory. They were invisible on this page — the list asked the
# API for `?source_type=keboola` and the heading said "Keboola projects" —
# while the Add-data drawer happily offered all four connectors. That is the
# inconsistency this table closes: a connector that can be ADDED here must be
# VISIBLE here, so each of these gets a card built from the tables it
# actually registered, and its card names where its credentials really live
# instead of pretending they live on the card.
#
# Keboola also earns an entry — NOT because it never keeps a connection row
# (the multi-connection wizard normally seeds one), but because an instance
# configured the OLD way (first-time-setup / server-config, before that
# wizard existed) can be fully credentialed at instance level with no
# registry row at all. `_source_inventory()` only ever builds a Keboola card
# from this entry when no real `source_connections` row of that type exists,
# so a real connection's card is never duplicated.
_DERIVED_SOURCES: dict[str, dict] = {
    "keboola": {
        "name": "Keboola",
        "subtitle": "Instance-level connection · token from env or vault",
        "settings_href": "/admin/server-config",
        "settings_label": "Server config",
    },
    "bigquery": {
        "name": "BigQuery",
        "subtitle": "Live queries · service account in instance secrets",
        "settings_href": "/admin/datasource-credentials",
        "settings_label": "Instance secrets",
    },
    "snowflake": {
        "name": "Snowflake",
        "subtitle": "Live or materialized · SQL warehouse",
        "settings_href": "/admin/server-config",
        "settings_label": "Server config",
    },
    "databricks": {
        "name": "Databricks",
        "subtitle": "Live queries & materialized · Unity Catalog",
        "settings_href": "/admin/server-config",
        "settings_label": "Server config",
    },
    "jira": {
        "name": "Jira",
        "subtitle": "Webhook-driven · incremental",
        "settings_href": "/admin/sync",
        "settings_label": "Sync status",
    },
    "local": {
        "name": "Uploaded files",
        "subtitle": "CSV / Parquet in the extracts directory",
        "settings_href": "/admin/tables",
        "settings_label": "Tables",
    },
}


#: `query_mode` values whose parquet reaches an analyst through a data package
#: (`agnes pull`) — blank/NULL reads as `local`. The same fold `/admin`'s gap
#: card (`admin_dashboard._DISTRIBUTABLE_QUERY_MODES`) and the unpackaged tray
#: use, so they cannot disagree about which rows "reach nobody" applies to.
#: `remote` rows answer server-side WITHOUT a package.
_PACKAGEABLE_QUERY_MODES = ("", "local", "materialized")

#: The verify step. The Access page's person lens previews a Library from the
#: same `StackResolver.browse` projection `/library` runs, so it cannot drift
#: from what they will really see. NOT the analyst page, which arrives as
#: YOURSELF — a different question (admin_package_detail.html says so too).
_SIMULATE_LENS_HREF = "/admin/access?lens=simulate"


def _source_next_step(source_type: str, tables: dict, feeds: dict) -> dict | None:
    """The ONE thing to do next so this source's data reaches a person — or
    ``None`` when there is nothing honest to say.

    A connected source shows its tables on /admin/data-sources and reaches
    nobody until an admin has put them in a data package AND granted that
    package to a group somebody is in. Connecting does neither, nothing said
    so, and the reported symptom was an admin concluding the product was
    broken because /library (grant-scoped, deliberately not admin god-mode)
    read "Your library is empty". This is the missing bridge, on the card the
    admin is already looking at. Derived from the strip's OWN cells rather
    than a second read, so a card's counts and its next step cannot disagree.

    The ladder, in the order the work happens: ``package`` (some distributable
    table is in no package) → ``share`` (all bundled, no group holds those
    packages) → ``people`` (granted to groups nobody is in) → ``None``.

    Besides that finished chain, four situations answer ``None`` on purpose:

    * **no tables at all** — the strip's Tables cell already renders "Add the
      first tables →"; a second copy of that verb on the same card is noise;
    * **nothing packageable** — a `remote`-only source (BigQuery live queries)
      is reachable server-side without a package;
    * **``people == -1``** — the strip's "granted to Everyone" sentinel, which
      read as a falsy zero would nag the setup that reaches the most people;
    * **a file source** — SharePoint delivers through collections + groups and
      carries its own sharing rows on the same card; the package chain must
      not speak over them.

    The later rungs read ``feeds``, which counts packages holding ANY of this
    source's tables — coarser than the first rung, which counts unpackaged
    DISTRIBUTABLE rows exactly. A source whose remote rows are bundled while
    its local ones are not is caught by ``package``, which fires first.
    """
    if source_type == "sharepoint":
        return None
    distributable = tables.get("distributable") or 0
    if not distributable:
        return None

    unpackaged = tables.get("unpackaged") or 0
    groups = feeds.get("groups") or 0
    people = feeds.get("people") or 0

    if unpackaged:
        # "3 of this source's tables" only once some ARE bundled: on the
        # common fresh-connection path every row is unpackaged, and "5 of 5"
        # is a riddle where "This source's 5 tables" is a sentence. No
        # denominator either way — it would be the DISTRIBUTABLE count, which
        # is not the number in the Tables cell beside it on a source that also
        # has remote rows.
        subject = (
            f"This source's {distributable} {_plural_word(distributable, 'table is', 'tables are')}"
            if unpackaged >= distributable
            else f"{unpackaged} of this source's tables {_plural_word(unpackaged, 'is', 'are')}"
        )
        step = {
            "key": "package",
            "text": (
                f"{subject} in no data package, so nobody can see "
                f"{_plural_word(unpackaged, 'it', 'them')} yet — a package is the unit you share, "
                "and a table outside one reaches no analyst however it is granted."
            ),
            "cta": f"Put {_plural_word(unpackaged, 'it', 'them')} in a data package",
            # The pile itself, pre-filtered: `?unpackaged=1` arms the Tables
            # lens's "In no package" facet, so the reader lands on exactly the
            # rows this sentence is about rather than on every table.
            "href": "/admin/tables?unpackaged=1",
        }
    elif not groups:
        packages = feeds.get("packages") or 0
        step = {
            "key": "share",
            "text": (
                f"Bundled into {packages} data {_plural_word(packages, 'package', 'packages')}, "
                "shared with no group — a package reaches a person only through a group they are "
                "in, so this data is still in nobody's Library."
            ),
            "cta": "Share it with a group",
            "href": "/admin/data-packages",
        }
    elif people == 0:
        step = {
            "key": "people",
            "text": (
                f"Shared with {groups} {_plural_word(groups, 'group', 'groups')} that nobody is in "
                "yet. Add people to the group and this data lands in their Library."
            ),
            "cta": "Add people to the group",
            "href": "/admin/access",
        }
    else:
        return None

    step["verify_cta"] = "Preview someone's Library"
    step["verify_href"] = _SIMULATE_LENS_HREF
    return step


def _plural_word(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _marketplace_plugin_delivery() -> dict:
    """Marketplace plugins that no group can reach — the same funnel gap as
    `_source_next_step`, one page over.

    `/admin/marketplaces` lists every plugin a synced repo produced, while the
    served feed (`/marketplace.zip`, `/marketplace.git/*`) is filtered per
    caller by joining `resource_grants ↔ marketplace_plugins` against their
    groups. So a freshly-registered marketplace is fully present for the admin
    who registered it and in nobody's Library, and the page never said so.

    Admin-disabled plugins are excluded — hidden from every served surface
    deliberately, so "nobody can see it" is the intended state, not a gap
    (the same exclusion `resource_types._marketplace_plugin_blocks` makes).

    Returns ``{"ungranted": int, "marketplaces": [slug, …], "total": int}``.
    Never raises: this is chrome on a page an admin opens when something is
    already wrong, so an unreadable repo means the strip says nothing.
    """
    empty: dict = {"ungranted": 0, "marketplaces": [], "total": 0}
    try:
        from src.repositories import marketplace_plugins_repo, resource_grants_repo

        plugins = [p for p in marketplace_plugins_repo().list_all() if not p.get("admin_disabled")]
        granted = {g["resource_id"] for g in resource_grants_repo().list_all(resource_type="marketplace_plugin")}
    except Exception as e:  # noqa: BLE001 — a missing strip beats a 500
        logger.warning("marketplace delivery: could not enumerate plugins or grants: %s", e)
        return empty

    ungranted_slugs: list[str] = []
    ungranted = 0
    for p in plugins:
        mid = p.get("marketplace_id")
        name = p.get("name")
        if not mid or not name:
            continue
        if f"{mid}/{name}" in granted:
            continue
        ungranted += 1
        if mid not in ungranted_slugs:
            ungranted_slugs.append(mid)
    return {"ungranted": ungranted, "marketplaces": ungranted_slugs, "total": len(plugins)}


def _source_pipelines(user: dict | None = None) -> dict:
    """The pipeline strip for every source card, keyed by connection id.

    Thin wrapper over `_source_inventory()` — kept because the strip is the
    part other callers and the guards name. ``user`` is optional and used
    ONLY by the sharepoint file-source cell's caller-scoped facts/edges
    counts (see `_sharepoint_pipeline_cell`) — every other cell is
    caller-independent, so every pre-existing call site (including every
    test that calls this with no arguments) is unaffected.
    """
    return _source_inventory(user=user)["pipelines"]


def _source_inventory(user: dict | None = None) -> dict:
    """Every source on this instance: its pipeline strip, and the cards that
    have no connection row of their own.

    ``{"pipelines": {source_id: cells}, "derived": [row, …]}``.

    **Pipelines.** Four cells per source — tables, sync, semantic layer, who
    it feeds — computed server-side because each one is a fold over a
    different table and the client would otherwise need four more round-trips
    per card. The strip is what makes a source card answer "is this project
    healthy AND is anyone getting its data", which previously took four pages
    (Data sources, Tables, Sync, Semantic layer health) to assemble by hand.

    Per-connector by construction rather than a fixed four: the semantic cell
    is Keboola-only (the Metastore is a Keboola API) and the cost cell is
    BigQuery-only, so each source carries only the keys that are true of it
    and the template renders the cells present.

    **Derived rows.** A connector with registered tables but no
    `source_connections` row (see `_DERIVED_SOURCES`) is synthesized into a
    row of the same shape, with its tables attributed to it, so ONE renderer
    draws every card and "Sources" means every source. They are marked
    ``derived: True``; the page offers them the actions that are real for
    them (add tables, open their tables) and links out for the rest instead
    of showing controls that would do nothing.

    Every cell degrades independently — a raising repo yields no key rather
    than a 500 — for the same reason the /admin dashboard isolates its
    resolvers: this page is where an admin lands when a source is already
    broken.
    """

    from src.repositories import (
        data_packages_repo,
        resource_grants_repo,
        source_connections_repo,
        sync_state_repo,
        table_registry_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    out: dict[str, dict] = {}
    derived: list[dict] = []
    try:
        connections = source_connections_repo().list()
    except Exception as e:
        logger.warning("data-sources pipelines: could not list connections: %s", e)
        return {"pipelines": out, "derived": derived}

    try:
        tables = table_registry_repo().list_all()
    except Exception as e:
        logger.warning("data-sources pipelines: could not list tables: %s", e)
        tables = []

    # ── tables per connection. `connection_id` is the precise link, but rows
    # registered before it existed (or through the CLI) carry only
    # `source_type`. Those are UNATTRIBUTABLE when a type has several
    # connections, and reporting them as "no tables yet" was the misleading
    # answer — an instance with eleven registered tables read as empty on
    # every card. They are counted separately and named as unlinked instead;
    # with exactly one connection of that type the attribution is safe, so
    # they simply belong to it.
    by_conn: dict[str, list] = {}
    unlinked_by_type: dict[str, list] = {}
    conns_per_type: dict[str, int] = {}
    for c in connections:
        st = c.get("source_type") or ""
        conns_per_type[st] = conns_per_type.get(st, 0) + 1
    for t in tables:
        st = t.get("source_type") or ""
        if st == "internal":
            continue
        if t.get("connection_id"):
            by_conn.setdefault(t["connection_id"], []).append(t)
        else:
            unlinked_by_type.setdefault(st, []).append(t)

    # ── The connectors that keep no connection row. A type with tables and no
    # connection of its own is not "unlinked" — it is a source whose identity
    # simply lives elsewhere, so it becomes a card and its tables are ITS
    # tables. BigQuery earns a card from a configured service account alone,
    # because an admin who set the credential and registered nothing yet is
    # exactly the one who needs somewhere to press "Add tables".
    for stype, meta in _DERIVED_SOURCES.items():
        if conns_per_type.get(stype):
            continue  # a real connection of this type owns the card
        own_tables = unlinked_by_type.pop(stype, [])
        # Computed once per iteration (and only actually calls the probe when
        # `stype == "keboola"`, via short-circuit) so the keboola branch below
        # can reuse the same boolean instead of calling `_keboola_credentialed()`
        # a second time to decide whether the "Import" button gets to render.
        keboola_credentialed = stype == "keboola" and _keboola_credentialed()
        if not own_tables and not (
            keboola_credentialed
            or (stype == "bigquery" and _bigquery_credentialed())
            or (stype == "snowflake" and _snowflake_credentialed())
            or (stype == "databricks" and _databricks_credentialed())
        ):
            continue
        did = f"derived:{stype}"
        by_conn[did] = own_tables
        row = {"id": did, "source_type": stype, "derived": True, **meta}
        if stype == "keboola":
            # The "Import as managed connection" button on this card needs
            # these two values to POST straight to
            # `/api/admin/source-connections` without a second round trip —
            # see `_keboola_instance_config()`. `credentialed` gates the
            # button itself: a stack_url with no working token anywhere has
            # nothing to import, and rendering the button in that state
            # created a connection with no credential and a badge that
            # claimed otherwise.
            row["stack_url"], row["token_env"] = _keboola_instance_config()
            row["credentialed"] = keboola_credentialed
            # `create_connection` rejects an unallowlisted `token_env` before
            # anything else (`_reject_disallowed_token_env`) — a card can be
            # credentialed via the generic env var or the instance vault
            # while `data_source.keboola.token_env` is still some custom,
            # unallowlisted name, in which case Import would 400 even though
            # the card looks ready. Gate the button on this too rather than
            # advertise a one-click path that dead-ends for that config.
            from src.orchestrator_security import is_config_secret_env_allowed

            row["token_env_allowlisted"] = is_config_secret_env_allowed(row["token_env"])
        derived.append(row)

    try:
        states = {s["table_id"]: s for s in sync_state_repo().get_all_states()}
    except Exception:
        states = {}
    try:
        pkg_members = data_packages_repo().list_member_ids_bulk()
        packages = {p["id"]: p for p in data_packages_repo().list()}
    except Exception:
        pkg_members, packages = {}, {}
    # Every table any package carries — what the next-step row's first rung
    # subtracts a source's distributable rows from. Same `pid in packages`
    # filter `feeds` applies below, so a membership row pointing at a deleted
    # package cannot make a table look delivered.
    packaged_table_ids: set[str] = set()
    for _pid, _tids in pkg_members.items():
        if _pid in packages:
            packaged_table_ids.update(_tids)
    try:
        pkg_grants: dict[str, list] = {}
        for g in resource_grants_repo().list_all(resource_type="data_package"):
            pkg_grants.setdefault(g["resource_id"], []).append(g)
    except Exception:
        pkg_grants = {}
    try:
        groups = {g["id"]: g for g in user_groups_repo().list_all()}
        members_repo = user_group_members_repo()
    except Exception:
        groups, members_repo = {}, None

    # Semantic-layer counts, per `source_ref` (== connection id).
    sem_metrics: dict[str, int] = {}
    sem_terms: dict[str, int] = {}
    try:
        from src.repositories import glossary_repo, metric_repo

        for m in metric_repo().list():
            if m.get("source") in KEBOOLA_SEMANTIC_LAYER_SOURCES and m.get("source_ref"):
                sem_metrics[m["source_ref"]] = sem_metrics.get(m["source_ref"], 0) + 1
        for t in glossary_repo().list(limit=100000):
            if t.get("source") in KEBOOLA_SEMANTIC_LAYER_SOURCES and t.get("source_ref"):
                sem_terms[t["source_ref"]] = sem_terms.get(t["source_ref"], 0) + 1
    except Exception as e:
        logger.warning("data-sources pipelines: semantic counts unavailable: %s", e)

    def _has_master(conn_id: str) -> bool:
        try:
            from app.api.admin_source_connections import master_secret_key
            from src.repositories import connection_secrets_repo

            return bool(connection_secrets_repo().has(master_secret_key(conn_id)))
        except Exception:
            return False

    # ── SharePoint batched precomputation, once for every connection on the
    # page rather than once PER connection (which itself used to mean once
    # PER SCOPE — up to ~180 on a real connection). See
    # `_sharepoint_pipeline_cell`'s docstring for what each precomputed dict
    # replaces.
    sharepoint_conns = [c for c in connections if (c.get("source_type") or "") == "sharepoint"]
    all_sp_scope_ids: set[str] = set()
    for c in sharepoint_conns:
        try:
            raw_scopes = (c.get("config") or {}).get("scopes") or []
            all_sp_scope_ids.update(
                s["collection_id"] for s in raw_scopes if isinstance(s, dict) and s.get("collection_id")
            )
        except Exception as e:
            logger.debug("data-sources pipelines: could not resolve scope collections for %s: %s", c.get("id"), e)
    corpus_status_counts: dict[str, dict[str, int]] = {}
    collection_grants_by_id: dict[str, set] = {}
    group_names_by_id: dict[str, str] = {}
    latest_crawl_by_connection: dict[str, dict] = {}
    latest_facts_run_by_connection: dict[str, dict | None] | None = None
    if sharepoint_conns:
        try:
            from src.repositories import corpus_files_repo

            corpus_status_counts = corpus_files_repo().status_counts_for_corpora(sorted(all_sp_scope_ids))
        except Exception as e:
            logger.warning("data-sources pipelines: corpus file status counts unavailable: %s", e)
        try:
            from src.repositories import resource_grants_repo

            for g in resource_grants_repo().list_all(resource_type="collection"):
                collection_grants_by_id.setdefault(g["resource_id"], set()).add(g["group_id"])
        except Exception as e:
            logger.warning("data-sources pipelines: collection grants unavailable: %s", e)
        try:
            group_names_by_id = {g["id"]: g["name"] for g in user_groups_repo().list_all()}
        except Exception as e:
            logger.warning("data-sources pipelines: group names unavailable: %s", e)
        try:
            # Issue #2595 — every SharePoint connection's newest top-level
            # run in ONE indexed `DISTINCT ON` (never one round trip per
            # card), so the card can say "last run 6 min ago" at render
            # time instead of waiting on, and depending entirely on, the
            # live status poll. PG-only (A3): a DuckDB-backed instance
            # leaves this empty and every card's `last_crawl` stays `None`.
            from src.repositories import extraction_runs_repo

            latest_crawl_by_connection = extraction_runs_repo().list_latest_for_connections(
                [str(c["id"]) for c in sharepoint_conns]
            )
        except Exception as e:
            logger.debug("data-sources pipelines: latest extraction runs unavailable: %s", e)
        try:
            from src.repositories import graph_ingest_runs_repo

            latest_facts_run_by_connection = graph_ingest_runs_repo().latest_for_corpus_ids_by_key(
                {
                    str(c["id"]): [
                        s["collection_id"]
                        for s in (c.get("config") or {}).get("scopes") or []
                        if isinstance(s, dict) and s.get("collection_id")
                    ]
                    for c in sharepoint_conns
                }
            )
        except Exception as e:
            logger.debug("data-sources pipelines: facts ingest run reports unavailable: %s", e)

    now = datetime.now(UTC)
    for conn in [*connections, *derived]:
        cid = conn["id"]
        cells: dict[str, dict] = {}

        # ── Tables
        stype = conn.get("source_type") or ""
        own = list(by_conn.get(cid, []))
        unlinked = unlinked_by_type.get(stype, [])
        basis = "connection"
        if conns_per_type.get(stype, 0) == 1 and unlinked:
            # Only one connection of this type — the pre-tracking rows can
            # only be its own, so attribute rather than report them as
            # orphans the admin cannot place.
            own += unlinked
            basis = "source_type"
            unlinked = []
        # How many of this source's rows a package could carry to a laptop,
        # and how many of those nobody has bundled. `_source_next_step` keys
        # off THESE, not the raw count — see `_PACKAGEABLE_QUERY_MODES`.
        distributable_rows = [t for t in own if (t.get("query_mode") or "") in _PACKAGEABLE_QUERY_MODES]
        cells["tables"] = {
            "count": len(own),
            "basis": basis,
            "unlinked": len(unlinked),
            "distributable": len(distributable_rows),
            "unpackaged": sum(1 for t in distributable_rows if t["id"] not in packaged_table_ids),
        }

        # ── Sync: the freshest run across this source's tables, and how many
        # are currently in error. `internal`/remote rows have no sync state,
        # so a source with none reads "not synced" rather than an error.
        errors = 0
        latest = None
        for t in own:
            st = sync_state_row_for_registry_row(t, states) or {}  # #2606
            if (st.get("status") or "") not in ("", "ok", "skipped"):
                errors += 1
            ts = st.get("last_sync")
            if ts is not None:
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=UTC)
                if latest is None or ts > latest:
                    latest = ts
        cells["sync"] = {
            "errors": errors,
            "last_sync": latest.isoformat() if latest else None,
            "age_minutes": int((now - latest).total_seconds() // 60) if latest else None,
        }

        # ── Semantic layer (Keboola only — the Metastore is a Keboola API).
        if stype == "keboola":
            cells["semantic"] = {
                "token": _has_master(cid),
                "metrics": sem_metrics.get(cid, 0),
                "terms": sem_terms.get(cid, 0),
            }

        # ── Cost guard (BigQuery / Snowflake). A remote source never syncs,
        # so the cell in the sync slot has to be the thing that CAN go wrong
        # with it: what a query is allowed to scan before the server refuses
        # it. Both caps are read from live config, so an operator who raised one
        # sees their number here rather than the documented default.
        if stype == "bigquery":
            cells["cost"] = {
                "scan": _gib(_bq_cap("bq_max_scan_bytes", 5_368_709_120)),
                "materialize": _gib(_bq_cap("max_bytes_per_materialize", 10_737_418_240)),
            }
        if stype == "snowflake":
            has_materialized = any(t.get("query_mode") == "materialized" for t in own)
            materialize_cap = _gib(_sf_cap("max_bytes_per_materialize", 10_737_418_240))
            if has_materialized:
                # Materialized rows sync, so show the sync cell and explain the
                # cost guard in its title instead of replacing it.
                cells["sync"]["title"] = (
                    f"Live queries run on Snowflake directly (no local scan cap). "
                    f"Materialized rows are refused above {materialize_cap}. Editable in server config."
                )
            else:
                cells["cost"] = {
                    "scan": "remote",
                    "materialize": materialize_cap,
                    "title": "Live queries run on Snowflake directly (no local scan cap). Materialized rows are refused above the materialize cap. Editable in server config.",
                }

        if stype == "databricks":
            has_materialized = any(t.get("query_mode") == "materialized" for t in own)
            remote_cap = _gib(_db_cap("max_bytes_per_remote_query", 1_073_741_824))
            materialize_cap = _gib(_db_cap("max_bytes_per_materialize", 10_737_418_240))
            if has_materialized:
                cells["sync"]["title"] = (
                    f"Databricks queries run on the SQL warehouse. "
                    f"Remote results are capped at {remote_cap}; materialized rows are refused above {materialize_cap}. Editable in server config."
                )
            else:
                cells["cost"] = {
                    "scan": remote_cap,
                    "materialize": materialize_cap,
                    "title": "Databricks queries run on the SQL warehouse. Remote results are capped at the scan limit and materialized rows are refused above the materialize cap. Editable in server config.",
                }

        # ── File source (sharepoint): a DIFFERENT pipeline shape entirely —
        # crawl → text extraction + scan transcription → facts → graph, not
        # tables/sync (spec §13.2 "Source card"). See
        # `_sharepoint_pipeline_cell` for what each sub-block means and its
        # honesty notes (placeholder cost, interim scope heuristic).
        if stype == "sharepoint":
            cells["file_source"] = _sharepoint_pipeline_cell(
                conn,
                user,
                corpus_status_counts=corpus_status_counts,
                collection_grants_by_id=collection_grants_by_id,
                group_names_by_id=group_names_by_id,
                latest_crawl_by_connection=latest_crawl_by_connection,
                latest_facts_run_by_connection=latest_facts_run_by_connection,
            )

        # ── Feeds: packages holding this source's tables → groups granted →
        # people reached. The end of the chain the redesign cares about; a
        # source with tables in no package reads "0 packages", which is the
        # honest answer to "who is getting this data".
        own_ids = {t["id"] for t in own}
        feeding = [pid for pid, tids in pkg_members.items() if own_ids.intersection(tids) and pid in packages]
        granted_group_ids = {g["group_id"] for pid in feeding for g in pkg_grants.get(pid, [])}
        everyone_ids = {g["id"] for g in groups.values() if g.get("is_system") and g.get("name") == "Everyone"}
        people = 0
        if granted_group_ids & everyone_ids:
            people = -1  # sentinel: everyone (the template words it)
        elif members_repo is not None:
            reached: set[str] = set()
            for gid in granted_group_ids:
                try:
                    reached.update(m["id"] for m in members_repo.list_members_for_group(gid))
                except Exception:
                    pass
            people = len(reached)
        cells["feeds"] = {
            "packages": len(feeding),
            "groups": len(granted_group_ids),
            "people": people,
        }
        # …and, when that chain is unfinished, the one move that advances it.
        # Folded from the two cells above, and carried in the same dict
        # `/api/admin/source-pipelines` serves — so a mutation that finishes
        # the chain drops the row without a page reload.
        cells["feeds"]["next"] = _source_next_step(stype, cells["tables"], cells["feeds"])

        out[cid] = cells
    return {"pipelines": out, "derived": derived}


# Not a real cost model: Agnes has no visibility into the producer's LLM
# extraction cost per item (that spend happens entirely outside this
# instance, in the crawler's own pipeline). This constant only keeps the
# source card's cost cell from being blank — spec §13.2 asks for "the
# queue's cost in $" but the only honest input Agnes holds is a rejected/
# deferred item COUNT from the last run report, not a $ figure. Replace once
# the producer reports real per-item cost.

# Every `claims_rejected` reason the verbatim gate itself produces (spec §8 +
# §8.4) — both fold into the "rejected quotes" badge, never "protocol
# errors" (unresolved doc id, malformed edge, …), even though they are
# distinct reasons an operator can tell apart in the drawer.
_VERBATIM_GATE_REASONS = frozenset({"verbatim_gate_failed", "quote_not_meaningful"})


def _resolve_sharepoint_rejection_doc_labels(doc_ids: list[str]) -> dict[str, dict]:
    """Resolve "Last run" rejection rows' ``doc_id``s (the crawler's
    ``sha256[:16]`` citation key, e.g. ``6a8e0bc93c07c56a``) to the corpus
    file name + collection name each belongs to, for the card's drawer — a
    bare hash "tells nobody anything" (live-use feedback, TCRD-240/241
    follow-up).

    ONE batched call (:meth:`corpus_file_sources_repo().resolve_doc_labels`)
    for every id at once — this used to be 3 round trips PER unique doc_id
    (a mapping lookup, a corpus_files get, a file_corpora get), which on a
    run with hundreds of rejected/deferred claims dominated this cell's own
    query count. An id this instance has never seen, or any lookup failure
    (PG-only ``corpus_file_sources`` on a DuckDB-backed instance, …), is
    simply absent from the returned dict — the caller renders that as the
    honest "not in any collection" fallback next to the raw sha16, never a
    guess, and never a 500 for the card (resolution is a read-only display
    nicety).
    """
    if not doc_ids:
        return {}
    try:
        from src.repositories import corpus_file_sources_repo

        return corpus_file_sources_repo().resolve_doc_labels(doc_ids)
    except Exception as e:
        logger.debug("sharepoint pipeline cell: doc_id resolution failed: %s", e)
        return {}


def _enrich_sharepoint_rejection_rows(rows: list[dict], doc_labels: dict[str, dict] | None = None) -> list[dict]:
    """Add a resolved ``doc`` key (``{name, collection}`` or ``None``) to
    each "Last run" rejection/deferred row. Every original key (``row``,
    ``reason``, ``doc_id``, …) is preserved untouched — this only adds
    information, it never replaces the raw fields the drawer's category
    counts and any other reader of this cell already depend on.

    ``doc_labels``, when the caller precomputed it via ONE
    :func:`_resolve_sharepoint_rejection_doc_labels` call spanning EVERY
    rejection category for this run (not just this one list — the same
    doc_id can recur across ``rejected_quotes``/``deferred``/…), is reused
    as-is. ``None`` (a caller with just one list, e.g. a direct unit test)
    resolves this list's own doc_ids in one batched call — the same shape,
    at the one-list cost.
    """
    if doc_labels is None:
        doc_labels = _resolve_sharepoint_rejection_doc_labels(
            sorted({row.get("doc_id") for row in rows if row.get("doc_id")})
        )
    enriched = []
    for row in rows:
        row = dict(row)
        doc_id = row.get("doc_id")
        row["doc"] = doc_labels.get(doc_id) if doc_id else None
        enriched.append(row)
    return enriched


def _crawl_liveness_status(run: dict) -> str:
    """This run's status as the card may honestly CLAIM it, not as the row
    happens to store it.

    A worker killed outright finalizes nothing, so a row can sit at
    ``running`` forever. `GET …/extraction/status` already refuses to repeat
    that (``app/api/admin_extraction.py::_derived_outcome``) — but the source
    card's own poll is gated on `document.visibilityState`, so a background
    tab never reaches that endpoint and would keep rendering "Running" for a
    crawl that died in the night. That is the same defect as issue #2595 with
    its sign flipped, and it belongs to the server-rendered path too.

    Deliberately the CHECKPOINT-AGE half of `_derived_outcome` only, reusing
    its threshold (``_stall_after_s``) rather than a second copy of the
    number. The other half asks the ``jobs`` table whether the owning job
    failed, and that is one query PER CONNECTION on a page fold whose whole
    cost contract is "one batched read" (this function's own history: a
    per-scope loop here once took the app down). So: a quiet row is reported
    ``stalled``, which is true and cheap; a row whose JOB failed while its
    checkpoint is still fresh keeps reading ``running`` until the first poll
    lands, which is a window of seconds on a visible tab and the narrower,
    shorter-lived of the two claims. `_derived_outcome` remains the whole
    rule; this is its cheap, strictly-weaker prefix, and it never contradicts
    it — every status it returns is one that endpoint would also return.
    """
    stored = str(run.get("status") or "running")
    if stored != "running":
        return stored
    from app.api.admin_extraction import _age_s, _stall_after_s

    stale_s = _age_s(run.get("checkpoint_at"))
    if stale_s is not None and stale_s > _stall_after_s():
        return "stalled"
    return "running"


def _sharepoint_pipeline_cell(
    conn: dict,
    user: dict | None,
    *,
    corpus_status_counts: dict[str, dict[str, int]] | None = None,
    collection_grants_by_id: dict[str, set] | None = None,
    group_names_by_id: dict[str, str] | None = None,
    latest_crawl_by_connection: dict[str, dict] | None = None,
    latest_facts_run_by_connection: dict[str, dict | None] | None = None,
) -> dict:
    """The file-source pipeline strip + card rows for a SharePoint connection
    (spec §13.2 "Source card"): crawl → text extraction + scan transcription
    → facts → graph counts, a queue-cost PLACEHOLDER (see the constant
    above), the static schedule line, the certificate row (origin + set-date,
    never the value), the identity-matching row, and the LAST persisted
    ingest run's error badges — each carrying its itemized detail for the
    admin's filtered drawer — and `last_crawl`, the newest top-level
    `extraction_runs` row (issue #2595; not to be confused with `last_run`
    below, which is the newest FACTS-INGEST run report and a different
    table entirely).

    `corpus_status_counts`/`collection_grants_by_id`/`group_names_by_id`/
    `latest_crawl_by_connection` are optional PRECOMPUTED batched reads:
    `_source_inventory` builds each ONCE across every SharePoint connection
    on the page (rather than once per connection, per scope) and passes them
    down. Omitting any (any direct/isolated call, e.g. a unit test) falls
    back to computing it for just this connection — the same answer, at the
    one-connection cost this function used to pay for every connection on
    the page. `group_names_by_id` (id →
    name, `user_groups_repo().list_all()`) is what lets `identity.
    group_names` name the matched groups without a second round-trip once
    the card is expanded (source-card redesign §8 — the head's `Shared
    with` tile).

    **"Scope collections" is this connection's OWN scope mapping** — every
    confirmed scope's `collection_id` off `conn["config"]["scopes"]`, the
    same rows the crawl itself routes documents into (`connectors.
    sharepoint.crawler._confirmed_scopes` reads the identical field). This
    used to be `graph_ingest_runs_repo().distinct_corpus_ids()` — every
    collection this INSTANCE had ever ingested FACTS into, a proxy that only
    worked once a document reached the (opt-in, off-by-default) facts stage.
    A crawl with `extraction.facts.enabled: false` — the common case — has
    ALWAYS ingested documents, but the proxy returned `[]` for it, so
    `cell["crawl"]["documents"]` and `cell["extract"]` read as zero/empty on
    an instance that had already indexed real files (live symptom: "CRAWL —
    0 documents", "EXTRACTION — Nothing yet" on a connection with 71
    `indexed` files). The connection's own scopes are exact, not a proxy,
    and read correctly whether or not the facts stage has ever run.

    **Error badge categories are a deliberate, narrower simplification** of
    spec §13.2's illustrative four (unsupported type / model error / deleted
    / rejected quote) — those live in the CRAWLER's own per-document error
    log, which Agnes never receives. The badges below are the ones Agnes's
    own ingest run report actually carries: `rejected_quotes` (the verbatim
    gate, spec §8, doing its job — both `verbatim_gate_failed` and the
    meaningfulness floor's `quote_not_meaningful`, §8.4: two different
    reasons the SAME gate refuses a quote), `deferred` (a claim whose file
    was not yet `indexed` — free retry once it is), `protocol_errors` (every
    OTHER `claims_rejected` reason — unresolved doc id, malformed edge,
    alias type conflict, …), and `source_urls_rejected` (O7 follow-up: a
    document's `source_url` the ingest validator dropped — the claim itself
    still wrote, only its citation link is missing; a producer that never
    sends `source_url` is not in this list at all).

    Every sub-block degrades independently on its own `try/except` — a
    repo call that raises (PG-only `RequiresPostgresBackend` on a
    DuckDB-backed instance, a misconfigured certificate, no vault) yields a
    partial/empty shape for that block, never a 500 for the whole page.
    """
    cell: dict[str, Any] = {}

    scope_ids: list[str] = []
    try:
        raw_scopes = (conn.get("config") or {}).get("scopes") or []
        scope_ids = sorted({s["collection_id"] for s in raw_scopes if isinstance(s, dict) and s.get("collection_id")})
    except Exception as e:  # noqa: BLE001 — a malformed config degrades, never a 500
        logger.debug("sharepoint pipeline cell: could not resolve scope collections: %s", e)

    # ── crawl / extract: corpus_files across scope collections, bucketed by
    # processing_status (the five-state lifecycle: pending | processing |
    # indexed | needs_review | rejected).
    #
    # `corpus_status_counts`, when the caller (`_source_inventory`) already
    # computed it for every SharePoint connection's scopes in one batched
    # `corpus_files_repo().status_counts_for_corpora()` call, is reused
    # as-is — this used to call `list_for_corpus(scope_id)` once PER SCOPE
    # (up to ~180 on a real connection), which made this cell's query count
    # scale with scope count instead of staying flat. `None` (a caller that
    # hasn't precomputed it — e.g. a direct unit-test call) falls back to
    # doing that one batched call itself, scoped to this connection alone.
    documents = 0
    extracted: dict[str, int] = {}
    if scope_ids:
        try:
            if corpus_status_counts is None:
                from src.repositories import corpus_files_repo

                corpus_status_counts = corpus_files_repo().status_counts_for_corpora(scope_ids)
            for scope_id in scope_ids:
                for status, n in corpus_status_counts.get(scope_id, {}).items():
                    documents += n
                    extracted[status] = extracted.get(status, 0) + n
        except Exception as e:
            logger.warning("sharepoint pipeline cell: could not list corpus files: %s", e)
    cell["crawl"] = {"documents": documents}
    cell["extract"] = extracted

    # ── last_crawl: the newest TOP-LEVEL `extraction_runs` row for this
    # connection, or `None` when it has genuinely never run (issue #2595).
    #
    # Server-rendered on purpose. The card's state chip used to learn "has
    # this ever run" ONLY from the live `…/extraction/status` poll, and its
    # one healthy rung required `next_run_at` as well — which is `null`
    # whenever the instance-wide sweep (`extraction.schedule`, shipped
    # EMPTY) is unconfigured or this connection's own cadence is `off`. On a
    # stock instance that rung was unreachable, so a connection with a
    # finished crawl behind it read "Never run" forever: reported against an
    # instance with 292k files indexed and an 805k-fact graph built out of
    # them, which is the opposite of an empty state and invites a needless
    # full re-crawl. The chip now reads this at first paint and the head's
    # `Last run` tile prints its checkpoint; the poll still overrides both
    # the moment it lands, being newer and richer.
    #
    # Batched by `_source_inventory` across every SharePoint connection on
    # the page (`list_latest_for_connections`, one indexed `DISTINCT ON`)
    # and passed in; a direct/isolated call (a unit test) falls back to the
    # same method scoped to this connection alone. PG-only (A3 ratchet —
    # `extraction_runs` has no DuckDB sibling), so a DuckDB-backed instance
    # degrades to `None` here exactly like every other sub-block, never a
    # 500 for the whole page.
    cell["last_crawl"] = None
    try:
        by_connection = latest_crawl_by_connection
        if by_connection is None:
            from src.repositories import extraction_runs_repo

            by_connection = extraction_runs_repo().list_latest_for_connections([str(conn["id"])])
        run = by_connection.get(str(conn["id"]))
        if run:
            cell["last_crawl"] = {
                "id": run.get("id"),
                "status": _crawl_liveness_status(run),
                "stored_status": run.get("status"),
                "started_at": run.get("started_at"),
                "finished_at": run.get("finished_at"),
                "checkpoint_at": run.get("checkpoint_at"),
                "files_done": run.get("files_done"),
            }
    except Exception as e:  # noqa: BLE001 — a status cell degrades, never a 500
        logger.debug("sharepoint pipeline cell: last crawl unavailable for %s: %s", conn.get("id"), e)

    # ── facts / graph: NOT computed here (perf follow-up, 2026-09-03 live
    # finding). `count_visible_nodes_for_collections`/`count_visible_edges_
    # for_collections` run one query EACH per corpus_id — correct and
    # deliberate (see their own docstrings: the caller's readable set
    # resolves once, but the per-collection COUNT is a genuinely separate,
    # security-scoped read every time), but that means 2 statements per
    # scope. Summed across every SharePoint connection's scopes on the page
    # (up to ~180 each), that dominated the page's own render time on a live
    # instance — 22 of ~28 samples of a page load's `pg_stat_activity` were
    # exactly these two statements. This cell fold must cost ZERO
    # `claims`-touching statements (`tests/test_admin_data_sources_page.py`'s
    # bounded-queries guard), so `cell["graph"]` is `None` here — the strip
    # fetches it lazily, per connection, via
    # `GET /api/admin/sharepoint/connections/{id}/facts-graph-counts`
    # (`app/api/admin_sharepoint.py::facts_graph_counts`) once the card has
    # painted, never blocking the page response.
    cell["graph"] = None

    # ── the last persisted run report (see graph_ingest_runs_pg.py) — the
    # error badges' source, and this cell's only input for the cost
    # placeholder above.
    last_run = None
    try:
        by_connection_facts = latest_facts_run_by_connection
        if by_connection_facts is None:
            from src.repositories import graph_ingest_runs_repo

            by_connection_facts = graph_ingest_runs_repo().latest_for_corpus_ids_by_key({str(conn["id"]): scope_ids})
        last_run = by_connection_facts.get(str(conn["id"]))
    except Exception as e:
        logger.debug("sharepoint pipeline cell: run report history unavailable: %s", e)

    if last_run is not None:
        claims_rejected = last_run.get("claims_rejected") or []
        deferred = last_run.get("deferred") or []
        # O7 follow-up: NOT folded into `protocol_errors` — a dropped
        # `source_url` never rejects the claim (it still writes), so it is
        # a different signal than every `claims_rejected` reason and gets
        # its own badge rather than muddying "why was nothing written".
        source_urls_rejected = last_run.get("source_urls_rejected") or []
        rejected_quotes = [r for r in claims_rejected if r.get("reason") in _VERBATIM_GATE_REASONS]
        protocol_errors = [r for r in claims_rejected if r.get("reason") not in _VERBATIM_GATE_REASONS]
        queue_items = len(rejected_quotes) + len(protocol_errors) + len(deferred)
        # Honest queue signal (UX review 2026-08-31, finding on the fabricated
        # `$0.02 × items` figure): a COUNT of items awaiting review is a fact;
        # a dollar figure with no price model behind it is not. Real cost
        # rendering arrives with operator-configured pricing (extraction
        # observability spec §5) — until then no `$` is shown here at all.
        cell["queue"] = {"items": queue_items}
        # One doc_id resolution pass across ALL FOUR categories — a doc_id
        # rejected on one claim and deferred on another otherwise resolves
        # twice. See `_resolve_sharepoint_rejection_doc_labels`.
        all_doc_ids = sorted(
            {
                row.get("doc_id")
                for row in (*rejected_quotes, *deferred, *protocol_errors, *source_urls_rejected)
                if row.get("doc_id")
            }
        )
        doc_labels = _resolve_sharepoint_rejection_doc_labels(all_doc_ids)
        cell["last_run"] = {
            "id": last_run.get("id"),
            "created_at": last_run.get("created_at"),
            "rejected_quotes": _enrich_sharepoint_rejection_rows(rejected_quotes, doc_labels),
            "deferred": _enrich_sharepoint_rejection_rows(deferred, doc_labels),
            "protocol_errors": _enrich_sharepoint_rejection_rows(protocol_errors, doc_labels),
            "source_urls_rejected": _enrich_sharepoint_rejection_rows(source_urls_rejected, doc_labels),
        }
    else:
        cell["queue"] = {"items": 0}
        cell["last_run"] = None

    # ── schedule: static text — the crawl runs externally, so this is
    # honestly a label, never live state (spec §13.2's "hourly delta · 03:00
    # full check · extraction in its own lane" collapsed to one line here).
    #
    # `in_agnes` (TCRD-226) is a SEPARATE, additive sub-object: the
    # in-Agnes `corpus-extraction` job kind's own schedule state for THIS
    # connection — whether sharepoint.enabled is on, the configured cadence
    # (if any), and this connection's own last/next run (last_run_at is
    # this connection's own `config.extraction.last_run_at`, the SAME
    # bookkeeping `app/api/admin_sharepoint.py::_record_extraction_dispatch`
    # writes; next_run_at is a best-effort display estimate,
    # `src.scheduler.next_due_at` — see its own docstring for why it is
    # never the source of truth for an actual dispatch). Never confused
    # with the static `text` above, which describes the EXTERNAL
    # producer's own crawl cadence, not Agnes's job queue.
    in_agnes_schedule: dict[str, Any] = {
        "enabled": False,
        "schedule": None,
        "last_run_at": None,
        "next_run_at": None,
        # Honest-UI gate: the SAME two gates the manual trigger (`POST
        # .../extract`) and the scheduled sweep (`POST .../extraction/
        # run-due`) check BEFORE enqueueing — see `_extraction_readiness`
        # below. Computed here so the card can disable the "Run extraction
        # now" button instead of letting the click land a 409 the server
        # already knows about. Defaults closed (not ready, no reason) if
        # the block below never runs.
        "extraction_ready": False,
        "extraction_unready_reason": None,
        # The "Extract facts now" gate — the standalone
        # `sharepoint-facts-extraction` pass. Same posture as the two keys
        # above: computed here so the card disables the button with the
        # reason instead of letting the click land a 409 the server already
        # knows about, and closed (not ready, no switch named) if the block
        # below never runs.
        "facts_extraction_ready": False,
        "facts_extraction_unready_switch": None,
    }
    try:
        from app.instance_config import feature_enabled, get_value
        from src.scheduler import next_due_at

        in_agnes_schedule["enabled"] = feature_enabled(
            "sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False
        )
        schedule_cfg = str(get_value("extraction", "schedule", default="") or "").strip() or None
        in_agnes_schedule["schedule"] = schedule_cfg
        extraction_state = (conn.get("config") or {}).get("extraction") or {}
        last_run_at = extraction_state.get("last_run_at")
        in_agnes_schedule["last_run_at"] = last_run_at
        if schedule_cfg:
            next_run = next_due_at(schedule_cfg, last_run_at)
            in_agnes_schedule["next_run_at"] = next_run.isoformat() if next_run else None

        # `extraction_unready_reason` carries the SAME slug the 409 body's
        # `error` key uses (`extraction_disabled` /
        # `extraction_producer_not_configured`) — the frontend maps it to a
        # human sentence, same pattern as the rejection-reason badges below.
        from app.api.admin_sharepoint import _extraction_readiness

        usable, error = _extraction_readiness()
        in_agnes_schedule["extraction_ready"] = usable
        in_agnes_schedule["extraction_unready_reason"] = None if usable else (error or {}).get("error")

        # The facts pass honours the connector switch first (router-level:
        # the whole `/api/admin/sharepoint/*` surface answers `409
        # feature_disabled` without it) and then its own two switches —
        # `_facts_extraction_readiness`, the SAME check the trigger runs
        # before enqueueing, whose refusal names the key that is off. It
        # deliberately does NOT need the `extraction` dependency extra
        # (`extraction_dependencies_missing` above): the pass reads
        # already-converted markdown, never raw documents.
        from app.api.admin_sharepoint import _facts_extraction_readiness

        if not in_agnes_schedule["enabled"]:
            facts_usable, facts_switch = False, "sharepoint.enabled"
        else:
            facts_usable, facts_error = _facts_extraction_readiness()
            facts_switch = None if facts_usable else (facts_error or {}).get("switch")
        in_agnes_schedule["facts_extraction_ready"] = facts_usable
        in_agnes_schedule["facts_extraction_unready_switch"] = facts_switch
    except Exception as e:
        logger.debug("sharepoint pipeline cell: in-Agnes schedule state unavailable: %s", e)

    cell["schedule"] = {"text": "built-in crawler", "in_agnes": in_agnes_schedule}

    # ── certificate: origin + set-date from resolve_sharepoint_settings,
    # NEVER the value (spec §13.2). A resolution error (missing identity
    # fields, an unset/disallowed env var) is shown as its own message
    # rather than raised — this is a status row, not a gate. Enriched with
    # thumbprint/subject/issuer/expiry (`certificate_metadata` — same
    # derivation the standalone `GET .../certificate` endpoint calls, so
    # there is exactly one place that parses the certificate) so the card
    # answers two real failure modes: a registered certificate that doesn't
    # match what the connection presents, and one expiring silently.
    try:
        from connectors.sharepoint.graph_client import certificate_metadata
        from connectors.sharepoint.settings import resolve_sharepoint_settings

        settings = resolve_sharepoint_settings(conn)
        cert_cell: dict[str, Any] = {
            "origin": settings.credential_source,
            "env_name": settings.credential_env,
            "set_at": settings.credential_set_at.isoformat() if settings.credential_set_at else None,
            "auth_method": settings.auth_method,
            "error": None,
        }
        if settings.auth_method == "client_secret":
            # A client secret has no certificate to describe — the card
            # renders the method label instead of thumbprint/expiry rows.
            pass
        else:
            meta = certificate_metadata(settings.private_key)
            if meta["certificate"] is not None:
                cert_cell.update(meta["certificate"])
            else:
                # A resolvable-but-unusable certificate (no CERTIFICATE PEM
                # block, or one that fails to parse) — distinct from `error`
                # above, which is a settings-RESOLUTION failure, not a content
                # one.
                cert_cell["metadata_reason"] = meta["reason"]
        cell["certificate"] = cert_cell
    except Exception as e:
        # Logged, not just rendered: this block swallowed a real type bug
        # (a str set-date reaching .isoformat()) for as long as its only
        # signal was the word "unconfigured" on a card.
        logger.warning(
            "source card: sharepoint certificate row for connection %s failed to resolve",
            conn.get("id"),
            exc_info=True,
        )
        cell["certificate"] = {"origin": None, "env_name": None, "set_at": None, "error": str(e)}

    # ── identity: grants across scope collections — "N groups matched /
    # collections with no group", fail-closed (an ungranted collection is
    # invisible to everyone, spec §13.1's "under-sharing looks like a bug"
    # made visible as a count rather than discovered by an analyst).
    # `collections_total` (added alongside the card's rephrase to a plain
    # sharing-state sentence — "all scope collections have a group" needs to
    # know what "all" is) is `len(scope_ids)` regardless of whether the
    # grants lookup below succeeds — it costs no extra query.
    matched_group_ids: set[str] = set()
    collections_no_group = 0
    collections_total = len(scope_ids)
    if scope_ids:
        try:
            # `collection_grants_by_id`, when the caller precomputed it, is
            # the FULL grants-by-collection map across every scope on the
            # page — reused as-is rather than re-reading
            # `resource_grants_repo().list_all()` (a full table scan) once
            # per SharePoint connection. `None` (no caller-precomputed map)
            # falls back to reading it here, scoped to nothing since a
            # single read_all has no narrower form — same cost this always
            # paid for a lone connection.
            by_collection = collection_grants_by_id
            if by_collection is None:
                from src.repositories import resource_grants_repo

                by_collection = {}
                for g in resource_grants_repo().list_all(resource_type="collection"):
                    by_collection.setdefault(g["resource_id"], set()).add(g["group_id"])
            matched_group_ids = {gid for scope_id in scope_ids for gid in by_collection.get(scope_id, ())}
            collections_no_group = sum(1 for scope_id in scope_ids if not by_collection.get(scope_id))
        except Exception as e:
            logger.warning("sharepoint pipeline cell: grant lookup unavailable: %s", e)

    # Names for the matched group ids above — the source card's `Shared
    # with` tile (source-card redesign §2.1) renders `{groups} can search`
    # rather than a bare count, without a second fetch once the card
    # expands. Same "caller-precomputed map, else read it here" fallback as
    # `collection_grants_by_id`. Sorted so the tile's text is stable across
    # renders regardless of dict/set iteration order.
    group_names: list[str] = []
    if matched_group_ids:
        try:
            names_by_id = group_names_by_id
            if names_by_id is None:
                from src.repositories import user_groups_repo

                names_by_id = {g["id"]: g["name"] for g in user_groups_repo().list_all()}
            group_names = sorted(names_by_id[gid] for gid in matched_group_ids if gid in names_by_id)
        except Exception as e:
            logger.warning("sharepoint pipeline cell: group name lookup unavailable: %s", e)

    cell["identity"] = {
        "groups_matched": len(matched_group_ids),
        "collections_no_group": collections_no_group,
        "collections_total": collections_total,
        "group_names": group_names,
    }

    # ── scopes: the connection's OWN confirmed scope rows (`config.scopes`),
    # reused through `admin_sharepoint._scope_out` so the card renders
    # exactly the connect wizard's own step-3 "Share" shape — one source of
    # truth for what a scope row looks like, not a second projection that
    # can drift from it — but NOT rendered here (perf follow-up, 2026-09-03,
    # second finding on the same live instance): `cell["scopes"]` used to
    # carry every confirmed scope's ENRICHED row (path, collection, group
    # grants) for every SharePoint connection on the page at once — even
    # capped at `_CARD_SCOPES_CAP`, 8 connections x 50 scopes each still
    # inlined ~170 KB of JSON nothing on first paint reads (the identity
    # cell above already carries the honest summary counts a card needs at a
    # glance). The full, per-scope enriched list is now ALWAYS fetched
    # lazily by the card — `GET .../scopes` (`admin_sharepoint.list_scopes`,
    # the SAME `_scope_out` projection) — the instant it is expanded, never
    # baked into the page response. Only the cheap count survives here.
    cell["scopes_total"] = sum(1 for s in (conn.get("config") or {}).get("scopes") or [] if isinstance(s, dict))

    # ── anonymization (spec §9/§9.2/§13.2): "requested" (this connection's
    # own confirmed scopes marked anonymize=true, read straight off `conn` —
    # the SAME config `app/api/admin_sharepoint.py` writes) vs "declared"
    # (the LATEST persisted run report's `anonymization.scopes` — the
    # producer's own claim). Never collapse the two: a collection can be
    # requested with nothing declared yet (badge: "anonymization
    # requested", warn), or declared (badge: "anonymized", ok). A
    # collection declared but never requested is surfaced too — an operator
    # misconfiguration worth seeing, not hiding.
    requested_ids = {
        s.get("collection_id")
        for s in (conn.get("config") or {}).get("scopes") or []
        if isinstance(s, dict) and s.get("anonymize") and s.get("collection_id")
    }
    declared_ids: set[str] = set()
    if last_run is not None:
        anon = last_run.get("anonymization") or {}
        run_scopes = anon.get("scopes")
        if isinstance(run_scopes, dict):
            declared_ids = set(run_scopes.keys())
    cell["anonymization"] = {
        "requested": sorted(requested_ids),
        "declared": sorted(requested_ids & declared_ids),
        "pending": sorted(requested_ids - declared_ids),
    }

    return cell


def _bq_cap(key: str, default: int) -> int:
    """A BigQuery cost cap from live config, falling back to the documented
    default the API seeds it with (`_BQ_OPTIONAL_FIELD_DEFAULTS`)."""
    try:
        from app.instance_config import get_value

        raw = get_value("data_source", "bigquery", key, default=default)
        return int(raw) if raw is not None else default
    except Exception:
        return default


def _bigquery_credentialed() -> bool:
    """Whether this instance has a BigQuery service account at all — in the
    vault or in the environment. Either one is enough for the card to be true."""
    import os

    if os.getenv("BIGQUERY_SERVICE_ACCOUNT_JSON"):
        return True
    try:
        from src.repositories import system_secrets_repo

        return bool(system_secrets_repo().has("BIGQUERY_SERVICE_ACCOUNT_JSON"))
    except Exception:
        return False


def _snowflake_credentialed() -> bool:
    """Whether this instance has Snowflake coordinates + password available.

    The password may live in the env or in the vault, and the non-secret
    coordinates must be set in instance.yaml / /admin/server-config.
    """
    try:
        from connectors.snowflake.settings import resolve_snowflake_settings

        return bool(resolve_snowflake_settings())
    except Exception:
        return False


def _sf_cap(key: str, default: int) -> int:
    """A Snowflake materialize cap from live config."""
    try:
        from app.instance_config import get_value

        raw = get_value("data_source", "snowflake", key, default=default)
        return int(raw) if raw is not None else default
    except Exception:
        return default


def _databricks_credentialed() -> bool:
    """Whether this instance has Databricks host + warehouse + token."""
    try:
        from connectors.databricks.semantic_layer import resolve_databricks_settings

        return bool(resolve_databricks_settings())
    except Exception:
        return False


def _db_cap(key: str, default: int) -> int:
    """A Databricks cost cap from live config."""
    try:
        from app.instance_config import get_value

        raw = get_value("data_source", "databricks", key, default=default)
        return int(raw) if raw is not None else default
    except Exception:
        return default


def _keboola_instance_config() -> tuple[str, str]:
    """The instance-level Keboola `stack_url` + `token_env`, however they got
    there (`instance.yaml` or `/admin/server-config`).

    Shared by `_keboola_credentialed()` (which only needs the boolean half)
    and the derived Keboola card's "Import as managed connection" button
    (`_source_inventory()`), which needs the actual values to POST to
    `POST /api/admin/source-connections` without a second round trip.
    """
    from app.instance_config import get_value

    stack_url = (get_value("data_source", "keboola", "stack_url", default="") or "").strip()
    token_env = (
        get_value("data_source", "keboola", "token_env", default="KEBOOLA_STORAGE_TOKEN") or "KEBOOLA_STORAGE_TOKEN"
    ).strip()
    return stack_url, token_env


def _keboola_credentialed() -> bool:
    """Whether this instance has an instance-level Keboola stack URL + token
    — the pre-flight half of the same check
    `app.api.admin_keboola_test.test_connection` runs before it makes a
    network round trip, reused here because a card render cannot afford one.

    A `source_connections` registry row proves a Keboola PROJECT was
    connected through the multi-connection wizard; this proves the OLDER,
    still-supported path — `data_source.keboola.*` in instance.yaml /
    server-config plus a token in the environment or the vault — is usable
    even when no such row exists. That gap is exactly what left
    `_DERIVED_SOURCES` without a Keboola entry despite
    `app/connections_seed.py` seeding one on first boot only when both are
    already present.

    The 3-step fallback itself lives in
    `app.datasource_secrets.keboola_instance_token` — shared with the
    derived Keboola card's "Import as managed connection" vault-seeding
    step (`app/api/admin_source_connections.py`), which also needs to know
    WHICH of the three actually holds the value, not just whether one does.
    """
    stack_url, token_env = _keboola_instance_config()
    if not stack_url:
        return False

    from app.datasource_secrets import keboola_instance_token

    value, _provenance = keboola_instance_token(token_env)
    return value is not None


# The in-page lenses of /admin/semantic-layer: "coverage" (F4.1), "health"
# (F4.2), "mute" (F4.3) and "feedback" (F4.5) — all four are fully built.
_SEMANTIC_LAYER_ADMIN_TABS = ("coverage", "health", "mute", "feedback")

_SEMANTIC_LAYER_ADMIN_TAB_LABELS = {
    "coverage": "Coverage",
    "health": "Health",
    "mute": "Mute",
    "feedback": "Feedback",
}

# Column headers for the cross-domain grid, in the report's own order
# (src.semantic.coverage.DOMAINS). The keys travel to the client as-is; only
# the labels differ.
_COVERAGE_DOMAIN_LABELS = {
    "semantic": "Semantic",
    "metrics": "Metrics",
    "glossary": "Glossary",
    "skill": "Skill",
    "agent": "Agent",
    "knowledge_base": "Knowledge base",
}


@router.get("/admin/semantic-layer", response_class=HTMLResponse)
async def admin_semantic_layer_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Cross-source, cross-domain completeness for the semantic layer.

    REBUILT in F4.1. This was a Keboola sync-ops page — one row per
    master-token Keboola connection, with hand-computed "connections without a
    master token", "orphaned rows" and "legacy / unattributed" sections
    alongside. Every one of those is gone, replaced by ONE report that asks
    the same questions of EVERY connected source
    (``src.semantic.coverage.compute_cross_domain_coverage``), which is why
    this handler is now smaller than the page it replaces rather than larger:

    * a Keboola connection with no owner token is a ROW in that report (the
      wrapper fills the hole K0.5 leaves) instead of a list underneath it;
    * the connection-scoped "orphaned" count measured stale flat
      ``metric_definitions`` rows — projections of the canonical document, not
      the truth — and its successor is F4.2's source-agnostic
      "disconnected models" check over the document itself;
    * the "legacy / unattributed" bucket is the report's synthetic
      ``__local__`` source.

    The grid itself is fetched after paint, not rendered here: the report's
    Keboola provider makes upstream Metastore calls (the retired page already
    refused to block on those), and the report is Postgres-only, so a DuckDB
    instance gets an inline explanation instead of a page that will not load.

    What this handler still renders server-side is what the client cannot ask
    for: the tab shell, the Keboola sync strip, and the tagging form's
    options — the latter straight off ``app/resource_types.py``'s
    ``list_blocks`` delegates, the same projection /admin/access renders, so
    the two can never disagree about what is taggable.

    The Feedback tab (F4.5) is the same shape one layer down: the report queue
    is fetched after paint (also Postgres-only, and its status filter re-queries
    without a reload), so all this handler renders for it is the filter's
    vocabulary — read from the API's own ``FEEDBACK_STATUSES`` rather than
    re-typed, since a status the select offers but the endpoint rejects would
    400 on click.

    The Mute tab (F4.3) follows the same rule once more: the list of silenced
    checks is fetched after paint, and what this handler renders is the scope
    vocabulary the form composes from — the report's own ``DOMAINS`` and the
    connected sources, so a scope the picker offers is always a scope something
    is actually scored on.
    """
    from app.api.semantic_sources_refresh import get_sync_status_summary
    from app.resource_types import RESOURCE_TYPES, ResourceType
    from src.models.semantic_feedback import FEEDBACK_STATUSES
    from src.repositories import source_connections_repo
    from src.semantic.coverage import DOMAINS, LOCAL_BUCKET_ID, LOCAL_BUCKET_NAME, TAG_RESOURCE_TYPE_BY_DOMAIN

    ctx = _build_context(request, user=user)

    requested = (request.query_params.get("tab") or "").strip().lower()
    active_tab = requested if requested in _SEMANTIC_LAYER_ADMIN_TABS else "coverage"

    ctx["lens_tabs"] = [
        {
            "key": tab,
            "label": _SEMANTIC_LAYER_ADMIN_TAB_LABELS[tab],
            "href": f"/admin/semantic-layer?tab={tab}",
            "active": tab == active_tab,
        }
        for tab in _SEMANTIC_LAYER_ADMIN_TABS
    ]
    ctx["active_tab"] = active_tab
    ctx["coverage_domains"] = [{"key": key, "label": _COVERAGE_DOMAIN_LABELS[key]} for key in DOMAINS]
    # The Feedback tab's filter reads the API's own vocabulary rather than a
    # hand-typed copy: a status the select offers but the endpoint rejects
    # would 400 on click, and one it drops would hide reports.
    ctx["feedback_statuses"] = list(FEEDBACK_STATUSES)

    # The tagging form: one option group per taggable resource type, each
    # projected by the SAME `list_blocks` delegate the RBAC grant form uses.
    # Ordered as the report's columns are, so the picker and the grid read in
    # the same direction.
    tag_types = []
    for domain in ("skill", "agent", "knowledge_base"):
        resource_type = TAG_RESOURCE_TYPE_BY_DOMAIN[domain]
        spec = RESOURCE_TYPES[ResourceType(resource_type)]
        items = []
        for block in spec.list_blocks():
            for item in block.get("items") or []:
                items.append(
                    {
                        "resource_id": item.get("resource_id"),
                        "label": f"{block.get('name')} · {item.get('name')}" if block.get("name") else item.get("name"),
                    }
                )
        tag_types.append(
            {
                "key": resource_type,
                "label": spec.display_name,
                "id_format": spec.id_format,
                # NOT "items": Jinja resolves `tag_type.items` on a dict to
                # dict.items (the METHOD), so the template would iterate a
                # bound builtin and blow up at render time.
                "resources": items,
            }
        )
    ctx["tag_types"] = tag_types
    ctx["tag_sources"] = [
        {"id": c["id"], "name": c.get("name") or c["id"], "source_type": c.get("source_type") or ""}
        for c in source_connections_repo().list()
    ]
    ctx["prefill_tag_source"] = request.query_params.get("tag_source") or ""
    ctx["prefill_tag_type"] = request.query_params.get("tag_type") or ""

    # The Mute tab's scope picker. Two selects — source and domain, each with
    # an "any" option — compose all three scope forms (`domain:<d>`,
    # `source:<s>`, `source:<s>:domain:<d>`) without asking the admin to learn
    # the string grammar. The domain list is the report's own, so the picker
    # cannot offer a domain nothing is scored on; the source list adds the
    # synthetic local bucket, which IS a row in the report even though it is
    # not a connection.
    ctx["mute_domains"] = [{"key": key, "label": _COVERAGE_DOMAIN_LABELS[key]} for key in DOMAINS]
    ctx["mute_sources"] = [{"id": LOCAL_BUCKET_ID, "label": LOCAL_BUCKET_NAME}] + [
        {"id": source["id"], "label": source["name"] + (f" ({source['source_type']})" if source["source_type"] else "")}
        for source in ctx["tag_sources"]
    ]

    # The whole-sweep status the strip renders, and what its "Sync now"
    # button triggers: since #1707 Block 3 step 4 there is ONE scheduled
    # semantic refresh over every registered source, not a per-connector one.
    # Composed, not raw: the sweep summary is in-memory and therefore empty
    # after every redeploy, so this carries a durable fallback derived from
    # the sources' own `last_sync_at` for the strip to label as what it is.
    ctx["semantic_refresh_summary"] = get_sync_status_summary()
    return templates.TemplateResponse(request, "admin_semantic_layer.html", ctx)


# Shell-only route — every dynamic bit (list/add/sync/delete) is client-fetched
# against the existing /api/admin/semantic-sources* REST API
# (app/api/semantic_models.py), same pattern as /admin/mcp-sources above. This
# is upstream of /admin/semantic-layer: that page reports whether what was
# IMPORTED is complete and healthy (cross-domain coverage/health/mute/
# feedback); this one manages WHERE it comes from — `semantic_source` rows of
# any kind (git/upload/connection) and any registered adapter (native/
# keboola_metastore/snowflake_semantic/databricks_metric_views).
@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/semantic-sources",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/semantic-sources", response_class=HTMLResponse)
async def admin_semantic_sources_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """List page for registered semantic sources."""
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_semantic_sources.html", ctx)


@router.get("/admin/ontology", response_class=HTMLResponse)
async def admin_ontology_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Ontology builder (fact-graph-over-Collections §13.2) — a semantic
    model authored through the shared builder shell: Create | Preview left,
    numbered sections right, the right panel the source of truth, Save the
    only write. Zero new navigation (spec §13.2) — the only entry point is
    the link on ``/admin/semantic-layer``; this route carries no admin-nav
    entry of its own.

    When the ``facts`` flag is off, or the active backend is DuckDB (drafts
    are PG-only, A3 ratchet — the builder cannot persist a draft without
    Postgres), renders an explanatory empty state instead of 404ing, same
    posture as ``/apps`` when ``data_apps`` is disabled.
    """
    from app.instance_config import feature_enabled_with_legacy
    from src.repositories import use_pg

    ctx = _build_context(request, user=user)
    ctx["facts_enabled"] = feature_enabled_with_legacy("graph", "enabled", env_var="AGNES_GRAPH_ENABLED", default=False)
    ctx["pg_backend"] = use_pg()
    #: What the extraction pass actually produced, on the page of the person who
    #: configured it. It used to head the Library, where it answered a question
    #: no analyst was asking — a reader there wants their documents, and the
    #: node-type counts describe what was pulled OUT of documents. Here it is
    #: the answer to "did the crawl work, and what did it find", next to the
    #: controls that would fix a bad number. Static chips: this page has no
    #: filter for them to drive.
    ctx["library_type_map"] = _library_type_map(user)
    return templates.TemplateResponse(request, "ontology_builder.html", ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/database",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/database", response_class=HTMLResponse)
async def admin_database_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """DB backend state machine — current backend, allowed transitions,
    active migration progress. Standalone page (not buried in
    /admin/server-config) so the operator workflow is one click from
    the admin menu.
    """
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_database.html", ctx)


@router.get("/admin/users", response_class=HTMLResponse)
async def admin_users_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Admin page for user management."""
    ctx = _build_context(request, user=user)
    # Server-rendered first paint: the total-users metric and the
    # group-filter dropdown options. The table rows themselves are fetched
    # client-side from GET /api/users (recency window + search/group filter).
    ctx["total_users"] = users_repo().count_all()
    groups = user_groups_repo().list_all()
    ctx["groups"] = groups
    # Pre-built option list for the ds.dropdown() visual replacement (#1055)
    # of #group-filter — Jinja's expression grammar has no list-comprehension
    # syntax, so the {id, name} → {value, label} mapping happens here.
    ctx["group_filter_options"] = [{"value": "", "label": "All groups"}] + [
        {"value": g["id"], "label": g["name"]} for g in groups
    ]
    # Identity provider, for the strip above the table. Google Workspace
    # produces PEOPLE (sign-in + nightly group sync), not tables — so its
    # status belongs on the page showing the people it produces, not in Data.
    # `google_group_count` is what makes the strip checkable rather than
    # decorative: it is the number of groups Workspace actually owns here, so
    # "why isn't Maria in Finance yet?" starts with a real number.
    from app.instance_config import get_allowed_domains

    ctx["idp_domains"] = get_allowed_domains()
    ctx["google_group_count"] = sum(
        1 for g in groups if str(g.get("created_by") or "").startswith("system:google-sync")
    )
    return templates.TemplateResponse(request, "admin_users.html", ctx)


@router.get("/admin/users/{user_id}", response_class=HTMLResponse)
async def admin_user_detail_page(
    user_id: str,
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Per-user detail page — core role + module capabilities + effective-roles debug.

    Renders shell HTML; the JS bootstraps all role data via the admin REST API
    (/api/admin/internal-roles, /api/admin/users/{id}/role-grants,
    /api/admin/users/{id}/effective-roles). Server-side we only need the
    target user's email + name so the page header renders before the API
    round-trips finish; everything role-related is loaded client-side so an
    admin reload picks up state changes from a sibling tab without a
    full-page reload elsewhere.
    """
    repo = users_repo()
    target = repo.get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    ctx = _build_context(request, user=user, target_user=target, shares=_shares_owned_by(str(target["id"])))
    return templates.TemplateResponse(request, "admin_user_detail.html", ctx)


def _shares_owned_by(owner_id: str) -> dict:
    """Everything this person owns that is shared, and with whom.

    /admin/access shows a shared row from the GROUP's side ("Finance has
    Ada's agent"); nothing showed it from the person's side, so an admin
    following the owner's name off that row landed on a page that said
    nothing about sharing (audit U7). This is the other side of the same
    fact, rendered server-side from the same repositories — no new endpoint.

    Agents and collections only, for now: they are the two owner-shared kinds
    whose projections carry an owner. Data apps and skills do not yet, and
    are named as absent rather than silently left out. Reads only; every call
    exists on both app-state backends.
    """
    from src.repositories import (
        agents_repo,
        file_corpora_repo,
        resource_grants_repo,
        user_groups_repo,
        users_repo,
    )

    groups = {g["id"]: g.get("name") or g["id"] for g in user_groups_repo().list_all()}
    grants = resource_grants_repo()
    items: list[dict] = []
    for a in agents_repo().list_for_user(owner_id) or []:
        # `/admin/agents#agent-<id>` — the admin inventory, which lands on
        # this one row. Was `None` while no admin page for an agent existed.
        items.append(
            {"kind": "agent", "id": a["id"], "name": a.get("name") or a["id"], "href": f"/admin/agents#agent-{a['id']}"}
        )
    for c in file_corpora_repo().list_all() or []:
        if str(c.get("created_by") or "") == owner_id:
            # `/library/{slug}` — the route resolves by SLUG, and there is
            # no `/library/d/…` path. This built one anyway, so every
            # collection link in a person's Shares section 404'd. A
            # collection without a slug gets no link rather than a broken
            # one (the template renders the name plain when href is None).
            items.append(
                {
                    "kind": "collection",
                    "id": c["id"],
                    "name": c.get("name") or c["id"],
                    "href": f"/library/{c['slug']}" if c.get("slug") else None,
                }
            )

    by_kind = {k: grants.list_all(resource_type=k) for k in ("agent", "collection")}
    # Resolve who granted, once: ids to names (the Library records the sharer's
    # id), emails pass through.
    ids = sorted(
        {
            str(g.get("assigned_by"))
            for rows in by_kind.values()
            for g in rows
            if g.get("assigned_by") and "@" not in str(g.get("assigned_by"))
        }
    )
    who: dict[str, str] = {}
    if ids:
        try:
            for uid_, info_ in (users_repo().get_info_by_ids(ids) or {}).items():
                who[uid_] = (info_ or {}).get("name") or (info_ or {}).get("email") or uid_
        except Exception:  # a users-table read failure must not take the page down
            logger.exception("share names unresolved on /admin/users; falling back to raw ids")

    for it in items:
        it["grants"] = []
        for g in by_kind[it["kind"]]:
            if g.get("resource_id") != it["id"]:
                continue
            by = str(g.get("assigned_by") or "")
            it["grants"].append(
                {
                    "group_id": g.get("group_id"),
                    "group": groups.get(g.get("group_id"), g.get("group_id")),
                    "by_owner": by == owner_id,
                    "by": who.get(by, by.split("@")[0] if "@" in by else by),
                    "requirement": g.get("requirement") or "available",
                }
            )
        it["grants"].sort(key=lambda x: str(x["group"]).lower())
    items.sort(key=lambda x: (x["kind"], str(x["name"]).lower()))
    # Keyed `owned`, not `items`: in a Jinja template `shares.items` resolves
    # to the DICT's .items method before any key of that name, and `|length`
    # on a bound method is a TypeError at render time — which Jinja's compile
    # step cannot see. Found by rendering the page, not by compiling it.
    return {
        "owned": items,
        "shared": sum(1 for it in items if it["grants"]),
        "kinds_covered": ["agents", "collections"],
        "kinds_missing": ["data apps", "skills"],
    }


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/agents",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/agents", response_class=HTMLResponse)
def admin_agents_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Every agent on the instance, whoever owns it — Content → Agents
    (TCRD-282 / TCRD-283 item 5).

    `/agents` lists the CALLER's agents; `agent` has long been a grantable
    `ResourceType`, so an admin could grant what they could not list, and a
    leaver's agents — with the agent PATs minted for them — were invisible.
    Server-rendered from one batched projection
    (`app.services.admin_agents_inventory.build_inventory`); the two admin
    actions the rows offer live in `app/api/admin_agents.py`.

    Reading other people's agents is new admin reach, so the route declares
    a real audit action (`admin.agents_browse`) rather than an exemption.
    Not gated on the agent-profiles toggle: a disabled instance still holds
    seeded default agents and their tokens, and governance must reach them.

    Plain ``def``, not ``async def`` — the inventory is a stack of synchronous
    repository reads with zero ``await``s, so FastAPI offloads it to the worker
    pool instead of blocking the event loop (Tier-1 convention,
    `tests/test_event_loop_offload_guard.py`).
    """
    from app.services.admin_agents_inventory import build_inventory

    ctx = _build_context(request, user=user, inventory=build_inventory())
    return templates.TemplateResponse(request, "admin_agents.html", ctx)


@router.get("/admin/usage")
async def admin_usage_redirect(_user: dict = Depends(require_admin)):
    """Legacy URL — 308 to /admin/telemetry. The page was renamed in the
    platform-telemetry epic to match what's actually shown (tool/skill
    invocations from session JSONLs). Old bookmarks land on the right
    place without breaking."""
    return RedirectResponse(url="/admin/telemetry", status_code=308)


@router.get("/admin/telemetry", response_class=HTMLResponse)
async def admin_telemetry_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Interactive Telemetry page — filter / group-by / search on usage_events.

    All data loads client-side from /api/admin/telemetry/* (facets, kpis,
    query) so the page state lives in the URL and the server doesn't
    preload a fixed window's snapshot.
    """
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_usage.html", ctx)


@router.get("/admin/sessions", response_class=HTMLResponse)
async def admin_sessions_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Global Sessions browser — every collected session JSONL across all
    users. The list page is a shell; data loads client-side via
    /api/admin/sessions/{list,kpis,facets}."""
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_sessions.html", ctx)


@router.get("/admin/session-analysis", response_class=HTMLResponse)
async def admin_session_analysis_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Aggregate view of conversation facets — task categories, failure
    types, sentiment, by-corpus split. A shell; data loads client-side from
    /api/admin/session-analysis/summary, same as the sessions page next
    door."""
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_session_analysis.html", ctx)


@router.get("/admin/adoption", response_class=HTMLResponse)
async def admin_adoption_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Adoption dashboard — system-wide KPI cards (24h/7d/30d), 30-day
    daily trend charts, top skills, and a users-by-activity list. A shell;
    data loads client-side from /api/admin/adoption/*."""
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_adoption.html", ctx)


@router.get("/admin/adoption/users/{user_id}", response_class=HTMLResponse)
async def admin_adoption_user_page(
    user_id: str,
    request: Request,
    user: dict = Depends(require_admin),
):
    """Per-user adoption drill-down. Resolves the target user (404 if
    unknown) and renders a shell; data loads from
    /api/admin/adoption/users/{id}/*."""
    target = users_repo().get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    ctx = _build_context(
        request,
        user=user,
        target_user_id=user_id,
        target_user_email=target.get("email") or "",
        target_user_name=target.get("name") or "",
    )
    return templates.TemplateResponse(request, "admin_adoption_user.html", ctx)


@router.get("/admin/sessions/{username}/{session_file}", response_class=HTMLResponse)
async def admin_session_detail(
    request: Request,
    username: str,
    session_file: str,
    user: dict = Depends(require_admin),
):
    """Session transcript viewer. Username + session_file are revalidated by
    the API route (regex + path-escape guard) when /transcript is fetched;
    here we just render the shell."""
    ctx = _build_context(request, user=user, username=username, session_file=session_file)
    return templates.TemplateResponse(request, "admin_session_detail.html", ctx)


@router.get("/admin/groups", response_class=HTMLResponse)
async def admin_groups_redirect(request: Request, user: dict = Depends(require_admin)):
    """The group LIST is the Access workspace's left column.

    This URL was a full-width table of ``user_groups`` — name, description,
    origin, member and grant counts, created, edit/delete. Every one of
    those is on ``/admin/access`` now: the counts and the origin ride the
    selector rows, the description and the created date are the pane's
    header, and edit/delete are the header's two buttons. What the table
    could not do is the thing the page is for — change what a group can
    use — so the section had two tabs that were both a list of groups.

    ``#table:<id>`` (the /admin/tables deep link) is a fragment, so it never
    reaches the server; the workspace rewrites it to its own ``?resource=``
    spelling client-side. Kept as a 308 rather than deleted: this URL is
    linked from a dozen places, is in the admin keyboard shortcuts, and is
    what an operator's muscle memory types.
    """
    return RedirectResponse(url="/admin/access", status_code=308)


@router.get("/admin/groups/{group_id}", response_class=HTMLResponse)
async def admin_group_detail_redirect(
    group_id: str,
    request: Request,
    user: dict = Depends(require_admin),
):
    """A single group is the Access workspace with that group selected.

    The detail page carried a header plus Members and Access tabs. Those
    two tabs are the workspace's two panes, side by side rather than behind
    a switch, and the header is the pane's header — so this page was the
    same three editors reached by a second route, over one pair of tables
    (``user_group_members``, ``resource_grants``). The full roster it owned,
    including each member's origin, is the pane's "Show all N" disclosure.

    ``?group=`` is the shape the workspace already accepted, so the
    selection survives the hop. The 404 on an unknown id stays here: it is
    cheaper and more honest than redirecting to a page that would silently
    open on a different group.
    """
    if not user_groups_repo().get(group_id):
        raise HTTPException(status_code=404, detail="Group not found")
    return RedirectResponse(url=f"/admin/access?group={quote(group_id, safe='')}", status_code=308)


@router.get("/admin/access", response_class=HTMLResponse)
async def admin_access_page(request: Request, user: dict = Depends(require_admin)):
    """The Access surface — the third leg of People → Data → Access, and
    the ONE place a group is edited.

    This URL has had four lives. It was a standalone grant matrix; it was
    retired into the group detail page's Access tab (``resource_grants``
    keys on ``group_id``, so the group's own page looked like where the
    editor belonged); it came back as a two-pane workspace beside that tab;
    and it is now the only one of the three left standing.

    The consolidation is the point. A group is one object with two sides —
    an audience, and a bundle of what that audience can use — and the
    product had grown FOUR editors over that one object: this page, the
    group list, the group detail page, and the create drawer's own copies
    of both panes. Four surfaces, one pair of tables
    (``user_group_members``, ``resource_grants``), and every one of them
    free to drift from the others.

    So this page absorbed what the other three uniquely had, rather than
    dropping it:

      * the list's origin pill and member/grant counts → the selector rows;
        its description, created date, rename and delete → the pane header
      * the detail page's full roster, with each member's origin and the
        rule that only admin-added membership can be removed here → the
        audience block's "Show all N"; its resource filter and its
        ``#table:`` deep link → the pane's filter and ``?resource=``
      * the drawer keeps the one job nothing else does (naming a group)
        and lost its duplicate people/access steps

    What stays elsewhere is only the TRANSPOSE — a resource's Share panel
    (which groups get this package) and a person's memberships on their own
    page. Those answer different questions; they are not second copies of
    this one.

    ``?group=<id>`` selects that group — the shape ``/admin/groups/{id}``
    now redirects to. ``?resource=<type>:<id>`` pre-filters the grant tree,
    which is how /admin/tables' "Manage access" arrives.
    """
    ctx = _build_context(request, user=user)
    # Inviting from a group's People search completes an address rather than
    # asking for one. The instance's configured sign-in domains are the only
    # ones an invited account could ever authenticate with, so they are the
    # candidates worth offering; with none configured the field takes a full
    # address, as before.
    from app.instance_config import get_allowed_domains

    ctx["invite_domains"] = get_allowed_domains() or []
    # Double-submit CSRF token for the person lens's "Open a page as them"
    # POST (F2) — the same mint-and-set pair /me/profile and /auth/logout use.
    csrf_token = _get_or_mint_web_csrf(request)
    ctx["csrf_token"] = csrf_token
    # Who is asking — so the person lens can decline to OFFER a view-as of the
    # caller themselves. `view_as_self` is a real 400 at the entry route, and
    # without this the page rendered the button for the caller's own row and
    # sent them to a full-page error carrying a machine token and no way back
    # to the lens they came from.
    ctx["viewer_user_id"] = str(user["id"])
    response = templates.TemplateResponse(request, "admin_access.html", ctx)
    _set_web_csrf_cookie(response, request, csrf_token)
    return response


@router.get("/admin/grants", response_class=HTMLResponse)
async def admin_grants_redirect(request: Request, user: dict = Depends(require_admin)):
    """Backward-compat redirect for the page's oldest URL.

    Carries ``?group=`` through, which the Access page reads to preselect a
    group. Keeps the admin gate the destination has, so a non-admin gets 403
    here rather than a 308 naming an internal URL.
    """
    gid = request.query_params.get("group", "").strip()
    target = f"/admin/access?group={quote(gid, safe='')}" if gid else "/admin/access"
    return RedirectResponse(url=target, status_code=308)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/marketplaces",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/marketplaces", response_class=HTMLResponse)
async def admin_marketplaces_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Admin page for marketplace git repositories (register / sync / delete)."""
    # NOTE: keep the docstring above to ONE line — FastAPI publishes it as this
    # route's OpenAPI `description`, so prose here drifts tests/snapshots/openapi.json.
    #
    # `plugin_delivery` carries the one thing this page could not see about its
    # own content: a synced plugin is listed here for the admin and served to
    # nobody until a group is granted it. See `_marketplace_plugin_delivery`.
    ctx = _build_context(request, user=user)
    ctx["plugin_delivery"] = _marketplace_plugin_delivery()
    ctx["simulate_lens_href"] = _SIMULATE_LENS_HREF
    return templates.TemplateResponse(request, "admin_marketplaces.html", ctx)


@router.get("/admin/linked-apps", response_class=HTMLResponse)
async def admin_linked_apps_page(
    request: Request,
    user: dict = Depends(require_admin),
    source: str | None = None,
):
    """Publish apps from a tool server that is already connected.

    The other half of the MCP builder's apps section, and a different errand:
    there you are connecting a server and its apps are the obvious next move;
    here the server was connected weeks ago and today's job starts from the
    app list. Routing that through the connection form would ask an admin to
    re-answer questions they answered once.

    It is the same panel in both places (``linked_apps_panel.js``), so "what
    does reading the list write" cannot have two answers. What the retired
    wizard did wrong is not repeated: the source is CHOSEN from a list rather
    than detected by elimination, and the empty state hands off to the builder
    instead of saying "register one first, then come back".

    ``?source=`` preselects a server — how the builder's "publish these
    elsewhere" link and a return trip from connecting one land on the right
    row instead of an empty picker.
    """
    if not _data_apps_nav_enabled():
        raise HTTPException(
            status_code=404,
            detail={
                "code": "data_apps_disabled",
                "message": (
                    "Linked apps are switched off on this instance. Turn on data_apps.enabled "
                    "in server config, then come back."
                ),
            },
        )
    ctx = _build_context(request, user=user)
    ctx["prefer_source_id"] = source
    return templates.TemplateResponse(request, "admin_linked_apps.html", ctx)


@router.get("/admin/contribute-skill", response_class=HTMLResponse)
async def admin_contribute_skill_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Paste a generated SKILL.md and publish it into the contributed
    marketplace. This is the landing target for an external "Load skill to
    Agnes" button: the external tool copies the skill to the clipboard and
    opens this page (optionally with ?prefill=1 to auto-read the clipboard)."""
    # Hidden since the admin cleanup (features.contribute_skill_enabled, off by
    # default) — the Library's skill builder is the supported path. Both POSTs
    # below carry the same gate: an external "Load skill to Agnes" button that
    # still points here must not be able to publish past a hidden page.
    if not get_contribute_skill_enabled():
        return RedirectResponse("/", status_code=302)

    from src.repositories import user_groups_repo

    ctx = _build_context(request, user=user)
    ctx["groups"] = user_groups_repo().list_all()
    csrf_token = _get_or_mint_web_csrf(request)
    ctx["csrf_token"] = csrf_token
    response = templates.TemplateResponse(request, "contribute_skill.html", ctx)
    _set_web_csrf_cookie(response, request, csrf_token)
    return response


@router.post("/admin/contribute-skill", response_class=HTMLResponse)
def admin_contribute_skill_submit(
    request: Request,
    user: dict = Depends(require_admin),
    skill_md: str = Form(...),
    grant_group: str = Form("Admin"),
    csrf_token: str = Form(""),
):
    """Publish the pasted SKILL.md, then re-render the page with a deep link
    to the new plugin (the "open it in Agnes" advert loop).

    Declared ``def`` (not ``async def``) so FastAPI dispatches it to the thread
    pool: ``contribute_skill()`` acquires the process-wide marketplace ``_lock``,
    which the nightly bulk sync can hold for minutes across git clones. Blocking
    on it from the event-loop thread would freeze every concurrent request, so
    the blocking work must run off-loop — same rationale as ``trigger_sync_all``
    (app/api/marketplaces.py)."""
    if not get_contribute_skill_enabled():
        return RedirectResponse("/", status_code=302)

    from app.marketplace_server.packager import invalidate_etag_cache
    from src.skill_contribution import SkillContributionError, contribute_skill

    ctx = _build_context(request, user=user)
    ctx["groups"] = user_groups_repo().list_all()
    issued_token = _get_or_mint_web_csrf(request)
    ctx["csrf_token"] = issued_token
    if not _web_csrf_ok(request, csrf_token):
        ctx["error"] = "Security check failed (missing or stale form token) — reload the page and try again."
        ctx["skill_md"] = skill_md
        resp = templates.TemplateResponse(request, "contribute_skill.html", ctx, status_code=400)
        _refresh_web_csrf_cookie(resp, request, issued_token)
        return resp
    try:
        result = contribute_skill(
            skill_md,
            registered_by=user.get("email") or user.get("id"),
            grant_group=(grant_group or "Admin").strip(),
        )
        invalidate_etag_cache()
        # Assign result only after every fallible step succeeded, so a failure
        # never leaves both the success and error banners rendered at once.
        ctx["result"] = result
    except SkillContributionError as e:
        ctx["error"] = str(e)
        ctx["skill_md"] = skill_md
    except Exception as e:
        logger.exception("contribute-skill failed")
        ctx["error"] = f"Unexpected error: {e}"
        ctx["skill_md"] = skill_md
    return templates.TemplateResponse(request, "contribute_skill.html", ctx)


@router.post("/admin/contribute-skill/{name}/delete", response_class=HTMLResponse)
def admin_contribute_skill_delete(
    name: str,
    request: Request,
    user: dict = Depends(require_admin),
    csrf_token: str = Form(""),
):
    """Delete a contributed skill plugin and redirect back to the list page."""
    import json as _json
    import shutil

    from fastapi.responses import RedirectResponse

    if not get_contribute_skill_enabled():
        return RedirectResponse("/", status_code=302)

    from app.marketplace_server.packager import invalidate_etag_cache
    from app.utils import get_marketplaces_dir
    from src.marketplace import _lock, _refresh_plugin_cache
    from src.skill_contribution import CONTRIBUTED_MARKETPLACE_SLUG

    if not _web_csrf_ok(request, csrf_token):
        from src.repositories import user_groups_repo

        ctx = _build_context(request, user=user)
        ctx["groups"] = user_groups_repo().list_all()
        issued_token = _get_or_mint_web_csrf(request)
        ctx["csrf_token"] = issued_token
        ctx["error"] = "Security check failed (missing or stale form token) — reload the page and try again."
        resp = templates.TemplateResponse(request, "contribute_skill.html", ctx, status_code=400)
        _refresh_web_csrf_cookie(resp, request, issued_token)
        return resp

    repo_root = get_marketplaces_dir() / CONTRIBUTED_MARKETPLACE_SLUG
    plugins_dir = repo_root / "plugins"
    plugin_dir = (plugins_dir / name).resolve()
    if not str(plugin_dir).startswith(str(plugins_dir.resolve())):
        from src.repositories import user_groups_repo

        ctx = _build_context(request, user=user)
        ctx["groups"] = user_groups_repo().list_all()
        ctx["csrf_token"] = _get_or_mint_web_csrf(request)
        ctx["error"] = "Invalid plugin name."
        return templates.TemplateResponse(request, "contribute_skill.html", ctx)

    with _lock:
        if not plugin_dir.exists():
            from src.repositories import user_groups_repo

            ctx = _build_context(request, user=user)
            ctx["groups"] = user_groups_repo().list_all()
            ctx["csrf_token"] = _get_or_mint_web_csrf(request)
            ctx["error"] = f"Plugin '{name}' not found."
            return templates.TemplateResponse(request, "contribute_skill.html", ctx)
        shutil.rmtree(plugin_dir)
        manifest_path = repo_root / ".claude-plugin" / "marketplace.json"
        if manifest_path.is_file():
            try:
                data = _json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    old_plugins = data.get("plugins")
                    if isinstance(old_plugins, list):
                        data["plugins"] = [
                            p for p in old_plugins if not (isinstance(p, dict) and p.get("name") == name)
                        ]
                    manifest_path.write_text(_json.dumps(data, indent=2) + "\n", encoding="utf-8")
            except (OSError, ValueError):
                pass
        _refresh_plugin_cache(CONTRIBUTED_MARKETPLACE_SLUG)
        resource_grants_repo().delete_by_resource("marketplace_plugin", f"{CONTRIBUTED_MARKETPLACE_SLUG}/{name}")
        invalidate_etag_cache()

    return RedirectResponse("/admin/contribute-skill", status_code=303)


@router.get("/admin/initial-workspace", response_class=HTMLResponse)
async def admin_initial_workspace_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Merged into /admin/prompts as its "Template repository" tab.

    The repo and the prompts that bind to it were one job split across two
    pages: this page's provenance table sent you to /admin/prompts to change a
    binding, and that page could not offer git mode at all until this one had
    registered a repo. 308 keeps every bookmark and in-page link alive — same
    treatment /admin/agent-prompt and /admin/workspace-prompt got when #622
    folded them into the same page.

    KEEPS ``require_admin`` even though it only redirects — the two sibling
    redirects below carry no gate, and a merge is the wrong moment to copy
    that: this route answered 403 to a non-admin yesterday, and a refactor
    that quietly turns a 403 into a 308 has changed who the endpoint answers,
    not where it points. The target is admin-gated too, so the gate here is
    belt-and-braces rather than the only check.
    """
    return RedirectResponse(url="/admin/prompts?tab=repo", status_code=308)


# ── Inbound MCP source admin (RFC keboola/agnes-the-ai-analyst#461) ──
#
# Shell-only routes — every dynamic bit is fetched client-side from the
# REST API under /api/admin/mcp-sources and /api/admin/mcp-tools (built in
# parallel; contract pinned in the RFC §5). Keeping the server side this
# thin means a contract drift only requires touching the templates' JS.
#
# /admin/mcp-sources itself is flipped to the React shell (web/spa-routes.json,
# "spa": true); ``spa_router`` is registered before ``web_router`` (app/main.py)
# so it wins that path and this Jinja handler now only actually answers at
# /_legacy/admin/mcp-sources, the parity gates' reference rendering — same
# pattern as admin_data_packages above.
@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/mcp-sources",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/mcp-sources", response_class=HTMLResponse)
async def admin_mcp_sources_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """List page for registered MCP sources."""
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_mcp_sources.html", ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/chat",
    response_class=HTMLResponse,
    include_in_schema=False,
)
async def admin_chat_legacy_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    return templates.TemplateResponse(request, "admin_chat.html", _build_context(request, user=user))


@router.get("/admin/mcp-sources/{source_id}", response_class=HTMLResponse)
async def admin_mcp_source_detail_page(
    source_id: str,
    request: Request,
    user: dict = Depends(require_admin),
):
    """Detail page for a single MCP source — config, introspect, curation."""
    from app.api.mcp_oauth_connect import CONNECT_ERROR_FALLBACK, CONNECT_ERROR_MESSAGES

    error_code = request.query_params.get("connect_error") or ""
    just_connected = False
    if request.query_params.get("connected"):
        from src.repositories import mcp_user_oauth_tokens_repo

        just_connected = mcp_user_oauth_tokens_repo().get(source_id, user["id"]) is not None
    if error_code == "client_registration_missing":
        connect_error = "no OAuth client is registered for this source yet — register one below, then reconnect"
    elif error_code == "public_url_unset":
        connect_error = "no public URL is configured for this server — set one at /admin/server-config, then reconnect"
    else:
        connect_error = CONNECT_ERROR_MESSAGES.get(error_code, CONNECT_ERROR_FALLBACK) if error_code else ""
    ctx = _build_context(
        request,
        user=user,
        source_id=source_id,
        connect_error=connect_error,
        just_connected=just_connected,
    )
    return templates.TemplateResponse(request, "admin_mcp_source_detail.html", ctx)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/mcp-tools/{{tool_id}}/grants",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/mcp-tools/{tool_id}/grants", response_class=HTMLResponse)
async def admin_mcp_tool_grants_page(
    tool_id: str,
    request: Request,
    user: dict = Depends(require_admin),
):
    """Grant-management page for a passthrough MCP tool."""
    ctx = _build_context(request, user=user, tool_id=tool_id)
    return templates.TemplateResponse(request, "admin_mcp_tool_grants.html", ctx)


# ── Maintained digests admin (K4, #799) ──
#
# Shell-only route — data + CRUD are fetched client-side against
# /api/admin/knowledge-digests (app/api/knowledge_digests.py), the same
# posture as admin_mcp_sources_page above. Read/distribution grants are
# managed separately on /admin/access (ResourceType.KNOWLEDGE_DIGEST).
@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/knowledge-digests",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/knowledge-digests", response_class=HTMLResponse)
async def admin_knowledge_digests_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """List page for admin-defined maintained digests."""
    # PAGE gate only (features.knowledge_digests_enabled, off by default since
    # the admin cleanup). The API, `agnes admin digest`, the scheduler job and
    # `agnes pull`'s digest delivery are deliberately untouched — an instance
    # already running digests keeps running them while the page is hidden.
    if not get_knowledge_digests_ui_enabled():
        return RedirectResponse("/", status_code=302)

    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_knowledge_digests.html", ctx)


# Scheduler-driven admin actions audited by app/api/admin.py and
# app/api/marketplaces.py. Keep in sync with the JOBS list in
# services/scheduler/__main__.py.
#
# `data-refresh` (POST /api/sync/trigger) and `script-runner`
# (POST /api/scripts/run-due) are scheduler jobs but they do NOT write
# audit_log today, so they can't appear here. If you add audit calls to
# those endpoints, add the matching action strings to this list.
SCHEDULER_AUDIT_ACTIONS = [
    "run_session_collector",
    "run_session_processor:verification",
    "run_session_processor:usage",
    "run_corporate_memory",
    "marketplace.sync_all",
    "run_blocked_purge",
    # Initial Workspace Template nightly auto-sync (#622 Slice 3 PR-B) —
    # written by _do_sync via the /sync-if-configured scheduler job.
    "initial_workspace.sync",
    "initial_workspace.sync_failed",
]


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/store",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/store", response_class=HTMLResponse)
async def admin_moderation_hub_page(
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Moderation & Trust — one admin surface for entity verification,
    submission review, and marketplace curation.

    Lists Store entities awaiting verification (``verification_state='requested'``)
    with a direct link to each entity's detail page, where the Verify /
    Request changes / Archive / Override actions live. The pre-publish
    submission queue and marketplace curation are surfaced as links (count +
    jump-off), not rebuilt here. ``/admin/store`` is the natural parent of the
    ``/admin/store/submissions`` review queue.

    Hidden by default (``features.store_moderation_enabled``): the two links
    it surfaces are their own nav rows, and verification has its own switch,
    so the page was a landing spot for doors already in the column. Redirect
    rather than 404 — its entry points were a sidebar row and a palette shortcut,
    and a bookmark from before the flip should land somewhere useful.

    NOTE: this page is the only UI that renders the queued agent-share
    approvals (Track C6). While it is hidden they are decided through
    ``GET/PATCH /api/admin/share-requests`` only, which is deliberate — owner-
    initiated agent sharing is itself V2-deferred in the agent-profiles spec,
    so on a default instance the queue this page would show is empty.
    """
    if not get_store_moderation_enabled():
        return RedirectResponse("/", status_code=302)

    from app.instance_config import get_store_verification_enabled

    verification_enabled = get_store_verification_enabled()
    verification_requests: list = []
    verification_total = 0
    verification_limit = 200
    if verification_enabled:
        # Admin view: no visibility_status filter, so a requested entity
        # surfaces regardless of its lifecycle state. Keep the repo's real
        # total (not len(rows)) so the page can flag when more are waiting
        # than the page shows.
        verification_requests, verification_total = store_entities_repo().list(
            verification_state=["requested"],
            limit=verification_limit,
        )

    # "Needs review" count — the exact verdict set the submission queue's
    # "Needs review" chip uses (admin_store_submissions.html), so this number
    # matches what the admin sees after clicking through. `blocked_inline`
    # (the Rescan-flow state) MUST be included — dropping it undercounts.
    _, pending_submissions_total = store_submissions_repo().list_for_admin(
        status=["blocked_inline", "blocked_llm", "review_error"],
        limit=1,
    )

    # Track C6 — agent-sharing approval queue. PG-only (A3 ratchet): on a
    # DuckDB-backed instance the feature doesn't exist here at all, so the
    # zone is simply omitted rather than 501ing the whole moderation hub —
    # same posture as `app.web.admin_signals._resolve_agent_share_requests`.
    from src.repositories import use_pg

    agent_share_requests_enabled = use_pg()
    pending_share_requests: list = []
    if agent_share_requests_enabled:
        pending_share_requests = _pending_agent_share_requests_for_admin()

    ctx = _build_context(
        request,
        user=user,
        verification_requests=verification_requests,
        verification_total=verification_total,
        verification_limit=verification_limit,
        pending_submissions_total=pending_submissions_total,
        store_verification_enabled=verification_enabled,
        agent_share_requests_enabled=agent_share_requests_enabled,
        pending_share_requests=pending_share_requests,
    )
    return templates.TemplateResponse(request, "admin_moderation_hub.html", ctx)


def _pending_agent_share_requests_for_admin() -> list:
    """Pending rows for the moderation hub's "Pending agent shares" zone,
    with the ids the template needs resolved to names — mirrors
    ``app.api.share_requests_admin._serialize``'s projection, kept local
    to this module rather than importing a private helper across the
    app.api / app.web boundary."""
    from src.repositories import (
        agents_repo,
        share_requests_repo,
        user_groups_repo,
        users_repo,
    )

    rows, _ = share_requests_repo().list_for_admin(status=["pending"], limit=200)
    agents = agents_repo()
    groups = user_groups_repo()
    users = users_repo()
    out = []
    for r in rows:
        agent = agents.get_by_id(r["resource_id"]) if r["resource_type"] == "agent" else None
        requester = users.get_by_id(r["requested_by"])
        group = groups.get(r["requested_group_id"])
        out.append(
            {
                "id": r["id"],
                "resource_name": (agent or {}).get("name") or r["resource_id"],
                "requested_group_name": (group or {}).get("name") or r["requested_group_id"],
                "requested_by_email": (requester or {}).get("email") or r["requested_by"],
                "created_at": r.get("created_at"),
            }
        )
    return out


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/store/submissions",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/store/submissions", response_class=HTMLResponse)
async def admin_store_submissions_page(
    request: Request,
    status: str | None = None,
    submitter: str | None = None,
    type: str | None = None,
    name: str | None = None,
    version: str | None = None,
    sort: str | None = None,
    order: str | None = None,
    limit: int = 50,
    skip: int = 0,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Triage page for flea-market guardrail submissions.

    Lists every submission row newest-first with the inline-check verdicts,
    LLM findings, and override action buttons. Server-side render keeps the
    page accessible without JS for the read-only inspect path; mutating
    actions (override, retry, delete) hit the JSON admin endpoints under
    ``/api/admin/store/submissions``.

    Filters AND together; URL is bookmarkable. Pagination via ``skip`` /
    ``limit`` (default 50, clamped to [1, 200] for the UI page-size
    selector).
    """

    statuses = None
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
    valid_type = type if type in {"skill", "agent", "plugin"} else None
    limit = max(1, min(int(limit), 200))
    skip = max(0, int(skip))

    # v36+ chip routing — see app/api/admin.py:admin_list_store_submissions
    # for the same logic on the JSON endpoint. Lifecycle tokens
    # ('archived', 'deleted') route to the JOIN-based filter; verdict
    # tokens pass through.
    lifecycle = None
    if statuses == ["archived"]:
        lifecycle = "archived"
        statuses = None
    elif statuses == ["deleted"]:
        lifecycle = "deleted"
        statuses = None

    valid_sort = sort if sort in {"created_at", "file_size", "status", "name"} else None
    valid_order = order if order in {"asc", "desc"} else None
    items, total = store_submissions_repo().list_for_admin(
        status=statuses,
        submitter_id=submitter or None,
        type_=valid_type,
        name_substr=name or None,
        version_substr=version or None,
        sort_by=valid_sort,
        sort_order=valid_order,
        lifecycle=lifecycle,
        limit=limit,
        skip=skip,
    )

    # TCRD-276: the queue could not tell a private draft from an artifact
    # candidate. `list_for_admin` has always carried the item's live
    # `visibility_status` (its LEFT JOIN selects it as
    # `entity_visibility_status`) and no column rendered it, so a row the
    # author deliberately made Private sat in the Pending chip pulsing
    # "awaiting review" and would never be published.
    #
    # `hidden` CANNOT be labelled off `visibility_status` alone. It is written
    # by two opposite paths — the author choosing Private, and guardrail
    # quarantine — and the submission history is the only thing that separates
    # them (see `is_own_unflagged_private`, and #1177 / #1178 for the two bugs
    # a visibility-only read already caused). On THIS page, of all pages,
    # rendering a quarantined item as "Private" would misreport the state the
    # queue exists to act on. So `hidden` splits on
    # `entity_has_adverse_verdict` — the exported predicate the detail page
    # uses, not a second copy of the rule.
    #
    # The split is exhaustive because `hidden` is never the default: an
    # entity is created at `pending` (store_entities.create's default), and a
    # normally-submitted item sits there until a verdict promotes it. `hidden`
    # is written only by the author choosing Private at save time, or by
    # quarantine. So a `hidden` row with a review still in flight is a private
    # item whose review cannot publish it (`set_visibility_if_pending` only
    # promotes from `pending`) — "Private draft" is right for it, not a gap.
    #
    # One call per DISTINCT item, not per row: a page of 50 submissions is
    # usually far fewer items, and each call scans that item's whole
    # submission chain.
    from app.api.store import entity_has_adverse_verdict

    _adverse: dict[str, bool] = {}
    for _item in items:
        # The submission's OWN status — distinct from entity_visibility_label
        # below, which is resolved off the joined entity, not this row.
        _item["status_label"] = _SUBMISSION_STATUS_LABEL.get(_item.get("status") or "", _item.get("status") or "")
        _eid = _item.get("entity_id")
        if not _eid:
            # No item at all: the bundle was TTL-purged or predates entities.
            # Any state word here would be a claim about something absent.
            _item["entity_visibility_label"] = ""
            continue
        _vis = _item.get("entity_visibility_status") or ""
        if _vis == "pending":
            # `pending` is NOT only "awaiting a verdict". `pending_llm →
            # blocked_llm` leaves the entity at `pending` (see the transition
            # table in src/db.py), so a first upload that review REJECTED sat
            # here reading "In review" — the verdict had landed and nothing
            # was in flight. On the column added to stop this page misreporting
            # state, and inconsistent with `blocked_inline`, which writes
            # `hidden` and so correctly read "Quarantined".
            if _eid not in _adverse:
                _adverse[_eid] = entity_has_adverse_verdict(_eid)
            _item["entity_visibility_label"] = "Rejected, not published" if _adverse[_eid] else "In review"
        elif not _vis:
            # The row points at an item that is GONE. A hard delete tombstones
            # the submission (`status='deleted'`) and deliberately keeps its
            # `entity_id` so the audit timeline and the sha256/size/verdict
            # stay readable — so the LEFT JOIN finds no entity and yields
            # NULL here, which is not the same as the row never having had an
            # item. Falling through to the lookup rendered these "Unknown",
            # on the queue's own Deleted filter where every row is one.
            _item["entity_visibility_label"] = "Deleted"
        elif _vis == "hidden":
            if _eid not in _adverse:
                _adverse[_eid] = entity_has_adverse_verdict(_eid)
            _item["entity_visibility_label"] = "Quarantined" if _adverse[_eid] else "Private draft"
        else:
            _item["entity_visibility_label"] = _QUEUE_ITEM_STATE.get(_vis, "Unknown")

    # Resolve submitter_id → email for the active-filter chip when set.
    # (The submitter id is opaque to admins; show the human label instead.)
    submitter_email = ""
    if submitter:
        urow = users_repo().get_by_id(submitter)
        if urow:
            submitter_email = urow.get("email") or submitter

    pages = max(1, (int(total) + limit - 1) // limit)
    current_page = (skip // limit) + 1

    ctx = _build_context(
        request,
        user=user,
        items=items,
        total=total,
        status_filter=status or "",
        submitter_filter=submitter or "",
        submitter_email=submitter_email,
        type_filter=valid_type or "",
        name_filter=name or "",
        version_filter=version or "",
        sort_filter=valid_sort or "",
        order_filter=valid_order or "",
        limit=limit,
        skip=skip,
        pages=pages,
        current_page=current_page,
    )
    return templates.TemplateResponse(request, "admin_store_submissions.html", ctx)


@router.get("/admin/store/submissions/{submission_id}", response_class=HTMLResponse)
async def admin_store_submission_detail_page(
    submission_id: str,
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Per-submission detail with full verdict + override + retry actions."""

    sub = store_submissions_repo().get(submission_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="submission_not_found")

    # Live entity lifecycle, separate from the submission's verdict.
    # Verdict (sub.status) is immutable forensic record; lifecycle
    # (entity.visibility_status) reflects current state — see plan
    # "Admin Submissions Filter: Use Entity Visibility, Not Denormalized Status".
    # Resolve THIS submission's version_no via submission_id (NOT
    # hash — multiple history entries can share a hash when the user
    # re-uploads byte-identical bundles, and the hash-match-first-wins
    # loop always picked v1, mislabeling every reupload as v1). Same
    # fix as PR #330 for the runner / override paths; we missed this
    # display site at the time.
    # Initialised up front: the delete-scope resolver below reads `ent` on a
    # path where it is bound, but only because of branch order.
    ent = None
    entity_visibility_status = None
    entity_version_no = None
    submission_version_no = None
    entity_installer_count = 0
    sibling_submissions: list = []
    if sub.get("entity_id"):
        # How many people currently have this installed. The Delete button
        # on this page removes the whole entity, so the confirm has to say
        # out loud how many installs go with it (TCRD-276) — an admin
        # triaging one queue row should never learn the blast radius after
        # the fact.
        entity_installer_count = user_store_installs_repo().installer_count(sub["entity_id"])
        ent = store_entities_repo().get(sub["entity_id"])
        if ent:
            entity_visibility_status = ent.get("visibility_status")
            entity_version_no = ent.get("version_no")
            from app.api.store import _version_no_for_submission

            submission_version_no = _version_no_for_submission(
                ent,
                submission_id,
            )
            # Build a version-switcher: every submission row linked to
            # this entity, sorted newest first, with its derived v#.
            # Admin clicks a row → jumps to that submission's detail.
            # Surfaces multi-version entities clearly + lets admin
            # compare verdicts across versions without bouncing back
            # to the queue.
            history = ent.get("version_history") or []
            history_by_sub: dict = {}
            for entry in history:
                sid = entry.get("submission_id")
                if sid:
                    try:
                        history_by_sub[sid] = int(entry.get("n"))
                    except (TypeError, ValueError):
                        continue
            # list_for_admin doesn't filter by entity_id and we don't want
            # to add a parameter for this one display need. list_for_entity
            # orders by created_at DESC so newest is first in the switcher.
            ent_sub_rows = store_submissions_repo().list_for_entity(sub["entity_id"])
            for row in ent_sub_rows:
                sibling_submissions.append(
                    {
                        "id": row["id"],
                        "status": row.get("status"),
                        "version": row.get("version"),
                        "created_at": row.get("created_at"),
                        "version_no": history_by_sub.get(row["id"]),
                        "reviewed_by_model": row.get("reviewed_by_model"),
                        "is_current": row["id"] == submission_id,
                    }
                )

    # Which delete, if any, the queue may offer for this row (TCRD-276).
    # Bounded to an upload nobody depends on — the spam case the button
    # exists for. Anything published, installed or multi-version is an
    # item-level decision, so the queue links out to the item's own page
    # instead and triage is never one click from removing something people
    # rely on. The 409 in app.api.admin.admin_delete_store_submission is the
    # real guard; this only decides what to render, off the same predicate
    # so the two cannot disagree.
    from src.store_versions import LIVE_VISIBILITY_STATUSES, safe_to_remove_whole_item

    entity_manage_url = ""
    delete_blocked_reason = ""
    if not sub.get("entity_id"):
        submission_delete_scope = "record"
    elif ent is None:
        # The pointer is set but the item is GONE — a hard delete tombstones
        # the submission and keeps `entity_id` for the audit timeline. Without
        # this branch `safe_to_remove_whole_item` answered True (a missing
        # entity row "counts as safe", which is right for the purge reclaiming
        # debris and wrong as a UI scope signal), so the page rendered
        # "entity gone" beside a "Delete item + all installs" button whose
        # confirm itemised versions, bundles and votes that no longer exist.
        # That is this ticket's own defect inverted: an action labelled for a
        # whole item, describing the destruction of things that are not there.
        submission_delete_scope = "gone"
    elif safe_to_remove_whole_item(
        sub["entity_id"],
        subs_repo=store_submissions_repo(),
        ents_repo=store_entities_repo(),
        installs_repo=user_store_installs_repo(),
    ):
        submission_delete_scope = "item"
    else:
        submission_delete_scope = "elsewhere"
        entity_manage_url = f"/marketplace/flea/{sub['entity_id']}"
        # Say WHICH of the reasons apply, so the admin is not left guessing why
        # Delete is absent from this row and present on another.
        #
        # Every reason that is true, not the first one found: an item can be
        # published AND installed, and naming only "it is published" left the
        # people out of a sentence whose whole job is naming who is affected —
        # while `entity_installer_count` sat on the page already. Ordered by
        # what an admin acts on: people first, then the public commitment,
        # then history.
        # Each reason carries a long form and a short one. Alone, a reason
        # gets to explain itself ("it is published, so anyone can install
        # it"); in a list that trailing clause turns the sentence into a
        # run-on, because the joining commas collide with its own — "12
        # people have it installed, it is published, so anyone can install it
        # and it has versions...". In a list the clauses stay short and
        # parallel, and the count already carries the weight.
        reasons: list[tuple[str, str]] = []
        if entity_installer_count:
            people = (
                f"{entity_installer_count} "
                f"{'person has' if entity_installer_count == 1 else 'people have'} it installed"
            )
            reasons.append((people, people))
        # A group grant lets its members install the item with no install
        # row existing yet — the fifth half of the predicate, and the one
        # an install count cannot see.
        try:
            from src.repositories import resource_grants_repo

            granted_groups = {
                g.get("group_id")
                for g in resource_grants_repo().list_all(resource_type="store_entity")
                if g.get("resource_id") == sub["entity_id"]
            }
        except Exception:
            granted_groups = set()
        if granted_groups:
            shared = f"it is shared with {len(granted_groups)} {'group' if len(granted_groups) == 1 else 'groups'}"
            reasons.append((f"{shared}, whose members can install it", shared))
        if entity_visibility_status in LIVE_VISIBILITY_STATUSES:
            if entity_visibility_status == "approved":
                reasons.append(("it is published, so anyone can install it", "it is published"))
            else:
                reasons.append(
                    (
                        "it is archived, and people who installed it are still served it",
                        "it is archived",
                    )
                )
        # The remaining halves of `safe_to_remove_whole_item`'s bound. Only
        # claimed when actually known — a version can exist with no submission
        # row, so neither test implies the other.
        if (entity_version_no or 1) > 1 or len(sibling_submissions) > 1:
            reasons.append(("it has versions beyond this submission", "it has other versions"))
        if len(reasons) > 1:
            short = [r[1] for r in reasons]
            delete_blocked_reason = ", ".join(short[:-1]) + f" and {short[-1]}"
        elif reasons:
            delete_blocked_reason = reasons[0][0]
        else:
            # The predicate refused for a reason this page cannot see (an
            # unreadable history reads as unsafe, by design). Say that rather
            # than inventing one.
            delete_blocked_reason = "its history could not be read, so it is treated as depended on"

    other_count = store_submissions_repo().count_for_submitter(
        sub["submitter_id"],
        exclude_id=submission_id,
    )

    user_repo = users_repo()
    override_email = ""
    if sub.get("override_by"):
        urow = user_repo.get_by_id(sub["override_by"])
        if urow:
            override_email = urow.get("email") or sub["override_by"]

    # Activity timeline — pull every audit_log row scoped to this
    # submission OR its linked entity. Resolves actor user_id → email
    # so the timeline reads naturally. Cached in-memory per-render so
    # we don't fan out N user lookups on a 100-row history.
    #
    # Four resource patterns matter:
    #   * "store_submission:{id}" — admin actions (override / rescan
    #     / retry / delete / bundle download) + post-fix runner audits
    #   * "store_entity:{id}"     — when {id} is a submission_id, this
    #     is what the legacy `_audit` helper in app/api/store.py emits
    #     for submission-scoped events because the helper hardcodes
    #     the `store_entity:` prefix. Surface them under the timeline
    #     so accepted / approved / blocked_inline audits are visible.
    #   * "{id}" (bare submission id) — older runner.py rows from
    #     before the prefix fix; kept for back-compat.
    #   * "store_entity:{entity_id}" — entity-scoped events
    #     (creation, hard delete). entity_id stays on submission
    #     rows even after hard delete (tombstone), so the linkage
    #     survives — see mark_deleted_for_entity.
    submission_resources = [
        f"store_submission:{submission_id}",
        f"store_entity:{submission_id}",
        submission_id,
    ]
    submission_audit_rows = audit_repo().query_for_resources(
        submission_resources,
        limit=100,
    )
    entity_audit_rows: list = []
    if sub.get("entity_id"):
        entity_audit_rows = audit_repo().query_for_resources(
            [f"store_entity:{sub['entity_id']}"],
            limit=100,
        )
        # Drop entity-scoped rows that are actually submission audits for
        # OTHER versions of the same entity (the helper writes them at
        # resource=store_entity:{sub_id} for ALL submissions). Keep only
        # rows whose action is a true entity-scoped event so admins see
        # entity lifecycle (archive / install / delete) here without
        # other versions' verdict noise leaking in.
        entity_audit_rows = [
            r for r in entity_audit_rows if not (r.get("action") or "").startswith("store.submission.")
        ]
    actor_cache: dict = {}

    def _resolve_actor(rows):
        for row in rows:
            uid = row.get("user_id")
            if not uid:
                row["actor_email"] = ""
                continue
            if uid not in actor_cache:
                urow = user_repo.get_by_id(uid)
                actor_cache[uid] = (urow or {}).get("email") or uid
            row["actor_email"] = actor_cache[uid]

    _resolve_actor(submission_audit_rows)
    _resolve_actor(entity_audit_rows)
    # Combine for back-compat with the existing template var name.
    audit_rows = submission_audit_rows

    from app.instance_config import (
        get_guardrails_enabled,
        get_guardrails_llm_provider_ready,
    )

    ctx = _build_context(
        request,
        user=user,
        sub=sub,
        other_count=other_count,
        override_email=override_email,
        audit_rows=audit_rows,
        submission_audit_rows=submission_audit_rows,
        entity_audit_rows=entity_audit_rows,
        entity_visibility_status=entity_visibility_status,
        entity_version_no=entity_version_no,
        submission_version_no=submission_version_no,
        entity_installer_count=entity_installer_count,
        submission_delete_scope=submission_delete_scope,
        entity_manage_url=entity_manage_url,
        delete_blocked_reason=delete_blocked_reason,
        sibling_submissions=sibling_submissions,
        guardrails_llm_ready=get_guardrails_enabled() and get_guardrails_llm_provider_ready(),
        review_state=review_marker.review_state(sub),
    )
    return templates.TemplateResponse(request, "admin_store_submission_detail.html", ctx)


@router.get("/admin/scheduler-runs")
async def admin_scheduler_runs_redirect(_user: dict = Depends(require_admin)):
    """Scheduler runs is now a filter on the unified Activity page, not a
    standalone view — see the unification done in the platform-telemetry
    epic. Keep the URL as a 308 so existing bookmarks land on the right
    pre-filtered view.
    """
    return RedirectResponse(url="/admin/activity?source=scheduler", status_code=308)


@router.get("/admin/prompts", response_class=HTMLResponse)
async def admin_prompts_page(
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Unified admin page for managed prompts (#622): two cards (install +
    workspace), each with a Git⇄Editor source toggle, a CodeMirror editor for
    editor mode, and a repo-path bind field for git mode. All dynamic state is
    fetched client-side from /api/admin/prompts/{kind}; the route only needs to
    know whether an IWT repo is registered so the git toggle can be disabled
    when there's nothing to bind to.

    ``tab`` picks which of the two panes renders — the prompt cards, or the
    Initial Workspace Template repo that used to be /admin/initial-workspace.
    Resolved here rather than in the browser so each tab is a real URL and
    only the active pane's markup and script reach the page (see the template's
    `block page` comment). Anything other than ``repo`` is the prompt cards,
    so a stale or hand-typed ``?tab=`` lands on the default rather than an
    empty page.
    """
    from src.initial_workspace import is_configured

    ctx = _build_context(
        request,
        user=user,
        iwt_configured=is_configured(),
        tab="repo" if request.query_params.get("tab") == "repo" else "prompts",
    )
    return templates.TemplateResponse(request, "admin_prompts.html", ctx)


@router.get("/admin/agent-prompt", response_class=HTMLResponse)
async def admin_agent_prompt_page(request: Request):
    """Superseded by /admin/prompts (#622). 308 keeps bookmarks alive."""
    return RedirectResponse(url="/admin/prompts", status_code=308)


@router.get("/admin/workspace-prompt", response_class=HTMLResponse)
async def admin_workspace_prompt_page(request: Request):
    """Superseded by /admin/prompts (#622). 308 keeps bookmarks alive."""
    return RedirectResponse(url="/admin/prompts", status_code=308)


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/admin/tokens",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/admin/tokens", response_class=HTMLResponse)
async def admin_tokens_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Admin — list of ALL tokens for incident response + offboarding.

    Admin-only. No create form here (admins mint their own PATs via /me/profile).
    URL param ?user=<email> pre-fills the owner filter (deep-link from
    /admin/users "Tokens" action).
    """
    ctx = _build_context(request, user=user)
    return templates.TemplateResponse(request, "admin_tokens.html", ctx)


@router.get("/me/profile", response_class=HTMLResponse)
async def profile_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """User profile — self-service view of identity and group memberships.

    Renders the user's account info plus a list of group memberships joined
    against ``user_groups`` (with the source label so users can tell which
    were added by an admin, by Google sync, or seeded at deploy).
    """
    memberships = user_group_members_repo().list_groups_with_meta_for_user(user["id"])
    # Project the same chip metadata the /admin/users/{id} page derives:
    # origin (single source of truth via app.api.access._derive_origin),
    # plus a display_name that shortens raw Workspace emails for
    # google_sync rows (`grp_acme_legal@workspace.example.com` → `Legal`). The
    # Jinja template just renders these without env lookups.
    from app.api.access import _derive_origin

    prefix = os.environ.get("AGNES_GOOGLE_GROUP_PREFIX", "").strip().lower()
    for m in memberships:
        m["origin"] = _derive_origin(m)
        if m["origin"] == "google_sync" and m["name"] and m["name"] not in ("Admin", "Everyone"):
            local = m["name"].split("@", 1)[0]
            if prefix and local.lower().startswith(prefix):
                local = local[len(prefix) :]
            local = local.lstrip("_- \t")
            if not local:
                local = m["name"].split("@", 1)[0]
            m["display_name"] = local[:1].upper() + local[1:]
        else:
            m["display_name"] = m["name"]

    # Session-diagnostics context (formerly the /me/debug page). The
    # troubleshooting section renders the caller's OWN decoded JWT +
    # Google-sync snapshot — their own data, no debug gate on the read.
    _SENSITIVE_USER_COLUMNS = ("password_hash", "setup_token", "reset_token")
    user_record_safe = {k: v for k, v in user.items() if k not in _SENSITIVE_USER_COLUMNS}
    raw_token = _read_session_token(request)
    # Double-submit CSRF token for the refetch-groups POST below (F2); the
    # troubleshooting partial sends it back as the X-CSRF-Token header.
    csrf_token = _get_or_mint_web_csrf(request)

    from app.auth.elevation import elevation_paused

    # Notification channels (moved off the retired /dashboard landing, #896).
    # Telegram link state is read for real via the backend-aware repo factory
    # (the dashboard rendered a hardcoded not-linked stub); desktop stays a
    # static private-beta row until it grows a self-serve link flow.
    try:
        _tg_link = notifications_telegram_repo().get_link(user["id"])
    except Exception:
        _tg_link = None
    telegram_status = {"linked": bool(_tg_link)}
    desktop_status = {"linked": False}

    # Linked external identity (design 2026-08-28) — PG-only feature; on a
    # DuckDB-backed instance (or any read failure) the row simply reads as
    # not-linked so the profile never 501s over one aside line.
    external_identity = None
    try:
        from src.repositories import user_external_identities_repo

        external_identity = user_external_identities_repo().get_by_user_id(user["id"])
    except Exception:
        external_identity = None

    ctx = _build_context(
        request,
        user=user,
        memberships=memberships,
        is_admin=is_user_admin(user["id"], conn),
        # Subject-scoped, not the bare no-argument form (task-13 brief parked
        # item, aligning with `app.auth_context.build_auth_context`'s own
        # `elevation_paused(uid)` call): this page always renders the
        # request's OWN caller (`user` here, never another admin being
        # viewed), so the subject-scoped and request-scoped answers coincide
        # today — but naming the subject explicitly is what keeps this
        # correct if that ever stops being true, per `elevation_paused`'s own
        # docstring ("the pause is a person pausing THEIR OWN god-mode").
        elevation_paused=elevation_paused(user["id"]),
        user_record=user_record_safe,
        claims=_decoded_claims(raw_token),
        token_fingerprint=_token_fingerprint(raw_token),
        sync_summary=_last_sync_summary(user["id"]),
        telegram_status=telegram_status,
        desktop_status=desktop_status,
        external_identity=external_identity,
        # Display-only — keep original case (no .lower()), unlike the
        # refetch-groups handler below which lowercases for set comparison.
        google_group_prefix=os.environ.get("AGNES_GOOGLE_GROUP_PREFIX", "").strip(),
        csrf_token=csrf_token,
    )
    response = templates.TemplateResponse(request, "profile.html", ctx)
    _set_web_csrf_cookie(response, request, csrf_token)
    return response


@router.post("/me/profile/refetch-groups", name="me_profile_refetch_groups")
async def me_profile_refetch_groups(
    request: Request,
    _: None = Depends(require_debug_auth_enabled),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Re-issue ``fetch_user_groups`` for the current user and return a
    dry-run diff against the cached ``user_group_members`` snapshot,
    writing nothing. Gated behind AGNES_DEBUG_AUTH — a dry-run admin
    debug action, not user-facing content.

    Requires the ``X-CSRF-Token`` header to match the ``web_csrf`` cookie
    issued by the profile page (F2 double-submit; the cookie fallback in the
    auth layer means even JSON POSTs are not automatically CSRF-exempt)."""
    if not _web_csrf_ok(request, request.headers.get("x-csrf-token", "")):
        raise HTTPException(status_code=403, detail="csrf_check_failed")
    from app.auth.group_sync import fetch_user_groups

    fetched = fetch_user_groups(user["email"])
    soft_failed = fetched is None
    fetched_list = list(fetched) if fetched else []

    prefix = os.environ.get("AGNES_GOOGLE_GROUP_PREFIX", "").strip().lower()
    if prefix:
        relevant = [g.lower() for g in fetched_list if g.lower().startswith(prefix)]
    else:
        relevant = [g.lower() for g in fetched_list]

    current_rows = user_group_members_repo().list_google_sync_groups_for_user(user["id"])
    # The repo abstracts the information_schema external_id probe: rows carry
    # external_id=None when the column is absent (Postgres, or DuckDB without
    # the column). `has_ext` mirrors the old probe — when no row carries a
    # non-NULL external_id we suppress would_remove exactly as the legacy
    # column-absent branch did (current_external_ids is empty in that case
    # anyway, so the diff is identical across backends).
    has_ext = any(r.get("external_id") for r in current_rows)
    current_external_ids = {r["external_id"].lower() for r in current_rows if r.get("external_id")}
    current_names = [r["name"] for r in current_rows]

    fetched_set = set(relevant)
    would_add = sorted(fetched_set - current_external_ids)
    would_remove = sorted(current_external_ids - fetched_set) if has_ext else []

    return {
        "soft_failed": soft_failed,
        "prefix": prefix or None,
        "fetched": fetched_list,
        "fetched_relevant": relevant,
        "current_names": current_names,
        "current_external_ids": sorted(current_external_ids),
        "would_add": would_add,
        "would_remove": would_remove,
        "applied": False,
    }


@router.get("/profile/sessions", response_class=HTMLResponse)
async def profile_sessions_redirect(request: Request):
    """Legacy redirect — ``/profile/sessions`` → ``/me/activity?tab=sessions``."""
    return RedirectResponse(url="/me/activity?tab=sessions", status_code=301)


@router.get("/profile/sessions/{filename}")
async def profile_session_download(
    filename: str,
    user: dict = Depends(get_current_user),
):
    """Download a single jsonl session file owned by the caller.

    Path safety: filename is single-component (no separators, no `..`,
    must end in `.jsonl`); the served path is built under
    `${DATA_DIR}/user_sessions/<current_user.id>/` and must resolve into
    that directory. Any deviation yields 404 — never 403, so we don't
    leak the existence of files belonging to other users.
    """
    import pathlib

    if "/" in filename or "\\" in filename or filename.startswith(".") or ".." in filename:
        raise HTTPException(status_code=404, detail="Not found")
    if not filename.endswith(".jsonl"):
        raise HTTPException(status_code=404, detail="Not found")

    user_id = user["id"]
    data_dir = pathlib.Path(os.environ.get("DATA_DIR", "/data")).resolve()
    user_dir = (data_dir / "user_sessions" / user_id).resolve()
    target = (user_dir / filename).resolve()

    try:
        target.relative_to(user_dir)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")

    return FileResponse(
        path=str(target),
        filename=filename,
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/_debug/error-surfaces", response_class=HTMLResponse, include_in_schema=False)
async def _debug_error_surfaces(request: Request, user: dict = Depends(get_current_user)):
    """Dev helper — the error surfaces that are NOT the error page.

    Only mounted when DEBUG=1 (gated below), the same as the throw routes it
    sits beside. Those cover the page side; a transcript note, an upload
    dialog's error slot and a toast only appear when something upstream
    actually fails, so they were the hardest surfaces to review and the
    easiest to ship broken — a 429 during an upload rendered "[object
    Object]" for as long as those dialogs existed.

    The page renders by importing the shipped ``chat_errors.js`` and calling
    it, so it cannot drift from what chat actually says.
    """
    if not _is_debug():
        raise HTTPException(status_code=404, detail="Not found")
    return templates.TemplateResponse(
        request,
        "debug_error_surfaces.html",
        _build_context(request, user=user),
    )


@router.get("/_debug/throw/http/{code:int}", response_class=HTMLResponse, include_in_schema=False)
async def _debug_throw_http(request: Request, code: int):
    """Dev helper — raise an HTTPException with the given status code.

    Only mounted when DEBUG=1 (gated below). Lets you eyeball the error
    page chrome + debug-toolbar panels for any HTTP status code:
      /_debug/throw/http/404  → 404 page
      /_debug/throw/http/418  → 418 page (custom title falls back to "Error")
      /_debug/throw/http/500  → 500 page rendered via the StarletteHTTPException
                                handler (NOT the unhandled-exception handler —
                                use /_debug/throw/exc for that)
    """
    if not _is_debug():
        raise HTTPException(status_code=404, detail="Not found")
    raise HTTPException(status_code=code, detail=f"Forced {code} via /_debug/throw/http/{code}")


@router.get("/_debug/throw/exc", response_class=HTMLResponse, include_in_schema=False)
async def _debug_throw_exc(request: Request):
    """Dev helper — raise an unhandled exception to exercise the 500 path."""
    if not _is_debug():
        raise HTTPException(status_code=404, detail="Not found")
    # Force a real traceback so the DEBUG-only `<details>Traceback</details>`
    # block in error.html shows something interesting (not just "RuntimeError").
    payload = {"a": 1}
    return payload["nope"]  # KeyError with a useful traceback


def _is_debug() -> bool:
    return os.environ.get("DEBUG", "").lower() in ("1", "true", "yes")


def _chats_rows(request: Request, user: dict) -> tuple[list[dict], dict[str, int], list[tuple]]:
    """Project the caller's conversations into Chats-page rows.

    Returns ``(rows, bucket_counts, agent_options)``. Rows are what the template
    renders and the client-side toolbar filters over; ``bucket_counts`` fills the
    four segment badges; ``agent_options`` is the Filter menu's Agent category.

    Scope is the caller's OWN sessions — archived ones included, because the page
    is the only surface that can list and undo that state — plus co-drive
    sessions someone else owns and shared with them (``shared_with_me``). Those
    last ones are read-only here: pin / rename / archive / delete are all
    owner-only server-side (404 for anyone else), so the row offers none of them
    rather than showing four controls that would fail.
    """
    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None:
        return [], {"all": 0, "pinned": 0, "shared": 0, "archived": 0}, []

    email = user.get("email") or ""
    try:
        own = repo.list_sessions(email, include_archived=True)
    except Exception:
        logger.exception("/chats: listing own sessions failed")
        own = []
    # Co-drive sessions the caller takes part in. The owner is a participant of
    # their own co-session too (see fork_session_as_co_session), so this list
    # overlaps `own` — dedupe on id and keep the owned reading, which is the one
    # that carries the row actions.
    try:
        shared_with_me = [s for s in repo.list_sessions_for_participant(email) if s.user_email != email]
    except Exception:
        logger.exception("/chats: listing shared sessions failed")
        shared_with_me = []

    # WHO answered, for each session's Agent column. Resolved through the shared
    # `app.chat.agent_display` rather than a local read, because this page had
    # the bug that module exists to prevent: it resolved names through
    # `list_for_user`, which filters SOFT-DELETED agents out, so every
    # conversation with a removed agent fell through to a "Default agent" label
    # — a false claim about who answered, made out of a name the database still
    # holds. `GET /api/chat/sessions` renders the same fact for the rail, and
    # the two must not be able to disagree about it again.
    from app.chat.agent_display import (
        hidden_session_agent_ids,
        resolve_agent_display,
        unattended_session_ids,
    )

    # A /skills Preview's scratch session is machinery, not a conversation —
    # its agent row is invisible everywhere else, and the session was the one
    # place it leaked into the caller's own history. Resolved once for both
    # lists rather than per row (this page reads archived sessions too, so the
    # list is the longest one in the product).
    # Which conversations nobody started — from the run's own trigger, not the
    # surface. Empty where runs cannot be read, which is the honest answer.
    _unattended = unattended_session_ids([s.id for s in own] + [s.id for s in shared_with_me])
    _hidden = hidden_session_agent_ids(
        user.get("id") or "",
        [s.agent_id for s in own] + [s.agent_id for s in shared_with_me],
    )
    if _hidden:
        own = [s for s in own if s.agent_id not in _hidden]
        shared_with_me = [s for s in shared_with_me if s.agent_id not in _hidden]

    agent_display = resolve_agent_display(
        user.get("id") or "",
        [s.agent_id for s in own] + [s.agent_id for s in shared_with_me],
    )
    # What the DEFAULT agent is called here, matching the rail's own answer
    # (`.rail[data-brand-short]`, read by js/components/agent_mark.js).
    brand_short = get_instance_brand_short()

    SURFACE_LABELS = {
        "web": "Web",
        "slack_dm": "Slack DM",
        "slack_thread": "Slack thread",
        "teams_dm": "Teams DM",
        # The TRANSPORT, said plainly. It is emphatically not "Automated":
        # `agnes chat <slug>` opens a session on this surface too, so the
        # label would tell someone the conversation they were typing in their
        # terminal was machine-generated. Whether nobody started it is a
        # different question, answered per row below from the run's own
        # trigger.
        "api": "CLI / API",
    }

    rows: list[dict] = []
    seen: set[str] = set()
    for s, owned in [(s, True) for s in own] + [(s, False) for s in shared_with_me]:
        if s.id in seen:
            continue
        seen.add(s.id)
        archived = bool(s.archived)
        # An archived conversation is never presented as pinned. `archive_session`
        # clears `pinned_at` and the pin endpoint refuses a pin on an archived
        # row, so the invariant holds at the source going forward — this is what
        # makes it hold for rows written BEFORE it existed, on every instance, in
        # place of a data migration the frozen DuckDB ladder could not carry.
        pinned = owned and s.pinned_at is not None and not archived
        shared = bool(s.is_co_session) or not owned
        # The LIFECYCLE STATE the page's `Show` radios filter on — one
        # `exclusive` facet over `data-status` (filter_toolbar.js), so exactly
        # one of Active / Archived / All is ever chosen. A set rather than a
        # single value only so that `all` can be a token every row carries and
        # the option of that name can mean what it says.
        #
        # `active` is the facet's `whenEmpty` value — what the list rests on
        # before anything is chosen — which is how archived conversations stay
        # out of the default view without a special case in the engine.
        #
        # Pinned and Shared are NOT in here. They are ATTRIBUTES, not states: a
        # conversation carries them on either side of the archive, they are
        # independent of each other, and they are independent toggle facets over
        # the `data-pinned` / `data-shared` the row already carries. Mixing the
        # two dimensions into one OR-group is what made combinations like
        # "All + Shared" mean nothing.
        status = ["all", "archived" if archived else "active"]
        # The default agent is called by the instance's own name — its row is
        # literally named "Default", which answers "who am I talking to" with
        # the mechanism. A REMOVED agent keeps the name its owner gave it and
        # says that it is gone. A session with no agent at all (one predating
        # the column, or a Preview's scratch identity) claims nothing rather
        # than being attributed to the default agent, which is what it used to
        # do and what made a deleted agent's chats lie about their author.
        shown = agent_display.get(s.agent_id or "")
        if shown is not None and not shown.name and not shown.is_default:
            # Resolved and came back empty: we tried to read this agent and
            # could not (`agent_display.UNRESOLVED`). Say so, rather than
            # falling through to the default agent below — that would be a
            # confident claim about who answered, assembled out of a failed
            # query, which is the exact bug this resolver exists to prevent.
            agent_label = "Agent unavailable"
            agent_initials = ""
            agent_kind = "none"
        elif shown is None:
            # No agent recorded. Before `chat_sessions.agent_id` existed there
            # was one chat and it was this one, so "not recorded" and "the
            # default agent" describe the same conversation — which is what
            # this page said, deliberately, before the shared resolver existed.
            # Saying "we do not know" instead is true of the COLUMN and false
            # about the world, and it cost every pre-agents conversation its
            # mark and grew a "Not recorded" bucket in the agent filter.
            agent_label = brand_short
            agent_initials = ""
            agent_kind = "default"
        elif shown.is_default:
            agent_label = brand_short
            agent_initials = ""
            agent_kind = "default"
        elif shown.deleted:
            agent_label = f"{shown.name} · removed"
            agent_initials = shown.initials
            agent_kind = "gone"
        else:
            agent_label = shown.name
            agent_initials = shown.initials
            agent_kind = "named"
        updated = s.last_message_at or s.started_at
        title = (s.title or "").strip() or "Untitled chat"
        rows.append(
            {
                "id": s.id,
                "title": title,
                "href": f"/chat?session={quote(s.id, safe='')}",
                "agent_label": agent_label,
                "agent_key": agent_label.lower(),
                # The 20px mark, drawn here in Jinja and by
                # js/components/agent_mark.js on the rail's copy of this list.
                # `agent_initials` is empty for the default agent and for a name
                # carrying no identity of its own — both render the glyph.
                "agent_initials": agent_initials,
                "agent_kind": agent_kind,
                "surface": s.surface.value,
                "surface_label": SURFACE_LABELS.get(s.surface.value, "Web"),
                # Nobody was at the keyboard for this one. Its own fact, kept
                # apart from the surface: the two answer different questions
                # and conflating them mislabelled interactive CLI sessions.
                "unattended": s.id in _unattended,
                # No message count: it says nothing about WHICH conversation a
                # row is, and as a column of small numbers it was the kind of
                # furniture that made the list read as a table.
                "updated_iso": updated.isoformat() if updated else "",
                "pinned": pinned,
                "archived": archived,
                "shared": shared,
                "owned": owned,
                "status": "|".join(status),
                # What the page's search box matches on — lowercased here so the
                # engine's own lowercased query is a plain substring test.
                "search": " ".join([title, agent_label, SURFACE_LABELS.get(s.surface.value, "")]).lower(),
            }
        )

    # Pinned first, then most-recent-first — the same order the rail's list uses,
    # so the page opens on the ordering the caller already knows. One `reverse`
    # covers both keys because both want descending (True before False, and ISO
    # 8601 sorts lexicographically). Archived rows keep their recency order
    # inside their own segment.
    rows.sort(key=lambda r: (r["pinned"], r["updated_iso"] or ""), reverse=True)

    # The UNFILTERED tally per option — the same convention every other Filter
    # menu in the app uses. `all` is the whole list, because that is what the
    # option means now.
    #
    # `pinned` is live-only by construction (archiving unpins, and an archived
    # row is never presented as pinned above), so the tally needs no `archived`
    # clause. `shared` is genuinely orthogonal to the state — an archived
    # co-session is coherent — so it spans the archive.
    counts = {
        "all": len(rows),
        "active": sum(1 for r in rows if not r["archived"]),
        "archived": sum(1 for r in rows if r["archived"]),
        "pinned": sum(1 for r in rows if r["pinned"]),
        "shared": sum(1 for r in rows if r["shared"]),
    }

    # Facet options carry the UNFILTERED tally per value, matching how every
    # other Filter menu in the app counts (see the Library's categories).
    agent_tally: dict[str, int] = {}
    for r in rows:
        agent_tally[r["agent_label"]] = agent_tally.get(r["agent_label"], 0) + 1
    agent_options = [(label.lower(), label, n) for label, n in sorted(agent_tally.items())]
    return rows, counts, agent_options


@router.get("/chats", response_class=HTMLResponse)
async def chats_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Chats — the caller's conversations, in one manageable list.

    The rail carries New chat, the pinned shelf and a handful of recent
    conversations; past that a 240px column cannot answer "where is the analysis
    I ran three weeks ago" or "clear out everything I started and abandoned".
    This page is that surface, and it deliberately reuses the Library's
    structure — prominent search in the header, one filter/sort dock, scannable
    rows — so the two inventories read as the same product.

    Same gate as /chat: chat has to be enabled AND the caller must hold the chat
    grant; both failures bounce home rather than 403, matching the chat page (the
    rail hides the link for them too, so this guards a direct URL hit).

    Rendering is server-side; search, the Show controls (a lifecycle state —
    Active / Archived / All, resting on Active — plus independent "Pinned only"
    and "Shared only" toggles), the Agent + Source facets, sort, the row actions
    and the bulk bar are all client-side over those rows
    (static/js/chats_page.js).
    """
    if not request.app.state.chat_config.enabled:
        return RedirectResponse("/")
    from app.auth.access import can_access
    from app.resource_types import ResourceType

    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        return RedirectResponse("/")

    rows, counts, agent_options = _chats_rows(request, user)
    surface_tally: dict[str, tuple[str, int]] = {}
    for r in rows:
        key = r["surface"]
        label, n = surface_tally.get(key, (r["surface_label"], 0))
        surface_tally[key] = (label, n + 1)
    surface_options = [(k, label, n) for k, (label, n) in sorted(surface_tally.items())]

    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        current_user=user,
        chat_rows=rows,
        chat_bucket_counts=counts,
        chat_agent_options=agent_options,
        # Only offered when it can change the list: a caller who has only ever
        # used the web composer would get a one-option category that filters
        # nothing.
        chat_surface_options=surface_options if len(surface_options) > 1 else [],
    )
    return templates.TemplateResponse(request, "chats.html", ctx)


@router.get("/chat", response_class=HTMLResponse)
async def chat_page(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Web chat UI — streams Claude Code sessions over WebSocket.

    Goes through ``_build_context`` so the page inherits the standard
    Agnes chrome from ``base_ds.html``: ``_app_rail.html`` (nav),
    ``static_url(...)``-resolved CSS, ``config.INSTANCE_NAME``,
    ``session.user.is_admin`` for the admin dropdown, footer copyright.
    Without this, the head's four ``<link rel="stylesheet" href="">``
    tags render with empty href and the nav block short-circuits on
    ``{% if session.user %}``.
    """
    if not request.app.state.chat_config.enabled:
        return RedirectResponse("/")
    # Cloud chat is an RBAC resource (default-deny). Non-granted users (and
    # everyone but admins until a grant exists) are bounced to home — the nav
    # link is hidden for them too, this guards a direct URL hit.
    from app.auth.access import can_access
    from app.resource_types import ResourceType

    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        return RedirectResponse("/")
    upgraded = _upgrade_discuss_to_bound(request, user)
    if upgraded is not None:
        return RedirectResponse(upgraded, status_code=302)
    # No Stack counts here any more. They fed one line under the composer
    # ("Using N knowledge sources and M capabilities from your Stack"), which is
    # retired — it reported a number the reader could not act on. Nothing else
    # consumed them, and they were not free: two StackResolver reads plus an
    # RBAC plugin resolve on every /chat render. The helpers went with them; git
    # history holds the "actual Stack, not the whole catalog" reasoning if the
    # line ever comes back.

    # Admin first landing — ONE line, not a checklist.
    #
    # A six-step setup panel lived here and was removed as misleading: it read
    # as onboarding (hero slot, "0 of 6 done"), it only existed before the first
    # message, and being gated on "chain incomplete" it vanished for good at 6
    # of 6 — the moment an admin might still want another source. Setup is
    # recurring work and its home is /admin, where the chain is one collapsible
    # card among many.
    #
    # What is left is the single claim that is a FACT about the instance rather
    # than a milestone in a sequence: with nothing registered, no answer can be
    # grounded in company data. Note the scope — asking still WORKS in this
    # state and the answer arrives from general knowledge, which is why the copy
    # this gates says "answers from general knowledge rather than your company's
    # data" and not "it can answer nothing" (it could, and a reader would find
    # that out on their first question). So the gate is "no tables registered",
    # not "chain unfinished" — true whenever it is true, and silent as soon as
    # there is data, without ever implying the work is finished.
    #
    # Still read off resolve_journey() rather than a new query, so the notice
    # and the /admin chain cannot disagree about what "registered" means; the
    # `tables` step already carries exactly that boolean, and the first
    # unfinished step supplies the action to offer. Best-effort: the journey
    # does six areas' worth of repo reads and none is worth taking chat down
    # for.
    #
    # `?preview=member` is a LOCAL-DEV-ONLY switch for looking at the other
    # audience's landing page without a second account: it suppresses the panel
    # so an admin sees exactly what a member sees. Gated on
    # ``is_local_dev_mode()`` — under LOCAL_DEV_MODE the whole auth layer is
    # already bypassed, so this adds no reachable surface to a real deployment,
    # and on any instance without it the parameter is inert rather than
    # half-honoured. It changes only which hero renders: no authority, no grant
    # and no other page behaviour is faked, so it must not be read as a
    # role-switcher (`_dev_preview` is passed to the template purely so the
    # toggle can render and say which view you are looking at).
    #
    # `_resolve_dev_preview` applies that gate — this route no longer imports
    # `is_local_dev_mode` itself, since the only thing that used it was the
    # duplicate `dev_preview_available` below.

    # `empty` is the third value: it forces the "nothing registered" notice on
    # so the state can be reviewed without registering or deleting real tables
    # to reach it. It fakes only the RENDER — no repo read is bypassed, nothing
    # is written, and the instance keeps whatever data it has.
    #
    # Resolved by the shared helper, not re-derived here: this used to be the
    # only page that understood `?preview=`, which is exactly why the switch
    # worked nowhere else.
    _dev_preview = _resolve_dev_preview(request)
    _forced = _dev_preview_tokens(_dev_preview)

    admin_notice = None
    admin_setup = None
    if "member" not in _forced and is_user_admin(user["id"], conn):
        try:
            from app.services.admin_dashboard import resolve_journey

            _setup = resolve_journey().get("setup") or {}
            _steps = _setup.get("steps") or []
            _tables = next((s for s in _steps if s.get("key") == "tables"), None)
            # A step whose repo read RAISED reports `failed`, and is neither
            # done nor a safe thing to assert about — staying silent is the
            # honest reading of "we could not check", not "there is no data".
            _nothing_registered = bool(_tables) and not _tables.get("done") and not _tables.get("failed")
            # …and the journey's own definition of "registered" is not this
            # page's. Its `tables` step counts EVERY row in the registry, and a
            # brand-new instance registers three of its own at first boot —
            # `agnes_audit`, `agnes_sessions`, `agnes_telemetry`
            # (`source_type='internal'`). So the step reports done on an
            # instance with no company data at all, and this state — the whole
            # admin empty-instance treatment — was unreachable in production:
            # it only ever rendered through `?preview=empty`. Verified on a
            # fresh DATA_DIR: `tables done=True` with exactly those three rows.
            #
            # Agnes's own telemetry cannot answer a question about the company,
            # so it does not count as "connected". The journey keeps supplying
            # the CTA and the progress below — it is the right owner of "what
            # is the next step" — and this owns the one claim the page makes.
            # Best-effort, in the same direction as the step above: a count
            # that cannot be read asserts nothing.
            try:
                if table_registry_repo().count_non_internal() == 0:
                    _nothing_registered = True
            except Exception:
                logger.exception("chat empty state: company-table count failed")
            if _nothing_registered or "empty" in _forced:
                _next = next((s for s in _steps if not s.get("done") and not s.get("failed")), None)
                if _next:
                    admin_notice = {"cta": _next["cta"], "href": _next["href"]}
                else:
                    # No unfinished step to borrow a label from — either the
                    # forced preview on a fully set-up instance, or an instance
                    # whose journey reports complete while the registry holds
                    # no company table (which is exactly what the internal
                    # `agnes_*` rows do to the `tables` step). "Nothing is
                    # registered" always has a first move, so the state must
                    # not depend on the journey having one left: name it.
                    admin_notice = {"cta": "Connect a source", "href": "/admin/data-sources?add=1"}
            # Progress, for EVERY admin rather than only an empty instance: the
            # "Set up {brand}" card is on the page whether or not there is data,
            # and on a running instance its whole job is saying how far along the
            # chain this instance actually is. Two counts, no step list — the
            # steps themselves live on /admin, which is where the card points.
            if _setup.get("total"):
                admin_setup = {
                    "done": _setup.get("done_count") or 0,
                    "total": _setup["total"],
                    "complete": bool(_setup.get("complete")),
                }
        except Exception:
            logger.exception("chat empty state: admin setup notice failed")

    # ── The landing's LIFECYCLE, read off the caller's own journey row ────────
    #
    # This page used to render the same thing on visit 1 and visit 500: an
    # introduction to what Agnes is, a trust caption, and two large cards — one
    # of which ("Set up Agnes") restated the rail's onboarding row down to the
    # same ring and the same fraction, the other ("Take Agnes to your tools")
    # the rail's own nav row of that exact name. Both are permanent chrome on
    # every page, so the landing was spending its best space advertising two
    # controls sitting a few hundred pixels to its left, forever.
    #
    # The cards are gone (the chrome keeps both, and the rail's setup row
    # already retires itself at 5/5). What replaces them is not a smaller card
    # but the state that decides whether anything needs saying at all —
    # `user_journey_state`, which the product has recorded per user all along
    # and this page never read.
    _journey: dict = {}
    try:
        from src.repositories import user_journey_repo

        _journey = user_journey_repo().get(user["id"]) or {}
    except Exception:
        # A landing that cannot read the journey renders the NEWCOMER copy —
        # one extra sentence for someone who did not need it is the cheap
        # direction to fail in; withholding the introduction from a first-time
        # reader is not.
        logger.exception("chat empty state: journey read failed")

    # "Has used this before", by the product's own definition: `first_asked` is
    # set on the first message of any conversation (chat_onboarding.js →
    # onUserMessage), from any surface. That makes it self-healing for accounts
    # that predate the column — one more message sets it — so the worst case is
    # a long-standing user meeting the introduction once more, never a
    # newcomer who is denied it.
    home_returning = bool(_journey.get("first_asked"))
    if "newcomer" in _forced:
        home_returning = False

    # The one-time offer, at the only moment it can land. Before anyone has
    # asked anything, "the same knowledge in your editor" names a thing the
    # reader has no referent for — which is why this was the weakest half of
    # the retired card pair, permanently on a page where it could not mean
    # anything yet. Offered once they HAVE asked, and never again once they
    # have looked: arriving at /how-it-works sets `use_anywhere` (see that
    # route), so following the link retires the offer server-side, per user,
    # for good. Nothing to dismiss and nothing to store.
    #
    # Never on an instance with nothing registered: an admin looking at a
    # workspace that cannot answer from company data yet has exactly one job,
    # and it is not installing a CLI.
    # `tools` forces only the ONE flag it names — "pretend this reader has not
    # opened the connect page". The other two conditions still have to hold, so
    # `?preview=newcomer,tools` correctly shows nothing: a reader who has asked
    # nothing does not get the offer, and a switch that faked its way past that
    # would be showing a state the product cannot be in.
    _seen_tools = bool(_journey.get("use_anywhere")) and "tools" not in _forced
    home_offer_tools = bool(home_returning and not _seen_tools and not admin_notice)

    # The same emptiness, seen from the other side of the permission line.
    #
    # `admin_notice` is derived from the admin-only journey and so is None for
    # a member no matter what the instance holds — which meant a member on an
    # instance with nothing connected got the ORDINARY landing: an invitation
    # to ask, over a composer that could only answer from general knowledge,
    # with no indication that anything was missing. They were the one reader
    # who could not find out why the answers were thin.
    #
    # Their signal is not the admin's. `_nothing_registered` counts what the
    # INSTANCE holds; a member's ceiling is what they can REACH, which can be
    # zero on a fully-loaded instance nobody has granted them. That is the
    # more useful fact for them and it is already computed for the capability
    # snapshot, so this reads the same number rather than a second one.
    #
    # No call to action. An admin gets a button because there is a move they
    # can make; a member has no route to connecting a source, and a button
    # that lands them somewhere they lack permission is worse than the
    # sentence alone.
    # Resolved HERE rather than at the context assembly below, because the
    # lifecycle needs the number too and computing it twice would let the
    # heading and the suggestions disagree about whether this reader can
    # reach anything.
    _caps = _chat_capability_snapshot(conn, user)
    # MEMBERS only. An admin looking at an instance with nothing in it gets
    # `admin_notice` and a button; an admin who somehow has zero reach without
    # it still must not be told to "ask your admin", which is the one sentence
    # that cannot be true for them. `is_admin` here is the snapshot's own —
    # `is_user_admin`, which already reads False for a view-as subject and for
    # an admin whose elevation is paused, so those see what they are
    # previewing rather than what they could do.
    _as_member = "member" in _forced or not _caps.get("is_admin")
    # `is not None` before `== 0`: the count is None when the registry could
    # not be read, and `or 0` would have turned that into "nothing is shared
    # with you" — the one sentence a failed read must not produce.
    _reachable = _caps.get("tables_total")
    home_no_reach = bool(
        not admin_notice and _as_member and ((_reachable is not None and _reachable == 0) or "empty" in _forced)
    )
    # …and the tools offer is withheld from them too, for the same reason it is
    # withheld from an admin whose instance has nothing registered: "use THIS
    # SAME KNOWLEDGE in your editor" names nothing a reader with nothing shared
    # with them has. It sat directly under the sentence saying so.
    # Resolved here rather than at the flag above, which is computed before this
    # number is known.
    home_offer_tools = home_offer_tools and not home_no_reach

    # The first move an admin can actually make, named after the connector this
    # instance is configured for. `openWizard(connector)` in
    # admin_data_sources.html already pre-selects its source from an argument,
    # so `?add=<type>` opens the wizard ON that connector rather than on its
    # picker — which is what lets the chip name a system instead of saying
    # "connect a source" and landing somewhere generic.
    #
    # Only the configured type is offered plus one neutral escape: listing every
    # connector Agnes can theoretically speak to would be a menu of things this
    # instance has no credentials for.
    connect_options: list[dict] = []
    if admin_notice:
        _source_labels = {
            "keboola": "Connect a Keboola project",
            "bigquery": "Connect BigQuery",
            "databricks": "Connect Databricks",
            "snowflake": "Connect Snowflake",
        }
        # `local` is the DEFAULT type (get_data_source_type falls back to it), so
        # leaving it out of the map left the commonest instance with no first
        # move at all. It gets a label but no `?add=<type>` pre-scope: there is
        # no external system to pre-select, so it opens the picker.
        _plain_types = {"local", "csv"}
        try:
            from app.instance_config import get_data_source_type

            _configured = (get_data_source_type() or "").strip().lower()
            if _configured in _source_labels:
                connect_options.append(
                    {
                        "label": _source_labels[_configured],
                        "href": f"/admin/data-sources?add={_configured}",
                        "primary": True,
                    }
                )
            elif _configured in _plain_types:
                connect_options.append(
                    {"label": "Add your first data", "href": "/admin/data-sources?add=1", "primary": True}
                )
        except Exception:
            logger.exception("chat empty state: data source type lookup failed")
        # A neutral way in, unless the primary already opens the same picker —
        # two chips pointing at one URL is a choice that isn't one.
        if not any(o["href"] == "/admin/data-sources?add=1" for o in connect_options):
            connect_options.append(
                {"label": "See all the ways in", "href": "/admin/data-sources?add=1", "primary": False}
            )

    ctx = _build_context(
        request,
        user=user,
        conn=conn,
        current_user=user,
        greeting=_time_of_day_greeting(),
        admin_notice=admin_notice,
        connect_options=connect_options,
        admin_setup=admin_setup,
        # The landing's lifecycle — see the block that resolves them. `False`
        # for both is the calmest render (returning reader, nothing to offer),
        # which is what an instance whose journey read failed should NOT get,
        # hence the explicit default above rather than a bare `.get`.
        home_returning=home_returning,
        home_offer_tools=home_offer_tools,
        # The DEPLOYING ORGANIZATION (`instance.name`), used only to say whose
        # company Agnes knows nothing about yet. Suppressed when it matches the
        # product brand: operators who leave `name` at a product-shaped default
        # would otherwise get "It knows nothing about AI Data Analyst yet",
        # which reads as a bug. Falling back to "your company" is always true.
        instance_org=_chat_instance_org(),
        dev_preview=_dev_preview,  # same value chrome resolved; kept explicit for this page's own branches
        # `dev_preview_available` is NOT set here. It used to be, narrowed to
        # `is_local_dev_mode() and is_user_admin(...)` because a connection was
        # already open — which left the key with two definitions, this one and
        # `_chrome_ctx`'s, and only one of them corrected when the dead clause
        # came out. The admin half was redundant either way: `_dev_preview.html`
        # is the key's only consumer and gates on `session.user.is_admin`
        # itself, so a member never saw the switch through either route. One
        # definition, in chrome, where the switch is chrome.
    )
    ctx["chat_capabilities"] = _caps
    ctx["home_no_reach"] = home_no_reach
    # What each of the caller's agents reaches, and the starters that follow
    # from it — embedded rather than fetched so switching agents recomposes the
    # landing without a round-trip. See `_chat_agent_reach`.
    # ONE readiness resolution per render. Both resolvers below need it, and
    # each call is a full member scan plus a three-way join plus a vault
    # query — paying that twice for an identical answer is the landing page's
    # own N+1. Same for the tool floor, which is a module import.
    _pkg_status = _chat_package_status()
    _ready = _chat_ready_packages(_pkg_status)
    _tools = _chat_tool_floor()
    # …and ONE accessible-package resolution, for the same reason: both
    # resolvers gate on it, and it is a member scan plus a grant join.
    _pkgs = _chat_accessible_packages(user=user, conn=conn)
    ctx["chat_agent_reach"] = _chat_agent_reach(
        user, _ready, conn=conn, status=_pkg_status, tools=_tools, accessible=_pkgs
    )
    # The plain chat's own entry, under a reserved key — its reach is the
    # caller's reach, so it takes the same shape as a named agent's.
    ctx["chat_agent_reach"][CHAT_DEFAULT_REACH_KEY] = _chat_default_starters(
        conn, user, _ready, status=_pkg_status, tools=_tools, accessible=_pkgs
    )
    if "member" in _forced:
        # The snapshot is what chat_dashboard.js picks the suggested questions
        # from, and it picks by `is_admin` — so without this the "member"
        # preview showed an admin their OWN governance question, including
        # whole purpose is looking at the other audience's landing page.
        #
        # What this MOVES: the reach line's admin-only marks (a failing source
        # is named for an admin and not for anyone else) and the zero-reach
        # action set. What it does NOT move: the suggestions, because the
        # resolvers a few lines up have already run with the caller's real
        # authority — an admin previewing "member" still sees the admin's
        # questions. Render-only is the contract of this switch (no grant, no
        # authority and no repo read is faked), so the fix for that is
        # view-as, which is a real identity, and the page already points at it.
        ctx["chat_capabilities"] = {**ctx["chat_capabilities"], "is_admin": False}
    if "empty" in _forced:
        # Render-only, matching the heading it accompanies: without this the
        # forced preview showed "it knows nothing about your company" above four
        # suggestions that all need data — a combination no real instance can be
        # in. No repo read is bypassed and nothing is written.
        #
        # NOTE (review round 1, M2): this override only reaches the template
        # context — `chat_capabilities` embedded in chat.html for the
        # capability PANEL. The suggestion CARDS below it no longer read
        # that embedded blob; chat_dashboard.js fetches
        # GET /api/chat/suggestions, which computes its own fresh snapshot
        # server-side (`_chat_capability_snapshot` above, called again
        # inside the route) with no knowledge of `?dev_preview=empty`. So on
        # an instance that genuinely has data, this preview mode still
        # shows the real (non-empty) suggestion cards under the forced
        # "knows nothing about your company" heading — a combination this
        # override exists to prevent, now only half-prevented. Dev/admin-only
        # surface; not plumbed through because doing so would mean the
        # first non-debug consumer of `/api/chat/suggestions` (a future
        # desktop client, an MCP tool) carrying a dev-preview parameter it
        # has no use for.
        ctx["chat_capabilities"] = {**ctx["chat_capabilities"], "tables_total": 0, "tables_by_source": {}}
        # The same coherence for the reach line: an instance with nothing
        # registered has no packages to be degraded, so the forced render must
        # not say "Nothing connected yet — Support Ops unavailable". Render
        # only, like the rest of the switch.
        _blank = dict(ctx["chat_agent_reach"].get(CHAT_DEFAULT_REACH_KEY) or {})
        _blank["reach"] = []
        ctx["chat_agent_reach"][CHAT_DEFAULT_REACH_KEY] = _blank
    # WHO is reading and WHICH state this is, resolved once and named — after
    # the preview overrides above, so the switch moves the whole page and not
    # only the half of it that reads the snapshot. Rendered onto the hero as
    # data attributes: the template's own branches, the state tests and the
    # screenshot harness then all name the same four states instead of each
    # re-deriving them from `admin_notice` / `home_no_reach` / `home_returning`.
    ctx["landing_role"] = _chat_landing_role(
        is_admin=bool(ctx["chat_capabilities"].get("is_admin")),
        owns_agents=any(k != CHAT_DEFAULT_REACH_KEY for k in ctx["chat_agent_reach"]),
    )
    ctx["landing_state"] = _chat_landing_state(
        role=ctx["landing_role"],
        nothing_registered=bool(admin_notice),
        reachable_tables=ctx["chat_capabilities"].get("tables_total"),
        returning=home_returning,
    )
    # Deep link: /chat?session=<id>. We DO NOT validate the id here (no
    # 404 on unknown/forbidden) — the page always renders and RBAC is
    # enforced when chat.js calls the session-scoped endpoints
    # (POST /sessions/{id}/ticket, GET /sessions/{id}/messages), which
    # carry the existing ownership guards. A bad id fails those calls and
    # surfaces an error status in the UI; the page itself still renders.
    ctx["initial_session_id"] = request.query_params.get("session")
    # The media dialog's `accept` list and its visible hint come from the SAME
    # allowlist the upload endpoint validates against. Hand-written copies are
    # what let the browse picker hide a format the server had started
    # accepting (Devin Review on #2505).
    from src.chat_upload_types import picker_accept, picker_hint

    ctx["upload_accept"] = picker_accept("image", "document")
    ctx["upload_hint"] = picker_hint("image", "document")
    # The streaming painter's kill switch (`features.chat_stream_block_sealing`),
    # stamped on <body> for chat.js. Resolved per request, not at import, so an
    # admin's flip in /admin/server-config reaches the next page load.
    from app.switches import switch_value

    ctx["chat_stream_block_sealing"] = bool(switch_value("chat_stream_block_sealing"))

    from app.chat.user_memory import composer_state

    ctx["chat_user_memory"] = composer_state(str(user["id"]))
    # The web-journey-metrics client instrumentation (#2951 phase 1): gated by
    # BOTH the kill switch and the app-state backend being Postgres, since
    # the ingest route and its storage are PG-only (A3) — on a DuckDB
    # instance the switch alone must not make chat.js send a request that
    # can only 501. Resolved per request, same reasoning as the sealing flag
    # above. Extracted into its own function (rather than inlined here) so a
    # test can exercise the switch x backend combinations directly, without
    # faking ``use_pg()`` for the WHOLE render — every other repo read in
    # this function and in ``_build_context`` above also resolves its
    # backend through the same global selector, so flipping it here would
    # otherwise send them all after a real Postgres engine that does not
    # exist in a test environment.
    ctx["web_journey_metrics"] = _web_journey_metrics_enabled()
    ctx["artifact_reader_origin"] = _chat_artifact_reader_origin()
    return templates.TemplateResponse(request, "chat.html", ctx)


def _chat_artifact_reader_origin() -> str:
    from app.instance_config import artifacts_config

    try:
        cfg = artifacts_config() or {}
    except Exception:
        logger.warning("chat: could not read the artifacts config for the docked artifact", exc_info=True)
        return ""
    if not cfg.get("enabled"):
        return ""
    host = str(cfg.get("host") or "").strip().lower().rstrip(".")
    return f"https://{host}" if host else ""


def _web_journey_metrics_enabled() -> bool:
    """Whether chat.js should post web-journey timing samples this request.

    Both the kill switch and the Postgres app-state backend (the ingest
    route and ``web_journey_samples`` are PG-only, A3) must hold — resolved
    fresh per call, never cached, so an admin's switch flip or a backend
    migration reaches the next page load.
    """
    from app.switches import switch_value
    from src.repositories import use_pg

    return bool(switch_value("web_journey_metrics")) and use_pg()


def _chat_instance_org() -> str:
    """The deploying organization's name, or "" when there isn't a usable one.

    ``instance.name`` is documented as the deploying organization and
    ``instance.brand`` as the product (config/instance.yaml.example), but
    nothing enforces the distinction — plenty of instances leave ``name`` at
    something product-shaped like "AI Data Analyst". Saying "it knows nothing
    about AI Data Analyst yet" would read as a bug, so an org name that matches
    the brand (or is absent) resolves to "" and the caller says "your company"
    instead, which is true on every instance.
    """
    try:
        from app.instance_config import get_value

        org = (get_value("instance", "name", default="") or "").strip()
        brand = (get_value("instance", "brand", default="") or "").strip()
        short = (get_value("instance", "brand_short", default="") or "").strip()
        if not org or org.casefold() in {brand.casefold(), short.casefold()}:
            return ""
        return org
    except Exception:
        logger.exception("chat empty state: instance org lookup failed")
        return ""


#: Reserved key in the agent-reach map for the PLAIN CHAT. The default agent's
#: reach is the caller's own reach, so it needs the same shape as a named
#: agent's and the client can look both up the same way.
CHAT_DEFAULT_REACH_KEY = "__default__"


#: Why a package's questions are being withheld. A CLOSED vocabulary — the
#: reach line and the tests both switch on it, and an unknown value must not
#: be inventable at a call site.
#:
#: The two failures are not the same message and must not collapse into one.
#: ``no_tables`` is unfinished setup (somebody authored a package and never put
#: anything in it); ``source_unreadable`` is a live outage on data that was
#: there yesterday. An admin can act on both, differently, and a reader told
#: "unavailable right now" about a package that has never held a table is being
#: told to wait for something that is not coming.
CHAT_PKG_READY = "ready"
CHAT_PKG_NO_TABLES = "no_tables"
CHAT_PKG_SOURCE_UNREADABLE = "source_unreadable"
#: Not a readiness outcome — resolved per CALLER, further down (`_chat_agent_reach`).
#: The package is fine; this reader's grant on it is gone.
CHAT_PKG_NOT_GRANTED = "not_granted"
#: In the agent's scope, reachable by the READER, and still not reachable by
#: the agent. Not a revocation and it must not be worded as one: an agent's
#: authority is its owner's GROUP GRANTS intersected with their stack, with no
#: admin short-circuit (`_owner_ids_for_type`, SR-1) — so an admin who built
#: an agent over a package no group of theirs holds, and a member in classic
#: membership mode who never subscribed to an available one, both land here
#: with their own access intact. Gating them is right (the turn would refuse);
#: telling them they lost access is not.
CHAT_PKG_NOT_AGENT_GRANTED = "not_agent_granted"


def _chat_package_status() -> dict[str, str] | None:
    """Per-package readiness, as one of the ``CHAT_PKG_*`` reasons above.

    See :func:`_chat_ready_packages` for why each condition is checked and
    why a failure to FIND OUT returns ``None`` rather than "nothing is ready".
    """
    try:
        from app.services.admin_dashboard import readable_connection_ids
        from src.repositories import data_packages_repo

        repo = data_packages_repo()
        members = repo.list_member_ids_bulk()
        pinned = repo.list_connection_ids_bulk()
        readable = readable_connection_ids()
    except Exception:
        logger.exception("chat empty state: package readiness lookup failed")
        return None

    status: dict[str, str] = {}
    for pkg_id, table_ids in members.items():
        if not table_ids:
            status[pkg_id] = CHAT_PKG_NO_TABLES
        elif all(cid in readable for cid in pinned.get(pkg_id, ())):
            status[pkg_id] = CHAT_PKG_READY
        else:
            status[pkg_id] = CHAT_PKG_SOURCE_UNREADABLE
    return status


def _chat_ready_packages(status: dict[str, str] | None = None) -> set[str] | None:
    """Ids of the data packages whose questions are worth offering.

    A package's ``example_questions`` are admin-authored and specific, which
    is what makes them better than the categories they replaced — and exactly
    what makes them worse than nothing when the data behind them is not
    there. "What was net revenue retention last quarter?" over a package whose
    source lost its token is a confident question with no answer, and a reader
    who clicks it learns that Agnes is broken rather than that a credential
    expired.

    Two conditions, per package, both cheap:

      * it holds at least one table — an authored-but-empty package is a plan,
        not a dataset;
      * every source connection PINNED behind those tables can be read.

    Unpinned tables do not block. A NULL ``table_registry.connection_id`` is
    the internal / BigQuery / webhook case — local parquet or ambient auth,
    readable with no connection secret — and the column arrived in v79 with
    no backfill, so treating "unknown" as "broken" here would silently
    suppress those packages forever. The health question is only asked of
    tables that named a connection to ask it of.

    Returns ``None`` when readiness cannot be established at all (a repo read
    raised). ``None`` means "do not gate", not "nothing is ready": a landing
    page that answers a registry blip by withholding every suggestion has
    turned a monitoring problem into a product one. The narrower failures —
    an unreadable connection, an empty package — are still caught, because
    those are answers, not outages.

    Thin over :func:`_chat_package_status`, which carries WHICH of the two
    conditions a withheld package failed. Kept as the set-shaped read for the
    call sites that only need the gate.
    """
    if status is None:
        status = _chat_package_status()
    if status is None:
        return None
    return {pkg_id for pkg_id, state in status.items() if state == CHAT_PKG_READY}


#: What a suggested question NEEDS before it may be offered, keyed by the kind
#: of thing it came from. The kind implies the capability, so no per-question
#: tagging is needed and an author cannot forget to declare one.
#:
#: This is the second half of the offer rule. The first half is "the data is
#: there" (`_chat_package_status`); this is "the agent can act on it". A
#: question is only shown when both hold, so a suggestion can never be a
#: prompt the selected agent would have to refuse.
CHAT_STARTER_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    # The kinds that produce questions today: an admin-authored
    # `example_questions` entry on a data package, and the two tiers of the
    # metric fallback.
    "data_package": ("query",),
    # A question that reports a NUMBER — "How has MRR changed over the last 12
    # months?" — looks the definition up and then RUNS its SQL, so it needs
    # both tools. Separate from `metric` on purpose: on an instance with no
    # query tool these drop and the definition questions below still stand,
    # which is the capability gate doing something useful rather than emptying
    # the row.
    "metric_value": ("glossary_search", "query"),
    "metric": ("glossary_search",),
    # The other two kinds a knowledge id can be. They appear in an agent's
    # REACH (an agent can be scoped to a collection or a memory domain) and
    # cannot produce a starter yet, because neither carries authored questions
    # — so these two entries are the declared requirement for a kind that does
    # not reach the gate. Kept, rather than added later by whoever wires the
    # first one: a kind missing from this map passes the gate silently, which
    # is the one failure mode the map exists to prevent.
    "collection": ("collection_get",),
    "memory_domain": ("knowledge_search",),
}


#: How many of an agent's knowledge ids the landing RESOLVES. Each one is up
#: to three registry reads (the kind is re-derived by probing), so an
#: unbounded walk would make one page render cost one read per bucket an admin
#: ever attached. Above the display caps below on purpose: the agent's STATE
#: (is everything it has blocked? is any of it readable?) is computed from the
#: resolved set, so resolving fewer than we display would let a partial look
#: claim "all of its data is unavailable".
#:
#: RAISED from 24, which was low enough to change what the page SAID. An agent
#: pointed at twenty-five packages whose only authored question lived on the
#: twenty-fifth reported `unauthored` — "No suggested questions for this data"
#: — about a package carrying four, while the plain chat (which walks every
#: package, `CHAT_PACKAGE_SCAN_CAP`) offered one of them on the same instance.
#: One page, two answers about one package. A cap that silently decides which
#: authored questions exist is the wrong place to save reads, and the honest
#: fix for the cost is a bulk read of `example_questions` keyed by id rather
#: than a lower ceiling — see the follow-up that carries the render timing.
#: The `truncated` guard in `_chat_agent_state` stays as the safety net for a
#: scope larger than even this.
CHAT_AGENT_RESOLVE_CAP = 200

#: How many data packages the plain chat's walk reads. The repo defaults to
#: 200 ordered by name, which truncates mid-alphabet on a large instance —
#: and this read is the one the stack-first ordering and the whole authored-
#: question pool come from, so a truncation silently decides which questions
#: exist. High enough to be every package on any instance anyone runs; a cap
#: rather than no cap because the row needs four questions, not a full
#: inventory, and an unbounded read here would be the page paying for one.
CHAT_PACKAGE_SCAN_CAP = 2000

#: How many names the reach line prints before it counts the rest. Four is
#: one line at the page's measure; twelve was two lines of near-identical
#: chips that a reader has to read all of to answer "is Revenue Core in
#: there", which is the only question the line exists for.
CHAT_REACH_NAME_CAP = 4

#: Same, for the skills row — which already counted the remainder; what it
#: could not do is count it correctly (see `_chat_agent_axes`).
CHAT_SKILL_NAME_CAP = 4


def _chat_tool_floor() -> frozenset[str] | None:
    """The tool names any chat on this instance can call.

    ``FOUNDATION_TOOL_NAMES`` is the instance-wide floor — every chat session
    gets it, and an agent's ``plugins_mode`` narrows MARKETPLACE PLUGINS
    rather than this set, so the floor is what a starter's ``requires`` is
    checked against. That makes the check pass in the ordinary case and fail
    for real when an instance ships without a family: `query` is what every
    data-package question needs, and an instance whose query tool is not
    registered must not be offering four questions that begin "What was".

    ``None`` when the registry cannot be read — "do not gate", the same
    direction as an unknown readiness. A landing page that hides every
    suggestion because an import failed has turned its own bug into the
    reader's.
    """
    try:
        from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

        return frozenset(FOUNDATION_TOOL_NAMES)
    except Exception:
        logger.exception("chat empty state: tool floor lookup failed")
        return None


#: How far back a trend question reaches, per the grain the metric declares.
#: One window per grain rather than a single "over time": a daily metric asked
#: about 12 months returns 365 points nobody reads, and a yearly one asked
#: about 30 days returns one.
CHAT_METRIC_TREND_WINDOW: dict[str, str] = {
    "daily": "30 days",
    "weekly": "12 weeks",
    "monthly": "12 months",
    "quarterly": "8 quarters",
    "yearly": "5 years",
}

#: The most recent COMPLETE period, per grain — what "what was it recently"
#: means for this metric. Deliberately not "this month": a partial period
#: invites a number that is real and misleading.
CHAT_METRIC_LAST_PERIOD: dict[str, str] = {
    "daily": "yesterday",
    "weekly": "last week",
    "monthly": "last month",
    "quarterly": "last quarter",
    "yearly": "last year",
}

#: How many of a metric's declared dimensions become breakdown questions. Two,
#: because the round-robin takes one question per source per pass and a metric
#: with six dimensions would otherwise own the row.
CHAT_METRIC_DIMENSION_CAP = 2


def _chat_metric_dimensions(m: dict) -> list[str]:
    """A metric's declared dimensions, phrased for a sentence.

    Stored as an array on BOTH backends (``VARCHAR[]`` on DuckDB,
    ``ARRAY(String)`` on Postgres — migration 0005) and both drivers decode it
    to a list. The string branch below is therefore defence against a writer
    that stores JSON text, NOT a documented backend difference: an earlier
    version of this docstring claimed `dimensions` was `JSONB` on Postgres,
    which review checked and it is not. Underscores become spaces because the
    value is a column name (`plan_type`) and the question is prose ("by plan
    type").
    """
    raw = m.get("dimensions")
    if isinstance(raw, str):
        try:
            raw = _json.loads(raw)
        except (ValueError, TypeError):
            raw = None
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    for d in raw:
        label = str(d or "").strip().replace("_", " ")
        if label and label not in out:
            out.append(label)
    return out


def _chat_metric_rank(m: dict) -> int:
    """How good a question this metric can produce — 0 is best.

    The row holds four and the round-robin takes one per metric, so with
    eleven metrics the ORDER decides the whole row. Unsorted it was
    `metric_definitions` order, which is alphabetical by name — so an
    instance whose richest definition happened to start with M showed four
    "What is <X> right now?" questions from A, and never mentioned it.

    Rank is what the declaration SUPPORTS, not which metric matters more:
    that is a business judgement and nothing here knows it. Ties keep the
    alphabetical order they arrived in, so the row is stable between visits.
    """
    grain = str(m.get("grain") or "").strip().lower()
    if str(m.get("time_column") or "").strip() and grain in CHAT_METRIC_TREND_WINDOW:
        return 0
    if _chat_metric_dimensions(m):
        return 1
    return 2


def _chat_metric_questions(m: dict) -> list[str]:
    """The questions one canonical metric definition can answer, best first.

    This is the answer to "what do we suggest when nobody authored anything",
    and it replaces `How is <X> defined here?` as the lead. That question was
    answerable and specific and still the wrong thing to offer: it asks about
    the DEFINITION, so the best case is a reader learning what a word means on
    a page they came to ask about their business. A metric definition already
    carries everything a real question needs — a display name, a grain, the
    time column, the dimensions it is valid to cut by, and the SQL that
    computes it — so the question can be about the number instead.

    What makes each shape offerable is the DECLARATION, and the two halves are
    not equally strong — worth being precise about, because this page's rule is
    that a suggestion must be completable:

      * the trend and the current value are answerable by running the
        definition's own SQL. `mrr.yml` in the starter pack returns a month
        series already, so "How has Monthly Recurring Revenue changed over the
        last 12 months?" is read off that result, not invented.
      * a breakdown rests on `dimensions`, which is the admin's assertion that
        this is a valid cut — the same authority as an authored question, and
        checked against nothing here. The canonical SQL may not carry the
        column (mrr.yml keeps its `plan_type` cut in a separate `sql_by_plan`
        variant and has none for `region`), so the agent adapts the definition
        rather than replaying it. Flagged in review; kept, because a declared
        dimension is a person saying "you can slice it this way" and that is
        exactly the kind of claim this page is allowed to pass on.

    Nothing is inferred about the BUSINESS. "Which accounts churned after the
    price change" needs someone who knows the company and stays the job of an
    authored question; this is the floor, not the ceiling.
    """
    name = (m.get("display_name") or m.get("name") or "").strip()
    if not name:
        return []
    grain = str(m.get("grain") or "").strip().lower()
    timed = bool(str(m.get("time_column") or "").strip())
    dims = _chat_metric_dimensions(m)
    out: list[str] = []
    # A trend first: it is the question a metric with a time column is FOR, and
    # the one whose answer a reader can check against what they expected.
    if timed and grain in CHAT_METRIC_TREND_WINDOW:
        out.append(f"How has {name} changed over the last {CHAT_METRIC_TREND_WINDOW[grain]}?")
    # Then a cut the definition says is valid. Only the declared dimensions —
    # inventing a breakdown by a column that happens to exist is how a
    # confident answer becomes a wrong one.
    if dims:
        out.append(f"How does {name} break down by {dims[0]}?")
    if timed and grain in CHAT_METRIC_LAST_PERIOD:
        out.append(f"What was {name} {CHAT_METRIC_LAST_PERIOD[grain]}?")
    for d in dims[1:CHAT_METRIC_DIMENSION_CAP]:
        out.append(f"How does {name} break down by {d}?")
    if not out:
        # No time column and no dimensions: the SQL still runs, so the current
        # value is still a real question.
        out.append(f"What is {name} right now?")
    return out


def _chat_queryable_tables(*, user: dict, conn: duckdb.DuckDBPyConnection | None) -> set[str] | None:
    """Table ids this caller can actually QUERY, readiness included.

    See ``app.services.chat_reach.queryable_tables`` — the rule moved there
    so the memory follow-up chip under a chat answer (spec 2026-09-16 §2.3)
    applies the same reach gate as this landing: the promise is a question
    that can be completed right now, not one the reader is merely entitled
    to ask. ``None`` means "could not tell", and gates nothing.
    """
    from app.services.chat_reach import queryable_tables

    return queryable_tables(user=user, conn=conn)


def _chat_agent_metric_starters(
    pkg_ids: list[str],
    tools: frozenset[str] | None,
    metrics: list[dict] | None,
) -> list[dict]:
    """Derived questions for a SCOPED agent whose data nobody has written one for.

    The same fallback the plain chat gets, with the agent's own tables as the
    allowed set instead of the caller's. Without it `unauthored` was a dead end
    under an agent — reach is fine, the data is readable, and the row said "No
    suggested questions for this data" on an instance whose metric definitions
    could have answered four.

    Gate 2 is ALREADY SPENT by the time this runs: `pkg_ids` are the packages
    that passed the agent's own reach check and came back ready, so the tables
    under them are exactly what this agent may query. That also makes the
    allowed set concrete rather than `None` — `_first_inaccessible_table` reads
    `None` as "no gating at all", which is right for an admin asking as
    themselves and never right for an agent.

    Names vs ids is handled inside the predicate, which resolves each metric's
    declared table NAME through the registry before testing membership and
    fails closed on one it cannot resolve.
    """
    if not pkg_ids or not metrics:
        return []
    try:
        from app.api.metrics import _first_inaccessible_table
        from src.repositories import data_packages_repo

        allowed = set(data_packages_repo().list_member_table_ids(set(pkg_ids)))
        if not allowed:
            return []
        pools: list[tuple[int, int, str, list[str]]] = []
        for index, m in enumerate(metrics):
            name = (m.get("display_name") or m.get("name") or m.get("id") or "").strip()
            if not name:
                continue
            if _first_inaccessible_table(m, allowed) is not None:
                continue
            questions = _chat_metric_questions(m)
            if questions:
                pools.append((_chat_metric_rank(m), index, name, questions))
        pools.sort(key=lambda item: (item[0], item[1]))
        return _chat_round_robin([(n, qs) for _rank, _i, n, qs in pools], tools, kind="metric_value")
    except Exception:
        # An empty row, not a broken page — the same posture the plain chat's
        # own metric fallback takes.
        logger.exception("chat empty state: agent metric fallback failed")
        return []


def _chat_starter(text: str, *, kind: str, name: str) -> dict:
    """One offerable question, with the provenance and the requirement that
    let a reader (and a test) see WHY it is offerable.

    ``source`` is the governed set the question came from — the reader's cue
    for whether to trust the answer before they have one. ``requires`` is the
    capability the kind implies; it rides along so the client never has to
    re-derive it and so a starter that reached the page can be shown to have
    passed the gate.

    Every starter is sent AS TYPED: the row the reader pressed is the message
    that goes. A starter whose text is not the whole prompt (a short question
    over a long instruction) was tried and removed — the row has to be the
    question, or a reader cannot tell what they are about to ask.
    """
    return {
        "text": text,
        "source": {"kind": kind, "name": name},
        "requires": list(CHAT_STARTER_REQUIREMENTS.get(kind, ())),
    }


def _chat_starter_offerable(starter: dict, tools: frozenset[str] | None) -> bool:
    """Whether this instance can actually run the question.

    ``tools is None`` means the floor could not be read, which gates nothing
    (see :func:`_chat_tool_floor`). A requirement not in a KNOWN floor drops
    the question — fail closed, because the alternative is a confident
    question whose first tool call does not exist.
    """
    if tools is None:
        return True
    return all(req in tools for req in starter.get("requires") or ())


def _chat_round_robin(
    pools: list[tuple[str, list[str]]], tools: frozenset[str] | None, *, kind: str = "data_package"
) -> list[dict]:
    """Up to four questions, one per source per pass.

    ROUND-ROBIN rather than draining each source in turn: an agent scoped to a
    well-authored package and a sparse one showed four questions from the
    first and none from the second, so the row advertised one dataset instead
    of the reach — which is the more useful thing for four slots to say.

    ``pools`` is ``(source name, questions)`` and ``kind`` says what those
    sources ARE — a data package's authored questions, or the questions derived
    from one canonical metric definition. It is passed rather than assumed
    because the kind decides which capability the gate checks for.
    """
    out: list[dict] = []
    seen: set[str] = set()
    depth = 0
    while len(out) < 4 and any(len(pool) > depth for _, pool in pools):
        for name, pool in pools:
            if len(out) >= 4:
                break
            if len(pool) <= depth:
                continue
            q = (pool[depth] or "").strip()
            if not q or q in seen:
                continue
            starter = _chat_starter(q, kind=kind, name=name)
            if not _chat_starter_offerable(starter, tools):
                continue
            seen.add(q)
            out.append(starter)
        depth += 1
    return out


#: Sentinel for "the caller did not resolve the accessible-package set".
#: `None` already means god mode (every package) and the empty set means
#: nothing, so a third value is needed to mean "resolve it yourself".
_CHAT_UNRESOLVED = object()

#: Sentinel for "the accessible-package read FAILED". Distinct from `None`,
#: which is god mode, because the two want opposite answers: god mode offers
#: everything, and a failure must offer nothing it cannot vouch for. They shared
#: `None` until a review on #2389 pointed out what that costs — see
#: `_chat_accessible_packages`.
_CHAT_REACH_UNKNOWN = object()


def _chat_accessible_packages(*, user: dict, conn: duckdb.DuckDBPyConnection | None):
    """The data packages this caller can reach — ``None`` for god mode.

    Read ONCE per render and handed to both resolvers. Each used to resolve it
    for itself, which is a member scan and a grant join twice over, directly
    under a comment about paying for one readiness resolution.

    A failed read returns ``_CHAT_REACH_UNKNOWN``, and the two consumers answer
    it DIFFERENTLY on purpose:

    * the plain chat's suggestion row fails CLOSED. Its questions are content —
      "What was churn on enterprise accounts last quarter?" names the shape of
      the business — so offering them to a caller whose grants could not be
      verified discloses what data exists to someone who may not be allowed to
      know. An empty row costs nothing; the block already carries ``"unknown"``
      for exactly this.
    * the agent reach LINE keeps its posture of not gating, because there the
      unknown would be rendered as a sentence accusing a working grant of being
      revoked, which is worse than saying nothing.

    This used to be one ``None`` for both, which is god mode — so a raised
    lookup handed a member every package's authored questions. The docstring
    below describes the same bug class being caught once already; it came back
    through the fail-open path rather than the argument order.

    KEYWORD-ONLY, and not for style. The two resolvers either side of it take
    ``(conn, user)`` and ``(user, …)`` respectively, and the first version of
    this helper was called with the pair swapped: `get_accessible_ids` raised,
    the except returned ``None``, and ``None`` is god mode — so gate 2 was
    silently off for every reader and a revoked package's questions came back.
    Nothing failed loudly; the capture harness caught it because one agent's
    reach line named a package the seeded owner cannot reach.
    """
    try:
        from app.resource_types import ResourceType
        from src.rbac import get_accessible_ids

        return get_accessible_ids(user, ResourceType.DATA_PACKAGE.value, conn)
    except Exception:
        logger.exception("chat empty state: accessible package lookup failed")
        return _CHAT_REACH_UNKNOWN


def _chat_agent_axis_reach(resource_type: str, *, user: dict, conn: duckdb.DuckDBPyConnection | None):
    """How far the caller's access reaches on one axis, measured the way an
    AGENT's runtime authority is measured. ``None`` only when the read failed.

    This is `identity_ids_for_type` — the public name of the owner side of
    `resolve_agent_authority` — and using anything else here was the gate's
    second bug in two days. `get_accessible_ids` differs from it three ways,
    and every one of them offers a question the session then refuses:

      * it applies the ADMIN short-circuit and answers ``None`` (reach
        everything). Agent authority deliberately never does
        (`_owner_ids_for_type`: "an admin identity's agent gets the admin's
        *explicit* grants, never the short-circuit"), so an admin-built agent
        scoped to a package no group of theirs was granted has empty runtime
        authority — and this page was offering its questions;
      * for a data package it is raw grants, where authority is raw grants
        ∩ the owner's effective stack. Under the classic membership model
        (`features.stack_auto_membership: false`) an *available* package
        nobody subscribed to is not in the stack and its tables 403;
      * for a collection it omits the ones the caller CREATED, which need no
        group grant. Gating on it would have marked a reader's own uploads
        "no longer shared with you".

    One call per (axis, render). Agents are owner-only
    (`agents_repo().list_for_user` is `WHERE owner_user_id = ?`), so the
    caller IS the identity being measured for every agent on the page.
    """
    try:
        from src.agent_scope_intersection import identity_ids_for_type

        return identity_ids_for_type(user["id"], resource_type, conn)
    except Exception:
        logger.exception("chat empty state: agent-axis reach lookup failed (%s)", resource_type)
        return None


def _chat_default_starters(
    conn: duckdb.DuckDBPyConnection,
    user: dict,
    ready: set[str] | None,
    *,
    status: dict[str, str] | None = None,
    tools: frozenset[str] | None = None,
    accessible=_CHAT_UNRESOLVED,
) -> dict:
    """The plain chat's block: questions this caller's own data supports.

    The four that stood here were CATEGORIES — "Summarize a document",
    "Compare revenue trends" — and a category cannot be answered, only
    narrowed, which is why every one of their openers began "Ask me which…".
    Clicking a suggestion produced an interview: a click, a sandbox spawn and a
    model turn to arrive at a form. They were also identical on every
    deployment, so half of them named data a given instance does not have.

    What replaces them is authored, not generated: the ``example_questions``
    an admin wrote on each data package, filtered to the packages this caller
    can actually reach. Three properties follow —

      * every question is answerable AS TYPED, so nothing has to interview;
      * a question can never reference data the reader cannot see, because the
        package it came from is in their accessible set by construction. That
        is the RBAC constraint met by the source of the content rather than by
        remembering to check;
      * a question can never need a capability this instance does not have,
        because the kind of its source implies the requirement and the
        requirement is checked (`_chat_starter_offerable`).

    Ordered STACK-FIRST. The stack is the packages this person actually works
    with (admin-granted plus their own subscriptions), so it is a better
    ordering than recency without being a ranking model — nothing here learns
    anything, and there is no cold start beyond an admin writing the questions.

    Falls back to the METRIC catalog when no package in reach has authored
    questions: a canonical definition is specific, answerable, and exists
    without anyone writing prose for it. Returns ``state='unauthored'`` when
    neither is available — an empty slot beats four questions this instance
    cannot answer, and the state says which empty this is so the page can be
    deliberate about it rather than falling through to silence.
    """
    out: dict = {
        "reach": [],
        "starters": [],
        "skills": [],
        # How many things in reach are NOT ready — the count the reach line
        # falls back to when naming them all would be a paragraph.
        "blocked": 0,
        # The plain chat names no reach list at all ("everything you can
        # reach" is one claim, not a list), so there is never a remainder to
        # count. Present so every block has one shape and the client reads
        # them all the same way.
        "reach_more": 0,
        "skills_more": 0,
        # The plain chat declares no scope: it reaches whatever the caller
        # reaches. Kept explicit so the client can read every block the same
        # way instead of special-casing the reserved key.
        "scoped": False,
        "state": "unauthored",
    }
    allowed = _chat_accessible_packages(user=user, conn=conn) if accessible is _CHAT_UNRESOLVED else accessible
    if allowed is _CHAT_REACH_UNKNOWN:
        # Grants could not be verified, so nothing here can be vouched for.
        # These questions are CONTENT, not chrome — they name the business back
        # to the reader — and the whole rule this page exists to keep is "never
        # offer what the caller cannot have". Same exit as the failed package
        # read below, so the client needs nothing new to render it.
        out["state"] = "unknown"
        return out
    try:
        from src.repositories import data_packages_repo

        # The repo's default is 200 and its order is by NAME, so on a large
        # instance the walk stopped in the middle of the alphabet — before the
        # stack-first sort below could bring the reader's own packages to the
        # front, and while `_chat_package_status` (unbounded) had already read
        # every one. Asked for explicitly so the two reads see the same set.
        packages = data_packages_repo().list(limit=CHAT_PACKAGE_SCAN_CAP)
    except Exception:
        logger.exception("chat empty state: default starters lookup failed")
        out["state"] = "unknown"
        return out

    # `None` is admin god-mode — every package, no filter.
    reachable = [p for p in packages if allowed is None or p.get("id") in allowed]

    # Reach is not readiness. A package can be granted, named and authored and
    # still have nothing behind it, and its questions are the most confident
    # unanswerable ones on the page. `None` from the gate means it could not
    # tell, in which case nothing is withheld.
    usable = reachable if ready is None else [p for p in reachable if p.get("id") in ready]

    # …and a GRANT is not query access. Under classic stack membership an
    # "available" grant confers nothing until the reader subscribes: the raw
    # data-package grants this gate reads admit the package, while the tables
    # under it stay outside the caller's effective stack, so its authored
    # questions were offered to somebody whose query would be refused (review
    # review on #2389). The same set the metric fallback already gates on,
    # hoisted so both halves of this resolver answer to one rule.
    _queryable = _chat_queryable_tables(user=user, conn=conn)
    if _queryable is not None:
        try:
            from src.repositories import data_packages_repo as _dpr

            _members = _dpr().list_member_ids_bulk()
            usable = [
                p
                for p in usable
                # An empty package has no tables to be outside the stack; it is
                # already excluded by `ready`, and treating "no tables" as "not
                # queryable" here would be the same fact reported twice.
                if any(t in _queryable for t in _members.get(p.get("id"), ()))
            ]
        except Exception:
            logger.exception("chat empty state: stack membership check failed")

    # DEGRADED, and only degraded. A package that has lost its credential is a
    # live outage on data that answered yesterday; one that has never held a
    # table is an unfinished authoring job. Only the first is reported here —
    # an admin told "4 unavailable" about four empty test packages learns
    # nothing and stops reading the line.
    if status is not None:
        _degraded = [p for p in reachable if status.get(p.get("id")) == CHAT_PKG_SOURCE_UNREADABLE]
        # CAPPED, with the true count beside it. One dead connection can be
        # pinned behind thirty packages, and for an admin `reachable` is every
        # package on the instance — so this list went into one sentence in the
        # hero, unbounded, in exactly the state the feature exists for. Four
        # names is a sentence; past that the count is the message and the
        # client says so instead of naming them.
        out["reach"] = [
            {
                "kind": "data_package",
                "name": (p.get("name") or "").strip(),
                "status": CHAT_PKG_SOURCE_UNREADABLE,
            }
            for p in _degraded[:4]
        ]
        out["blocked"] = len(_degraded)

    # Stack first. Best-effort: an ordering aid, never a gate — if the resolver
    # blips the questions are the same ones in a different order.
    in_stack: set = set()
    try:
        from app.resource_types import ResourceType as _RT
        from app.services.stack_resolver import StackResolver

        in_stack = {e.id for e in StackResolver(conn).stack(user["id"], _RT.DATA_PACKAGE)}
    except Exception:
        logger.debug("chat empty state: stack ordering unavailable", exc_info=True)
    usable.sort(key=lambda p: (p.get("id") not in in_stack, (p.get("name") or "").lower()))

    out["starters"] = _chat_round_robin(
        [((p.get("name") or "").strip(), list(p.get("example_questions") or [])) for p in usable],
        tools,
    )
    if out["starters"]:
        out["state"] = "ready"
        return out

    # The metric fallback. A canonical definition is specific and answerable
    # and nobody had to write prose for it — and it goes through the SAME gates
    # as everything else, which it did not before: `metric_repo().list()` is
    # unfiltered, so this branch offered metric names defined over tables the
    # caller cannot query, phrased as a confident question about them. It was
    # the one place the four-gate rule this page claims was provably false, and
    # a metric-name disclosure besides.
    #
    # Gated with `_first_inaccessible_table`, which is the predicate every
    # other metric surface in the app uses (`/library`'s Definitions strip,
    # `app/api/metrics.py`) — a metric is offerable when the caller can reach
    # every table it is defined over. `allowed=None` is admin/no-gating, the
    # same three-valued convention as the rest of this resolver; a read that
    # raises withholds the fallback rather than guessing, because unlike
    # readiness there is nothing here to fail open FOR — the alternative is an
    # empty slot, not a broken page.
    try:
        from app.api.metrics import _first_inaccessible_table

        # The SAME set the authored path above gates on — stack membership and
        # connection readiness together. RBAC alone was not enough: a table
        # stays accessible after its source loses its credential, so gating on
        # grants offered "How has Monthly Revenue changed over the last 12
        # months?" over a connection that cannot authenticate, with the
        # authored question from that very package having just been withheld
        # for exactly that reason (review on #2389). One helper, so the
        # two halves of this resolver cannot drift into disagreeing.
        _allowed_tables = _queryable if _queryable is not None else None
        pools: list[tuple[int, int, str, list[str]]] = []
        reachable_metrics: list[str] = []
        for index, m in enumerate(metric_repo().list() or []):
            name = (m.get("display_name") or m.get("name") or m.get("id") or "").strip()
            if not name:
                continue
            if _first_inaccessible_table(m, _allowed_tables) is not None:
                continue
            reachable_metrics.append(name)
            questions = _chat_metric_questions(m)
            if questions:
                pools.append((_chat_metric_rank(m), index, name, questions))
        # Richest declaration first — the row is four slots and the
        # round-robin takes one per metric, so on an instance with eleven
        # metrics this is what decides which four a reader sees.
        # `enumerate` keeps the repo's own alphabetical order inside a rank,
        # so the row does not reshuffle between visits.
        pools.sort(key=lambda item: (item[0], item[1]))
        out["starters"] = _chat_round_robin(
            [(name, questions) for _rank, _i, name, questions in pools], tools, kind="metric_value"
        )
        if not out["starters"] and reachable_metrics:
            # The capability tier. Reaching here means the value questions were
            # withheld — an instance with the glossary but no query tool — and
            # what a reader can still have answered is the definition. Offered
            # only in that case: as the LEAD it asks about a word on a page
            # they came to ask about their business.
            out["starters"] = _chat_round_robin(
                [(n, [f"How is {n} defined here, and how is it calculated?"]) for n in reachable_metrics],
                tools,
                kind="metric",
            )
    except Exception:
        logger.exception("chat empty state: metric fallback failed")

    out["starters"] = out["starters"][:4]
    if out["starters"]:
        out["state"] = "ready"
    elif usable:
        # Data in reach, and not one offerable question behind it. The distinct
        # state matters: this is the one empty the reader could not have
        # guessed from the reach line, and the only one an admin can fix by
        # authoring rather than by connecting.
        out["state"] = "unauthored"
    elif reachable:
        # Everything in reach is withheld by readiness — the instance-wide
        # version of an agent's all-blocked scope.
        out["state"] = "all_blocked"
    else:
        out["state"] = "no_reach"
    return out


def _chat_agent_reach(
    user: dict,
    ready: set[str] | None,
    *,
    conn: duckdb.DuckDBPyConnection | None = None,
    status: dict[str, str] | None = None,
    tools: frozenset[str] | None = None,
    accessible=_CHAT_UNRESOLVED,
) -> dict:
    """What each of the caller's agents REACHES, and the starters that follow.

    The chat landing recomposes around whichever agent is selected, and two of
    the three things it shows about one are not on the agent record: the names
    of the knowledge it is scoped to, and the questions worth suggesting under
    its name. Both are one lookup away and neither may be invented.

      * ``reach`` — the agent's ``knowledge`` ids resolved to
        ``(kind, name, status)``. The ids are all this side has; the kind is
        re-derived by probing the three registries a knowledge id can belong
        to, exactly as ``_classify_knowledge`` does for the write path.
      * ``skills`` — the agent's own declared skills, when it declares any.
        "What this agent can access" has two halves and the tool half was
        missing: an agent narrowed to two skills looked identical to one with
        every skill its owner has.
      * ``starters`` — the ``example_questions`` of the DATA PACKAGES in that
        scope, each gated four ways (below). Admin-authored, per package, so a
        starter under an agent's name is a question that agent can actually
        answer.
      * ``state`` — WHICH of the several empties this is, when there is
        nothing to offer. They are not interchangeable: an agent nobody
        finished, an agent whose package was deleted, an agent whose
        credential expired and an agent whose reader lost the grant all show
        no suggestions, and the reader can only tell which from this.

    The four gates a starter passes:

      1. its package resolves at all (not deleted);
      2. this CALLER can still reach it — ``get_accessible_ids``. An agent's
         declaration is not authority: a package can be un-granted after the
         agent was built, and the runtime intersects the agent's scope with
         the caller's own (``src/agent_scope_intersection.py``), so a question
         from a revoked package is one the session would refuse;
      3. the package is READY (holds tables, sources readable);
      4. this instance has the capability the question needs.

    An agent whose scope mode is ``all`` reaches whatever its owner reaches,
    so it gets no reach list and no starters of its own — the caller's own
    block is already the honest answer for it, and naming "everything" as a
    list of chips would be a different claim.

    Embedded at render like ``chat_capabilities`` rather than fetched: the
    switch has to recompose without a blink, and a per-switch round-trip is
    exactly a blink. Keyed by slug; a slug the client does not find here (an
    agent created since this page loaded) falls back to the caller's own block.

    Best-effort throughout — a landing page must not fail because one registry
    read did.
    """
    out: dict = {}
    try:
        from src.repositories import (
            agents_repo,
            data_packages_repo,
            file_corpora_repo,
            memory_domains_repo,
        )

        rows = agents_repo().list_for_user(user["id"]) or []
    except Exception:
        logger.exception("chat empty state: agent reach lookup failed")
        return out

    # Gate 2's input, resolved by the caller so both resolvers share one read.
    # `None` is admin god-mode — no filter, and no way for an admin to lose a
    # grant they never needed; it is also what a failed read returns, because
    # "could not tell" must not accuse a working grant of being revoked.
    if accessible is _CHAT_UNRESOLVED:
        accessible = _chat_accessible_packages(conn=conn, user=user)
    if accessible is _CHAT_REACH_UNKNOWN:
        # Deliberately the OTHER answer from the plain chat's row, which fails
        # closed on the same value. Here the gate's output is a sentence about
        # the reader's own access, so withholding renders as "you no longer have
        # access to…" — a failed read must not tell someone their grant was
        # revoked. Ungated, the worst case is a question that does not run; the
        # reach line is per-agent and already names its scope, so it discloses
        # nothing the agent's own page does not.
        accessible = None

    # One cache per render: several agents commonly share a package, and each
    # miss is a repo read.
    _seen: dict = {}
    # …and one `agent_scope` read per agent at most, shared by both hydration
    # helpers below rather than one each.
    _scope_cache: dict = {}
    # `(granter_id, axis) -> ids that granter can reach`, for the delegated
    # rows above. Several scope rows commonly name one granter.
    _granter_reach: dict = {}
    # How far the caller reaches on each axis an agent's scope can name,
    # resolved on first sight of that kind and cached for the render. NOT the
    # `accessible` set the route hands in: that one gates the plain chat,
    # where the reader asks as themselves and an admin really does reach
    # everything. An agent never inherits that — see
    # `_chat_agent_axis_reach`.
    _axis_reach: dict = {}
    # The metric definitions, read AT MOST ONCE per render and only when some
    # agent actually needs the fallback. Several agents can be `unauthored` on
    # one page and this list is the same for all of them; a read per agent is
    # the N+1 an earlier review already removed from this resolver once.
    _metrics_cache: list = []

    def _metrics():
        if not _metrics_cache:
            try:
                _metrics_cache.append(list(metric_repo().list() or []))
            except Exception:
                logger.exception("chat empty state: metric list read failed")
                _metrics_cache.append([])
        return _metrics_cache[0]

    def _reach_on(kind: str):
        if kind not in _axis_reach:
            _axis_reach[kind] = _chat_agent_axis_reach(kind, user=user, conn=conn)
        return _axis_reach[kind]

    # …and the reader's OWN reach on the same axis, which is a different set
    # (god mode, and no stack intersection). Only consulted for an item the
    # agent cannot reach, to tell "you lost this" from "your agent cannot
    # inherit this". `accessible` is this set for data packages, already
    # resolved once by the route.
    _own_reach: dict = {"data_package": accessible}

    def _granted_by_another(agent_id, item_id: str, owner_id: str, *, kind: str) -> bool:
        """Whether this scope row names a granter who is not the agent's owner.

        The runtime resolves a `selected` scope row against its GRANTER, not
        always against the owner: a row a distinct admin granted is accepted
        unconditioned, and any other distinct granter's row is accepted when
        the item is in THAT identity's reach (`_resolve_selected`). The
        landing computed one owner-only set and applied it to every row, so a
        package an admin had granted to somebody else's agent — which the
        runtime accepts and a turn can query — was reported as data the agent
        cannot reach (review on #2389).

        It used to stop at "a distinct granter exists", on the argument that
        this page is not the enforcement point. The residue of that shortcut is
        a real case: a distinct NON-admin granter who has since lost the item
        left the page offering questions the turn refuses, which is the one
        thing this feature promises not to do (review on #2389). So the
        runtime's two conditions are asked here as well — is the granter an
        admin, and if not, can they still reach it — using the same predicates
        the runtime uses rather than a paraphrase of them.

        Still not the enforcement point: a wrong answer here costs a suggestion
        shown or withheld, never access. What it must not do is make a
        CONFIDENT claim either way that the turn then contradicts.

        Read lazily and only for an item the gate is about to reject: the rows
        are cached per render, and reading them for every agent would undo the
        N+1 a previous review removed. `granted_by` is always `None` on the
        DuckDB backend (the repo says so), where delegated grants cannot be
        written either, so this is inert there.
        """
        rows = _scope_cache.get(agent_id)
        if rows is None:
            try:
                from src.repositories import agents_repo

                rows = agents_repo().get_scope(agent_id) or []
            except Exception:
                logger.debug("chat empty state: scope granter read unavailable", exc_info=True)
                rows = []
            _scope_cache[agent_id] = rows
        for r in rows:
            if r.get("item_id") != item_id:
                continue
            granter = str(r.get("granted_by") or "")
            if not granter or granter == owner_id:
                return False
            # The RESOLVED kind from the call site, not the row's own
            # `item_type`: the axis names `identity_ids_for_type` takes are the
            # resolver's, and a scope row's vocabulary is not guaranteed to be
            # the same one.
            return _granter_still_confers(granter, item_id, kind=kind)
        return False

    def _granter_still_confers(granter_id: str, item_id: str, *, kind: str) -> bool:
        """`_resolve_selected`'s rule, asked of one row.

        A distinct ADMIN's grant is unconditioned — the agent holds that
        authority in its own right. Every other granter's row survives only
        while the item is in that identity's own reach, so a granter who has
        since lost it takes the row down with them.

        Cached per granter per axis: several rows commonly share one granter,
        and each miss is a membership scan plus a grant join.
        """
        try:
            from src.agent_scope_intersection import _is_user_admin

            if _is_user_admin(granter_id, conn):
                return True
        except Exception:
            logger.debug("chat empty state: granter admin check unavailable", exc_info=True)
            # Could not tell whether the granter is an admin, so do not make a
            # negative claim off the back of it.
            return True
        key = (granter_id, kind)
        if key not in _granter_reach:
            try:
                from src.agent_scope_intersection import identity_ids_for_type

                _granter_reach[key] = identity_ids_for_type(granter_id, kind, conn)
            except Exception:
                logger.debug("chat empty state: granter reach unavailable", exc_info=True)
                _granter_reach[key] = None
        allowed = _granter_reach[key]
        return allowed is None or item_id in allowed

    def _own_reach_on(kind: str):
        if kind not in _own_reach:
            try:
                from src.rbac import get_accessible_ids

                _own_reach[kind] = get_accessible_ids(user, kind, conn)
            except Exception:
                logger.exception("chat empty state: own-reach lookup failed (%s)", kind)
                _own_reach[kind] = None
        return _own_reach[kind]

    # ONE read per kind for the whole render, instead of up to three per item.
    # An agent's scope items have no kind on them, so resolving one meant
    # probing all three registries until something answered — three reads per
    # item, every item, every agent. Raising the resolution cap (so an authored
    # question past it stops vanishing) made that arithmetic much worse, which
    # is what review flagged: hundreds of serial reads on one page render.
    #
    # Built lazily — an instance with no scoped agents pays nothing — and only
    # once, because the same package is commonly in several agents' scopes.
    _index: dict = {}

    def _build_index() -> None:
        for kind, factory in (
            ("data_package", data_packages_repo),
            ("memory_domain", memory_domains_repo),
            ("collection", file_corpora_repo),
        ):
            try:
                for row in factory().list(limit=CHAT_PACKAGE_SCAN_CAP) or []:
                    rid = row.get("id")
                    # First kind wins, which is the probe order this replaces.
                    if rid and rid not in _index:
                        _index[rid] = (kind, row)
            except Exception:
                logger.exception("chat empty state: could not index %s for agent scope", kind)

    def _resolve(item_id: str):
        if item_id in _seen:
            return _seen[item_id]
        if not _index:
            _build_index()
        found = _index.get(item_id)
        if found is None:
            # NOT in the index is not proof of absence: every `list` above is
            # capped, so an instance past the cap would otherwise report an
            # agent's data as deleted. The probe this replaced stays as the
            # fallback for exactly that case, which also keeps a partial index
            # (one kind's read raised) from inventing a `scope_gone`.
            for kind, lookup in (
                ("data_package", lambda i: data_packages_repo().get(i)),
                ("memory_domain", lambda i: memory_domains_repo().get(i)),
                ("collection", lambda i: file_corpora_repo().get(i)),
            ):
                try:
                    row = lookup(item_id)
                except Exception:
                    row = None
                if row:
                    found = (kind, row)
                    break
        _seen[item_id] = found
        return found

    for row in rows:
        slug = (row.get("slug") or "").strip()
        if not slug:
            continue
        reach: list = []
        pools: list[tuple[str, list[str]]] = []
        # The packages that passed this agent's own gates and came back ready.
        # Carries ids, which `reach` deliberately does not — it is a display
        # list — and they are what the metric fallback gates on.
        ready_pkg_ids: list[str] = []
        # `knowledge` is the BUILDER's declaration, and it is not the only
        # place a scope can live: `/api/v1/agents` and `agnes agent scope set`
        # write `agent_scope` rows and never touch the JSON column. Reading
        # the column alone made a governance-scoped agent claim it reached
        # "everything you can reach" — the opposite of what the runtime
        # enforces for it — and then offered it the caller's whole default
        # set, questions it would refuse. Hydrated through the same helper the
        # agents API reads with, so the landing and the builder agree.
        raw, skills, declared_knowledge, declared_skills = _chat_agent_axes(row, _scope_cache)
        # NARROWED, to something this page cannot name. `knowledge` carries
        # the three item types the builder writes (`_KNOWLEDGE_ITEM_TYPES`:
        # data package, memory domain, collection), but `/api/v1/agents` and
        # `agnes agent scope set` also take `--table` and `--connection`, and
        # an agent narrowed to raw tables hydrates to an EMPTY knowledge list.
        # Read as "declares no scope" that made the page claim "Everything you
        # can reach" for an agent restricted to three tables, and then hand it
        # the caller's whole default starter set — the exact failure the offer
        # rule exists to prevent, arrived at from the other direction.
        #
        # The modes are on the agent row, so this costs no read. What it
        # cannot do is NAME the tables (they are not a governed set with a
        # display name on this surface) or tell "narrowed to three tables"
        # apart from "narrowed to none" without another scope read — so the
        # copy says what is true of both and sends the reader to the agent,
        # which lists them.
        #
        # `tables_mode` only. `connections_mode` narrows the per-user MCP
        # connections at a different seam and is deliberately absent from the
        # table-authority mapping (`MODE_TO_RESOURCE_TYPE` in
        # `src/agent_scope_intersection.py`), so an agent with `tables_mode:
        # all` and selected connections reaches exactly what its owner
        # reaches — treating it as opaque withheld every starter it could
        # answer.
        if not raw and (row.get("tables_mode") or "") == "selected":
            out[slug] = {
                "reach": [],
                "skills": skills[:CHAT_SKILL_NAME_CAP],
                "starters": [],
                "blocked": 0,
                "reach_more": 0,
                "skills_more": max(0, declared_skills - len(skills[:CHAT_SKILL_NAME_CAP])),
                "scoped": True,
                "state": "scope_opaque",
            }
            continue
        for item_id in raw:
            hit = _resolve((item_id or "").strip())
            if not hit:
                # Declared, and gone. Distinguished below from "never
                # assigned" — the owner should not be sent looking for a step
                # they already did.
                continue
            kind, obj = hit
            name = (obj.get("name") or obj.get("title") or "").strip()
            item_status = CHAT_PKG_READY
            # GATE 2, for all three kinds, against what the agent's runtime
            # authority will actually be. A memory domain and a collection
            # have no readiness map (an empty collection is not a broken one),
            # so for them the grant is the whole gate.
            _allowed = _reach_on(kind)
            if (
                _allowed is not None
                and (obj.get("id") not in _allowed)
                # …unless a DISTINCT granter put it in scope, whose authority
                # the runtime honours rather than the owner's.
                and not _granted_by_another(row.get("id"), item_id, str(row.get("owner_user_id") or ""), kind=kind)
            ):
                # WHY it is out of the agent's reach decides the sentence: a
                # grant the reader has lost too, or one they still hold in a
                # way an agent cannot inherit.
                _mine = _own_reach_on(kind)
                item_status = (
                    CHAT_PKG_NOT_AGENT_GRANTED if (_mine is None or obj.get("id") in _mine) else CHAT_PKG_NOT_GRANTED
                )
            if kind == "data_package" and item_status == CHAT_PKG_READY:
                pkg_id = obj.get("id")
                if status is not None:
                    # ABSENT means no_tables, not ready. The status map is keyed
                    # off `list_member_ids_bulk`, which documents that it omits
                    # empty packages — so defaulting a miss to "ready" told the
                    # reader an agent pointed at an empty package was fine and
                    # reported the state as `unauthored` (nobody wrote a
                    # question) instead of `scope_empty` (there is nothing to
                    # write one against).
                    item_status = status.get(pkg_id) or CHAT_PKG_NO_TABLES
                elif ready is not None and pkg_id not in ready:
                    item_status = CHAT_PKG_SOURCE_UNREADABLE
            if not name:
                # A registry row with no name cannot be shown OR counted: it
                # would contribute starters the reach line has no way to
                # attribute, and `_chat_agent_state` would then see fewer
                # resolved items than there are pools. One list, one truth.
                continue
            reach.append({"kind": kind, "name": name, "status": item_status})
            if kind == "data_package" and item_status == CHAT_PKG_READY:
                ready_pkg_ids.append(obj.get("id"))
                pools.append(
                    (
                        name,
                        [(q or "").strip() for q in (obj.get("example_questions") or [])],
                    )
                )

        starters = _chat_round_robin(pools, tools)
        if not starters:
            # AUTHORED FIRST, always. This runs only when the round-robin came
            # back empty, so a written question can never be outranked by a
            # derived one — the admin who wrote it knows something the schema
            # does not.
            starters = _chat_agent_metric_starters(ready_pkg_ids, tools, _metrics())
        # `reach` is the one list all of these come from. `resolved` used to
        # be computed while `pools` was appended independently of whether the
        # item had a name, so a nameless-but-resolving package contributed
        # starters and not to the count — and `_chat_agent_state` then reported
        # `scope_gone` for an agent that was showing four questions.
        resolved = len(reach)
        blocked = [i for i in reach if i["status"] != CHAT_PKG_READY]
        ready_items = [i for i in reach if i["status"] == CHAT_PKG_READY]
        # DISPLAY is a slice; the state above is not. The reader gets a few
        # names and a count of the rest, because twelve near-identical names
        # is not an answer to "what can this agent see".
        shown = ready_items[:CHAT_REACH_NAME_CAP] + blocked[:CHAT_REACH_NAME_CAP]
        # Computed here rather than inline in the dict below, because the
        # admin fill after it has to READ the state without changing what the
        # state was computed from.
        _state = _chat_agent_state(
            declared=len(raw),
            resolved=resolved,
            blocked=blocked,
            starters=starters,
            truncated=declared_knowledge > len(raw),
        )
        out[slug] = {
            "reach": shown,
            "skills": skills,
            "starters": starters,
            "blocked": len(blocked),
            # Reachable things the line does NOT name: the declared total,
            # less the blocked ones (which `blocked` counts separately), less
            # the ready ones it did name. Counted off the DECLARED total, so
            # the ids beyond the resolution cap are included — the reader is
            # told how much this agent was pointed at, not how much we looked
            # at. An id that no longer resolves inflates it by one; naming
            # that trade beats resolving every bucket on every render.
            "reach_more": max(0, declared_knowledge - len(blocked) - len(ready_items[:CHAT_REACH_NAME_CAP])),
            "skills_more": max(0, declared_skills - len(skills[:CHAT_SKILL_NAME_CAP])),
            # Declared scope, not RESOLVED scope. An empty declaration means
            # "reaches whatever its owner reaches" and a non-empty one means
            # the agent was pointed at something. Reading this off `reach`
            # instead would collapse the two: an agent scoped to three
            # packages that have all been deleted would claim to reach
            # everything.
            "scoped": bool(raw),
            "state": _state,
        }
    return out


def _chat_agent_axes(row: dict, cache: dict) -> tuple[list[str], list[str], int, int]:
    """This agent's knowledge ids and skill names, read the way the agents API
    reads them — ONE place, because there is one contract.

    The builder writes the JSON columns; ``/api/v1/agents`` and ``agnes agent
    scope set`` write ``agent_scope`` rows and leave the columns at ``[]``.
    Both are real scopes and the runtime enforces either, so the landing has to
    read either — and it has to fill only an EMPTY axis, so an axis its owner
    deliberately cleared stays cleared.

    That is exactly ``_hydrate_builder_axes``, which the agents API and the
    builder already share. This used to reimplement it, including its contract,
    its item-type tuple and the ``scope_rows`` batching parameter that exists
    because a previous review found this same N+1 — two copies of one rule,
    one review away from drifting. Now there is one, and the read it skips
    when both axes are declared comes back for free.

    The scope rows are still cached per render: ``_hydrate_builder_axes``
    fetches its own when not handed any, and several agents on one page would
    each pay for that.
    """
    from app.api.agents_builder_shared import _decode, _hydrate_builder_axes

    declared_knowledge = _decode(row.get("knowledge"), [])
    declared_plugins = _decode(row.get("plugins"), [])
    scope_rows: list[dict] | None = None
    # Only pay for the rows when an axis is actually empty — the helper's own
    # early return does the same, and reading them unconditionally is what made
    # this a read per agent even for builder-created agents that need none.
    if not declared_knowledge or not declared_plugins:
        agent_id = row.get("id")
        if agent_id in cache:
            scope_rows = cache[agent_id]
        else:
            try:
                from src.repositories import agents_repo

                scope_rows = agents_repo().get_scope(agent_id) or []
            except Exception:
                logger.debug("chat empty state: agent scope hydrate unavailable", exc_info=True)
                scope_rows = []
            cache[agent_id] = scope_rows
    try:
        knowledge, plugins = _hydrate_builder_axes(
            row.get("id"),
            list(declared_knowledge),
            list(declared_plugins),
            scope_rows=scope_rows,
        )
    except Exception:
        logger.debug("chat empty state: builder axes unavailable", exc_info=True)
        knowledge, plugins = declared_knowledge, declared_plugins
    ids = [str(i).strip() for i in knowledge if str(i or "").strip()]
    # The readable half of a `<marketplace>/<plugin>` grant id is the last
    # segment, so the skills need no lookup. An agent that declares none is not
    # narrowed, and an empty list is how the client knows to say nothing rather
    # than "0 skills".
    skills = [str(p).rsplit("/", 1)[-1].strip() for p in plugins if str(p or "").strip()]
    # The DECLARED totals ride back with the capped lists. Returning only the
    # slices is what made an agent pointed at 25 buckets report 12 — the page
    # named twelve, never mentioned thirteen, and the skills row's own "+N"
    # was computed from the truncated twelve and so under-counted. A cap is
    # right (a landing render must not cost one registry read per bucket an
    # admin ever attached); a cap nobody is told about is not.
    return ids[:CHAT_AGENT_RESOLVE_CAP], skills[:CHAT_SKILL_NAME_CAP], len(ids), len(skills)


def _chat_agent_state(
    *,
    declared: int,
    resolved: int,
    blocked: list[dict],
    starters: list[dict],
    truncated: bool = False,
) -> str:
    """Which of the agent states this is. One name per reachable outcome.

    Every branch of the landing's agent half reads this instead of
    re-deriving the condition from whatever is at hand, which is how the
    client and the server came to disagree about what an empty starter list
    meant. The names are the matrix's own.
    """
    if not declared:
        return "unscoped"
    # A PARTIAL look may not make a total claim. `scope_gone` and the three
    # all-blocked outcomes each say "everything this agent has is unusable",
    # and past the resolution cap we stopped looking — so an agent pointed at
    # forty buckets whose first twenty-four happened to be blocked must not
    # report that the other sixteen are too.
    if truncated:
        return "ready" if starters else "unauthored"
    if not resolved:
        # Declared, and nothing resolves: the packages it was given are gone.
        return "scope_gone"
    if len(blocked) == resolved:
        reasons = {i["status"] for i in blocked}
        if reasons and reasons <= {CHAT_PKG_NOT_GRANTED, CHAT_PKG_NOT_AGENT_GRANTED}:
            # One state, two sentences. Both are "this agent cannot reach its
            # data because of grants", which is what the state is for; WHICH
            # grant story it is comes off the item statuses, because the
            # difference is in the wording and not in what the page offers.
            return "all_revoked"
        if reasons == {CHAT_PKG_NO_TABLES}:
            return "scope_empty"
        return "all_blocked"
    if starters:
        return "ready"
    return "unauthored"


# ── The landing's own audience and page state ───────────────────────────────
#
# There is no user-role enum in this product and there is no "business admin":
# the model is GROUP MEMBERSHIP, `Admin` is a god-mode short-circuit rather
# than a tier, and `users.role` was nulled out in v13. So the three audiences
# this screen has to serve are derived from what a reader can actually DO, and
# each name below is one permission boundary that exists in code:
#
#   admin        `is_user_admin()` — connecting a source, registering a table,
#                creating a data package and authoring its `example_questions`
#                are all admin-gated at the API. Every setup action this page
#                could offer belongs to exactly this audience.
#                (Naming the dependency in full here would be read by
#                `tests/test_web_nav_user_parity.py`'s static route sweep — it
#                windows a route's body to the next decorator and drops any
#                route whose body carries that identifier, so a COMMENT
#                mentioning it makes /chat look admin-only and disappear from
#                the guide's liveness check. Hence the paraphrase.)
#                NOTE `is_user_admin()` is EFFECTIVE authority: it is False for
#                the subject of a view-as and for an admin who paused their own
#                elevation, so both resolve to one of the two below and see
#                what they are previewing rather than what they could do.
#
#   agent_owner  not an admin, and owns at least one agent. Agent creation is
#                `require_session_token` (`app/api/agents_admin.py`), so any
#                signed-in person can build one, and `first_inaccessible_data_
#                item` stops them scoping it past their own access. They
#                administer agents and nothing else: they can point an agent at
#                data, and they cannot connect a source or author a question.
#                This is what the brief calls a business admin, mapped onto the
#                only permission boundary the code actually has for it.
#
#   user         neither. Every agent-shaped state is unreachable for them by
#                construction — `agents_repo().list_for_user()` is
#                `WHERE owner_user_id = ?`, so a reader who owns no agents only
#                ever sees the plain chat.
CHAT_ROLE_ADMIN = "admin"
CHAT_ROLE_AGENT_OWNER = "agent_owner"
CHAT_ROLE_USER = "user"


def _chat_landing_role(*, is_admin: bool, owns_agents: bool) -> str:
    """Which of the three audiences above is reading. See that comment."""
    if is_admin:
        return CHAT_ROLE_ADMIN
    return CHAT_ROLE_AGENT_OWNER if owns_agents else CHAT_ROLE_USER


def _chat_landing_state(
    *,
    role: str,
    nothing_registered: bool,
    reachable_tables: int | None,
    returning: bool,
) -> str:
    """The page-level state, resolved in ONE place and named.

    Four outcomes, mutually exclusive, first match wins:

      ``setup``     an admin on an instance with nothing registered. The only
                    state where an action outranks the composer.
      ``no_reach``  a reader who can reach no data. For an admin that is the
                    line above; for everyone else it is a fact with no action,
                    because connecting a source is admin-gated and a button
                    to somewhere they get a 403 is worse than the sentence.
      ``first``     data in reach, and this reader has never asked anything
                    (`user_journey_state.first_asked`).
      ``returning``  data in reach, and they have.

    Exists so the template, the tests and the screenshots name the same thing.
    The conditions were spread across three `{% if %}`s and two JS branches,
    which is how the page came to have two slot orders depending on instance
    state.

    ``reachable_tables`` is ``None`` when the count could not be established;
    that is not evidence of emptiness, so it does not produce ``no_reach``.
    """
    if role == CHAT_ROLE_ADMIN and nothing_registered:
        return "setup"
    if role != CHAT_ROLE_ADMIN and reachable_tables == 0:
        return "no_reach"
    return "returning" if returning else "first"


def _chat_capability_snapshot(conn: duckdb.DuckDBPyConnection, user: dict) -> dict:
    """Compute the empty-state capability panel data server-side.

    The previous shape called ``/api/catalog`` + ``/api/marketplaces`` from
    JS. Those URLs were wrong (``/api/catalog`` 404s — the real endpoint is
    ``/api/catalog/tables``; ``/api/marketplaces`` is admin-only and 403s
    for normal users), so the panel always rendered "unavailable" /
    "no plugins". Resolving here side-steps both: we already have ``user``
    + ``conn`` from the route's Depends, both RBAC-filter helpers are
    sync, and rendering becomes a single round-trip with no client-side
    fetch races. JSON gets embedded by the template via ``| tojson``.
    """
    from app.api.marketplace import _curated_stack_sets
    from src.marketplace_filter import resolve_allowed_plugins
    from src.rbac import get_accessible_tables

    by_source: dict[str, int] = {}
    try:
        all_tables = table_registry_repo().list_all()
        accessible_ids = get_accessible_tables(user, conn)  # None => admin/all
        allowed = None if accessible_ids is None else set(accessible_ids)
        for t in all_tables:
            if allowed is not None and t["id"] not in allowed:
                continue
            src = t.get("source_type") or "unknown"
            # AGNES'S OWN tables are not data about the company.
            #
            # A fresh instance registers three at first boot — `agnes_audit`,
            # `agnes_sessions`, `agnes_telemetry` — and seeds a data package
            # over them with four authored questions. They are readable, so the
            # whole offer chain passed: an admin on an instance with nothing
            # connected got the heading "Set up Agnes for your team", the line
            # "Nothing is connected yet", the reach line "Everything you can
            # reach", and four questions about their own token spend. Every one
            # of those three claims was decided by this count.
            #
            # Counted for every other purpose (they are packageable, grantable
            # and genuinely queryable — /catalog gives them their own card);
            # this is the ONE number that answers "can this reader ask about
            # the company", which is what the landing spends its copy on.
            if src == "internal":
                continue
            by_source[src] = by_source.get(src, 0) + 1
        tables_total = sum(by_source.values())
    except Exception:
        logger.exception("chat capability snapshot: tables query failed")
        # `None`, not 0. Three consumers treat this number's absence as "we
        # could not determine" and deliberately conclude nothing from it —
        # `_chat_landing_state`, the reach line and the suggestion swap — and
        # all three were unreachable, because a failed read reported zero. A
        # registry blip therefore told every non-admin "nothing is shared with
        # you yet", hid the reach line, and replaced their questions with the
        # no-data product set: exactly the "turn our bug into the reader's"
        # direction those branches exist to avoid.
        tables_total = None
        by_source = {}

    try:
        plugins = resolve_allowed_plugins(conn, user)
        # Grant-only is only ELIGIBILITY (issue #1913): resolve_allowed_plugins
        # answers "did some group's admin make this plugin reachable", not
        # "is this plugin actually in the caller's served set". The sandbox
        # only ever installs `resolve_user_marketplace`'s effective stack --
        # admin-granted plugins narrowed to `subscriptions ∪ required-tier
        # grants` -- so a plugin an admin merely made available, that this
        # caller never subscribed to, was never loaded into their session and
        # this panel must not claim otherwise. `_curated_stack_sets` is the
        # exact same union `resolve_user_marketplace` filters the admin set
        # through (and what the Library derives its own "in stack" state
        # from, per its own docstring) -- reusing it here is what keeps this
        # panel from drifting from the sandbox's real content a second time.
        # Two more fixed-cardinality reads, no loop over `plugins`: still
        # single-pass, same as the tables branch above.
        in_stack, _required = _curated_stack_sets(conn, user["id"])
        plugins = [p for p in plugins if (p["marketplace_id"], p["original_name"]) in in_stack]
        # Keep only the fields the template renders to keep the embedded
        # JSON small; ``plugin_dir`` is a Path which doesn't survive
        # ``tojson``, ``raw`` is upstream marketplace.json and can be MB.
        plugin_summaries = [
            {
                "name": p.get("manifest_name") or p.get("original_name"),
                "marketplace": p.get("marketplace_slug"),
                "tagline": (p.get("raw") or {}).get("description"),
            }
            for p in plugins
        ]
        marketplace_count = len({p["marketplace"] for p in plugin_summaries})
    except Exception:
        logger.exception("chat capability snapshot: plugins query failed")
        plugin_summaries = []
        marketplace_count = 0

    return {
        "tables_total": tables_total,
        "tables_by_source": by_source,
        # Who the zero-data state should offer what to: an admin can connect a
        # source, a member can only ask for access. Resolved here because the
        # snapshot is the one thing the dashboard JS already reads.
        "is_admin": is_user_admin(user["id"], conn),
        "plugins": plugin_summaries,
        "marketplace_count": marketplace_count,
    }


@router.get("/ask", include_in_schema=False)
async def ask_landing(user: dict = Depends(get_current_user)):
    """Retired surface (#896). ``/ask`` was a visual-only landing hero whose
    composer just forwarded to ``/chat`` — a cosmetic doorstep in front of the
    real chat, and a dead-end for users without a chat grant. The rail IA now
    lands users on the working chat (``/chat``) or the Library, so ``/ask``
    has no job. Kept as a 302 to ``/`` (not deleted) so any bookmarked/linked
    ``/ask`` resolves through the canonical home route instead of 404ing.
    Its context-line idea outlived it in ``/chat``'s empty state for a while and
    is retired there too — a count of the caller's Stack was a number with no
    action attached.
    """
    return RedirectResponse(url="/", status_code=302)


# ---------------------------------------------------------------------------
# Artifacts: the main-origin half of the one-time session handoff (spec §8.2)
# ---------------------------------------------------------------------------


@router.get("/artifacts/handoff", response_class=HTMLResponse)
def artifacts_handoff(
    request: Request,
    share: str = "",
    n: str = "",
    user: dict | None = Depends(get_optional_user),
):
    """Step 2 of the reader-host handoff: mint a one-time code for ``share``.

    The artifacts host cannot see the main origin's session — deliberately,
    because it also runs author-controlled HTML (see
    ``app/artifacts/reader_auth.py``). So an ``instance``-visibility
    artifact bounces the reader here, where the session DOES exist:

    1. the host set a host-only nonce cookie and sent ``n = sha256(nonce)``;
    2. this route requires an ordinary session, re-checks that this user may
       actually read that artifact, and parks
       ``{user_id, share_id, nonce_hash, host}`` in the coordination backend
       under a key DERIVED from a fresh code, for 60 seconds;
    3. it redirects to ``https://<artifacts host>/_handoff?c=<code>``,
       which redeems the code (delete-on-read), checks the nonce and the host,
       and mints the viewer cookie.

    What each piece buys: the 60-second TTL and delete-on-read make a leaked
    code worthless almost immediately and unusable twice; the nonce binds
    redemption to the browser that started the flow, so a code lifted from a
    log or a ``Referer`` cannot be spent elsewhere; the access re-check here
    means the host never has to be told what a user may read.

    A caller who may NOT read the artifact gets ``404``, not ``403`` — the
    same existence non-leak as the rest of the artifacts API. Neither the
    code nor the nonce is ever logged, on any branch.
    """
    import json as _json
    from html import escape as html_escape

    from app.artifacts.reader_auth import HANDOFF_CODE_TTL_SECONDS, reader_level
    from app.coordination.factory import coordination
    from app.instance_config import artifacts_config
    from src.artifacts.secrets import handoff_key, new_handoff_code

    config = artifacts_config()
    host = (config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host:
        raise HTTPException(status_code=404, detail={"error": "artifacts_disabled"})
    if not share or not n:
        raise HTTPException(status_code=400, detail={"error": "handoff_invalid"})

    if user is None:
        # Land back here after sign-in so the reader continues into the
        # artifact instead of the dashboard. `n` travels along: it is the
        # hash of a cookie the reader host already set, not a secret.
        nxt = quote(f"/artifacts/handoff?share={quote(share, safe='')}&n={quote(n, safe='')}", safe="")
        return RedirectResponse(url=f"/login?next={nxt}", status_code=302)

    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get_by_share_id(share)
    if artifact is None or artifact.get("status") == "trashed":
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    if reader_level(user, artifact) is None:
        from src.artifacts import access_requests as _access_requests

        if _access_requests.request_eligible(artifact, user):
            return RedirectResponse(url=f"/artifacts-access?share={quote(share, safe='')}", status_code=302)
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})

    # The view-as ticket cookie is `SameSite=Strict`, so it never rides the
    # cross-site redirect from the reader host: an admin who is viewing as
    # someone would silently be handed a session as THEMSELVES. Only an
    # admin can be in view-as, so for an admin's cross-site arrival bounce
    # once through a same-origin page (`b=1` stops a loop): the browser then
    # sends the Strict cookie, and the branch below sees the ticket.
    from app.auth import view_as as _view_as

    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").lower()
    if (
        request.query_params.get("b") != "1"
        and sec_fetch_site in ("cross-site", "same-site")
        and _view_as.active_ticket() is None
        and is_user_admin(str(user["id"]))
    ):
        again = f"/artifacts/handoff?share={quote(share, safe='')}&n={quote(n, safe='')}&b=1"
        bounce = HTMLResponse(
            '<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
            f'<meta http-equiv="refresh" content="0;url={html_escape(again, quote=True)}">'
            f'<p><a href="{html_escape(again, quote=True)}">Continue</a></p>',
        )
        bounce.headers["cache-control"] = "no-store"
        return bounce

    ticket_payload = {
        "user_id": str(user["id"]),
        "share_id": str(artifact["share_id"]),
        "nonce_hash": n,
        "host": host,
    }
    # Admin view-as: the handoff answers as the viewed-as person, and the
    # reader session it produces must stay as read-only as the mode itself
    # and must not outlive it. The reader host mints a `view_as` session
    # that expires with the ticket and refuses every write.
    ticket = _view_as.active_ticket()
    if ticket is not None and ticket.target_user_id == str(user["id"]):
        expires_at = _view_as.ticket_expires_at(request.cookies.get(_view_as.VIEW_AS_COOKIE))
        if expires_at is None:
            raise HTTPException(status_code=403, detail={"error": "view_as_expired"})
        ticket_payload["view_as"] = {"viewer_user_id": ticket.viewer_user_id, "expires_at": int(expires_at)}

    # Bind the code to the credential that minted it, its issue time and the
    # view-as mode it answers for: redemption re-checks all three, so a
    # logout, a deactivation or a view-as change before the reader host
    # spends the code leaves it worthless, and the reader session it mints
    # keeps this credential's age instead of starting a fresh one.
    from app.artifacts.reader_auth import origin_binding

    binding = origin_binding(request, str(user["id"]))
    if binding is None:
        raise HTTPException(status_code=403, detail={"error": "handoff_needs_session"})
    ticket_payload["binding"] = binding

    code = new_handoff_code()
    coordination().kv_set(
        handoff_key(code),
        _json.dumps(ticket_payload),
        ttl_s=HANDOFF_CODE_TTL_SECONDS,
    )
    return RedirectResponse(url=f"https://{host}/_handoff?c={quote(code, safe='')}", status_code=302)


# ---------------------------------------------------------------------------
# Artifacts: the web section (plan Task 11, spec §19)
# ---------------------------------------------------------------------------
#
# Registered here — AFTER every literal route above and BEFORE the
# `/{full_path:path}` catch-all just below — so Starlette's registration-
# order matching resolves them before the catch-all swallows the path (the
# same reasoning `artifacts_handoff` above already documents for itself).
# `/artifacts/design-systems` is registered BEFORE
# `/artifacts/{artifact_id}` for the same reason: a literal segment
# must win the match race against a variable one declared later, or
# "design-systems" would be captured as a `artifact_id`.
#
# Every route below builds its context directly from the service/repos
# (never an internal HTTP call to `/api/artifacts*`) and spreads
# `_chrome_ctx(request, user)` — the standard recipe every `base_page.html`
# leaf uses. `_service()` and `_require_read` are imported from
# `app.api.artifacts` and called as PLAIN FUNCTIONS (not through
# `Depends(...)`) so the "redirect to `/` when the switch is off" check can
# run FIRST, before either one touches a repository — Depends() parameters
# always resolve before a route's own body runs, which would otherwise let
# `_require_read`'s repository lookup fire (and, on a DuckDB-backed
# instance, raise the typed 501) ahead of the disabled-feature redirect.
# Calling them directly does cost the `_require_read` override the
# `app.dependency_overrides` mechanism the REST API's own tests use for it —
# tests here instead `monkeypatch.setattr("app.api.artifacts._require_read", …)`,
# which the fresh `from app.api.artifacts import _require_read` inside
# each route below picks up at call time.


#: The Data panel's refresh cadences, seconds -> label (plain language, no
#: "seconds" field to type into).
_ARTIFACT_CADENCE_CHOICES = [
    (900, "Every 15 minutes"),
    (3600, "Hourly"),
    (21600, "Every 6 hours"),
    (86400, "Daily"),
]


def _artifact_backing_accounts() -> list[dict]:
    """The technical accounts an artifact's shared data may run under, each
    with the NAMES of the groups it may serve (``audience_names``). Empty on
    any failure (including the DuckDB app-state backend, where the audience
    column does not exist) — the panel then explains how to get one."""
    from src.repositories import user_groups_repo, users_repo

    try:
        accounts = users_repo().list_artifact_backing_accounts()
    except Exception:
        return []
    try:
        group_names = {g["id"]: g["name"] for g in user_groups_repo().list_all()}
    except Exception:
        group_names = {}
    for account in accounts:
        account["audience_names"] = [
            group_names.get(gid, gid) for gid in account.get("artifact_audience_group_ids") or []
        ]
    return accounts


def _artifact_unoffered_service_accounts(offered: int) -> int:
    """How many ACTIVE service accounts the Data panel does NOT offer (no
    Artifact audience yet) — told to an admin so the picker can say why it
    lists fewer accounts than /admin/users. Offered accounts are a subset of
    the active ones, so the difference is exact. 0 on any failure (the
    DuckDB app-state backend has no service accounts at all)."""
    from src.repositories import users_repo

    try:
        active = sum(1 for a in users_repo().list_service_accounts() if a.get("active"))
    except Exception:  # noqa: BLE001 — advice only; the panel still works
        return 0
    return max(0, active - offered)


def _any_remote_table_registered() -> bool:
    """Whether any registered table is queried live (``query_mode='remote'``)."""
    from src.repositories import table_registry_repo

    try:
        return any((t.get("query_mode") or "") == "remote" for t in table_registry_repo().list_all())
    except Exception:
        return False


def _artifact_shared_with(repo, artifact_id: str, granted_group_ids: "set[str] | None" = None) -> list[dict]:
    """The groups one artifact is shared with, each with its level.

    Two independent tables meet here, exactly as `/api/sharing` composes them
    (`app/api/sharing.py`): the READ grant lives in `resource_grants` and is
    what `current_share_group_ids` reports (with the everyone sentinel
    collapsed), while `artifact_grants` carries the finer
    Commenter/Editor level an artifact owner may hand a group on top of
    it. A group with a read grant and no row in the second table is plain
    `read` — the level map is a refinement, never the membership.

    `granted_group_ids` lets a list page pass an already-batched read in;
    omitted, this does the single-resource lookup itself.
    """
    from app.services.library_sharing import current_share_group_ids
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import user_groups_repo

    granted = current_share_group_ids("artifact", artifact_id) if granted_group_ids is None else granted_group_ids
    try:
        levels = {g["group_id"]: g["level"] for g in repo.grants_for(artifact_id)}
    except Exception:
        levels = {}
    # A group can hold a Commenter/Editor level in `artifact_grants` with no
    # plain read row in `resource_grants` (the level table is additive, not
    # gating) — union both sources so such a group still gets a row here and
    # the owner can Remove it (issue: detail page dropped it silently).
    all_group_ids = set(granted) | set(levels)
    if not all_group_ids:
        return []
    try:
        names = {g["id"]: g["name"] for g in user_groups_repo().list_all()}
    except Exception:
        names = {}
    rows = [
        {
            "id": gid,
            "name": "Everyone" if gid == EVERYONE_TARGET_ID else names.get(gid, gid),
            "level": levels.get(gid, "read"),
            "is_everyone": gid == EVERYONE_TARGET_ID,
        }
        for gid in all_group_ids
    ]
    # Everyone first, then alphabetical — the widest audience is the one a
    # reader checking "who can see this" most needs to see without scanning.
    rows.sort(key=lambda r: (not r["is_everyone"], r["name"].lower()))
    return rows


#: Views of the `/artifacts` list, in tab order. `instance` is appended for
#: admins only (the REST route refuses it to anyone else as well).
_ARTIFACT_LIST_VIEWS = (("mine", "Mine"), ("shared", "Shared with me"), ("all", "All I can see"))
#: A head-version keyword that marks an artifact as a walkthrough of the
#: feature itself; the list page's "Try it" dialogs link the newest one the
#: caller can see (see `artifacts_list_page`).
_ARTIFACTS_GUIDE_KEYWORD = "artifacts-guide"
_ARTIFACT_LIST_SORTS = (
    ("updated", "Recently updated"),
    ("created", "Newest"),
    ("opens", "Most opened"),
    ("title", "Title"),
)
#: Rows per page. The grouped "Shared with me" view asks for more, so a group
#: is not cut in half by a page boundary on any realistic inbox.
_ARTIFACT_LIST_PAGE = 50
_ARTIFACT_LIST_GROUPED_PAGE = 200
#: The owner typeahead's owner set is capped (ordered by name); past the cap
#: the page says so rather than pretending the list is complete.
_ARTIFACT_OWNER_OPTIONS_CAP = 500
#: No-JS fallback: at most this many "Show only artifacts owned by …" links
#: when a submitted search also names owners.
_ARTIFACT_OWNER_FALLBACK_LINKS = 3


def _fold_for_match(text: str) -> str:
    """Case- and accent-insensitive form ("Mašek" -> "masek") — mirrored by
    `fold()` in `static/js/artifacts_owner_suggest.js`. Upper-then-lower
    (not ``casefold()``) because JavaScript has no casefold: both languages
    apply the same Unicode full case mapping this way ("ß" -> "ss",
    dotless "ı" -> "i"), so the typeahead and these links always agree.
    Capital sharp S ("ẞ") lowers to "ß" without expanding, hence the
    explicit "ß" -> "ss" at the end (mirrored in JS)."""
    import unicodedata

    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).upper().lower().replace("ß", "ss")


def _owner_matches(query: str, name: str | None, email: str | None) -> bool:
    """Word-prefix match of a search box `query` against an owner.

    The query is split into words on anything that is not a letter or digit
    ("renat.m" -> "renat", "m"), and every one must start some word of the
    name or of the email's local part. The email domain takes no part:
    typing a company domain would otherwise match every owner. The same
    rule runs client-side in `static/js/artifacts_owner_suggest.js`.
    """
    tokens = [t for t in re.split(r"[\W_]+", _fold_for_match(query)) if t]
    if not tokens:
        return False
    local = (email or "").split("@", 1)[0]
    words = [w for h in (name or "", local) for w in re.split(r"[\W_]+", _fold_for_match(h)) if w]
    return all(any(w.startswith(t) for w in words) for t in tokens)


def _relative_time(value: "datetime | None", now: "datetime") -> str:
    """ "3 h ago" for a list cell; the exact timestamp rides in `title`."""
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    seconds = max(0, int((now - value).total_seconds()))
    if seconds < 60:
        return "just now"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} h ago"
    days = hours // 24
    if days < 14:
        return f"{days} d ago"
    if days < 60:
        return f"{days // 7} wk ago"
    if days < 365:
        return f"{days // 30} mo ago"
    return f"{days // 365} y ago"


@router.get("/artifacts", response_class=HTMLResponse)
async def artifacts_list_page(request: Request, user: dict = Depends(get_current_user)):
    """`/artifacts` — the caller's artifacts list: views (Mine / Shared with
    me / All I can see, plus All on instance for admins), server-side search,
    status / live-data / personal-tag filters, sorting and paging, with open
    counts, age and the caller's private tags on every row.

    Every filter is a query-string parameter read here by hand (not as typed
    FastAPI parameters): a stale bookmark with an unknown value must fall back
    to the default and still render, never answer a 422 page. The page asks
    the repository for ONE decorated page of rows (`list_view`), so there is
    no per-row query for comments, opens or tags.
    """
    from app.artifacts.access import _group_ids
    from app.instance_config import artifacts_config

    cfg = artifacts_config()
    if not cfg.get("enabled"):
        return RedirectResponse(url="/", status_code=302)

    from app.api.artifacts import _service
    from app.artifacts.access import require_person
    from app.auth.access import is_user_admin
    from app.services.library_sharing import share_group_ids_by_resource, visibility_from_group_ids
    from src.artifacts.links import enqueue_index, highlight_terms, snippet_html
    from src.grant_scopes import EVERYONE_TARGET_ID, EVERYONE_TARGET_LABEL
    from src.repositories import RequiresPostgresBackend

    svc = _service()
    # A person's page: an agent / co-session credential would otherwise list
    # as its human, Admin "All on instance" view included (review #4).
    uid = require_person(user)
    is_admin = is_user_admin(uid)
    qp = request.query_params

    views = list(_ARTIFACT_LIST_VIEWS) + ([("instance", "All on instance")] if is_admin else [])
    view_keys = {k for k, _ in views}
    view = qp.get("view") if qp.get("view") in view_keys else "all"
    group_by = "owner" if qp.get("group") == "owner" else "group"
    status = qp.get("status") if qp.get("status") in ("draft", "final", "trashed") else None
    live = qp.get("live") == "1"
    # "Watching": only artifacts the caller watches (any of their channels).
    watching = qp.get("watching") == "1"
    q = (qp.get("q") or "").strip()[:200]
    sorts = ((("relevance", "Best match"),) if q else ()) + _ARTIFACT_LIST_SORTS
    default_sort = "relevance" if q else "updated"
    sort = qp.get("sort") if qp.get("sort") in dict(sorts) else default_sort
    # Exact "filter by owner": unlike `q` (which ORs an owner name/email
    # substring in with title/summary/tags), `owner` is a single
    # `owner_user_id` and clears `q` on the link that sets it — see the
    # owner-cell/chip below.
    owner = (qp.get("owner") or "").strip()[:200] or None
    try:
        offset = max(0, int(qp.get("offset") or 0))
    except ValueError:
        offset = 0

    tag = None
    raw_tag = (qp.get("tag") or "").strip()
    if raw_tag:
        from src.repositories.artifact_user_tags_pg import InvalidTag, normalize_tag

        try:
            tag = normalize_tag(raw_tag)
        except InvalidTag:
            tag = None

    # A keyword of the head version's summary (wave 3) — what a keyword chip
    # on the detail page links to. A malformed one is dropped, like `tag`.
    keyword = None
    raw_keyword = (qp.get("keyword") or "").strip()
    if raw_keyword:
        from src.artifacts.errors import ArtifactError
        from src.artifacts.summaries import normalize_keywords

        try:
            keyword = (normalize_keywords([raw_keyword]) or [None])[0]
        except ArtifactError:
            keyword = None

    grouped = view == "shared"
    limit = _ARTIFACT_LIST_GROUPED_PAGE if grouped else _ARTIFACT_LIST_PAGE
    if q and svc.repo.has_stale_index():
        enqueue_index()
    rows, total = svc.repo.list_view(
        uid,
        group_ids=_group_ids(uid),
        view=view,
        is_admin=is_admin,
        q=q or None,
        tag=tag,
        keyword=keyword,
        status=status,
        include_trashed=status == "trashed",
        has_live_data=True if live else None,
        watching=watching,
        sort=sort,
        limit=limit,
        offset=offset,
        owner=owner,
    )
    for row in rows:
        escaped = snippet_html(row.get("search_snippet"))
        row["search_snippet"] = Markup(escaped) if escaped else None
        if q and q.strip():
            for field in ("title", "head_summary"):
                marked = highlight_terms(row.get(field), q)
                row[f"{field}_html"] = Markup(marked) if marked else None

    # The caller's tag cloud (the sidebar "folders"). Decorative next to the
    # list itself: a backend without the table renders the list untagged
    # rather than failing the page.
    try:
        from src.repositories import artifact_user_tags_repo

        my_tags = artifact_user_tags_repo().list_tags(uid)
    except RequiresPostgresBackend:
        my_tags = []

    # The owner typeahead's scoped owner set: the owners of what THIS view
    # and its structured filters would list — never `q`, `owner` or paging,
    # so a search that matched nothing or an owner filter already in place
    # never blocks switching owners. Only names/emails the rows' own owner
    # tooltips already disclose to this caller. Decorative: a failure
    # renders the page without suggestions.
    owner_options: list[dict] = []
    owner_options_truncated = False
    try:
        owner_rows, owner_options_truncated = svc.repo.list_view_owners(
            uid,
            group_ids=_group_ids(uid),
            view=view,
            is_admin=is_admin,
            tag=tag,
            keyword=keyword,
            status=status,
            include_trashed=status == "trashed",
            has_live_data=True if live else None,
            watching=watching,
            limit=_ARTIFACT_OWNER_OPTIONS_CAP,
        )
        owner_options = [
            {
                "id": o["owner_user_id"],
                "name": o.get("owner_name") or o.get("owner_email") or o["owner_user_id"],
                "email": o.get("owner_email") or "",
            }
            for o in owner_rows
            if o.get("owner_user_id")
        ]
    except Exception:
        logger.warning("artifacts list: owner set lookup failed", exc_info=True)

    # ONE read of the grants table for the whole page — see
    # `share_group_ids_by_resource`; the per-row helper would repeat it.
    granted_by_id = share_group_ids_by_resource("artifact")
    try:
        from src.repositories import user_groups_repo

        group_names = {g["id"]: g["name"] for g in user_groups_repo().list_all()}
    except Exception:  # noqa: BLE001 — group names only label the bands; ids still render
        group_names = {}
    group_names[EVERYONE_TARGET_ID] = EVERYONE_TARGET_LABEL

    now = datetime.now(UTC)
    artifacts = []
    for row in rows:
        decorated = svc._decorated(row)
        decorated.setdefault("open_comments", 0)
        decorated.setdefault("my_tags", [])
        decorated["owner_label"] = row.get("owner_name") or row.get("owner_email") or row.get("owner_user_id")
        decorated["is_mine"] = row.get("owner_user_id") == uid
        decorated["i_watch"] = bool(row.get("i_watch"))
        decorated["webhook_count"] = int(row.get("webhook_count") or 0)
        # A direct (per-person) grant, spec §1 — its own "Shared with you
        # directly" bucket below, and the "New" badge in the row itself.
        decorated["shared_directly"] = bool(row.get("shared_directly"))
        decorated["new_for_me"] = bool(row.get("new_for_me"))
        decorated["age_label"] = _relative_time(row.get("created_at"), now)
        decorated["updated_label"] = _relative_time(row.get("updated_at"), now)
        # The sharing badge is the row's share CONTROL for an owner/Admin and
        # a read-out for everyone else, exactly as the Library table's is.
        # A group holding only a Commenter/Editor role (`artifact_grants`, no
        # plain read row) reaches the artifact too — count it, as
        # `visibility_for` and `_artifact_shared_with` do.
        granted = set(granted_by_id.get(row["id"], set())) | set(row.get("role_group_ids") or ())
        share_visibility = visibility_from_group_ids(granted)
        # A people-only artifact (no group grant at all) still reads
        # "Shared", never "Private" — same upgrade `visibility_for` makes,
        # from the same batched `list_view` query rather than a per-row
        # lookup (`has_user_grants` is ANY direct grant, not just the
        # caller's own — this is the OWNER's list, checking their own
        # artifact's reach, not "am I shared with").
        if share_visibility == "private" and row.get("has_user_grants"):
            share_visibility = "shared"
        decorated["share_visibility"] = share_visibility
        # How many named groups hold a grant — the Reach cell's tooltip says
        # "shared with 2 groups" where the badge itself says "Specific groups".
        decorated["share_group_count"] = len(set(granted) - {EVERYONE_TARGET_ID})
        decorated["can_share"] = decorated["is_mine"] or is_admin
        # Trash rows carry their own Restore button. A trashed artifact is
        # listed for its owner and Admins only (`list_view`, PR #2969
        # decision 4), and those are exactly who may restore it.
        decorated["can_restore"] = row.get("status") == "trashed" and (decorated["is_mine"] or is_admin)
        artifacts.append(decorated)

    # "Shared with me" is grouped — by the group it reached the caller
    # through (a row reachable through two groups is listed under both), or
    # by who owns it. Everyone first, then alphabetical.
    #
    # A directly-shared row (spec §1, Review Focus 2) is bucketed under
    # "Shared with you directly" ONLY, even when it is also reachable
    # through a group — it appears once, never duplicated across a group
    # bucket and the direct one, and never falls through to the Everyone
    # bucket for lack of a `via_group_ids` entry (a direct grant carries no
    # group at all).
    _DIRECT_BUCKET = "__direct__"
    groups: list[dict] = []
    if grouped:
        buckets: dict[str, dict] = {}
        for p in artifacts:
            if group_by == "owner":
                keys = [(p.get("owner_user_id") or "", p["owner_label"] or "Unknown owner")]
            elif p.get("shared_directly"):
                keys = [(_DIRECT_BUCKET, "Shared with you directly")]
            else:
                via = p.get("via_group_ids") or [EVERYONE_TARGET_ID]
                keys = [(gid, group_names.get(gid, gid)) for gid in via]
            for key, label in keys:
                buckets.setdefault(key, {"key": key, "label": label, "rows": []})["rows"].append(p)

        def _bucket_order(b: dict) -> tuple[int, str]:
            # Everyone first, then the direct bucket (a person is a
            # narrower, more personal audience than any single named
            # group), then every group alphabetically.
            if b["key"] == EVERYONE_TARGET_ID:
                return (0, "")
            if b["key"] == _DIRECT_BUCKET:
                return (1, "")
            return (2, b["label"].lower())

        groups = sorted(buckets.values(), key=_bucket_order)

    def _url(**over: object) -> str:
        """This page's URL with `over` applied; `None` drops a parameter."""
        from urllib.parse import urlencode

        params = {
            "view": view,
            "q": q or None,
            "tag": tag,
            "keyword": keyword,
            "owner": owner,
            "status": status,
            "live": "1" if live else None,
            "watching": "1" if watching else None,
            "sort": sort if sort != default_sort else None,
            "group": group_by if grouped and group_by != "group" else None,
        }
        params.update(over)
        return "/artifacts?" + urlencode({k: v for k, v in params.items() if v not in (None, "")})

    filters_active = bool(q or tag or keyword or owner or status or live or watching)

    # "What can artifacts do?" (templates/_artifacts_landing.html): the full
    # landing replaces an empty, unfiltered view; a list with rows gets the
    # compact strip. An empty FILTERED view keeps its "no match" message —
    # the person is searching, not wondering what artifacts are for.
    landing_mode = "full" if not rows and not filters_active else ("strip" if rows else None)
    # Its live-app and watch dialogs link a published walkthrough when the
    # caller can see one: any artifact whose head version carries the
    # `artifacts-guide` keyword (the newest wins). Decorative, so a failed
    # lookup renders the page without it.
    landing_guide = None
    if landing_mode:
        try:
            guide_rows, _ = svc.repo.list_view(
                uid,
                group_ids=_group_ids(uid),
                view="all",
                is_admin=is_admin,
                keyword=_ARTIFACTS_GUIDE_KEYWORD,
                include_trashed=False,
                limit=1,
            )
            if guide_rows:
                landing_guide = {"id": guide_rows[0]["id"], "title": guide_rows[0].get("title") or "Walkthrough"}
        except Exception:
            logger.debug("artifacts landing: guide lookup failed", exc_info=True)

    # The chip's label comes only from visible data — the scoped owner set,
    # then the rows this call returned — never a global user lookup by id,
    # which would leak whether an id exists at all. Neither knowing it means
    # the caller cannot see this owner's artifacts (or the id does not
    # exist); either way the chip still shows, generically, so the filter
    # itself stays visible and removable.
    owner_label = None
    if owner:
        owner_label = next((o["name"] for o in owner_options if o["id"] == owner), None)
        if not owner_label:
            for a in artifacts:
                if a.get("owner_user_id") == owner:
                    owner_label = a.get("owner_label")
                    break
        if not owner_label:
            owner_label = "Owner filter"

    # No-JS fallback for the typeahead: a submitted search that also names
    # owners in the scoped owner set offers explicit links to the exact
    # owner filter (even on a zero-result page). `q` itself is never
    # reinterpreted as an owner filter.
    owner_suggestions = []
    if q:
        for o in owner_options:
            if o["id"] != owner and _owner_matches(q, o["name"], o["email"]):
                owner_suggestions.append({**o, "url": _url(owner=o["id"], q=None, offset=None)})
                if len(owner_suggestions) == _ARTIFACT_OWNER_FALLBACK_LINKS:
                    break

    design_systems = svc.design_systems.list()
    from app.api.ui_previews import preview_enabled

    preview_banner = preview_enabled("artifacts-list")
    preview_url = "/artifacts-preview"
    if preview_banner:
        from urllib.parse import urlencode

        carried = {"q": q, "view": "trash"} if status == "trashed" else {"q": q, "status": status, "view": view}
        if watching and status != "trashed":
            carried["view"] = "watching"
        carried.update({"label": tag, "topic": keyword, "owner": owner})
        qs = urlencode({k: v for k, v in carried.items() if v})
        preview_url = f"/artifacts-preview?{qs}" if qs else preview_url
    filters_preview_url = "/artifacts-filters"
    if preview_banner:
        carried_owner = None
        if owner:
            carried_owner = "You" if owner == str(user["id"]) else owner_label
            if carried_owner == "Owner filter":
                carried_owner = None
        filters_carried = {
            "view": view if view in ("mine", "shared", "instance") else None,
            "status": status,
            "q": q,
            "tag": tag,
            "topic": keyword,
            "owner": carried_owner,
            "watching": "1" if watching else None,
            "live": "1" if live else None,
        }
        filters_qs = urlencode({k: v for k, v in filters_carried.items() if v})
        filters_preview_url = f"/artifacts-filters?{filters_qs}" if filters_qs else filters_preview_url

    from src.content_systems.resolve import list_available

    viewer = _content_system_viewer(user)
    content_systems = list_available(viewer, content_kind="structure", limit=_ALL_CONTENT_SYSTEMS)
    writing_styles = list_available(viewer, content_kind="style", limit=_ALL_CONTENT_SYSTEMS)
    return templates.TemplateResponse(
        request,
        "artifacts.html",
        {
            **_chrome_ctx(request, user),
            "preview_banner": preview_banner,
            "preview_url": preview_url,
            "filters_preview_url": filters_preview_url,
            "artifacts": artifacts,
            "groups": groups,
            "grouped": grouped,
            "group_by": group_by,
            "views": views,
            "view": view,
            "sorts": sorts,
            "sort": sort,
            "default_sort": default_sort,
            "q": q,
            "tag": tag,
            "keyword": keyword,
            "owner": owner,
            "owner_label": owner_label,
            "owner_options": owner_options,
            "owner_options_truncated": owner_options_truncated,
            "owner_suggestions": owner_suggestions,
            "owner_url_template": _url(owner="__OWNER__", q=None, offset=None),
            "status": status,
            "live": live,
            "watching": watching,
            "my_tags": my_tags,
            "filters_active": filters_active,
            "landing_mode": landing_mode,
            "landing_guide": landing_guide,
            "total": total,
            "offset": offset,
            "limit": limit,
            "prev_url": _url(offset=max(0, offset - limit) or None) if offset else None,
            "next_url": _url(offset=offset + limit) if offset + len(rows) < total else None,
            "list_url": _url,
            "design_systems": design_systems,
            "design_systems_count": len(design_systems),
            "content_systems": content_systems,
            "writing_styles": writing_styles,
            "default_visibility": cfg.get("default_visibility"),
            "external_access": cfg.get("external_access"),
            "host": cfg.get("host"),
        },
    )


@router.get(
    f"{LEGACY_MIRROR_PREFIX}/artifacts/design-systems",
    response_class=HTMLResponse,
    include_in_schema=False,
)
@router.get("/artifacts/design-systems", response_class=HTMLResponse)
async def artifacts_design_systems_page(request: Request, user: dict = Depends(get_current_user)):
    """`/artifacts/design-systems` — the versioned token/component
    catalogue (spec §12), readable by every signed-in user."""
    from app.instance_config import artifacts_config

    cfg = artifacts_config()
    if not cfg.get("enabled"):
        return RedirectResponse(url="/", status_code=302)

    from app.api.artifacts import _service
    from app.api.design_systems import load_example_design_systems
    from app.artifacts.access import human_id
    from app.auth.access import is_user_admin
    from src.repositories import users_repo

    svc = _service()
    rows = svc.design_systems.list()
    u_repo = users_repo()
    for row in rows:
        owner = u_repo.get_by_id(row["owner_user_id"])
        row["owner_email"] = (owner or {}).get("email") or row["owner_user_id"]
        # The reader host is where a design system's style guide actually
        # renders; without a configured host there is nothing to link to.
        row["guide_url"] = f"https://{cfg['host']}/ds/{row['slug']}" if cfg.get("host") else None
    # "Some of the systems we ship are missing" is what earns the Import
    # button — an admin who already has all ten is not offered a no-op.
    have = {r["slug"] for r in rows}
    missing_examples = sorted(e["slug"] for e in load_example_design_systems() if e["slug"] not in have)
    return templates.TemplateResponse(
        request,
        "artifacts_design_systems.html",
        {
            **_chrome_ctx(request, user),
            "design_systems": rows,
            "host": cfg.get("host"),
            "is_page_admin": is_user_admin(human_id(user)),
            "missing_examples": missing_examples,
            "content_systems_count": len(_content_system_cards(user)),
        },
    )


_ALL_CONTENT_SYSTEMS = 1_000_000


def _content_system_viewer(user: dict) -> str:
    from app.artifacts.access import human_id
    from src.artifacts.service import ArtifactsService

    return ArtifactsService.content_system_viewer(user) or human_id(user)


def _content_system_cards(user: dict) -> list[dict]:
    from src.content_systems import resolve, starters

    viewer = _content_system_viewer(user)
    cards = []
    for summary in resolve.list_available(viewer, limit=_ALL_CONTENT_SYSTEMS):
        try:
            found = resolve.resolve(summary["ref"], viewer)
        except resolve.ContentSystemError:
            continue
        payload = found.payload
        builtin = found.kind == "starter"
        slug = found.ref.split("/", 1)[1].split("@", 1)[0] if builtin else None
        example = starters.example_markdown(slug) if slug else None
        example_title = next(
            (line[2:].strip() for line in (example or "").splitlines() if line.startswith("# ")), None
        )
        is_style = found.content_kind == "style"
        cards.append(
            {
                "ref": found.ref,
                "link": slug or found.ref,
                "example_title": example_title,
                "title": found.title,
                "builtin": builtin,
                "content_kind": found.content_kind,
                "purpose": payload["purpose"],
                "when_to_use": payload.get("when_to_use"),
                "when_not_to_use": payload.get("when_not_to_use"),
                "sections": [] if is_style else payload["sections"],
                "languages": payload.get("languages", []) if is_style else [],
                "max_words_in_lists": payload.get("sentence", {}).get("max_words_in_lists") if is_style else None,
                "max_words_in_paragraphs": (
                    payload.get("sentence", {}).get("max_words_in_paragraphs") if is_style else None
                ),
                "max_sentences": payload.get("paragraph", {}).get("max_sentences") if is_style else None,
            }
        )
    return cards


@router.get("/artifacts/content-systems", response_class=HTMLResponse)
async def artifacts_content_systems_page(request: Request, user: dict = Depends(get_current_user)):
    from app.instance_config import artifacts_config

    if not artifacts_config().get("enabled"):
        return RedirectResponse(url="/", status_code=302)

    from app.api.artifacts import _service

    from app.api.content_system_examples import example_link_for, missing_example_slugs
    from app.artifacts.access import human_id
    from app.auth.access import is_user_admin

    svc = _service()
    cards = _content_system_cards(user)
    for card in cards:
        card["example_url"] = (
            example_link_for(card["link"], user) if card["builtin"] and card["content_kind"] != "style" else None
        )
    is_admin = is_user_admin(human_id(user))
    return templates.TemplateResponse(
        request,
        "artifacts_content_systems.html",
        {
            **_chrome_ctx(request, user),
            "is_page_admin": is_admin,
            "missing_examples": missing_example_slugs() if is_admin else [],
            "content_systems": cards,
            "document_types": [c for c in cards if c["content_kind"] != "style"],
            "writing_styles": [c for c in cards if c["content_kind"] == "style"],
            "content_systems_count": len(cards),
            "design_systems_count": len(svc.design_systems.list()),
        },
    )


@router.get("/artifacts/content-systems/{ref:path}", response_class=HTMLResponse)
async def artifacts_content_system_detail_page(ref: str, request: Request, user: dict = Depends(get_current_user)):
    from app.instance_config import artifacts_config

    if not artifacts_config().get("enabled"):
        return RedirectResponse(url="/", status_code=302)

    from app.api.artifacts import _service
    from src.content_systems import render, resolve, starters

    svc = _service()
    viewer = _content_system_viewer(user)
    builtin_slug = None
    try:
        if "@" not in ref:
            latest = next((s for s in starters.latest_versions() if s.slug == ref), None)
            if latest is None:
                raise resolve.ContentSystemNotFound(ref)
            found = resolve.resolve(latest.ref, viewer)
        else:
            found = resolve.resolve(ref, viewer)
    except resolve.ContentSystemError as exc:
        raise HTTPException(status_code=404, detail="Content system not found") from exc
    latest_ref = None
    if found.kind == "starter":
        builtin_slug = found.ref.split("/", 1)[1].split("@", 1)[0]
        latest_ref = next((s.ref for s in starters.latest_versions() if s.slug == builtin_slug), None)
    is_style = found.content_kind == "style"
    show_example = builtin_slug is not None and latest_ref == found.ref and not is_style
    from app.api.content_system_examples import example_link_for

    example_url = example_link_for(builtin_slug, user) if show_example else None
    showcase_url = example_link_for("showcase", user) if is_style and builtin_slug else None
    showcase = starters.showcase_renditions().get(builtin_slug) if is_style and builtin_slug else None
    return templates.TemplateResponse(
        request,
        "artifacts_content_system_detail.html",
        {
            **_chrome_ctx(request, user),
            "cs": found.payload,
            "is_style": is_style,
            "showcase": showcase,
            "precedence_rules": render.PRECEDENCE_RULES,
            "ref": found.ref,
            "title": found.title,
            "builtin": found.kind == "starter",
            "publisher": found.header.publisher,
            "provenance": found.header.provenance,
            "example": starters.example_markdown(builtin_slug) if show_example else None,
            "example_url": example_url,
            "showcase_url": f"{showcase_url}#style={builtin_slug}" if showcase_url else None,
            "latest_ref": latest_ref if builtin_slug and latest_ref != found.ref else None,
            "latest_link": builtin_slug,
            "design_systems_count": len(svc.design_systems.list()),
            "content_systems_count": len(_content_system_cards(user)),
        },
    )


def _summary_ai_available() -> bool:
    """Whether the instance has a server-side model a summary suggestion
    could come from — local work, no network (``summaries.model_info``)."""
    from src.artifacts.summaries import model_info

    return bool(model_info()["configured"])


#: One place for the "Menu shortcuts" fieldset's labels and grouping (For
#: readers panel). `READER_MENU_ITEMS` (`src/artifacts/reader_menu.py`) is
#: the vocabulary the API/CLI/reader menu share; this maps each of its keys
#: onto how the settings UI groups and names it. `test_reader_menu_item_meta_
#: covers_every_item` in `tests/test_artifacts_reader_menu_settings_ui.py`
#: fails the moment a key here and in `READER_MENU_ITEMS` disagree.
_READER_MENU_GROUP_LABELS: dict[str, str] = {
    "primary": "Primary",
    "read": "Read",
    "ai": "AI",
    "footer": "Footer",
}

#: (group, plain label) per item key. The label for `chat` is brand-aware
#: (`_reader_menu_item_label` substitutes the instance's short brand name)
#: since the reader-menu row itself reads "Ask Agnes" / "Agnes chat" only on
#: an unbranded instance.
_READER_MENU_ITEM_META: dict[str, tuple[str, str]] = {
    "copy_link": ("primary", "Copy link"),
    "comment": ("primary", "Comment"),
    "present": ("read", "Present as slides"),
    "versions": ("read", "Version history"),
    "markdown": ("read", "Download Markdown"),
    "chat": ("ai", "Ask {brand} / {brand} chat"),
    "copy_for_ai": ("ai", "Copy for an AI assistant"),
    "about": ("footer", "About artifacts"),
}


def _reader_menu_item_label(key: str, brand: str) -> str:
    _, label = _READER_MENU_ITEM_META[key]
    return label.format(brand=brand)


def _reader_menu_item_hint(key: str, *, pub: dict, brand: str) -> str | None:
    """Availability hints link a shortcut to its own feature switch instead
    of duplicating it — unchecking a shortcut here never flips the switch."""
    if key == "present":
        if (pub.get("presentation") or "available") == "off":
            return "Unavailable: presentation is off"
        return None
    if key == "comment":
        return "Shown to readers who may comment"
    if key == "chat":
        return f"Ask {brand} when it is on for this document, otherwise Open in {brand} chat"
    return None


def _reader_menu_items_context(pub: dict, brand: str) -> list[dict]:
    """One row per `READER_MENU_ITEMS` key for the Menu shortcuts fieldset:
    checked = not in the artifact's `reader_menu_hidden` deny-list. Missing
    or ``None`` (a backend that has not landed the column yet, or an
    artifact predating it) means nothing is hidden."""
    from src.artifacts.reader_menu import READER_MENU_ITEMS

    hidden = set(pub.get("reader_menu_hidden") or [])
    items = []
    for key in READER_MENU_ITEMS:
        group, _ = _READER_MENU_ITEM_META[key]
        items.append(
            {
                "key": key,
                "id": f"pd-menu-item-{key}",
                "group": group,
                "group_label": _READER_MENU_GROUP_LABELS[group],
                "label": _reader_menu_item_label(key, brand),
                "hint": _reader_menu_item_hint(key, pub=pub, brand=brand),
                "checked": key not in hidden,
            }
        )
    return items


def _artifact_list_return(value: str | None) -> str:
    if (
        value
        and (value == "/artifacts-filters" or value.startswith("/artifacts-filters?"))
        and "\\" not in value
        and "//" not in value
    ):
        return value
    return "/artifacts"


@router.get("/artifacts/{artifact_id}", response_class=HTMLResponse)
async def artifact_detail_page(artifact_id: str, request: Request, user: dict = Depends(get_current_user)):
    """`/artifacts/{id}` — link block, versions, people & access,
    comments, trash/restore/purge, rendered by `level` (spec §7, §19)."""
    from app.artifacts.access import at_least, human_id
    from app.auth.access import is_user_admin
    from app.instance_config import artifacts_config

    cfg = artifacts_config()
    if not cfg.get("enabled"):
        return RedirectResponse(url="/", status_code=302)

    from app.api.artifacts import _require_read, _service

    # A PLAIN call, not `Depends(...)` — see the module note above. 404s
    # (never 403s) when the caller cannot see the artifact at all, the
    # same existence non-leak `require_artifact_level` always enforces.
    user, pub, level = _require_read(request, user)
    svc = _service()

    versions = svc.repo.list_versions(pub["id"])
    versions.sort(key=lambda v: v["number"], reverse=True)
    # Wave 3: the head version's summary + keywords sit under the header. The
    # head is always a live version, so it is in `versions` whenever it exists.
    head_row = next((v for v in versions if v["number"] == pub.get("head_version")), None) or {}

    # Open threads the caller may see (all of them, or only their own while
    # comments are not visible to everyone) — the header's "N open comments".
    comments = svc.list_comments(actor={"id": human_id(user), "level": level}, artifact_id=pub["id"])

    from app.services.library_sharing import visibility_for
    from src.repositories import users_repo

    owner = users_repo().get_by_id(pub["owner_user_id"])

    # Wave-2 Data panel context: settings + the backing-account picker. Both
    # are manage-only — a plain reader gets neither, so the panel below is gated purely by their
    # ABSENCE from the template, the same convention every other
    # manage-only section on this page already follows.
    data_settings = None
    backing_accounts: list = []
    remote_tables_available = False
    if at_least(level, "manage"):
        try:
            data_settings = svc.data_settings(pub["id"])
        except Exception:
            data_settings = None
        backing_accounts = _artifact_backing_accounts()
        remote_tables_available = _any_remote_table_registered()
    page_admin = is_user_admin(human_id(user))
    # "Each reader sees their own" is limited to approved authors (the
    # service refuses the switch with 403 otherwise); the card says up front
    # whether THIS manager qualifies and which group grants it, instead of
    # letting them find out from the error. Manage-only, like the panel.
    viewer_authors: dict | None = None
    if at_least(level, "manage"):
        from src.artifacts.viewer_authors import AUTHORS_GROUP, authors_group_id, is_approved_author

        viewer_authors = {
            "approved": is_approved_author(human_id(user)),
            "group": AUTHORS_GROUP,
            "group_id": authors_group_id() if page_admin else None,
        }
    other_service_accounts = (
        _artifact_unoffered_service_accounts(len(backing_accounts)) if page_admin and at_least(level, "manage") else 0
    )
    # Lifecycle's "Send to agent" field: the row stores the agent's internal
    # id, but a person types (and should read back) its slug — the API
    # accepts either. One lookup, manage-only; an unresolvable id is shown
    # as is rather than blanked, so a save does not silently clear it.
    remind_agent_ref = pub.get("expiry_reminder_agent_id") or ""
    if remind_agent_ref and at_least(level, "manage"):
        try:
            from src.repositories import agents_repo

            agent = agents_repo().get_by_id(remind_agent_ref)
            remind_agent_ref = (agent or {}).get("slug") or remind_agent_ref
        except Exception:  # noqa: BLE001 — display only; the id still works
            pass

    # "Ask Agnes" (spec §5.2 / §5.7). The Chat block renders only while the
    # instance switch is on (absent from the markup, never CSS-hidden) and
    # offers the VIEWER's own agents — a pin must be one the setting user
    # owns — plus the current pin by name when it is another editor's, so a
    # save that leaves it alone never re-sends it. The header's Ask button
    # follows the reader menu's own guard: switch on, the artifact opted in,
    # and the viewer able to start a chat (`user_may_start_chat`, the same
    # predicate `_menu_tail` uses; it also refuses restricted principals).
    # Both are read per call — the switch is editable at runtime.
    from app.api.artifacts import _drop_manager_only
    from app.api.chat import user_may_start_chat
    from app.artifacts import pages as artifact_pages
    from app.instance_config import artifact_chat_enabled

    decorated = svc._decorated(pub)
    if not at_least(level, "manage"):
        # Same rule as the REST layer: the pin (id + resolved name) and the
        # reminder recipient are manager-only and never reach a reader's
        # template context, whatever the markup happens to print.
        _drop_manager_only(decorated)
    chat_switch = artifact_chat_enabled()
    chat_agent_options: list[dict] = []
    if chat_switch and at_least(level, "manage"):
        chat_agent_options.append({"value": "", "label": "None"})
        pinned = decorated.get("chat_agent_id") or ""
        try:
            from src.repositories import agents_repo

            own = agents_repo().list_for_user(human_id(user))
        except Exception:  # noqa: BLE001 — the picker degrades to "None" + the current pin
            own = []
        for agent in own:
            label = str(agent.get("name") or agent.get("slug") or agent["id"])
            if agent.get("slug"):
                label = f"{label} ({agent['slug']})"
            chat_agent_options.append({"value": agent["id"], "label": label})
        if pinned and all(o["value"] != pinned for o in chat_agent_options):
            name = decorated.get("chat_agent_name") or pinned
            chat_agent_options.append({"value": pinned, "label": f"{name} — pinned by another editor"})
    ask_url = None
    if chat_switch and pub.get("chat_enabled") and user_may_start_chat(request.app, user):
        # The same URL the reader menu's "Ask Agnes" opens, by share id.
        ask_url = artifact_pages.ask_page_path(str(pub["share_id"]))
    # "Incorporate into a new version" on an open comment (#2983): the door
    # into the full "Discuss in Agnes" conversation, `/chat?artifact=<share
    # id>` — the comments panel appends `&comment=<thread id>` per row and
    # the chat page builds the request from that id alone. Offered only to
    # an Editor (publishing a version is theirs), only when they could start
    # that chat (the reader menu's own guard), and only while the artifact
    # can still take a version — a final or trashed one cannot. Stamped as
    # ONE attribute; the per-row button is the panel's, never the template's.
    fold_url = None
    if (
        at_least(level, "manage")
        and pub.get("status") not in ("final", "trashed")
        and pub.get("share_id")
        and user_may_start_chat(request.app, user)
    ):
        fold_url = f"/chat?artifact={quote(str(pub['share_id']), safe='')}"

    owner_label = (owner or {}).get("name") or (owner or {}).get("email") or pub["owner_user_id"]
    shared_with = _artifact_shared_with(svc.repo, pub["id"])
    # A group outside the caller's own shareable set (an admin's or a
    # previous owner's share) is "foreign": the owner may only remove it,
    # never edit its role (PR #2969 decision 2). Computed here, server-side,
    # so the template can stamp `data-foreign` on the row at render time —
    # the JS Remove handler no longer depends on the async
    # `/api/sharing/groups` fetch to know a row is foreign, which used to
    # race the fetch and silently no-op a Remove click that landed first
    # (issue 2969 review). That fetch still runs, but only to populate the
    # "add a group" picker.
    try:
        from app.services.library_sharing import shareable_group_ids

        _shareable_group_ids = shareable_group_ids(human_id(user), is_admin=page_admin)
    except Exception:
        _shareable_group_ids = None
    for row in shared_with:
        row["foreign"] = (
            _shareable_group_ids is not None and not row.get("is_everyone") and row["id"] not in _shareable_group_ids
        )
    # Direct, per-person grants (migration 0167) — the People & access
    # panel's people list, owner-only like the group edit controls; a
    # failure here should not break the rest of the page.
    try:
        shared_users = svc.repo.user_grants_for(pub["id"])
    except Exception:
        shared_users = []
    # People & access shows how many people each group holds — one count per
    # shared group, on this page only (list pages batch `shared_with` and
    # never pay for it). An unreadable count is simply not shown.
    from src.repositories import user_group_members_repo

    for row in shared_with:
        if row.get("is_everyone"):
            continue
        try:
            row["members"] = user_group_members_repo().count_members(row["id"])
        except Exception:
            row["members"] = None
    # The artifact's direct (per-user) grants, resolved for the "Who sees
    # what" card next to `shared_with`'s groups (spec §1) — degrades to none
    # on a backend without the table (DuckDB app-state) rather than 500ing a
    # page that is otherwise still readable.
    try:
        people = [
            {"user_id": g["user_id"], "name": g.get("name") or g.get("email") or g["user_id"], "level": g["level"]}
            for g in svc.repo.user_grants_for(pub["id"])
        ]
    except Exception:  # noqa: BLE001 — advisory card content, never the page itself
        people = []
    # The "Who sees what" card: who can open it, whose access fetches its
    # numbers, and whether the two agree — computed here, in plain language,
    # from the same audience rule the data routes enforce.
    from app.artifacts.reach_summary import reach_summary_for

    reach = reach_summary_for(
        pub,
        svc=svc,
        viewer_id=human_id(user),
        level=level,
        owner_label=owner_label,
        shared_with=shared_with,
        data_settings=data_settings,
        people=people,
    )

    # For readers: whether the head version is a deck its author built
    # (explicit slide marks) or a document presentation mode will cut into
    # slides itself. 0 = checked, not a deck; None = unknown (not a manager,
    # no head, unreadable blob), which leaves the line out.
    author_slides: int | None = None
    if at_least(level, "manage") and pub.get("head_version"):
        try:
            import asyncio

            from src.artifacts.slides import author_slide_count

            # Object-store read + parse, off the event loop.
            author_slides = await asyncio.to_thread(lambda: author_slide_count(svc.read_html_text(pub["id"])) or 0)
        except Exception:  # noqa: BLE001 — advisory line, never the page itself
            author_slides = None

    decisions_listing = svc.decisions.list_decisions(
        actor={"id": human_id(user), "level": level}, artifact_id=pub["id"]
    )
    decisions_can_write = bool(decisions_listing["may_manage"]) and pub.get("status") != "trashed"
    decisions_card = {
        "data": decisions_listing["data"],
        "can_write": decisions_can_write,
        "suggest_available": decisions_can_write and _summary_ai_available(),
        "live_versions": sorted((v["number"] for v in versions if v.get("state") == "live"), reverse=True),
    }

    return templates.TemplateResponse(
        request,
        "artifact_detail.html",
        {
            **_chrome_ctx(request, user),
            "list_href": _artifact_list_return(request.query_params.get("return")),
            "pub": decorated,
            "decisions_card": decisions_card,
            "artifact_chat_switch": chat_switch,
            "chat_agent_options": chat_agent_options,
            "chat_questions_limits": _chat_questions_limits(),
            "ask_url": ask_url,
            "fold_url": fold_url,
            "author_slides": author_slides,
            "level": level,
            "versions": versions,
            "head_summary": head_row.get("summary"),
            "head_keywords": list(head_row.get("keywords") or []),
            "head_summary_source": head_row.get("summary_source"),
            # Editing a summary is for a manager or the head version's own
            # author — the same rule `ArtifactsService.set_version_summary`
            # enforces; the button is simply absent for anybody else.
            "can_edit_summary": bool(head_row)
            and (
                at_least(level, "manage")
                or (bool(head_row.get("author_user_id")) and head_row.get("author_user_id") == human_id(user))
            ),
            # "Generate with AI" in the summary editor: enabled whenever a
            # server-side model is configured, independent of the automatic
            # `artifacts.summaries.llm_enabled` switch.
            "summary_ai_available": _summary_ai_available(),
            "threads_open": int(comments["counts"].get("open") or 0),
            "may_comment": bool(comments.get("may_comment")),
            # `own` when the caller sees only the threads they started (not
            # an Editor, and comments are not visible to everyone).
            "comments_scope": comments.get("scope") or "all",
            "is_page_admin": page_admin,
            "is_owner": pub.get("owner_user_id") == human_id(user),
            "other_service_accounts": other_service_accounts,
            "remind_agent_ref": remind_agent_ref,
            "owner_label": owner_label,
            # Who can see it, and with what level — the rail's Sharing block.
            # Read for everybody, not just the owner: a Commenter arriving
            # from a link is exactly who wonders "who else has this?".
            # Instance-visible + open to everyone signed in reaches the whole
            # instance whatever the group grants say — never show "Private".
            "share_visibility": (
                "workspace"
                if pub.get("visibility") == "instance" and pub.get("instance_audience") == "everyone"
                else visibility_for("artifact", pub["id"])
            ),
            "shared_with": shared_with,
            "shared_users": shared_users,
            "reach": reach,
            "data_settings": data_settings,
            "viewer_authors": viewer_authors,
            "backing_accounts": backing_accounts,
            # The warehouse-tables switch only means something when the
            # instance HAS a live-queried (`query_mode='remote'`) table;
            # otherwise it is a control with no effect, so it is not drawn.
            "remote_tables_available": remote_tables_available,
            # The cadence select's fixed choices; a stored value outside them
            # is still offered (and selected) rather than silently replaced.
            "cadence_choices": _ARTIFACT_CADENCE_CHOICES,
            # For readers → Menu shortcuts: one row per `READER_MENU_ITEMS`
            # key, checked/hint/label/grouping precomputed here (single
            # source, see `_reader_menu_items_context`) rather than in the
            # template. `decorated` (not `pub`) so a Reader never receives a
            # manager-only field through this list either — none of the
            # current keys are manager-only, but the source is the same
            # redacted dict the rest of the page reads.
            "reader_menu_items": _reader_menu_items_context(decorated, get_instance_brand_short() or "Agnes"),
        },
    )


def _chat_questions_limits() -> dict[str, int]:
    """The suggested-questions caps the Ask Agnes panel states in its hint
    (issue #2983) — read from the service so the words and the 422 agree."""
    from src.artifacts.service import CHAT_QUESTION_MAX_CHARS, CHAT_QUESTIONS_MAX

    return {"max": CHAT_QUESTIONS_MAX, "max_chars": CHAT_QUESTION_MAX_CHARS}


ARTIFACT_VERSION_MAX = 2_147_483_647


def _bound_artifact_chat_supported() -> bool:
    from src.repositories import use_pg

    return use_pg()


def _artifact_askable(request: Request, user: dict, pub: dict) -> bool:
    from app.api.chat import user_may_start_chat
    from app.instance_config import artifact_chat_enabled

    return bool(artifact_chat_enabled() and pub.get("chat_enabled") and user_may_start_chat(request.app, user))


def _bound_artifact_chat_url(ref: str, version: int | None) -> str:
    url = f"/chat?artifact={quote(str(ref), safe='')}&ask=1"
    return url if version is None else f"{url}&v={int(version)}"


def _upgrade_discuss_to_bound(request: Request, user: dict) -> str | None:
    params = request.query_params
    ref = params.get("artifact")
    if not ref or "ask" in params or "session" in params:
        return None
    try:
        from app.artifacts.access import agent_read_level, at_least, resolve_agent_artifact
        from app.instance_config import artifacts_config

        if not artifacts_config().get("enabled") or not _bound_artifact_chat_supported():
            return None
        pub = resolve_agent_artifact(ref)
        if pub is None or not at_least(agent_read_level(user, pub, ref), "read"):
            return None
        if not _artifact_askable(request, user, pub):
            return None
    except Exception:
        logger.warning("chat: could not decide whether /chat?artifact=%s is askable", ref, exc_info=True)
        return None
    return "/chat?" + urlencode([*params.multi_items(), ("ask", "1")])


@router.get("/artifacts/{artifact_id}/ask", response_class=HTMLResponse)
async def artifact_ask_page(
    artifact_id: str,
    request: Request,
    v: str | None = Query(None, description="A published version to ask about (default: the head)"),
    user: dict = Depends(get_current_user),
):
    """`/artifacts/{ref}/ask` — the "Ask Agnes" entry point (#2983).

    Ask Agnes is the artifact's conversation in the chat, with the document
    docked beside it: an askable artifact answers with a redirect to
    ``/chat?artifact=<ref>&ask=1`` (carrying ``&v=N``), which continues the
    reader's newest conversation about it or starts one. On the frozen
    DuckDB app-state backend, which cannot bind a conversation, it goes to
    the unbound Discuss conversation (``/chat?artifact=<ref>``) instead.

    ``ref`` is the artifact's internal id or its share id, resolved and
    gated exactly as "Discuss in Agnes" is (``resolve_agent_artifact`` +
    ``agent_read_level``): a grant, or — by the CURRENT share id only — a
    public link a signed-in person may open on the reader host. Unreadable,
    or a ``v`` that names no published version, is the ordinary 404 page,
    never a 403 and never a redirect (the existence non-leak every artifact
    surface keeps). Readable but not askable — the instance switch off, the
    artifact not opted in, or a caller who may not start a chat (a
    restricted principal, a user without the chat grant) — renders a plain
    refusal with the way back.
    """
    from app.instance_config import artifacts_config

    cfg = artifacts_config()
    if not cfg.get("enabled"):
        return RedirectResponse(url="/", status_code=302)

    from app.api.artifacts import _service
    from app.api.chat import user_may_start_chat
    from app.artifacts.access import agent_read_level, at_least, effective_level, resolve_agent_artifact

    pub = resolve_agent_artifact(artifact_id)
    level = agent_read_level(user, pub, artifact_id) if pub else None
    if pub is None or level is None or not at_least(level, "read"):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    svc = _service()

    head = pub.get("head_version")
    # `?v=N` must name a PUBLISHED version the reader can read; anything
    # else — an unpublished number, a deleted one, garbage — is the same 404
    # an unknown artifact gets. No `v` is the head.
    number: int | None = None
    if v is not None:
        try:
            number = int(v)
        except ValueError:
            number = None
        live = {int(row["number"]) for row in svc.repo.list_versions(pub["id"])}
        if number is None or not 1 <= number <= ARTIFACT_VERSION_MAX or number not in live:
            raise HTTPException(status_code=404, detail={"error": "version_not_found"})

    if head is not None and _artifact_askable(request, user, pub):
        if _bound_artifact_chat_supported():
            return RedirectResponse(url=_bound_artifact_chat_url(artifact_id, number), status_code=302)
        return RedirectResponse(url=f"/chat?artifact={quote(str(artifact_id), safe='')}", status_code=302)

    decorated = svc._decorated(pub)
    # The way back. A reader admitted only through the public link (no
    # level of their own — `effective_level` is None) gets 404 from
    # `/artifacts/{id}`, so their back links point at the reader host.
    back_url = (
        f"/artifacts/{pub['id']}" if effective_level(user, pub) is not None else (decorated.get("url") or "/artifacts")
    )
    may_chat = user_may_start_chat(request.app, user)
    return templates.TemplateResponse(
        request,
        "artifact_ask.html",
        {
            **_chrome_ctx(request, user),
            "title": str(pub.get("title") or ""),
            "back_url": back_url,
            "discuss_url": (
                f"/chat?artifact={quote(str(pub['share_id']), safe='')}" if may_chat and pub.get("share_id") else None
            ),
        },
    )


@router.get("/{full_path:path}", response_class=HTMLResponse, include_in_schema=False)
async def _catch_all_404(request: Request, full_path: str):
    """Catch-all 404 for unmatched routes.

    Provides a matched route so fastapi-debug-toolbar can inject its panels —
    the toolbar bails out of injection when ``matched_route(request)`` is None
    (the case on truly unrouted paths). The actual rendering is delegated to
    ``app.main._html_auth_redirect_handler`` via the raised ``HTTPException``,
    which routes API paths to JSON and HTML paths to the ``error.html``
    template.
    """
    raise HTTPException(status_code=404, detail="Page not found")
