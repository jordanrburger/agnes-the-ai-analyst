from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from scripts.bench_memory.cbb_agnes import Driver
from scripts.eval.checks import CheckRefused, agent_by_slug, connect
from scripts.eval.company_build import provision_company
from scripts.eval.lock import Lock, load_lock, verify_lock
from scripts.eval.wide_company.cases import readable_by
from scripts.eval.wide_company.layer import (
    AUDIENCE_COLUMN,
    has_layer,
    layer_tables,
    lock_cases,
    table_csv,
    visible_rows,
)
from scripts.eval.corpus_gen import load_company
from src.repositories.memory_items_pg import new_item_id

COLLECTION = "Test A data"
PACKAGE_SLUG = "test-a-layer"
DOMAIN_SLUG = "test-a-company"
DOMAIN_DESCRIPTION = "Example Outfitters company knowledge for Test A"
PROVENANCE = "test_a_layer"
EVERYONE_GROUP = "Everyone"


def policy_sql(table: str) -> str:
    return (
        f"SELECT * FROM {table} WHERE {AUDIENCE_COLUMN} = 'Everyone' OR list_contains($user_groups, {AUDIENCE_COLUMN})"
    )


def _collection(driver: Driver) -> str:
    body = driver.call("GET", "/api/collections")
    rows = body if isinstance(body, list) else body.get("collections", body.get("items", []))
    for row in rows:
        if row.get("name") == COLLECTION:
            return str(row["id"])
    return str(driver.call("POST", "/api/collections", json={"name": COLLECTION})["id"])


def _registered(driver: Driver, collection_id: str) -> dict[str, dict[str, Any]]:
    body = driver.call("GET", "/api/admin/registry")
    rows = body.get("tables", []) if isinstance(body, dict) else body
    prefix = f"collection_{collection_id}_"
    return {
        str(r["id"])[len(prefix) :].rsplit("_", 1)[0]: r
        for r in rows
        if r.get("bucket") == collection_id and str(r["id"]).startswith(prefix)
    }


def load_tables(
    driver: Driver,
    tables: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    timeout_s: float = 300.0,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, dict[str, Any]]:
    driver.configure({"access_policies": {"enabled": True}})
    collection_id = _collection(driver)
    registered = _registered(driver, collection_id)
    missing = [name for name in tables if name not in registered]
    if missing:
        files = [
            ("files", (f"{name}.csv", table_csv(tables[name], list(tables[name][0])).encode(), "text/csv"))
            for name in missing
        ]
        driver.admin.request(
            "POST",
            f"/api/collections/{collection_id}/files",
            files=files,
            data={"paths": [f"{name}.csv" for name in missing]},
            timeout=120,
        )
    deadline = time.monotonic() + timeout_s
    while not all(name in registered for name in tables):
        if time.monotonic() > deadline:
            raise CheckRefused(f"tables not registered in time: {sorted(set(tables) - set(registered))}")
        sleep(5)
        registered = _registered(driver, collection_id)
    out = {}
    for name in tables:
        row = registered[name]
        table_id = str(row["id"])
        driver.call(
            "PUT",
            f"/api/admin/registry/{table_id}",
            json={
                "name": name,
                "server_only": True,
                "access_policy_sql": policy_sql(table_id),
                "access_policy_note": "Test A: each row shows to Everyone or to its audience group",
            },
        )
        out[name] = {"id": table_id, "name": table_id}
    return out


def share_tables(driver: Driver, tables: Mapping[str, Mapping[str, Any]]) -> str:
    existing = {p["slug"]: str(p["id"]) for p in driver.call("GET", "/api/admin/data-packages")}
    if PACKAGE_SLUG not in existing:
        body = {"name": "Test A data layer", "slug": PACKAGE_SLUG, "description": "Test A's three tables."}
        existing[PACKAGE_SLUG] = str(driver.call("POST", "/api/admin/data-packages", json=body)["id"])
    package = existing[PACKAGE_SLUG]
    listed = driver.call("GET", f"/api/admin/data-packages/{package}")
    held = {str(t.get("table_id") or t.get("id")) for t in (listed or {}).get("tables") or []}
    for entry in tables.values():
        if entry["id"] not in held:
            driver.call("POST", f"/api/admin/data-packages/{package}/tables", json={"table_id": entry["id"]})
    driver.grant(driver.groups()[EVERYONE_GROUP], "data_package", package)
    return package


