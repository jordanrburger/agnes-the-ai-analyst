"""Web UI routes — Jinja2 templates served by FastAPI.

Replicates all Flask webapp routes with DuckDB-backed data.
"""

import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote, urlencode

import duckdb
import jinja2
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.api.me_debug import require_debug_auth_enabled
from app.auth.access import is_user_admin, require_admin
from app.auth.dependencies import _get_db, get_current_user, get_optional_user
from app.auth.read_scope import get_read_scope
from app.auth.super_admin import guard_protected_account, require_transcript_access
from app.instance_config import (
    get_agent_profiles_enabled,
    get_agents_inbox_next_enabled,
    get_agnes_features_enabled,
    get_artifacts_apps_merged_enabled,
    get_contribute_skill_enabled,
    get_custom_scripts,
    get_hidden_login_features,
    get_home_automode_visibility,
    get_home_dashboard_enabled,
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
    get_look_next_accent,
    get_mcp_connector_ui_enabled,
    get_metric_governance_enabled,
    get_named_browse_destinations_enabled,
    get_nav_style,
    get_news_enabled,
    get_plugins_destination_enabled,
    get_privacy_policy_url,
    get_rail_library_bands_enabled,
    get_store_moderation_enabled,
    get_studio_enabled,
    get_theme_css_overrides,
    get_workspace_dir_name,
    get_workspace_launcher_word,
)
from app.library_page import (  # noqa: F401
    _ENTITY_FACET_LABELS,
    _LIBRARY_FACET_SEARCH_MAX,
    _LIBRARY_MATCH_LIMIT,
    _has_connected_tools,
    _library_child_row_context,
    facet_values,
    load_library_page,
)
from app.library_page import data_apps_nav_enabled as _data_apps_nav_enabled
from app.library_page import facts_repo_if_available as _facts_repo_if_available
from app.services.package_overview import (
    resolve_simulate_preview_ctx,
)
from app.web import vocabulary
from app.web.chrome_state import (
    admin_nav_attention,
    admin_nav_attention_hints,
    admin_nav_holder_entries,
    admin_setup_rail,
    compute_can_chat,
    journey_rail,
    rail_capabilities,
)
from app.web.csrf import WEB_CSRF_COOKIE, get_or_mint_web_csrf, refresh_web_csrf_cookie, web_csrf_ok
from app.web.library_index import humanbytes
from app.web.look import look_mode, look_next
from app.web.nav_availability import (
    company_decisions_available,
    issue_reporting_available,
    notifications_nav_enabled,
    onboarding_enabled,
    personal_agent_conversation_agent_id,
    workflows_available,
)
from app.web.route_helpers import detail_back, show_unverified_trust, svg_scope
from app.web.static_assets import static_url
from app.web.tls_trust import read_agnes_ca_pem
from src.corporate_memory.delivery import delivery_enabled
from src.repositories import (
    store_entities_repo,
    store_lint_repo,
    store_submissions_repo,
    sync_state_repo,
    table_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.request_memo import memoized
from src.semantic.keboola_sources import KEBOOLA_SEMANTIC_LAYER_SOURCES
from src.sharepoint_access.scope import ReadScope


def _resolved_home_route() -> str:
    """Lazy wrapper so tests/monkeypatch on env vars are honoured per-request."""
    return get_home_route()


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


templates.env.filters["humanbytes"] = humanbytes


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


templates.env.filters["svg_scope"] = svg_scope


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


def _issue_screenshot_blocked_paths() -> list[str]:
    from app.auth.super_admin import super_admin_mode
    from src.issue_privacy import RESTRICTED_PAGES

    return [prefix for prefix, _right in RESTRICTED_PAGES] if super_admin_mode() else []


templates.env.globals["issue_screenshot_blocked_paths"] = _issue_screenshot_blocked_paths

_HTML_ATTR = re.compile(r"""([^\s="'>/]+)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+))?""")
_MACRO_OWNED_ATTRS = frozenset({"type", "class"})


def _ds_button_reject_owned_attrs(attrs: str) -> None:
    for match in _HTML_ATTR.finditer(str(attrs)):
        name = match.group(1).lower()
        if name in _MACRO_OWNED_ATTRS:
            param = "klass" if name == "class" else name
            raise ValueError(
                f"ds.button got {name}= inside attrs={attrs!r}; the macro writes {name} itself, "
                f"so the browser ignores this one. Pass {param}=... as the macro argument."
            )


templates.env.globals["ds_button_reject_owned_attrs"] = _ds_button_reject_owned_attrs

# Stateless asset helper — register as a global so EVERY template resolves CSS/JS
# URLs even on routes that build a minimal context (e.g. the studio pages).
# Without this, base_ds.html emits <link href=""> and the page renders unstyled.
templates.env.globals["static_url"] = static_url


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
    from app.notifications import agent_attention_count

    return agent_attention_count(user["id"])


def _notifications_bell(user: dict | None, agents: int | None = None) -> dict:
    from app.notifications import admin_signal_count, bell_counts, bell_label, with_agents

    if not user or not notifications_nav_enabled(user):
        return {"label": bell_label({})}
    counts = bell_counts(user["id"])
    if agents is not None:
        counts = with_agents(counts, agents, admin_signal_count(user, wait=False))
    return {**counts, "label": bell_label(counts)}


def _cant_answer_reports_available() -> bool:
    from app.web.spa import _cant_answer_reports_available as available

    try:
        return available()
    except Exception:
        return False


templates.env.globals["admin_setup_rail"] = admin_setup_rail
templates.env.globals["journey_rail"] = journey_rail
templates.env.globals["data_apps_enabled"] = _data_apps_nav_enabled
templates.env.globals["home_dashboard_enabled"] = get_home_dashboard_enabled
templates.env.globals["look_mode"] = look_mode
templates.env.globals["plugins_destination_enabled"] = get_plugins_destination_enabled
templates.env.globals["artifacts_apps_merged_enabled"] = get_artifacts_apps_merged_enabled
templates.env.globals["agents_inbox_next_enabled"] = get_agents_inbox_next_enabled


@jinja2.pass_context
def _look_next_global(ctx) -> bool:
    return look_next(ctx.get("request"))


templates.env.globals["look_next"] = _look_next_global


templates.env.globals["onboarding_enabled"] = onboarding_enabled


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
        csrf_token = request.cookies.get(WEB_CSRF_COOKIE, "")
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
    ADMIN_NAV_RIGHT_FLAGS,
    ADMIN_NAV_SECTIONS,
    resolve_active_href,
    resolve_active_section_key,
    resolve_home_active,
    resolve_section_tabs,
    visible_sections,
)

