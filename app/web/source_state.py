import logging
import os
from datetime import UTC, datetime
from typing import Any

from app.auth.group_sources import group_labels
from src.repositories import data_packages_repo, sync_state_repo, table_registry_repo
from src.semantic.keboola_sources import KEBOOLA_SEMANTIC_LAYER_SOURCES
from src.sync_state_key import sync_state_row_for_registry_row

logger = logging.getLogger(__name__)


def table_delivery() -> dict[str, dict]:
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
    except Exception as e:
        logger.warning("table delivery: could not enumerate packages: %s", e)
        return out

    try:
        pkg_grants: dict[str, list] = {}
        for g in resource_grants_repo().list_all(resource_type="data_package"):
            pkg_grants.setdefault(g["resource_id"], []).append(g)
        groups = {g["id"]: g for g in user_groups_repo().list_all()}
        members_repo = user_group_members_repo()
    except Exception as e:
        logger.warning("table delivery: could not enumerate grants: %s", e)
        pkg_grants, groups, members_repo = {}, {}, None

    everyone_ids = {g["id"] for g in groups.values() if g.get("is_system") and g.get("name") == "Everyone"}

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
                except Exception:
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
            if row["people"] == -1 or people == -1:
                row["people"] = -1
            else:
                row["people"] = max(row["people"], people)

    try:
        states = {st["table_id"]: st for st in sync_state_repo().get_all_states()}
        for treg in table_registry_repo().list_all():
            st = sync_state_row_for_registry_row(treg, states)
            ts = (st or {}).get("last_sync")
            if ts is None:
                continue
            row = out.setdefault(treg["id"], {"packages": [], "people": 0, "last_sync": None})
            row["last_sync"] = int(ts.timestamp() * 1000)
    except Exception as e:
        logger.warning("table delivery: could not read sync state: %s", e)
    return out


def source_connection_names() -> dict[str, str]:
    from src.repositories import source_connections_repo

    try:
        return {c["id"]: (c.get("name") or c["id"]) for c in source_connections_repo().list()}
    except Exception as e:
        logger.warning("tables lens: could not list source connections: %s", e)
        return {}


def connected_source_types() -> list[str]:
    from src.repositories import source_connections_repo

    try:
        return sorted(
            {
                (c.get("source_type") or "").strip().lower()
                for c in source_connections_repo().list()
                if (c.get("source_type") or "").strip()
            }
        )
    except Exception as e:
        logger.warning("tables lens: could not list source connection types: %s", e)
        return []


def connected_sources() -> list[str]:
    types = set(connected_source_types())

    try:
        from app.instance_config import get_data_source_type

        primary = (get_data_source_type() or "").strip().lower()
    except Exception as e:
        logger.warning("connected sources: could not read legacy data_source.type: %s", e)
        primary = ""
    if primary and primary not in ("local", "csv"):
        types.add(primary)

    for stype, probe in (
        ("bigquery", bigquery_credentialed),
        ("snowflake", snowflake_credentialed),
        ("databricks", databricks_credentialed),
    ):
        try:
            if probe():
                types.add(stype)
        except Exception as e:
            logger.warning("connected sources: %s credential probe failed: %s", stype, e)

    return sorted(types)


DRAFT_BADGE_CAP = 99


def pending_semantic_draft_count() -> tuple[int, bool]:
    try:
        from app.auth.system_users import SEMANTIC_DRAFTER_USER_EMAIL
        from src.repositories import authoring_suggestions_repo

        rows = authoring_suggestions_repo().list(
            status="pending",
            domain="semantic-layer",
            created_by=SEMANTIC_DRAFTER_USER_EMAIL,
            limit=DRAFT_BADGE_CAP + 1,
        )
    except Exception as e:
        logger.warning("admin tables: could not count pending semantic auto-drafts: %s", e)
        return 0, False

    if len(rows) > DRAFT_BADGE_CAP:
        return DRAFT_BADGE_CAP, True
    return len(rows), False