def load_metrics(
    driver: Driver, metrics: Sequence[Mapping[str, Any]], tables: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    ids = []
    for metric in metrics:
        source = str(metric["table_name"])
        table_id = str(tables[source]["id"])
        body = {**metric, "table_name": source, "sql": str(metric["sql"]).replace(f"FROM {source}", f"FROM {table_id}")}
        driver.call("POST", "/api/admin/metrics", json=body)
        ids.append(str(metric["id"]))
    return ids


def _database_env(instance_dir: Path) -> dict[str, str]:
    from dotenv import dotenv_values

    values = dotenv_values(instance_dir / "agnes.env")
    wanted = {k: str(values[k]) for k in ("DATABASE_URL", "DATA_DIR", "CONFIG_DIR") if values.get(k)}
    if "DATABASE_URL" not in wanted:
        raise CheckRefused(f"{instance_dir / 'agnes.env'} names no DATABASE_URL; start the bench stack first")
    return wanted


def load_memory(driver: Driver, items: Sequence[Mapping[str, Any]], instance_dir: Path) -> tuple[dict[str, str], int]:
    driver.configure({"corporate_memory_v2": {"enabled": True, "check_daily_budget_usd": 0}})
    domain_id = driver.ensure_domain(DOMAIN_SLUG, DOMAIN_DESCRIPTION)
    driver.grant(driver.groups()[EVERYONE_GROUP], "memory_domain", domain_id)
    os.environ.update(_database_env(instance_dir))
    from src.repositories import memory_items_repo

    listed = driver.call("GET", "/api/memory/items", params={"domain_id": domain_id, "status": "active", "limit": 100})
    have = {str(item["title"]): str(item["id"]) for item in (listed or {}).get("items") or []}
    repo = memory_items_repo()
    ids: dict[str, str] = {}
    created_now = 0
    for item in items:
        if str(item["title"]) in have:
            ids[str(item["title"])] = have[str(item["title"])]
            continue
        created = repo.create_item(
            item_id=new_item_id(),
            title=str(item["title"]),
            statement=str(item["statement"]),
            entities=[],
            scope="all",
            domain_ids=[domain_id],
            provenance=PROVENANCE,
            proposal_id=None,
            created_by="test-a",
        )
        ids[str(item["title"])] = str(created["id"])
        created_now += 1
    return ids, created_now


def _visible_count(driver: Driver, token: str, table_name: str) -> int:
    body = driver.admin.request(
        "POST", "/api/query", token=token, json={"sql": f"SELECT COUNT(*) AS n FROM {table_name}"}
    ).json()
    rows = body.get("rows") or body.get("data") or []
    first = rows[0]
    return int(first[0] if isinstance(first, list) else next(iter(first.values())))


def verify_layer(
    driver: Driver,
    lock: Lock,
    tables: Mapping[str, Mapping[str, Any]],
    items: Mapping[str, str],
    metric_ids: Sequence[str] = (),
) -> dict[str, Any]:
    people = driver.people()
    users = {u["email"]: u for u in load_company()["users"]}
    askers = sorted({str(c["asker"]) for c in lock_cases(lock)})
    missing = [a for a in askers if a not in people]
    if missing:
        raise CheckRefused(
            f"askers not provisioned on the stack: {', '.join(missing)}; run `run_eval load-build` first"
        )
    source = layer_tables(lock)
    wrong = []
    for asker in askers:
        readable = readable_by(users[asker])
        for name, entry in tables.items():
            want = len(visible_rows(source[name], readable))
            got = _visible_count(driver, people[asker].pat, str(entry["name"]))
            if got != want:
                wrong.append(f"{asker} sees {got} rows of {name}, not {want}")
        delivered = {str(i["id"]) for i in driver.bundle_items(people[asker])}
        absent = [title for title, item_id in items.items() if item_id not in delivered]
        if absent:
            wrong.append(f"{asker}'s memory lacks {len(absent)} items, such as {absent[0]!r}")
        listed = driver.admin.request("GET", "/api/metrics", token=people[asker].pat).json().get("metrics") or []
        hidden = sorted(set(metric_ids) - {str(m.get("id")) for m in listed})
        if hidden:
            wrong.append(f"{asker} can't see metrics {', '.join(hidden)}")
    if wrong:
        raise CheckRefused("the layer on the stack doesn't match the lock:\n" + "\n".join(wrong[:20]))
    return {"askers_checked": len(askers)}


def scope_layer(driver: Driver, lock: Lock, items: Sequence[tuple[str, str]]) -> list[str]:
    from scripts.eval.kinds import (
        GraphKind,
        configure_clone,
        differences,
        require_eval_agent,
        scope_body,
        session_token,
    )

    eval_agent = str(lock.raw["eval_agent"])
    answer_model = str(lock.raw["answer_model"])
    source = require_eval_agent(driver, eval_agent, model=answer_model)
    token = session_token(driver)
    changed = []
    scope = scope_body(source)
    held = {(r["item_type"], r["item_id"]) for r in scope["items"]}
    if not set(items) <= held:
        scope["items"] = [{"item_type": t, "item_id": i} for t, i in sorted(held | set(items))]
        driver.admin.request("PUT", f"/api/v1/agents/{source['id']}/scope", token=token, json=scope)
        source = agent_by_slug(driver, eval_agent) or source
        changed.append(eval_agent)
    for slug, mode in GraphKind.arms:
        clone = agent_by_slug(driver, slug)
        if clone is not None and differences(clone, source):
            configure_clone(driver, token, str(clone["id"]), source, {"graph_mode": mode})
            changed.append(slug)
    GraphKind().prepare(driver, eval_agent=eval_agent, answer_model=answer_model)
    return changed


def verify_agent_reach(driver: Driver, lock: Lock, items: Sequence[tuple[str, str]]) -> dict[str, Any]:
    from scripts.eval.kinds import GraphKind

    people = driver.people()
    askers = sorted({str(c["asker"]) for c in lock_cases(lock)})
    wrong = []
    for slug in (arm for arm, _ in GraphKind.arms):
        agent = agent_by_slug(driver, slug)
        if agent is None:
            continue
        for asker in askers:
            reach = driver.admin.request("GET", f"/api/v1/agents/{agent['id']}/reach", token=people[asker].pat).json()
            named = {(i.get("type"), i.get("id")) for area in reach.get("areas") or [] for i in area.get("items") or []}
            absent = [f"{t} {i}" for t, i in items if (t, i) not in named]
            if absent:
                wrong.append(f"{slug} as {asker} doesn't reach {', '.join(absent)}")
    if wrong:
        raise CheckRefused("the answering agents can't reach the layer:\n" + "\n".join(wrong[:20]))
    return {"agent_reach_checked": len(askers)}


def load_layer(lock_path: Path, base_url: str, instance_dir: Path) -> dict[str, Any]:
    lock = load_lock(lock_path)
    verify_lock(lock)
    if not has_layer(lock):
        raise CheckRefused(f"{lock.path} pins no data layer")
    driver, _ = connect(base_url, instance_dir)
    provision_company(driver)
    source = layer_tables(lock)
    tables = load_tables(driver, source)
    package = share_tables(driver, tables)
    metrics = yaml.safe_load(lock.file("metrics").read_text(encoding="utf-8"))
    items = yaml.safe_load(lock.file("memory").read_text(encoding="utf-8"))
    metric_ids = load_metrics(driver, metrics, tables)
    item_ids, created = load_memory(driver, items, instance_dir)
    checked = verify_layer(driver, lock, tables, item_ids, metric_ids)
    reach = [
        ("data_package", package),
        ("memory_domain", driver.ensure_domain(DOMAIN_SLUG, DOMAIN_DESCRIPTION)),
    ]
    scoped = scope_layer(driver, lock, reach)
    reached = verify_agent_reach(driver, lock, reach)
    return {
        "tables": {name: {**entry, "rows": len(source[name])} for name, entry in tables.items()},
        "package": package,
        "metrics": metric_ids,
        "memory_items": len(item_ids),
        "memory_items_created": created,
        **checked,
        "agents_changed": scoped,
        **reached,
    }