vocabulary.install(templates.env)
templates.env.globals["admin_nav_sections"] = ADMIN_NAV_SECTIONS
templates.env.globals["admin_nav_docs"] = ADMIN_NAV_DOCS
templates.env.globals["admin_nav_home"] = ADMIN_NAV_HOME
templates.env.globals["admin_nav_active_href"] = resolve_active_href
templates.env.globals["admin_nav_active_section_key"] = resolve_active_section_key
templates.env.globals["admin_nav_home_active"] = resolve_home_active


def _admin_nav_user(ctx) -> dict | None:
    session = ctx.get("session")
    user = dict.get(session, "user") if isinstance(session, dict) else None
    return user if isinstance(user, dict) else None


def _admin_nav_rights(user: dict | None) -> dict[str, bool]:
    from app.auth.super_admin import can_read_audit_log, can_read_transcripts, super_admin_mode

    if not super_admin_mode():
        return dict.fromkeys(ADMIN_NAV_RIGHT_FLAGS, True)
    user_id = str((user or {}).get("id") or "")
    if not user_id:
        return dict.fromkeys(ADMIN_NAV_RIGHT_FLAGS, False)
    try:
        return memoized(
            ("admin_nav_rights", user_id),
            lambda: {
                "can_read_transcripts": can_read_transcripts(user_id),
                "can_read_audit_log": can_read_audit_log(user_id),
            },
        )
    except Exception:
        logger.warning("admin nav rights could not be resolved", exc_info=True)
        return dict.fromkeys(ADMIN_NAV_RIGHT_FLAGS, False)


@jinja2.pass_context
def _admin_nav_visible_sections(ctx) -> list[dict]:
    rights = _admin_nav_rights(_admin_nav_user(ctx))
    return visible_sections(lambda flag: rights[flag] if flag in rights else bool(ctx.get(flag)))


templates.env.globals["admin_nav_visible_sections"] = _admin_nav_visible_sections
templates.env.globals["admin_nav_holder_entries"] = admin_nav_holder_entries
templates.env.globals["admin_nav_attention"] = admin_nav_attention
templates.env.globals["admin_nav_attention_hints"] = admin_nav_attention_hints


