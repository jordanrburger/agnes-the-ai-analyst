import json as _json
import logging
from collections.abc import Mapping
from typing import Any

import duckdb
import jinja2
from fastapi import Request

from app.auth.access import is_user_admin
from app.web.admin_nav import ADMIN_NAV_RIGHT_FLAGS, attention_counts, attention_hints, holder_entries, visible_sections
from app.web.nav_availability import (
    agent_conversations_nav_enabled,
    agent_topics_nav_enabled,
    artifacts_nav_enabled,
    chat_channels_nav_enabled,
    chat_user_memory_nav_enabled,
    notifications_nav_enabled,
    personal_agent_nav_enabled,
)
from src.repositories import metric_repo, table_registry_repo
from src.request_memo import memoized
from src.semantic.metric_names import metric_reader_name

logger = logging.getLogger(__name__)


def admin_setup_rail() -> object:
    try:
        from app.services.admin_dashboard import setup_rail_without_waiting

        return setup_rail_without_waiting()
    except Exception:
        logger.warning("rail: admin setup chain unavailable", exc_info=True)
        return None


def journey_rail(user_id: object) -> object:
    try:
        from app.services.journey import resolve_journey_rail

        return resolve_journey_rail(str(user_id) if user_id else None)
    except Exception:
        logger.warning("rail: onboarding journey unavailable", exc_info=True)
        return None


@jinja2.pass_context
def admin_nav_holder_entries(ctx) -> list[dict]:
    from app.auth.super_admin import super_admin_mode

    user = admin_nav_user(ctx)
    if not user or user.get("is_admin") or not super_admin_mode():
        return []
    rights = admin_nav_rights(user)
    return holder_entries(lambda flag: rights.get(flag, False))


@jinja2.pass_context
def admin_nav_visible_sections(ctx) -> list[dict]:
    rights = admin_nav_rights(admin_nav_user(ctx))
    return visible_sections(lambda flag: rights[flag] if flag in rights else bool(ctx.get(flag)))


def with_waiting_decisions(ctx: Mapping[str, Any]) -> Mapping[str, Any]:
    if ctx.get("needs_you") is not None:
        return ctx
    try:
        from app.services.admin_dashboard import resolve_waiting_decisions

        return {**ctx, "needs_you": resolve_waiting_decisions()}
    except Exception:
        logger.warning("rail: waiting decisions unavailable", exc_info=True)
        return {**ctx, "needs_you": []}


@jinja2.pass_context
def admin_nav_attention(ctx) -> dict[str, int]:
    try:
        from app.services.admin_dashboard import nav_signals, resolve_waiting_decisions

        resolved = ctx.get("needs_you")
        if resolved is None:
            resolved = resolve_waiting_decisions()
        return attention_counts((item.path, item.count) for item in nav_signals(resolved))
    except Exception:
        logger.warning("rail: admin attention counts unavailable", exc_info=True)
        return {}


@jinja2.pass_context
def admin_nav_attention_hints(ctx) -> dict[str, str]:
    try:
        from app.services.admin_dashboard import nav_signals, resolve_waiting_decisions

        resolved = ctx.get("needs_you")
        if resolved is None:
            resolved = resolve_waiting_decisions()
        return attention_hints((item.path, item.phrase) for item in nav_signals(resolved))
    except Exception:
        logger.warning("rail: admin attention hints unavailable", exc_info=True)
        return {}


def compute_can_chat(request: Request, user: dict | None) -> bool:
    try:
        _cc = getattr(request.app.state, "chat_config", None)
        if user and _cc is not None and _cc.enabled:
            from app.auth.access import has_explicit_grant
            from app.resource_types import ResourceType

            return bool(has_explicit_grant(user["id"], ResourceType.CHAT.value, "chat"))
    except Exception:
        return False
    return False


def wallet_nav_enabled(user: dict | None) -> bool:
    try:
        from app.auth.access import wallet_page_visible

        return wallet_page_visible(user)
    except Exception:
        logger.warning("wallet nav visibility could not be resolved", exc_info=True)
        return False


