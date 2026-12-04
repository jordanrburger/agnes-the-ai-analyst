from __future__ import annotations

from typing import Any
from urllib.parse import quote

from client import Api, ApiError

ARTIFACT_PAGE = 200
ALREADY = (200, 201, 204, 409)
ARCHIVED_CHAT = "session_archived"


def switches(api: Api, world: dict[str, Any]) -> list[str]:
    api.post("/api/admin/server-config", {"sections": world["switches"]})
    return sorted(
        f"{section}.{key}={value}" for section, keys in world["switches"].items() for key, value in keys.items()
    )


def users(api: Api, world: dict[str, Any], invite: bool) -> dict[str, dict[str, Any]]:
    existing = {u["email"]: u for u in api.get("/api/users")}
    out: dict[str, dict[str, Any]] = {}
    for person in world["people"]:
        row = existing.get(person["email"]) or api.post(
            "/api/users",
            {"email": person["email"], "name": person["name"], "confirm_outside_domain": True, "send_invite": invite},
        )
        out[person["key"]] = row
    return out


def deactivate(api: Api, world: dict[str, Any], people: dict[str, dict[str, Any]]) -> int:
    made = 0
    for person in world["people"]:
        row = people[person["key"]]
        if person.get("active", True) or not row.get("active", True):
            continue
        api.post(f"/api/users/{row['id']}/deactivate")
        made += 1
    return made


def pin_chats(api: Api, world: dict[str, Any]) -> int:
    pinned = 0
    for chat_id in world["pinned_chats"]:
        try:
            api.put(f"/api/chat/sessions/{quote(chat_id)}/pin", {"pinned": True})
        except ApiError as exc:
            if exc.status != 409 or ARCHIVED_CHAT not in str(exc):
                raise
            continue
        pinned += 1
    return pinned


def groups(api: Api, world: dict[str, Any], people: dict[str, dict[str, Any]]) -> dict[str, str]:
    existing = {g["name"]: g["id"] for g in api.get("/api/admin/groups")}
    ids: dict[str, str] = {}
    for group in world["groups"]:
        ids[group["key"]] = (
            existing.get(group["name"])
            or api.post("/api/admin/groups", {"name": group["name"], "description": group["description"]})["id"]
        )
    for person in world["people"]:
        for key in person["groups"]:
            _join(api, ids[key], person["email"])
    return ids


def _join(api: Api, group_id: str, email: str) -> None:
    try:
        api.post(f"/api/admin/groups/{group_id}/members", {"email": email})
    except ApiError as exc:
        if exc.status != 409 or "already a member" not in str(exc):
            raise


def packages(api: Api, world: dict[str, Any], group_ids: dict[str, str]) -> dict[str, str]:
    existing = {p["slug"]: p["id"] for p in api.get("/api/admin/data-packages?limit=5000")}
    ids: dict[str, str] = {}
    for package in world["data_packages"]:
        ids[package["slug"]] = (
            existing.get(package["slug"])
            or api.post(
                "/api/admin/data-packages",
                {"name": package["name"], "slug": package["slug"], "description": package["description"]},
            )["id"]
        )
        for key in package["groups"]:
            api.post(
                "/api/admin/grants",
                {"group_id": group_ids[key], "resource_type": "data_package", "resource_id": ids[package["slug"]]},
                ok=ALREADY,
            )
    return ids


def tables(api: Api, world: dict[str, Any], package_ids: dict[str, str]) -> list[str]:
    for table in world["tables"]:
        if _exists(api, table["id"]):
            continue
        api.post(
            "/api/admin/register-table",
            {
                "name": table["id"],
                "source_type": "keboola",
                "bucket": table["bucket"],
                "source_table": table["id"],
                "query_mode": "local",
                "description": table["description"],
            },
            ok=ALREADY,
        )
    for table in world["tables"]:
        api.post(
            f"/api/admin/data-packages/{package_ids[table['package']]}/tables", {"table_id": table["id"]}, ok=ALREADY
        )
    return [t["id"] for t in world["tables"]]


def _exists(api: Api, table_id: str) -> bool:
    try:
        api.get(f"/api/catalog/tables/{table_id}")
        return True
    except ApiError:
        return False