def _admin_nav_labelled() -> bool:
    try:
        from app.services.improvement_waiting import one_count_on

        return one_count_on()
    except Exception:
        logger.warning("rail: admin attention labels unavailable", exc_info=True)
        return False


templates.env.globals["admin_nav_labelled"] = _admin_nav_labelled


@jinja2.pass_context
def _agent_avatar_looks_json(ctx) -> str:
    try:
        from app.agent_looks import avatars_enabled, looks_payload_for_user

        session = ctx.get("session")
        user = session.get("user") if session else None
        if not user or not avatars_enabled():
            return ""
        from app.auth.view_as import active_ticket

        raw = _json.dumps(looks_payload_for_user(user, write=active_ticket() is None), separators=(",", ":"))
        return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    except Exception:
        logger.warning("rail: agent avatar looks unavailable", exc_info=True)
        return ""


templates.env.globals["agent_avatar_looks_json"] = _agent_avatar_looks_json
# Tier two — the per-section tab strip (`_admin_tabs.html`). A global for the
# same reason the rest are: the partial is included from a page's own content
# block, so it must resolve regardless of which context builder that page uses.
templates.env.globals["admin_nav_tabs"] = resolve_section_tabs

# Nav state is derived from the request path, and a page flipped to React keeps
# its Jinja twin at `/_legacy<path>`: without this the mirror rendered with the
# navigation blanked out, so the parity comparison was between two different
# chromes. Strips the prefix for the nav only — the URL the browser shows is
# untouched.
from app.web.legacy_mirror import canonical_chrome_path

templates.env.globals["chrome_path"] = canonical_chrome_path


def _embedded_view(request: Any) -> dict[str, Any] | None:
    from app.middleware.frame_embedding import embedded_page, pane_patterns

    scope = getattr(request, "scope", None)
    page = embedded_page(scope) if isinstance(scope, dict) else None
    if page is None:
        return None
    return {"section": page.section, "pane": pane_patterns(page)}


templates.env.globals["embedded_view"] = _embedded_view


templates.env.globals["show_unverified_trust_enabled"] = show_unverified_trust


templates.env.globals["detail_back"] = detail_back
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


# Sentinel distinguishing "caller omitted conn" from "caller passed conn=None".
# On Postgres a supplied request conn is ALWAYS None (the system DuckDB is never
# opened), so None cannot tell an authenticated DB-backed caller (conn=Depends(
# _get_db) → None on PG) apart from an anonymous page that passed no conn at all.
# The sentinel captures that intent so the two stay distinguishable on Postgres.
_CONN_UNSET: Any = object()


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

        @staticmethod
        def look_next_accent():
            return get_look_next_accent()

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
        ca_pem = read_agnes_ca_pem()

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
        "static_url": static_url,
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
        "size_display": humanbytes(total_size_bytes, precision=1) if total_size_bytes else "0 MB",
        "total_rows": total_rows,
        "size_bytes": total_size_bytes,
        "last_updated": last_updated,
        "last_updated_display": last_updated_display,
        "remote_tables": 0,
        "local_tables": total_tables,
    }


@router.get("/how-it-works", response_class=HTMLResponse)
def how_it_works_page(
    tool: str | None = None,
    user: dict = Depends(get_current_user),
):
    """Retired: folded into ``/home`` (connect and CLI setup) and the
    documentation (the prose). Answers 302 to ``/home``; the browser keeps the
    ``#connect`` / ``#cli`` fragment, and a known ``?tool=<agent id>`` carries
    over so ``/home`` opens that tool's connector guide."""
    from urllib.parse import quote

    from app.web.agent_registry import get_agent

    target = f"/home?tool={quote(tool)}" if tool and get_agent(tool) else "/home"
    return RedirectResponse(target, status_code=302)