def memory_review_nav_enabled(user: dict | None) -> bool:
    if not user:
        return False
    try:
        from app.auth.access import is_admin_session
        from src.corporate_memory.curation import memory_review_reachable

        from app.web.router import _curator_work_in_knowledge

        if is_admin_session(user) or _curator_work_in_knowledge(user):
            return False
        return memory_review_reachable(user)
    except Exception:
        logger.warning("memory review nav visibility could not be resolved", exc_info=True)
        return False


def agent_panel_nav_enabled() -> bool:
    from app.instance_config import get_agent_profiles_enabled
    from app.switches import switch_value

    try:
        return bool(switch_value("agent_panel")) and bool(get_agent_profiles_enabled())
    except Exception:
        logger.warning("agent panel visibility could not be resolved", exc_info=True)
        return False


def people_nav_enabled() -> bool:
    try:
        from src.people.switch import people_enabled

        return people_enabled()
    except Exception:
        logger.warning("people visibility could not be resolved", exc_info=True)
        return False


def computers_nav_enabled() -> bool:
    try:
        from src.computers.config import enabled

        return enabled()
    except Exception:
        logger.warning("computers visibility could not be resolved", exc_info=True)
        return False


def rail_capabilities(user: dict | None) -> dict[str, bool]:
    return {
        "can_people": people_nav_enabled(),
        "can_computers": computers_nav_enabled(),
        "can_agent_panel": agent_panel_nav_enabled(),
        "can_agent_conversations": bool(agent_conversations_nav_enabled(user)),
        "can_agent_topics": bool(agent_topics_nav_enabled(user)),
        "can_chat_channels": bool(chat_channels_nav_enabled(user)),
        "can_notifications": bool(notifications_nav_enabled(user)),
        "can_personal_agent": bool(personal_agent_nav_enabled(user)),
        "can_artifacts": bool(artifacts_nav_enabled()),
        "can_wallet": bool(wallet_nav_enabled(user)),
        "can_user_memory": bool(chat_user_memory_nav_enabled(user)),
        "can_review_memory": memory_review_nav_enabled(user),
    }


