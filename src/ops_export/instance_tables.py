from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any

from src.ops_export import change_events

VERSION_COLUMNS = ("version", "channel", "image_tag", "build_tag", "config_hash", "deployed_at")
HEALTH_COLUMNS = ("status", "db_schema", "vault_key_configured")
SWITCH_COLUMNS = ("switch_name", "value", "default_value", "source")
SWITCH_CAPTURE_ATTEMPTS = 3
INHERITED_SWITCHES = frozenset({"home_dashboard"})
IMPACT_WINDOW_DAYS = 30
IMPACT_LEVELS = (("topic", "topics"), ("category", "categories"), ("theme", "themes"))
IMPACT_PROPOSAL_COUNTS = (
    "proposals_created",
    "proposals_decided",
    "proposals_applied",
    "proposals_checked",
    "proposals_verified",
    "items_delivered",
)
ROUTES_WINDOW_DAYS = 30
ROUTE_FIELDS = ("model", "cascade_model", "source", "escalations", "format_failures")
GRAPH_READS_WINDOW_DAYS = 90
GRAPH_READ_ACTIONS = ("graph.search", "graph.neighbors", "graph.claims", "graph.edges", "graph.aggregate")
GRAPH_COVERAGE_COUNTS = (
    "units",
    "flagged_units",
    "rows",
    "rows_quoted",
    "rows_tied",
    "second_pass_documents",
)
NODE_COUNTS = ("attributed", "attributed_succeeded", "unattributed", "unattributed_succeeded")