@router.get("/me/ai-connector", response_class=HTMLResponse)
async def me_ai_connector_page(
    user: dict = Depends(get_current_user),
):
    """AI Connector — consolidated into /home#connect.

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

    return RedirectResponse("/home#connect", status_code=302)


@router.get("/me/mcp", response_class=HTMLResponse)
@router.get("/me/cowork", response_class=HTMLResponse)
async def me_mcp_redirect(request: Request):
    """Legacy aliases → /me/ai-connector.

    302, not 301: a permanent redirect is cached by the browser forever, so
    it would be very hard to walk back if the routing is revisited.
    """
    from fastapi.responses import RedirectResponse

    return RedirectResponse("/me/ai-connector", status_code=302)


@router.get("/me/stats", response_class=HTMLResponse)
async def me_stats_redirect(request: Request):
    """Legacy redirect — ``/me/stats`` → ``/me/activity``."""
    return RedirectResponse(url="/me/activity", status_code=301)


@router.get("/notifications", response_class=HTMLResponse)
async def notifications_redirect(request: Request, user: dict = Depends(get_current_user)):
    """Redirect the Notifications page's old address to the Inbox, keeping its query."""
    query = request.url.query
    return RedirectResponse(url="/inbox?" + query if query else "/inbox", status_code=308)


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
    target = "/library?view=data" if get_plugins_destination_enabled() else "/library?scope=available"
    return RedirectResponse(url=target, status_code=302)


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


@router.get("/library/facets/{facet}")
def library_facet_search(
    facet: str,
    q: str = "",
    limit: int = 50,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    scope: ReadScope = Depends(get_read_scope),
):
    return facet_values(_facts_repo_if_available(), facet, q, limit, scope)


@router.get("/artefacts", include_in_schema=False)
async def artefacts_redirect():
    """``/artefacts`` was renamed to ``/library``.

    Kept as a temporary (307, not 308) redirect so existing links, bookmarks
    and the onboarding tour keep working without pinning the old path in
    browser caches.
    """
    return RedirectResponse(url="/library", status_code=307)


@router.get("/agents/templates", include_in_schema=False)
@router.get("/agents/templates/{template_id}", include_in_schema=False)
def agent_templates_address(request: Request, template_id: str = "") -> RedirectResponse:
    query = [
        ("view", "templates"),
        *((("tpl", template_id),) if template_id else ()),
        *((k, v) for k, v in request.query_params.multi_items() if k not in ("view", "tpl", "open")),
    ]
    return RedirectResponse(f"/agents?{urlencode(query)}", status_code=307)


@router.get("/agents/{agent_id}", include_in_schema=False)
async def agent_address(agent_id: str, request: Request) -> RedirectResponse:
    query = [("open", agent_id), *((k, v) for k, v in request.query_params.multi_items() if k != "open")]
    return RedirectResponse(f"/agents?{urlencode(query)}", status_code=307)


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
    params: list[tuple[str, str]] = (
        [("tab", request.query_params["tab"])] if request.query_params.get("tab") else [("legacy", "1")]
    )
    params += [(k, v) for k, v in request.query_params.multi_items() if k != "tab"]
    return RedirectResponse(url="/semantic-layer?" + urlencode(params), status_code=307)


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
# admin on Postgres. It detaches the model
# from its source's provenance and hands it to the manual editor rather than
# editing in place, which is why the list and object-detail pages below
# still carry none of it.
# ---------------------------------------------------------------------------


@router.get("/corporate-memory", response_class=HTMLResponse)
async def corporate_memory(user: dict = Depends(get_current_user)):
    """Retired per-domain Memory browse: 302 to `/memory` when named browse
    destinations are on, else to the Library's Memory section."""
    if get_named_browse_destinations_enabled():
        return RedirectResponse(url="/memory", status_code=302)
    return RedirectResponse(url="/library?section=memory_domain", status_code=302)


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
    return {"href": f"/chat?session={quote(raw)}", "label": "Conversation"}