def chat_landing(request: Request, user: dict, conn: duckdb.DuckDBPyConnection | None) -> dict:
    from app.api.agents_admin import _lap
    from app.web.dev_preview import dev_preview_tokens, resolve_dev_preview

    _dev_preview = resolve_dev_preview(request)
    _forced = dev_preview_tokens(_dev_preview)

    admin_notice = None
    admin_setup = None
    if "member" not in _forced and is_user_admin(user["id"], conn):
        try:
            from app.services.admin_dashboard import resolve_journey

            _setup = resolve_journey().get("setup") or {}
            _steps = _setup.get("steps") or []
            _tables = next((s for s in _steps if s.get("key") == "tables"), None)
            _nothing_registered = bool(_tables) and not _tables.get("done") and not _tables.get("failed")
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
                    admin_notice = {"cta": "Connect a source", "href": "/admin/data-sources?add=1"}
            if _setup.get("total"):
                admin_setup = {
                    "done": _setup.get("done_count") or 0,
                    "total": _setup["total"],
                    "complete": bool(_setup.get("complete")),
                }
        except Exception:
            logger.exception("chat empty state: admin setup notice failed")

    _lap("admin_notice")
    _journey: dict = {}
    try:
        from src.repositories import user_journey_repo

        _journey = user_journey_repo().get(user["id"]) or {}
    except Exception:
        logger.exception("chat empty state: journey read failed")

    home_returning = bool(_journey.get("first_asked"))
    if "newcomer" in _forced:
        home_returning = False

    _seen_tools = bool(_journey.get("use_anywhere")) and "tools" not in _forced
    home_offer_tools = bool(home_returning and not _seen_tools and not admin_notice)

    _lap("journey")
    _caps = chat_capability_snapshot(conn, user)
    _lap("capabilities")
    _as_member = "member" in _forced or not _caps.get("is_admin")
    _reachable = _caps.get("tables_total")
    home_no_reach = bool(
        not admin_notice and _as_member and ((_reachable is not None and _reachable == 0) or "empty" in _forced)
    )
    home_offer_tools = home_offer_tools and not home_no_reach

    connect_options: list[dict] = []
    if admin_notice:
        _source_labels = {
            "keboola": "Connect a Keboola project",
            "bigquery": "Connect BigQuery",
            "databricks": "Connect Databricks",
            "snowflake": "Connect Snowflake",
        }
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
        if not any(o["href"] == "/admin/data-sources?add=1" for o in connect_options):
            connect_options.append(
                {"label": "See all the ways in", "href": "/admin/data-sources?add=1", "primary": False}
            )

    ctx: dict = {
        "admin_notice": admin_notice,
        "connect_options": connect_options,
        "admin_setup": admin_setup,
        "home_returning": home_returning,
        "home_offer_tools": home_offer_tools,
        "instance_org": chat_instance_org(),
        "dev_preview": _dev_preview,
    }
    ctx["chat_capabilities"] = _caps
    ctx["home_no_reach"] = home_no_reach
    _lap("build_context")
    _pkg_status = chat_package_status()
    _ready = chat_ready_packages(_pkg_status)
    _tools = chat_tool_floor()
    _pkgs = chat_accessible_packages(user=user, conn=conn)
    ctx["chat_agent_reach"] = chat_agent_reach(
        user, _ready, conn=conn, status=_pkg_status, tools=_tools, accessible=_pkgs
    )
    ctx["chat_agent_reach"][CHAT_DEFAULT_REACH_KEY] = chat_default_starters(
        conn, user, _ready, status=_pkg_status, tools=_tools, accessible=_pkgs
    )
    _lap("reach")
    if "member" in _forced:
        ctx["chat_capabilities"] = {**ctx["chat_capabilities"], "is_admin": False}
    if "empty" in _forced:
        ctx["chat_capabilities"] = {**ctx["chat_capabilities"], "tables_total": 0, "tables_by_source": {}}
        _blank = dict(ctx["chat_agent_reach"].get(CHAT_DEFAULT_REACH_KEY) or {})
        _blank["reach"] = []
        ctx["chat_agent_reach"][CHAT_DEFAULT_REACH_KEY] = _blank
    ctx["landing_role"] = chat_landing_role(
        is_admin=bool(ctx["chat_capabilities"].get("is_admin")),
        owns_agents=any(k != CHAT_DEFAULT_REACH_KEY for k in ctx["chat_agent_reach"]),
    )
    ctx["landing_state"] = chat_landing_state(
        role=ctx["landing_role"],
        nothing_registered=bool(admin_notice),
        reachable_tables=ctx["chat_capabilities"].get("tables_total"),
        returning=home_returning,
    )
    return ctx


def chat_instance_org() -> str:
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


CHAT_DEFAULT_REACH_KEY = "__default__"


CHAT_PKG_READY = "ready"


CHAT_PKG_NO_TABLES = "no_tables"


CHAT_PKG_SOURCE_UNREADABLE = "source_unreadable"


CHAT_PKG_NOT_GRANTED = "not_granted"


CHAT_PKG_NOT_AGENT_GRANTED = "not_agent_granted"


def chat_package_status() -> dict[str, str] | None:
    try:
        from app.services.admin_dashboard import readable_connection_ids
        from src.repositories import data_packages_repo

        repo = data_packages_repo()
        members = memoized(("package_member_ids_bulk",), repo.list_member_ids_bulk)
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


def chat_ready_packages(status: dict[str, str] | None = None) -> set[str] | None:
    if status is None:
        status = chat_package_status()
    if status is None:
        return None
    return {pkg_id for pkg_id, state in status.items() if state == CHAT_PKG_READY}


CHAT_STARTER_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "data_package": ("query",),
    "metric_value": ("glossary_search", "query"),
    "metric": ("glossary_search",),
    "collection": ("collection_get",),
    "memory_domain": ("knowledge_search",),
}