def _typed(payload: dict[str, Any], names: tuple[str, ...]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    row = {name: payload.get(name) for name in names}
    return _columns(row), [row]


def _columns(row: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {
            "name": name,
            "type": "boolean" if isinstance(value, bool) else "integer" if isinstance(value, int) else "text",
        }
        for name, value in row.items()
    ]


def _listed(rows: list[dict[str, Any]]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    return (_columns(rows[0]) if rows else []), rows


def _succeeded(conversations: int, rate: float | None) -> int:
    return round(conversations * rate) if rate is not None else 0


def _impact_rows(impact: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    comparison = impact["comparison"]
    attributed = impact["conversations_attributed"]
    unattributed = comparison["unattributed_conversations"]
    summary = {
        "window_days": impact["days"],
        "basis": comparison["basis"],
        "attributed_conversations": attributed,
        "attributed_succeeded": _succeeded(attributed, impact["attributed_success_rate"]),
        "unattributed_conversations": unattributed,
        "unattributed_succeeded": _succeeded(unattributed, comparison["unattributed_success_rate"]),
        **{name: impact[name] for name in IMPACT_PROPOSAL_COUNTS},
    }
    nodes = [
        {
            "window_days": impact["days"],
            "node_level": level,
            "node_id": node["node_id"],
            **{name: node[name] for name in NODE_COUNTS},
        }
        for level, key in IMPACT_LEVELS
        for node in impact[key]
    ]
    return summary, nodes


def _impact_table(table: str) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from src.corporate_memory.impact import compute_impact

    summary, nodes = _impact_rows(compute_impact(IMPACT_WINDOW_DAYS, datetime.now(UTC)))
    if table == "memory_impact":
        return _columns(summary), [summary]
    return _listed(nodes)


def _routes_table() -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from app.api.admin_usage import build_llm_routes
    from connectors.llm.factory import _load_ai_config_or_none
    from connectors.llm.routing import TIERS, resolve_tier, routing_enabled
    from src.repositories import llm_calls_repo

    ai = _load_ai_config_or_none() or {}
    enabled = routing_enabled()
    since = datetime.now(UTC) - timedelta(days=ROUTES_WINDOW_DAYS)
    empty = dict.fromkeys(ROUTE_FIELDS)
    tiers = [
        {
            "route_kind": "tier",
            "workload": tier,
            "purpose": None,
            "enabled": enabled,
            **empty,
            "model": resolve_tier(tier, ai),
        }
        for tier in TIERS
    ]
    routes = [
        {
            "route_kind": "route",
            "workload": route["workload"],
            "purpose": route["purpose"],
            "enabled": enabled,
            **{name: route[name] for name in ROUTE_FIELDS},
        }
        for route in build_llm_routes(llm_calls_repo().route_stats(since=since), ai, enabled=enabled)
    ]
    return _listed(tiers + routes)


def _chat_table() -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from app.api.admin import _CHAT_LLM_PROVIDERS
    from app.chat.copilot_policy import copilot_enabled
    from app.chat.harness import APPROVED_HARNESSES
    from app.chat.tool_runtime import chat_config
    from app.switches import get_switch

    config = chat_config()
    row = {
        "harness": _known_text(config.harness, APPROVED_HARNESSES),
        "provider": _switch_text(get_switch("chat_provider"), config.provider),
        "llm_provider": _known_text(config.llm_provider, _CHAT_LLM_PROVIDERS),
        "daily_spend_cap_usd": config.daily_anthropic_spend_usd,
        "rate_messages_per_hour": config.rate_messages_per_hour,
        "copilot_enabled": copilot_enabled(config),
    }
    return _columns(row), [row]


INVALID_SWITCH_VALUE = "invalid"


def _known_text(value: str | None, allowed: tuple[str, ...]) -> str | None:
    if value is None or value in allowed:
        return value
    return INVALID_SWITCH_VALUE


def _switch_text(flag: Any, value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if flag is not None and flag.kind == "select" and flag.options and text not in flag.options:
        return INVALID_SWITCH_VALUE
    return text


def _in_overlay(overlay: dict[str, Any], keys: tuple[str, ...]) -> bool:
    node: Any = overlay
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return False
        node = node[key]
    return node is not None


def _switch_source(flag: Any, source: str, overlay: dict[str, Any], chat_flags: Any) -> str:
    from app.instance_config import LEGACY_CONFIG_KEYS, get_value

    if flag is not None and source == "default" and flag.name in INHERITED_SWITCHES:
        return "preset"
    if source != "config" or flag is None:
        return source
    if flag.name in chat_flags:
        return "overlay"
    keys = tuple(flag.config_keys)
    if _in_overlay(overlay, keys):
        return "overlay"
    if get_value(*keys, default=None) is not None:
        return "yaml"
    legacy = LEGACY_CONFIG_KEYS.get(keys)
    if legacy is not None and _in_overlay(overlay, legacy):
        return "overlay"
    return "yaml"


def _switch_rows(overlay: dict[str, Any]) -> list[dict[str, Any]]:
    from app.api.admin import _CHAT_RUNTIME_FLAGS, _feature_flags_inventory
    from app.instance_config import FEATURE_FLAGS

    flags = {flag.name: flag for flag in FEATURE_FLAGS}
    out = []
    for item in _feature_flags_inventory():
        flag = flags.get(item["name"])
        value = _switch_text(flag, item["value_label"] if "value_label" in item else item.get("effective"))
        default = _switch_text(flag, item.get("default"))
        out.append(
            {
                "switch_name": item["name"],
                "value": value,
                "default_value": default,
                "source": _switch_source(flag, item["source"], overlay, _CHAT_RUNTIME_FLAGS),
            }
        )
    return out


class OverlayChangedDuringCapture(RuntimeError):
    pass


def _overlay_identity() -> tuple[int, int, int] | None:
    from app.instance_overlay import overlay_path

    try:
        stat = overlay_path().stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def _switches_table() -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from app.instance_overlay import load_raw_overlay

    for _attempt in range(SWITCH_CAPTURE_ATTEMPTS):
        before = _overlay_identity()
        try:
            overlay = load_raw_overlay()
            out = _switch_rows(overlay)
        except Exception:
            if _overlay_identity() != before:
                continue
            raise
        if _overlay_identity() == before:
            return [{"name": name, "type": "text"} for name in SWITCH_COLUMNS], out
    raise OverlayChangedDuringCapture("instance_switches")


def _ontology_summary() -> dict[str, Any]:
    from connectors.sharepoint.facts_extraction import _ontology_models
    from connectors.sharepoint.facts_ontology import ontology_vocabulary, render_ontology
    from connectors.sharepoint.facts_prompt import (
        attribute_detail_enabled,
        prompt_fingerprint,
        resolve_extraction_prompt,
        system_prompt_in_force,
    )

    models = _ontology_models()
    if not models:
        return {"ontology_models": 0, "ontology_node_types": 0, "ontology_edge_types": 0, "ontology_fingerprint": ""}
    node_types, edge_types = ontology_vocabulary(models)
    prompt_text, _origin = resolve_extraction_prompt()
    system_prompt = system_prompt_in_force(
        prompt_text, render_ontology(models, attribute_detail=attribute_detail_enabled())
    )
    return {
        "ontology_models": len(models),
        "ontology_node_types": len(node_types),
        "ontology_edge_types": len(edge_types),
        "ontology_fingerprint": prompt_fingerprint(system_prompt),
    }


def _graph_size_table() -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from app.switches import switch_value
    from src.repositories import ops_export_repo

    enabled = bool(switch_value("graph"))
    totals = ops_export_repo().graph_size_totals() if enabled else {}
    row = {
        **dict.fromkeys(("nodes", "edges", "claims", "documents_with_claims"), 0),
        **totals,
        "graph_enabled": enabled,
        **_ontology_summary(),
    }
    return _columns(row), [row]


def _graph_coverage_table() -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from app.switches import switch_value
    from src.repositories import ops_export_repo

    repo = ops_export_repo()
    totals = repo.graph_coverage_totals()
    with_claims = repo.graph_size_totals()["documents_with_claims"] if switch_value("graph") else 0
    row = {
        "documents_total": totals["documents_total"],
        "documents_extracted": totals["documents_extracted"],
        "documents_with_claims": with_claims,
        **{name: totals[name] for name in GRAPH_COVERAGE_COUNTS},
    }
    return _columns(row), [row]


def _graph_onboarding_table() -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from src.repositories import ops_export_repo

    return _listed(
        ops_export_repo().graph_onboarding(actions=tuple(change_events.CHANGE_KINDS), reads=GRAPH_READ_ACTIONS)
    )


def _search_index_table() -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from src.ingest.embeddings import configured_embedding_dimension, configured_embedding_model_name
    from src.repositories import ops_export_repo

    stats = ops_export_repo().search_index_stats()
    row = {
        "pgvector_installed": stats["pgvector_installed"],
        "postgres_major": stats["postgres_major"],
        "embedding_model": configured_embedding_model_name(),
        "embedding_dimension": configured_embedding_dimension(),
        "chunks_total_estimate": stats["chunks_total_estimate"],
        "chunks_embedded_estimate": stats["chunks_embedded_estimate"],
        "artifact_sections_embedded_percent": stats["artifact_sections_embedded_percent"],
    }
    return _columns(row), [row]


def _fast_path_table() -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from src.corporate_memory.fast_path_report import fast_path_daily

    first_day = datetime.now(UTC).date() - timedelta(days=GRAPH_READS_WINDOW_DAYS - 1)
    return _listed(fast_path_daily(since=datetime.combine(first_day, time.min, tzinfo=UTC)))


def _graph_reads_table() -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from src.repositories import ops_export_repo

    first_day = datetime.now(UTC).date() - timedelta(days=GRAPH_READS_WINDOW_DAYS - 1)
    since = datetime.combine(first_day, time.min, tzinfo=UTC)
    return _listed(ops_export_repo().graph_search_daily(since=since))


def _export_status(selected: frozenset[str]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from src.repositories import ops_export_repo

    tables = ops_export_repo().state().get("tables") or {}
    return _listed(
        [
            {
                "table_name": name,
                "status": outcome.get("status"),
                "rows": outcome.get("rows"),
                "last_success_at": outcome.get("last_success_at"),
            }
            for name, outcome in sorted(tables.items())
            if name in selected and name != "export_status"
        ]
    )


def read_instance_table(
    table: str, selected: frozenset[str] = frozenset()
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from app.api.health import health_summary, version_payload

    if table == "instance_version":
        return _typed(version_payload(), VERSION_COLUMNS)
    if table == "instance_health":
        return _typed(health_summary(), HEALTH_COLUMNS)
    if table in ("memory_impact", "memory_impact_nodes"):
        return _impact_table(table)
    if table == "llm_routes":
        return _routes_table()
    if table == "instance_chat":
        return _chat_table()
    if table == "instance_switches":
        return _switches_table()
    if table == "graph_size":
        return _graph_size_table()
    if table == "graph_coverage":
        return _graph_coverage_table()
    if table == "graph_onboarding":
        return _graph_onboarding_table()
    if table == "graph_reads_daily":
        return _graph_reads_table()
    if table == "fast_path_daily":
        return _fast_path_table()
    if table == "search_index":
        return _search_index_table()
    if table in change_events.TABLES:
        return _listed(change_events.read_rows(table))
    if table == "export_status":
        return _export_status(selected)
    raise ValueError("not an instance table")