def _memory_review_main_nav(user: dict | None) -> dict[str, int] | None:
    if not user:
        return None
    try:
        from app.auth.access import is_admin_session
        from app.services.memory_queue_counts import cached_count
        from src.corporate_memory.curation import (
            curator_tools_on,
            explicit_curated_domain_ids,
            memory_review_reachable,
            metric_owner_scope,
        )
        from src.corporate_memory.curator_queue import open_memory_proposals, ready_count

        if not curator_tools_on() or is_admin_session(user):
            return None
        if memory_review_reachable(user):
            curated = frozenset(explicit_curated_domain_ids(user))
            count = cached_count(f"curator_ready:{user['id']}", lambda: ready_count(open_memory_proposals(), curated))
            return {"ready": count or 0}
        if metric_owner_scope(user):
            return {"ready": 0}
        return None
    except Exception:
        logger.warning("memory review main nav could not be resolved", exc_info=True)
        return None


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
        "can_agnes_features": get_agnes_features_enabled(),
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
        **rail_capabilities(user),
        "memory_review_nav": _memory_review_main_nav(user),
        "personal_agent_conversation_agent_id": personal_agent_conversation_agent_id(user),
        # "Report a problem" rail/user-menu entry + dialog — issue reports
        # are a Postgres-only table pair (A3 PG-first ratchet), so a
        # DuckDB-backed instance shows no button rather than one that 501s.
        "can_report_issue": issue_reporting_available(),
        "can_corporate_memory": delivery_enabled(),
        "can_cant_answer_reports": _cant_answer_reports_available(),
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
        "agent_attention_count": (_agents_waiting := _agent_attention_count(user)),
        "notifications_bell": _notifications_bell(user, _agents_waiting if get_agents_inbox_next_enabled() else None),
        # MCP connector surface visibility (#1024), same reason as
        # can_agent_profiles above — set independently here so it survives on
        # every _chrome_ctx page too.
        "can_mcp_connector_ui": get_mcp_connector_ui_enabled(),
        "can_metric_governance": get_metric_governance_enabled(),
        "can_company_decisions": company_decisions_available(),
        "can_workflows": workflows_available(),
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
        "can_chat": compute_can_chat(request, user),
    }


def _feature_off_page(request: Request, user: dict | None, guard: str) -> Response | None:
    from app.web.feature_off import feature_off, off_payload
    from app.web.spa import render_state_shell

    off = feature_off(guard, user, request.url.path) if look_next(request) else None
    if off is None:
        return None
    payload = off_payload(off, user, request.url.path)
    chrome = "admin" if request.url.path.startswith("/admin") else "app"
    return render_state_shell(request, user, str(payload["name"]), chrome=chrome, off_page=payload)


def _simulate_preview_ctx(request: Request) -> dict | None:
    """Who the admin came here to fix, when they arrived from the person lens.

    The Access page's person lens links out with `?from=simulate&user=<id>`,
    and a page that understands it can show "← Back to preview: Jane" and a
    "Re-check Jane →" return link — a closed loop, instead of dropping the
    person the moment you leave the audit.
    """
    if request.query_params.get("from") != "simulate":
        return None
    return resolve_simulate_preview_ctx(request.query_params.get("user") or "")


@router.get("/admin/corporate-memory")
async def corporate_memory_admin(request: Request):
    query = request.url.query
    return RedirectResponse(url="/admin/improvement/items" + (f"?{query}" if query else ""), status_code=308)


@router.get("/activity-center")
async def activity_center_redirect():
    """Legacy URL — redirect to /admin/activity."""
    return RedirectResponse(url="/admin/activity", status_code=308)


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
    if not web_csrf_ok(request, csrf_token):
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
    _transcripts: dict = Depends(require_transcript_access),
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
    if not web_csrf_ok(request, csrf_token):
        raise HTTPException(status_code=403, detail="csrf_check_failed")
    ticket = _begin_view_as(request, user, user_id, return_to)

    from app.auth.view_as import safe_internal_path

    response = RedirectResponse(url=safe_internal_path(next, "/"), status_code=303)
    _attach_view_as_cookie(response, request, ticket)
    return response


class ViewAsStartRequest(BaseModel):
    user_id: str
    next: str = ""
    return_to: str = ""


class ViewAsStartResponse(BaseModel):
    redirect: str


@router.post("/api/admin/view-as", response_model=ViewAsStartResponse)
async def view_as_enter_json(
    request: Request,
    payload: ViewAsStartRequest,
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
):
    """Begin a read-only view-as session for ``user_id`` from the React admin pages.

    The JSON twin of ``POST /admin/view-as``: the same gate, the same
    ``view_as.start`` audit row and the same ticket cookie, with the web CSRF
    token taken from the ``X-CSRF-Token`` header. Returns the page to open;
    the browser navigates there itself.
    """
    if not web_csrf_ok(request, request.headers.get("x-csrf-token", "")):
        raise HTTPException(status_code=403, detail="csrf_check_failed")
    ticket = _begin_view_as(request, user, payload.user_id, payload.return_to)

    from app.auth.view_as import safe_internal_path

    response = JSONResponse({"redirect": safe_internal_path(payload.next, "/")})
    _attach_view_as_cookie(response, request, ticket)
    return response