CHAT_AGENT_RESOLVE_CAP = 200


CHAT_PACKAGE_SCAN_CAP = 2000


CHAT_REACH_NAME_CAP = 4


CHAT_SKILL_NAME_CAP = 4


def chat_tool_floor() -> frozenset[str] | None:
    try:
        from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

        return frozenset(FOUNDATION_TOOL_NAMES)
    except Exception:
        logger.exception("chat empty state: tool floor lookup failed")
        return None


CHAT_METRIC_TREND_WINDOW: dict[str, str] = {
    "daily": "30 days",
    "weekly": "12 weeks",
    "monthly": "12 months",
    "quarterly": "8 quarters",
    "yearly": "5 years",
}


CHAT_METRIC_LAST_PERIOD: dict[str, str] = {
    "daily": "yesterday",
    "weekly": "last week",
    "monthly": "last month",
    "quarterly": "last quarter",
    "yearly": "last year",
}


CHAT_METRIC_DIMENSION_CAP = 2


def chat_metric_dimensions(m: dict) -> list[str]:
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


def chat_metric_rank(m: dict) -> int:
    grain = str(m.get("grain") or "").strip().lower()
    if str(m.get("time_column") or "").strip() and grain in CHAT_METRIC_TREND_WINDOW:
        return 0
    if chat_metric_dimensions(m):
        return 1
    return 2


def chat_metric_questions(m: dict) -> list[str]:
    name = metric_reader_name(m)
    if not name:
        return []
    grain = str(m.get("grain") or "").strip().lower()
    timed = bool(str(m.get("time_column") or "").strip())
    dims = chat_metric_dimensions(m)
    out: list[str] = []
    if timed and grain in CHAT_METRIC_TREND_WINDOW:
        out.append(f"How has {name} changed over the last {CHAT_METRIC_TREND_WINDOW[grain]}?")
    if dims:
        out.append(f"How does {name} break down by {dims[0]}?")
    if timed and grain in CHAT_METRIC_LAST_PERIOD:
        out.append(f"What was {name} {CHAT_METRIC_LAST_PERIOD[grain]}?")
    for d in dims[1:CHAT_METRIC_DIMENSION_CAP]:
        out.append(f"How does {name} break down by {d}?")
    if not out:
        out.append(f"What is {name} right now?")
    return out


def chat_queryable_tables(*, user: dict, conn: duckdb.DuckDBPyConnection | None) -> set[str] | None:
    from app.services.chat_reach import queryable_tables

    return queryable_tables(user=user, conn=conn)


def chat_agent_metric_starters(
    pkg_ids: list[str],
    tools: frozenset[str] | None,
    metrics: list[dict] | None,
) -> list[dict]:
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
            name = metric_reader_name(m)
            if not name:
                continue
            if _first_inaccessible_table(m, allowed) is not None:
                continue
            questions = chat_metric_questions(m)
            if questions:
                pools.append((chat_metric_rank(m), index, name, questions))
        pools.sort(key=lambda item: (item[0], item[1]))
        return chat_round_robin([(n, qs) for _rank, _i, n, qs in pools], tools, kind="metric_value")
    except Exception:
        logger.exception("chat empty state: agent metric fallback failed")
        return []


def chat_starter(text: str, *, kind: str, name: str) -> dict:
    return {
        "text": text,
        "source": {"kind": kind, "name": name},
        "requires": list(CHAT_STARTER_REQUIREMENTS.get(kind, ())),
    }


def chat_starter_offerable(starter: dict, tools: frozenset[str] | None) -> bool:
    if tools is None:
        return True
    return all(req in tools for req in starter.get("requires") or ())


def chat_round_robin(
    pools: list[tuple[str, list[str]]], tools: frozenset[str] | None, *, kind: str = "data_package"
) -> list[dict]:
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
            starter = chat_starter(q, kind=kind, name=name)
            if not chat_starter_offerable(starter, tools):
                continue
            seen.add(q)
            out.append(starter)
        depth += 1
    return out