def artifacts_by_title(api: Api, tag: str | None = None) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    offset = 0
    tagged = f"&tag={quote(tag)}" if tag else ""
    while True:
        page = api.get(f"/api/artifacts?view=all&include_trashed=false&limit={ARTIFACT_PAGE}&offset={offset}{tagged}")
        for row in page["data"]:
            found.setdefault(row["title"], row)
        offset += ARTIFACT_PAGE
        if offset >= page["total"]:
            return found


def _content(version: dict[str, Any]) -> dict[str, str]:
    return {"html": version["html"]} if "html" in version else {"markdown": version["markdown"]}


def artifact(api: Api, spec: dict[str, Any], existing: dict[str, dict[str, Any]]) -> str:
    row = existing.get(spec["title"])
    first = spec["versions"][0]
    body = {"title": spec["title"], "instance_audience": spec.get("audience", "everyone"), **_content(first)}
    artifact_id = row["id"] if row else api.post("/api/artifacts", body)["id"]
    published = api.get(f"/api/artifacts/{artifact_id}/versions")["data"]
    head = max(v["number"] for v in published)
    for version in spec["versions"][len(published) :]:
        api.post(
            f"/api/artifacts/{artifact_id}/versions",
            {"base_version": head, "title": spec["title"], "note": version["note"], **_content(version)},
        )
        head += 1
    if spec.get("tags"):
        api.put(f"/api/artifacts/{artifact_id}/tags", {"tags": spec["tags"]})
    return artifact_id


def space(api: Api, spec: dict[str, Any], ids: dict[str, str]) -> None:
    api.put(f"/api/artifacts/{ids[spec['key']]}/space", {"enabled": True})
    present = {m["id"] for m in api.get(f"/api/artifacts/{ids[spec['key']]}/space-members")["data"]}
    for position, key in enumerate(spec["members"]):
        if ids[key] not in present:
            api.put(f"/api/artifacts/{ids[spec['key']]}/space-members/{ids[key]}", {"position": position})


def artifacts(api: Api, world: dict[str, Any]) -> dict[str, str]:
    existing = artifacts_by_title(api)
    ids = {spec["key"]: artifact(api, spec, existing) for spec in world["artifacts"]}
    for spec in world["artifacts"]:
        if spec["kind"] == "space":
            space(api, spec, ids)
    return ids


def agents_by_slug(api: Api) -> dict[str, dict[str, Any]]:
    return {a["slug"]: a for a in api.get("/api/v1/agents/index")["agents"]}


def agent(api: Api, spec: dict[str, Any], existing: dict[str, dict[str, Any]]) -> dict[str, Any]:
    row = existing.get(spec["slug"]) or api.post(
        "/api/v1/agents",
        {"name": spec["name"], "slug": spec["slug"], "role": spec["role"], "instructions": spec["instructions"]},
    )
    schedules = {s["name"]: s["id"] for s in api.get(f"/api/v1/agents/{quote(spec['slug'])}/schedules")["data"]}
    ids: dict[str, str] = {}
    for schedule in spec["schedules"]:
        ids[schedule["key"]] = (
            schedules.get(schedule["name"])
            or api.post(
                f"/api/v1/agents/{quote(spec['slug'])}/schedules",
                {"name": schedule["name"], "schedule": schedule["schedule"], "prompt": schedule["prompt"]},
            )["id"]
        )
    return {"id": row["id"], "slug": spec["slug"], "schedules": ids}


def agents(api: Api, world: dict[str, Any]) -> dict[str, dict[str, Any]]:
    existing = agents_by_slug(api)
    return {spec["slug"]: agent(api, spec, existing) for spec in world["agents"]}


def memory_domains(api: Api, world: dict[str, Any]) -> dict[str, str]:
    existing = {d["slug"]: d["id"] for d in api.get("/api/admin/memory-domains")}
    for domain in world["memory_domains"]:
        if domain["slug"] not in existing:
            made = api.post(
                "/api/admin/memory-domains",
                {"name": domain["name"], "slug": domain["slug"], "description": domain["description"]},
            )
            existing[domain["slug"]] = made["id"]
    return {d["slug"]: existing[d["slug"]] for d in world["memory_domains"]}