def _begin_view_as(request: Request, user: dict, user_id: str, return_to: str) -> str:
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
    guard_protected_account(str(target["id"]), user)
    if not bool(target.get("active", True)):
        raise HTTPException(status_code=400, detail="view_as_inactive_user")

    from app.auth.view_as import sign_ticket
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
    return ticket


def _attach_view_as_cookie(response: Response, request: Request, ticket: str) -> None:
    from app.auth.public_url import cookie_secure
    from app.auth.view_as import VIEW_AS_COOKIE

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
    refresh_web_csrf_cookie(response, request, get_or_mint_web_csrf(request))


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

    if not web_csrf_ok(request, csrf_token):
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


# Legacy /store/{id}, /store, and /my-ai-stack page surfaces all
# removed. The unified /marketplace?tab=flea + /marketplace?tab=my views
# replaced the listing pages, /marketplace/flea/{id} is the canonical
# detail surface, and /store/new (the upload wizard) survives as the
# only /store/* page route. Stale external bookmarks to the deleted
# pages 404 — accepted in dev-mode cleanup.


@router.get("/admin/linked-apps/new")
async def admin_linked_apps_builder(
    request: Request,
    user: dict = Depends(require_admin),
) -> RedirectResponse:
    """The old "new linked app" path. There is no separate create step any
    more — publishing apps is picking a connected server and reading its list
    — so this lands on the page that does it."""
    return RedirectResponse("/admin/linked-apps", status_code=302)


@router.get("/admin/usage")
async def admin_usage_redirect(_user: dict = Depends(require_admin)):
    """Legacy URL — 308 to /admin/telemetry. The page was renamed in the
    platform-telemetry epic to match what's actually shown (tool/skill
    invocations from session JSONLs). Old bookmarks land on the right
    place without breaking."""
    return RedirectResponse(url="/admin/telemetry", status_code=308)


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
    "run_session_processor:usage",
    "marketplace.sync_all",
    "run_blocked_purge",
    # Initial Workspace Template nightly auto-sync (#622 Slice 3 PR-B) —
    # written by _do_sync via the /sync-if-configured scheduler job.
    "initial_workspace.sync",
    "initial_workspace.sync_failed",
]


@router.get("/admin/scheduler-runs")
async def admin_scheduler_runs_redirect(_user: dict = Depends(require_admin)):
    """Scheduler runs is now a filter on the unified Activity page, not a
    standalone view — see the unification done in the platform-telemetry
    epic. Keep the URL as a 308 so existing bookmarks land on the right
    pre-filtered view.
    """
    return RedirectResponse(url="/admin/activity?source=scheduler", status_code=308)


@router.get("/admin/agent-prompt", response_class=HTMLResponse)
async def admin_agent_prompt_page(request: Request):
    """Superseded by /admin/prompts (#622). 308 keeps bookmarks alive."""
    return RedirectResponse(url="/admin/prompts", status_code=308)


@router.get("/admin/workspace-prompt", response_class=HTMLResponse)
async def admin_workspace_prompt_page(request: Request):
    """Superseded by /admin/prompts (#622). 308 keeps bookmarks alive."""
    return RedirectResponse(url="/admin/prompts", status_code=308)


def _redirect_keeping_query(request: Request, target: str) -> RedirectResponse:
    query = request.url.query
    return RedirectResponse(url=f"{target}?{query}" if query else target, status_code=302)


@router.get("/settings", response_class=HTMLResponse, include_in_schema=False)
async def settings_root_redirect(request: Request):
    return _redirect_keeping_query(request, "/settings/profile")


@router.get("/me/profile", response_class=HTMLResponse, include_in_schema=False)
async def me_profile_redirect(request: Request):
    return _redirect_keeping_query(request, "/settings/profile")


@router.get("/me/connections", response_class=HTMLResponse, include_in_schema=False)
async def me_connections_redirect(request: Request):
    return _redirect_keeping_query(request, "/settings/connections")