CHAT_UNRESOLVED = object()


CHAT_REACH_UNKNOWN = object()


def chat_accessible_packages(*, user: dict, conn: duckdb.DuckDBPyConnection | None):
    try:
        from app.resource_types import ResourceType
        from src.rbac import get_accessible_ids

        return get_accessible_ids(user, ResourceType.DATA_PACKAGE.value, conn)
    except Exception:
        logger.exception("chat empty state: accessible package lookup failed")
        return CHAT_REACH_UNKNOWN


def chat_agent_axis_reach(resource_type: str, *, user: dict, conn: duckdb.DuckDBPyConnection | None):
    try:
        from src.agent_scope_intersection import identity_ids_for_type

        return identity_ids_for_type(user["id"], resource_type, conn)
    except Exception:
        logger.exception("chat empty state: agent-axis reach lookup failed (%s)", resource_type)
        return None


def chat_default_starters(
    conn: duckdb.DuckDBPyConnection,
    user: dict,
    ready: set[str] | None,
    *,
    status: dict[str, str] | None = None,
    tools: frozenset[str] | None = None,
    accessible=CHAT_UNRESOLVED,
) -> dict:
    out: dict = {
        "reach": [],
        "starters": [],
        "skills": [],
        "blocked": 0,
        "reach_more": 0,
        "skills_more": 0,
        "scoped": False,
        "state": "unauthored",
    }
    allowed = chat_accessible_packages(user=user, conn=conn) if accessible is CHAT_UNRESOLVED else accessible
    if allowed is CHAT_REACH_UNKNOWN:
        out["state"] = "unknown"
        return out
    try:
        from src.repositories import data_packages_repo

        packages = memoized(
            ("registry_scan", "data_package", CHAT_PACKAGE_SCAN_CAP),
            lambda: data_packages_repo().list(limit=CHAT_PACKAGE_SCAN_CAP),
        )
    except Exception:
        logger.exception("chat empty state: default starters lookup failed")
        out["state"] = "unknown"
        return out

    reachable = [p for p in packages if allowed is None or p.get("id") in allowed]

    usable = reachable if ready is None else [p for p in reachable if p.get("id") in ready]

    _queryable = chat_queryable_tables(user=user, conn=conn)
    if _queryable is not None:
        try:
            from src.repositories import data_packages_repo as _dpr

            _members = memoized(("package_member_ids_bulk",), _dpr().list_member_ids_bulk)
            usable = [p for p in usable if any(t in _queryable for t in _members.get(p.get("id"), ()))]
        except Exception:
            logger.exception("chat empty state: stack membership check failed")

    if status is not None:
        _degraded = [p for p in reachable if status.get(p.get("id")) == CHAT_PKG_SOURCE_UNREADABLE]
        out["reach"] = [
            {
                "kind": "data_package",
                "name": (p.get("name") or "").strip(),
                "status": CHAT_PKG_SOURCE_UNREADABLE,
            }
            for p in _degraded[:4]
        ]
        out["blocked"] = len(_degraded)

    in_stack: set = set()
    try:
        from app.resource_types import ResourceType as _RT
        from app.services.stack_resolver import StackResolver

        in_stack = {e.id for e in StackResolver(conn).stack(user["id"], _RT.DATA_PACKAGE)}
    except Exception:
        logger.debug("chat empty state: stack ordering unavailable", exc_info=True)
    usable.sort(key=lambda p: (p.get("id") not in in_stack, (p.get("name") or "").lower()))

    out["starters"] = chat_round_robin(
        [((p.get("name") or "").strip(), list(p.get("example_questions") or [])) for p in usable],
        tools,
    )
    if out["starters"]:
        out["state"] = "ready"
        return out

    try:
        from app.api.metrics import _first_inaccessible_table

        _allowed_tables = _queryable if _queryable is not None else None
        pools: list[tuple[int, int, str, list[str]]] = []
        reachable_metrics: list[str] = []
        for index, m in enumerate(memoized(("metric_definitions_list",), lambda: list(metric_repo().list() or []))):
            name = metric_reader_name(m)
            if not name:
                continue
            if _first_inaccessible_table(m, _allowed_tables) is not None:
                continue
            reachable_metrics.append(name)
            questions = chat_metric_questions(m)
            if questions:
                pools.append((chat_metric_rank(m), index, name, questions))
        pools.sort(key=lambda item: (item[0], item[1]))
        out["starters"] = chat_round_robin(
            [(name, questions) for _rank, _i, name, questions in pools], tools, kind="metric_value"
        )
        if not out["starters"] and reachable_metrics:
            out["starters"] = chat_round_robin(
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
        out["state"] = "unauthored"
    elif reachable:
        out["state"] = "all_blocked"
    else:
        out["state"] = "no_reach"
    return out


def chat_agent_reach(
    user: dict,
    ready: set[str] | None,
    *,
    conn: duckdb.DuckDBPyConnection | None = None,
    status: dict[str, str] | None = None,
    tools: frozenset[str] | None = None,
    accessible=CHAT_UNRESOLVED,
) -> dict:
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

    if accessible is CHAT_UNRESOLVED:
        accessible = chat_accessible_packages(conn=conn, user=user)
    if accessible is CHAT_REACH_UNKNOWN:
        accessible = None

    _seen: dict = {}
    _scope_cache: dict = {}
    try:
        _agent_ids = [r["id"] for r in rows if r.get("id")]
        _batched_scopes = agents_repo().get_scope_for_agents(_agent_ids) if _agent_ids else {}
        for _agent_id in _agent_ids:
            _scope_cache[_agent_id] = _batched_scopes.get(_agent_id, [])
    except Exception:
        logger.debug("chat empty state: batched agent scopes unavailable", exc_info=True)
        _scope_cache.clear()
    _granter_reach: dict = {}
    _axis_reach: dict = {}
    _metrics_cache: list = []

    def _metrics():
        if not _metrics_cache:
            try:
                _metrics_cache.append(memoized(("metric_definitions_list",), lambda: list(metric_repo().list() or [])))
            except Exception:
                logger.exception("chat empty state: metric list read failed")
                _metrics_cache.append([])
        return _metrics_cache[0]

    def _reach_on(kind: str):
        if kind not in _axis_reach:
            _axis_reach[kind] = chat_agent_axis_reach(kind, user=user, conn=conn)
        return _axis_reach[kind]

    _own_reach: dict = {"data_package": accessible}

    def _granted_by_another(agent_id, item_id: str, owner_id: str, *, kind: str) -> bool:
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
            return _granter_still_confers(granter, item_id, kind=kind)
        return False

    def _granter_still_confers(granter_id: str, item_id: str, *, kind: str) -> bool:
        try:
            from src.agent_scope_intersection import _is_user_admin

            if _is_user_admin(granter_id, conn):
                return True
        except Exception:
            logger.debug("chat empty state: granter admin check unavailable", exc_info=True)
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

    _index: dict = {}

    def _build_index() -> None:
        for kind, factory in (
            ("data_package", data_packages_repo),
            ("memory_domain", memory_domains_repo),
            ("collection", file_corpora_repo),
        ):
            try:
                for row in (
                    memoized(
                        ("registry_scan", kind, CHAT_PACKAGE_SCAN_CAP),
                        lambda factory=factory: factory().list(limit=CHAT_PACKAGE_SCAN_CAP),
                    )
                    or []
                ):
                    rid = row.get("id")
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

    def _scope_rows(agent_id) -> list:
        if agent_id not in _scope_cache:
            try:
                _scope_cache[agent_id] = agents_repo().get_scope(agent_id) or []
            except Exception:
                logger.debug("chat empty state: agent scope unavailable", exc_info=True)
                _scope_cache[agent_id] = []
        return _scope_cache[agent_id] or []

    _viewer_connections: dict = {}

    def _connection_issues(agent_id) -> list:
        ids = [str(r.get("item_id")) for r in _scope_rows(agent_id) if r.get("item_type") == "connection"]
        if not ids:
            return []
        if "by_id" not in _viewer_connections:
            try:
                from app.services.per_user_connections import connection_statuses

                _viewer_connections["by_id"] = {c["id"]: c for c in connection_statuses(user)}
            except Exception:
                logger.debug("chat empty state: connection states unavailable", exc_info=True)
                _viewer_connections["by_id"] = {}
        from urllib.parse import quote

        from app.services.per_user_connections import connection_fix_href

        issues = []
        for source_id in dict.fromkeys(ids):
            found = _viewer_connections["by_id"].get(source_id)
            if not found or found.get("has_secret"):
                continue
            issues.append(
                {
                    "name": found.get("name") or source_id,
                    "state": "expired" if found.get("stored") else "not_connected",
                    "href": (
                        f"/api/mcp/sources/{quote(source_id, safe='')}/oauth/authorize"
                        if found.get("auth_kind") == "oauth" and not found.get("stored")
                        else connection_fix_href(source_id)
                    ),
                }
            )
        return issues

    for row in rows:
        slug = (row.get("slug") or "").strip()
        if not slug:
            continue
        reach: list = []
        pools: list[tuple[str, list[str]]] = []
        ready_pkg_ids: list[str] = []
        raw, skills, declared_knowledge, declared_skills = chat_agent_axes(row, _scope_cache)
        connection_issues = (
            _connection_issues(row.get("id")) if (row.get("connections_mode") or "") == "selected" else []
        )
        if not raw and (row.get("tables_mode") or "") == "selected":
            narrowed = any(r.get("item_type") == "table" for r in _scope_rows(row.get("id")))
            out[slug] = {
                "reach": [],
                "skills": skills[:CHAT_SKILL_NAME_CAP],
                "starters": [],
                "blocked": 0,
                "reach_more": 0,
                "skills_more": max(0, declared_skills - len(skills[:CHAT_SKILL_NAME_CAP])),
                "scoped": True,
                "state": "scope_opaque" if narrowed else "nothing_attached",
                "connection_issues": connection_issues,
            }
            continue
        for item_id in raw:
            hit = _resolve((item_id or "").strip())
            if not hit:
                continue
            kind, obj = hit
            name = (obj.get("name") or obj.get("title") or "").strip()
            item_status = CHAT_PKG_READY
            _allowed = _reach_on(kind)
            if (
                _allowed is not None
                and (obj.get("id") not in _allowed)
                and not _granted_by_another(row.get("id"), item_id, str(row.get("owner_user_id") or ""), kind=kind)
            ):
                _mine = _own_reach_on(kind)
                item_status = (
                    CHAT_PKG_NOT_AGENT_GRANTED if (_mine is None or obj.get("id") in _mine) else CHAT_PKG_NOT_GRANTED
                )
            if kind == "data_package" and item_status == CHAT_PKG_READY:
                pkg_id = obj.get("id")
                if status is not None:
                    item_status = status.get(pkg_id) or CHAT_PKG_NO_TABLES
                elif ready is not None and pkg_id not in ready:
                    item_status = CHAT_PKG_SOURCE_UNREADABLE
            if not name:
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

        starters = chat_round_robin(pools, tools)
        if not starters:
            starters = chat_agent_metric_starters(ready_pkg_ids, tools, _metrics())
        resolved = len(reach)
        blocked = [i for i in reach if i["status"] != CHAT_PKG_READY]
        ready_items = [i for i in reach if i["status"] == CHAT_PKG_READY]
        shown = ready_items[:CHAT_REACH_NAME_CAP] + blocked[:CHAT_REACH_NAME_CAP]
        _state = chat_agent_state(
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
            "reach_more": max(0, declared_knowledge - len(blocked) - len(ready_items[:CHAT_REACH_NAME_CAP])),
            "skills_more": max(0, declared_skills - len(skills[:CHAT_SKILL_NAME_CAP])),
            "scoped": bool(raw),
            "state": _state,
            "connection_issues": connection_issues,
        }
    return out


def chat_agent_axes(row: dict, cache: dict) -> tuple[list[str], list[str], int, int]:
    from app.api.agents_builder_shared import _decode, _hydrate_builder_axes

    declared_knowledge = _decode(row.get("knowledge"), [])
    declared_plugins = _decode(row.get("plugins"), [])
    scope_rows: list[dict] | None = None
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
    skills = [str(p).rsplit("/", 1)[-1].strip() for p in plugins if str(p or "").strip()]
    return ids[:CHAT_AGENT_RESOLVE_CAP], skills[:CHAT_SKILL_NAME_CAP], len(ids), len(skills)


def chat_agent_state(
    *,
    declared: int,
    resolved: int,
    blocked: list[dict],
    starters: list[dict],
    truncated: bool = False,
) -> str:
    if not declared:
        return "unscoped"
    if truncated:
        return "ready" if starters else "unauthored"
    if not resolved:
        return "scope_gone"
    if len(blocked) == resolved:
        reasons = {i["status"] for i in blocked}
        if reasons and reasons <= {CHAT_PKG_NOT_GRANTED, CHAT_PKG_NOT_AGENT_GRANTED}:
            return "all_revoked"
        if reasons == {CHAT_PKG_NO_TABLES}:
            return "scope_gone" if resolved < declared else "scope_empty"
        return "all_blocked"
    if starters:
        return "ready"
    return "unauthored"


CHAT_ROLE_ADMIN = "admin"


CHAT_ROLE_AGENT_OWNER = "agent_owner"


CHAT_ROLE_USER = "user"


def chat_landing_role(*, is_admin: bool, owns_agents: bool) -> str:
    if is_admin:
        return CHAT_ROLE_ADMIN
    return CHAT_ROLE_AGENT_OWNER if owns_agents else CHAT_ROLE_USER


def chat_landing_state(
    *,
    role: str,
    nothing_registered: bool,
    reachable_tables: int | None,
    returning: bool,
) -> str:
    if role == CHAT_ROLE_ADMIN and nothing_registered:
        return "setup"
    if role != CHAT_ROLE_ADMIN and reachable_tables == 0:
        return "no_reach"
    return "returning" if returning else "first"


def chat_capability_snapshot(conn: duckdb.DuckDBPyConnection, user: dict) -> dict:
    from app.api.marketplace import _curated_stack_sets
    from app.services.chat_reach import accessible_tables
    from src.marketplace_filter import resolve_allowed_plugins

    by_source: dict[str, int] = {}
    try:
        all_tables = memoized(("table_registry_list_all",), lambda: table_registry_repo().list_all())
        accessible_ids = accessible_tables(user, conn)
        allowed = None if accessible_ids is None else set(accessible_ids)
        for t in all_tables:
            if allowed is not None and t["id"] not in allowed:
                continue
            src = t.get("source_type") or "unknown"
            if src == "internal":
                continue
            by_source[src] = by_source.get(src, 0) + 1
        tables_total = sum(by_source.values())
    except Exception:
        logger.exception("chat capability snapshot: tables query failed")
        tables_total = None
        by_source = {}

    try:
        plugins = resolve_allowed_plugins(conn, user)
        in_stack, _required = _curated_stack_sets(conn, user["id"])
        plugins = [p for p in plugins if (p["marketplace_id"], p["original_name"]) in in_stack]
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
        "is_admin": is_user_admin(user["id"], conn),
        "plugins": plugin_summaries,
        "marketplace_count": marketplace_count,
    }


def admin_nav_user(ctx) -> dict | None:
    session = ctx.get("session")
    user = dict.get(session, "user") if isinstance(session, dict) else None
    return user if isinstance(user, dict) else None


def admin_nav_rights(user: dict | None) -> dict[str, bool]:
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