def sync_cycle_minutes_for_display(default_seconds: int = 15 * 60) -> int:
    raw = os.environ.get("SCHEDULER_DATA_REFRESH_INTERVAL", "").strip()
    try:
        seconds = int(raw) if raw else default_seconds
    except ValueError:
        seconds = default_seconds
    if seconds <= 0:
        seconds = default_seconds
    return max(1, seconds // 60)


def gib(n: int) -> str:
    if not n:
        return "off"
    size = n / (1024**3)
    return f"{size:.0f} GiB" if size >= 1 and abs(size - round(size)) < 0.05 else f"{size:.1f} GiB"


DERIVED_SOURCES: dict[str, dict] = {
    "keboola": {
        "name": "Keboola",
        "subtitle": "Instance-level connection · token from env or vault",
        "settings_href": "/admin/server-config",
        "settings_label": "Instance settings",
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
        "settings_label": "Instance settings",
    },
    "databricks": {
        "name": "Databricks",
        "subtitle": "Live queries & materialized · Unity Catalog",
        "settings_href": "/admin/server-config",
        "settings_label": "Instance settings",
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


PACKAGEABLE_QUERY_MODES = ("", "local", "materialized")

SIMULATE_LENS_HREF = "/admin/users"


def source_next_step(source_type: str, tables: dict, feeds: dict) -> dict | None:
    if source_type in ("sharepoint", "google_drive", "confluence_service"):
        return None
    distributable = tables.get("distributable") or 0
    if not distributable:
        return None

    unpackaged = tables.get("unpackaged") or 0
    groups = feeds.get("groups") or 0
    people = feeds.get("people") or 0

    if unpackaged:
        subject = (
            f"This source's {distributable} {plural_word(distributable, 'table is', 'tables are')}"
            if unpackaged >= distributable
            else f"{unpackaged} of this source's tables {plural_word(unpackaged, 'is', 'are')}"
        )
        step = {
            "key": "package",
            "text": (
                f"{subject} in no data package, so nobody can see "
                f"{plural_word(unpackaged, 'it', 'them')} yet — a package is the unit you share, "
                "and a table outside one reaches no analyst however it is granted."
            ),
            "cta": f"Put {plural_word(unpackaged, 'it', 'them')} in a data package",
            "href": "/admin/tables?unpackaged=1",
        }
    elif not groups:
        packages = feeds.get("packages") or 0
        step = {
            "key": "share",
            "text": (
                f"Bundled into {packages} data {plural_word(packages, 'package', 'packages')}, "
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
                f"Shared with {groups} {plural_word(groups, 'group', 'groups')} that nobody is in "
                "yet. Add people to the group and this data lands in their Library."
            ),
            "cta": "Add people to the group",
            "href": "/admin/access",
        }
    else:
        return None

    step["verify_cta"] = "Preview someone's Library"
    step["verify_href"] = SIMULATE_LENS_HREF
    return step


def plural_word(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def source_pipelines(user: dict | None = None) -> dict:
    return source_inventory(user=user)["pipelines"]


def source_inventory(user: dict | None = None) -> dict:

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
        return {"pipelines": out, "derived": derived, "connections": []}

    try:
        tables = table_registry_repo().list_all()
    except Exception as e:
        logger.warning("data-sources pipelines: could not list tables: %s", e)
        tables = []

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

    for stype, meta in DERIVED_SOURCES.items():
        if conns_per_type.get(stype):
            continue
        own_tables = unlinked_by_type.pop(stype, [])
        keboola_ready = stype == "keboola" and keboola_credentialed()
        if not own_tables and not (
            keboola_ready
            or (stype == "bigquery" and bigquery_credentialed())
            or (stype == "snowflake" and snowflake_credentialed())
            or (stype == "databricks" and databricks_credentialed())
        ):
            continue
        did = f"derived:{stype}"
        by_conn[did] = own_tables
        row = {"id": did, "source_type": stype, "derived": True, **meta}
        if stype == "keboola":
            row["stack_url"], row["token_env"] = keboola_instance_config()
            row["credentialed"] = keboola_ready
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

    sync_collections: dict[str, dict] = {}
    if any(c.get("source_type") in ("google_drive", "confluence_service") for c in connections):
        try:
            from src.repositories import file_corpora_repo

            sync_collections = {str(row["id"]): row for row in file_corpora_repo().list_all()}
        except Exception as e:
            logger.warning("data-sources pipelines: could not list synced Collections: %s", e)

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
    document_permissions_connections: set[str] = set()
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
            group_names_by_id = {g["id"]: group_labels.group_label(g) for g in user_groups_repo().list_all()}
        except Exception as e:
            logger.warning("data-sources pipelines: group names unavailable: %s", e)
        try:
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
        try:
            from src.sharepoint_access.panel import document_permissions_connections as _doc_perm_connections

            document_permissions_connections = _doc_perm_connections(str(c["id"]) for c in sharepoint_conns)
        except Exception as e:
            logger.debug("data-sources pipelines: document permissions visibility unavailable: %s", e)

    now = datetime.now(UTC)
    for conn in [*connections, *derived]:
        cid = conn["id"]
        cells: dict[str, dict] = {}

        stype = conn.get("source_type") or ""
        own = list(by_conn.get(cid, []))
        unlinked = unlinked_by_type.get(stype, [])
        basis = "connection"
        if conns_per_type.get(stype, 0) == 1 and unlinked:
            own += unlinked
            basis = "source_type"
            unlinked = []
        distributable_rows = [t for t in own if (t.get("query_mode") or "") in PACKAGEABLE_QUERY_MODES]
        cells["tables"] = {
            "count": len(own),
            "basis": basis,
            "unlinked": len(unlinked),
            "distributable": len(distributable_rows),
            "unpackaged": sum(1 for t in distributable_rows if t["id"] not in packaged_table_ids),
        }

        errors = 0
        latest = None
        for t in own:
            st = sync_state_row_for_registry_row(t, states) or {}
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

        if stype == "keboola":
            cells["semantic"] = {
                "token": _has_master(cid),
                "metrics": sem_metrics.get(cid, 0),
                "terms": sem_terms.get(cid, 0),
            }

        if stype == "bigquery":
            cells["cost"] = {
                "scan": gib(bq_cap("bq_max_scan_bytes", 5_368_709_120)),
                "materialize": gib(bq_cap("max_bytes_per_materialize", 10_737_418_240)),
            }
        if stype == "snowflake":
            has_materialized = any(t.get("query_mode") == "materialized" for t in own)
            materialize_cap = gib(sf_cap("max_bytes_per_materialize", 10_737_418_240))
            if has_materialized:
                cells["sync"]["title"] = (
                    f"Live queries run on Snowflake directly (no local scan cap). "
                    f"Materialized rows are refused above {materialize_cap}. Editable in Instance settings."
                )
            else:
                cells["cost"] = {
                    "scan": "remote",
                    "materialize": materialize_cap,
                    "title": "Live queries run on Snowflake directly (no local scan cap). Materialized rows are refused above the materialize cap. Editable in Instance settings.",
                }

        if stype == "databricks":
            has_materialized = any(t.get("query_mode") == "materialized" for t in own)
            remote_cap = gib(db_cap("max_bytes_per_remote_query", 1_073_741_824))
            materialize_cap = gib(db_cap("max_bytes_per_materialize", 10_737_418_240))
            if has_materialized:
                cells["sync"]["title"] = (
                    f"Databricks queries run on the SQL warehouse. "
                    f"Remote results are capped at {remote_cap}; materialized rows are refused above {materialize_cap}. Editable in Instance settings."
                )
            else:
                cells["cost"] = {
                    "scan": remote_cap,
                    "materialize": materialize_cap,
                    "title": "Databricks queries run on the SQL warehouse. Remote results are capped at the scan limit and materialized rows are refused above the materialize cap. Editable in Instance settings.",
                }

        if stype == "google_drive":
            cells["drive_sync"] = collection_sync_pipeline_cell(conn, sync_collections)
        if stype == "confluence_service":
            cells["confluence_sync"] = collection_sync_pipeline_cell(conn, sync_collections)

        if stype == "sharepoint":
            cells["file_source"] = sharepoint_pipeline_cell(
                conn,
                user,
                corpus_status_counts=corpus_status_counts,
                collection_grants_by_id=collection_grants_by_id,
                group_names_by_id=group_names_by_id,
                latest_crawl_by_connection=latest_crawl_by_connection,
                latest_facts_run_by_connection=latest_facts_run_by_connection,
            )
            cells["file_source"]["document_permissions"] = str(cid) in document_permissions_connections

        own_ids = {t["id"] for t in own}
        feeding = [pid for pid, tids in pkg_members.items() if own_ids.intersection(tids) and pid in packages]
        granted_group_ids = {g["group_id"] for pid in feeding for g in pkg_grants.get(pid, [])}
        everyone_ids = {g["id"] for g in groups.values() if g.get("is_system") and g.get("name") == "Everyone"}
        people = 0
        if granted_group_ids & everyone_ids:
            people = -1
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
        cells["feeds"]["next"] = source_next_step(stype, cells["tables"], cells["feeds"])

        out[cid] = cells
    return {"pipelines": out, "derived": derived, "connections": connections}


def collection_sync_pipeline_cell(conn: dict, collections: dict[str, dict]) -> dict:
    from src.connection_specs import DOCUMENT_SYNC_DEFAULT_SCHEDULE
    from src.ingest.scheduled_document_sync import DELETION_REFUSED

    raw_config = conn.get("config")
    config: dict = raw_config if isinstance(raw_config, dict) else {}
    raw_sync = config.get("sync")
    sync: dict = raw_sync if isinstance(raw_sync, dict) else {}
    collection_id = str(config.get("collection_id") or "")
    collection = collections.get(collection_id)
    raw_result = sync.get("last_result")
    result = raw_result if isinstance(raw_result, dict) else None
    raw_error = sync.get("last_error")
    error = raw_error if isinstance(raw_error, str) and raw_error else None
    if conn.get("source_type") == "confluence_service":
        scope = {
            "site_url": str(config.get("site_url") or ""),
            "space_id": str(config.get("space_id") or ""),
            "service_account_email": str(config.get("service_account_email") or ""),
        }
    else:
        scope = {
            "folder_id": str(config.get("folder_id") or ""),
            "folder_name": config.get("folder_name") or None,
            "recursive": config.get("recursive") is True,
        }
    return {
        **scope,
        "schedule": str(config.get("schedule") or DOCUMENT_SYNC_DEFAULT_SCHEDULE),
        "collection_id": collection_id or None,
        "collection_name": collection.get("name") if collection else None,
        "collection_slug": collection.get("slug") if collection else None,
        "last_run_at": sync.get("last_run_at") or None,
        "last_result": result,
        "last_error": error,
        "deletion_refused": error is not None and DELETION_REFUSED in error,
    }


VERBATIM_GATE_REASONS = frozenset({"verbatim_gate_failed", "quote_not_meaningful"})


def resolve_sharepoint_rejection_doc_labels(doc_ids: list[str]) -> dict[str, dict]:
    if not doc_ids:
        return {}
    try:
        from src.repositories import corpus_file_sources_repo

        return corpus_file_sources_repo().resolve_doc_labels(doc_ids)
    except Exception as e:
        logger.debug("sharepoint pipeline cell: doc_id resolution failed: %s", e)
        return {}


def enrich_sharepoint_rejection_rows(rows: list[dict], doc_labels: dict[str, dict] | None = None) -> list[dict]:
    if doc_labels is None:
        doc_labels = resolve_sharepoint_rejection_doc_labels(
            sorted({row.get("doc_id") for row in rows if row.get("doc_id")})
        )
    enriched = []
    for row in rows:
        row = dict(row)
        doc_id = row.get("doc_id")
        row["doc"] = doc_labels.get(doc_id) if doc_id else None
        enriched.append(row)
    return enriched


def crawl_liveness_status(run: dict) -> str:
    stored = str(run.get("status") or "running")
    if stored != "running":
        return stored
    from app.api.admin_extraction import _age_s
    from connectors.sharepoint.run_liveness import is_stalled

    return "stalled" if is_stalled(_age_s(run.get("checkpoint_at"))) else "running"


def sharepoint_pipeline_cell(
    conn: dict,
    user: dict | None,
    *,
    corpus_status_counts: dict[str, dict[str, int]] | None = None,
    collection_grants_by_id: dict[str, set] | None = None,
    group_names_by_id: dict[str, str] | None = None,
    latest_crawl_by_connection: dict[str, dict] | None = None,
    latest_facts_run_by_connection: dict[str, dict | None] | None = None,
) -> dict:
    cell: dict[str, Any] = {}

    scope_ids: list[str] = []
    try:
        raw_scopes = (conn.get("config") or {}).get("scopes") or []
        scope_ids = sorted({s["collection_id"] for s in raw_scopes if isinstance(s, dict) and s.get("collection_id")})
    except Exception as e:
        logger.debug("sharepoint pipeline cell: could not resolve scope collections: %s", e)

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
                "status": crawl_liveness_status(run),
                "stored_status": run.get("status"),
                "started_at": run.get("started_at"),
                "finished_at": run.get("finished_at"),
                "checkpoint_at": run.get("checkpoint_at"),
                "files_done": run.get("files_done"),
            }
    except Exception as e:
        logger.debug("sharepoint pipeline cell: last crawl unavailable for %s: %s", conn.get("id"), e)

    cell["content_sync"] = None
    try:
        from connectors.sharepoint.access.gates import content_sync

        cell["content_sync"] = content_sync(conn)
    except Exception as e:  # noqa: BLE001
        logger.debug("sharepoint pipeline cell: content sync unavailable for %s: %s", conn.get("id"), e)

    cell["graph"] = None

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
        source_urls_rejected = last_run.get("source_urls_rejected") or []
        rejected_quotes = [r for r in claims_rejected if r.get("reason") in VERBATIM_GATE_REASONS]
        protocol_errors = [r for r in claims_rejected if r.get("reason") not in VERBATIM_GATE_REASONS]
        queue_items = len(rejected_quotes) + len(protocol_errors) + len(deferred)
        cell["queue"] = {"items": queue_items}
        all_doc_ids = sorted(
            {
                row.get("doc_id")
                for row in (*rejected_quotes, *deferred, *protocol_errors, *source_urls_rejected)
                if row.get("doc_id")
            }
        )
        doc_labels = resolve_sharepoint_rejection_doc_labels(all_doc_ids)
        cell["last_run"] = {
            "id": last_run.get("id"),
            "created_at": last_run.get("created_at"),
            "rejected_quotes": enrich_sharepoint_rejection_rows(rejected_quotes, doc_labels),
            "deferred": enrich_sharepoint_rejection_rows(deferred, doc_labels),
            "protocol_errors": enrich_sharepoint_rejection_rows(protocol_errors, doc_labels),
            "source_urls_rejected": enrich_sharepoint_rejection_rows(source_urls_rejected, doc_labels),
        }
    else:
        cell["queue"] = {"items": 0}
        cell["last_run"] = None

    in_agnes_schedule: dict[str, Any] = {
        "enabled": False,
        "schedule": None,
        "last_run_at": None,
        "next_run_at": None,
        "extraction_ready": False,
        "extraction_unready_reason": None,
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

        from app.api.admin_sharepoint import _extraction_readiness

        usable, error = _extraction_readiness()
        in_agnes_schedule["extraction_ready"] = usable
        in_agnes_schedule["extraction_unready_reason"] = None if usable else (error or {}).get("error")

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

    try:
        from connectors.sharepoint.graph_client import certificate_metadata
        from connectors.sharepoint.settings import certificate_filename, resolve_sharepoint_settings

        settings = resolve_sharepoint_settings(conn)
        cert_cell: dict[str, Any] = {
            "origin": settings.credential_source,
            "env_name": settings.credential_env,
            "set_at": settings.credential_set_at.isoformat() if settings.credential_set_at else None,
            "auth_method": settings.auth_method,
            "error": None,
        }
        if settings.auth_method == "client_secret":
            pass
        else:
            meta = certificate_metadata(settings.private_key)
            if meta["certificate"] is not None:
                cert_cell.update(meta["certificate"], filename=certificate_filename(conn))
            else:
                cert_cell["metadata_reason"] = meta["reason"]
        cell["certificate"] = cert_cell
    except Exception as e:
        from connectors.sharepoint.settings import SharePointSettingsError

        logger.log(
            logging.DEBUG if isinstance(e, SharePointSettingsError) else logging.WARNING,
            "source card: sharepoint certificate row for connection %s failed to resolve",
            conn.get("id"),
            exc_info=not isinstance(e, SharePointSettingsError),
        )
        cell["certificate"] = {"origin": None, "env_name": None, "set_at": None, "error": str(e)}
        try:
            from connectors.sharepoint.graph_client import certificate_metadata
            from connectors.sharepoint.settings import certificate_filename, stored_certificate_pem

            stored = certificate_metadata(stored_certificate_pem(conn)).get("certificate")
            if stored:
                cell["certificate"].update(
                    {key: value for key, value in stored.items() if key != "status"},
                    origin="vault",
                    error=None,
                    filename=certificate_filename(conn),
                    status="awaiting_ids",
                )
        except Exception:
            logger.debug("source card: no stored sharepoint certificate for %s", conn.get("id"), exc_info=True)

    matched_group_ids: set[str] = set()
    collections_no_group = 0
    collections_total = len(scope_ids)
    if scope_ids:
        try:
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

    group_names: list[str] = []
    if matched_group_ids:
        try:
            names_by_id = group_names_by_id
            if names_by_id is None:
                from src.repositories import user_groups_repo

                names_by_id = {g["id"]: group_labels.group_label(g) for g in user_groups_repo().list_all()}
            group_names = sorted(names_by_id[gid] for gid in matched_group_ids if gid in names_by_id)
        except Exception as e:
            logger.warning("sharepoint pipeline cell: group name lookup unavailable: %s", e)

    cell["identity"] = {
        "groups_matched": len(matched_group_ids),
        "collections_no_group": collections_no_group,
        "collections_total": collections_total,
        "group_names": group_names,
    }

    cell["scopes_total"] = sum(1 for s in (conn.get("config") or {}).get("scopes") or [] if isinstance(s, dict))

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


def bq_cap(key: str, default: int) -> int:
    try:
        from app.instance_config import get_value

        raw = get_value("data_source", "bigquery", key, default=default)
        return int(raw) if raw is not None else default
    except Exception:
        return default


def bigquery_credentialed() -> bool:
    import os

    if os.getenv("BIGQUERY_SERVICE_ACCOUNT_JSON"):
        return True
    try:
        from src.repositories import system_secrets_repo

        return bool(system_secrets_repo().has("BIGQUERY_SERVICE_ACCOUNT_JSON"))
    except Exception:
        return False


def snowflake_credentialed() -> bool:
    try:
        from connectors.snowflake.settings import resolve_snowflake_settings

        return bool(resolve_snowflake_settings())
    except Exception:
        return False


def sf_cap(key: str, default: int) -> int:
    try:
        from app.instance_config import get_value

        raw = get_value("data_source", "snowflake", key, default=default)
        return int(raw) if raw is not None else default
    except Exception:
        return default


def databricks_credentialed() -> bool:
    try:
        from connectors.databricks.semantic_layer import resolve_databricks_settings

        return bool(resolve_databricks_settings())
    except Exception:
        return False


def db_cap(key: str, default: int) -> int:
    try:
        from app.instance_config import get_value

        raw = get_value("data_source", "databricks", key, default=default)
        return int(raw) if raw is not None else default
    except Exception:
        return default


def keboola_instance_config() -> tuple[str, str]:
    from app.instance_config import get_value

    stack_url = (get_value("data_source", "keboola", "stack_url", default="") or "").strip()
    token_env = (
        get_value("data_source", "keboola", "token_env", default="KEBOOLA_STORAGE_TOKEN") or "KEBOOLA_STORAGE_TOKEN"
    ).strip()
    return stack_url, token_env


def keboola_credentialed() -> bool:
    stack_url, token_env = keboola_instance_config()
    if not stack_url:
        return False

    from app.datasource_secrets import keboola_instance_token

    value, _provenance = keboola_instance_token(token_env)
    return value is not None