@router.get("/me/memories", response_class=HTMLResponse, include_in_schema=False)
async def me_memories_redirect(request: Request):
    return _redirect_keeping_query(request, "/settings/memory")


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
    if not web_csrf_ok(request, request.headers.get("x-csrf-token", "")):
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
def profile_session_download(
    filename: str,
    user: dict = Depends(get_current_user),
):
    """Download one of the caller's own sessions as JSONL.

    An uploaded session is served from `${DATA_DIR}/user_sessions/<current_user.id>/`.
    A session received over telemetry has no file; with the
    `telemetry_session_download` switch on it is rebuilt from its stored events,
    but only when the caller owns it. The filename is a single path
    component ending in `.jsonl`; only a name without a leading `.` or a `..`
    is looked up on disk. Anything else, including another person's
    session, answers 404, never 403, so the existence of other people's
    sessions does not leak.
    """
    import pathlib

    from app.switches import switch_value
    from src.session_telemetry.stored import owned_stored_session, stored_session_turns

    if "/" in filename or "\\" in filename or not filename.endswith(".jsonl"):
        raise HTTPException(status_code=404, detail="Not found")

    user_id = str(user["id"])
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if not filename.startswith(".") and ".." not in filename:
        data_dir = pathlib.Path(os.environ.get("DATA_DIR", "/data")).resolve()
        user_dir = (data_dir / "user_sessions" / user_id).resolve()
        target = (user_dir / filename).resolve()
        try:
            target.relative_to(user_dir)
        except ValueError:
            raise HTTPException(status_code=404, detail="Not found")
        if target.is_file():
            return FileResponse(path=str(target), filename=filename, media_type="application/x-ndjson", headers=headers)

    session = None
    if switch_value("telemetry_session_download"):
        session = owned_stored_session((f"telemetry/{filename}", f"{user_id}/{filename}"), user_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Not found")
    payload = "".join(_json.dumps(turn, ensure_ascii=False) + "\n" for turn in stored_session_turns(session))
    return Response(content=payload.encode("utf-8"), media_type="application/x-ndjson", headers=headers)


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
    from app.instance_config import artifacts_config, artifacts_origin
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

    if reader_level(user, artifact) is None:
        from src.artifacts import access_requests as _access_requests

        if _access_requests.request_eligible(artifact, user):
            return RedirectResponse(url=f"/artifacts-access?share={quote(share, safe='')}", status_code=302)
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})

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
    return RedirectResponse(url=f"{artifacts_origin(host)}/_handoff?c={quote(code, safe='')}", status_code=302)


# ---------------------------------------------------------------------------
# Artifacts: the web section (plan Task 11, spec §19)
# ---------------------------------------------------------------------------
#
# Registered here — AFTER every literal route above and BEFORE the
# `/{full_path:path}` catch-all just below — so Starlette's registration-
# order matching resolves them before the catch-all swallows the path (the
# same reasoning `artifacts_handoff` above already documents for itself).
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


@router.get("/artifacts-preview")
@router.get("/artifacts-filters")
async def artifacts_index_alias(request: Request):
    query = request.url.query
    return RedirectResponse(url=f"/artifacts?{query}" if query else "/artifacts", status_code=308)


def _systems_tab_url(view: str, request: Request) -> str:
    kept = [(k, v) for k, v in request.query_params.multi_items() if k != "view"]
    return "/artifacts?" + urlencode([("view", view), *kept])


@router.get("/artifacts/design-systems", response_class=HTMLResponse)
async def artifacts_design_systems_alias(request: Request):
    return RedirectResponse(url=_systems_tab_url("design-systems", request), status_code=308)


@router.get("/artifacts/content-systems", response_class=HTMLResponse)
async def artifacts_content_systems_alias(request: Request):
    return RedirectResponse(url=_systems_tab_url("content-systems", request), status_code=308)


def _bound_artifact_chat_url(ref: str, version: int | None) -> str:
    url = f"/chat?artifact={quote(str(ref), safe='')}&ask=1"
    return url if version is None else f"{url}&v={int(version)}"


@router.get("/{full_path:path}", response_class=HTMLResponse, include_in_schema=False)
async def _catch_all_404(request: Request, full_path: str):
    """Catch-all 404 for unmatched routes.

    Provides a matched route so fastapi-debug-toolbar can inject its panels —
    the toolbar bails out of injection when ``matched_route(request)`` is None
    (the case on truly unrouted paths). The actual rendering is delegated to
    ``app.main._html_auth_redirect_handler`` via the raised ``HTTPException``,
    which routes API paths to JSON and HTML paths to the SPA
    error page.
    """
    raise HTTPException(status_code=404, detail="Page not found")
