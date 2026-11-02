"""Web UI routes — Jinja2 templates served by FastAPI.

Replicates all Flask webapp routes with DuckDB-backed data.
"""

import logging
import os
import re
from datetime import UTC, datetime
from typing import Any, Final
from urllib.parse import quote

import jinja2
from fastapi import Request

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
from app.web import vocabulary
from app.web.chrome_state import (
    admin_nav_attention,
    admin_nav_attention_hints,
    admin_nav_holder_entries,
    admin_nav_rights,
    admin_nav_user,
    admin_setup_rail,
    compute_can_chat,
    journey_rail,
    rail_capabilities,
)
from app.web.csrf import WEB_CSRF_COOKIE
from app.web.dev_preview import dev_preview_enabled, dev_preview_tokens, resolve_dev_preview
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
from app.web.shell_templates import _SilentUndefined, templates
from app.web.static_assets import static_url
from app.web.tls_trust import read_agnes_ca_pem
from src.corporate_memory.delivery import delivery_enabled
from src.semantic.keboola_sources import KEBOOLA_SEMANTIC_LAYER_SOURCES


def _resolved_home_route() -> str:
    """Lazy wrapper so tests/monkeypatch on env vars are honoured per-request."""
    return get_home_route()


logger = logging.getLogger(__name__)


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


@jinja2.pass_context
def _admin_nav_visible_sections(ctx) -> list[dict]:
    rights = admin_nav_rights(admin_nav_user(ctx))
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
    _preview = resolve_dev_preview(request)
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
        "dev_preview_on": list(dev_preview_tokens(_preview)),
        # The switch is chrome, so whether to render it is chrome's business.
        # LOCAL-DEV-ONLY here; the admin half of the rule is enforced in
        # `_dev_preview.html`, against the `session.user.is_admin` this dict
        # already carries — `_chrome_ctx` deliberately does not compute
        # `is_admin` (see the docstring above: an uncached lookup on every
        # page nobody asked for), and the partial gets the answer for free.
        "dev_preview_available": dev_preview_enabled(),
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
