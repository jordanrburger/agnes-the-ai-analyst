from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._config import MISSING_ENV_REASON, load_config
from tests.remote._seed import CATALOG_V2_PATH

EXIT_SAME = 0
EXIT_DIFFERENT = 1
EXIT_UNUSABLE = 2
SECTIONS = ("users", "groups", "grants", "collections", "packages", "tables")


class InventoryError(RuntimeError):
    pass


def _read(admin: Any, path: str, what: str, *, missing_ok: bool = True, **kwargs: Any) -> Any:
    response = admin.get(path, **kwargs)
    if response.status_code == 404 and missing_ok:
        return None
    if response.status_code != 200:
        raise InventoryError(f"{what}: {brief(response)}")
    return json_or_none(response)


def _user(admin: Any, entry: dict) -> dict | None:
    body = _read(admin, f"/api/users/{entry['id']}", f"user {entry['id']}")
    if not isinstance(body, dict):
        return None
    return {
        "email": body.get("email"),
        "active": body.get("active"),
        "is_admin": body.get("is_admin"),
        "role": body.get("role"),
        "groups": sorted(str(group.get("name")) for group in body.get("groups") or [] if isinstance(group, dict)),
    }


def _group(admin: Any, entry: dict) -> dict | None:
    body = _read(admin, f"/api/admin/groups/{entry['id']}", f"group {entry['id']}")
    if not isinstance(body, dict):
        return None
    members = _read(admin, f"/api/admin/groups/{entry['id']}/members", f"members of group {entry['id']}")
    return {
        "name": body.get("name"),
        "description": body.get("description"),
        "members": sorted(str(m.get("email")) for m in members or [] if isinstance(m, dict)),
    }


def _grants(admin: Any, entries: list[dict]) -> dict[str, dict | None]:
    listed: dict[str, dict] = {}
    for group_id in sorted({entry["group_id"] for entry in entries}):
        rows = _read(admin, "/api/admin/grants", f"grants of group {group_id}", params={"group_id": group_id})
        for row in rows or []:
            if isinstance(row, dict):
                listed[str(row.get("id"))] = row
    out: dict[str, dict | None] = {}
    for entry in entries:
        row = listed.get(entry["id"])
        out[entry["id"]] = (
            None
            if row is None
            else {
                "group_id": row.get("group_id"),
                "resource_type": row.get("resource_type"),
                "resource_id": row.get("resource_id"),
                "requirement": row.get("requirement"),
                "scope": row.get("scope"),
            }
        )
    return out


def _collection(admin: Any, entry: dict) -> dict | None:
    body = _read(admin, f"/api/collections/{entry['id']}", f"collection {entry['id']}")
    if not isinstance(body, dict):
        return None
    return {
        "name": body.get("name"),
        "slug": body.get("slug"),
        "visibility": body.get("visibility"),
        "files_total": body.get("files_total"),
    }


def _package(admin: Any, entry: dict) -> dict | None:
    body = _read(admin, f"/api/admin/data-packages/{entry['id']}", f"package {entry['id']}")
    if not isinstance(body, dict):
        return None
    return {
        "name": body.get("name"),
        "tables": sorted(str(t.get("id")) for t in body.get("tables") or [] if isinstance(t, dict)),
    }


def _tables(admin: Any, entries: list[dict]) -> dict[str, dict | None]:
    body = _read(admin, CATALOG_V2_PATH, "catalog", missing_ok=False)
    rows = (body or {}).get("tables") or []
    listed = {str(row.get("id")): row for row in rows if isinstance(row, dict)}
    return {
        entry["id"]: None if entry["id"] not in listed else {"name": listed[entry["id"]].get("name")}
        for entry in entries
    }


def read_inventory(admin: Any, seed: dict) -> dict[str, dict[str, dict | None]]:
    return {
        "users": {entry["id"]: _user(admin, entry) for entry in seed.get("users", [])},
        "groups": {entry["id"]: _group(admin, entry) for entry in seed.get("groups", [])},
        "grants": _grants(admin, seed.get("grants", [])),
        "collections": {entry["id"]: _collection(admin, entry) for entry in seed.get("collections", [])},
        "packages": {entry["id"]: _package(admin, entry) for entry in seed.get("packages", [])},
        "tables": _tables(admin, seed.get("tables", [])),
    }


def diff_inventories(before: dict, after: dict) -> list[str]:
    problems: list[str] = []
    for section in SECTIONS:
        old, new = before.get(section, {}), after.get(section, {})
        for key, record in old.items():
            if record is None:
                problems.append(f"{section} {key}: missing before the upgrade")
                continue
            current = new.get(key)
            if current is None:
                problems.append(f"{section} {key}: lost")
                continue
            for field_name in sorted(set(record) | set(current)):
                if record.get(field_name) != current.get(field_name):
                    problems.append(
                        f"{section} {key}: {field_name} changed {record.get(field_name)!r} -> "
                        f"{current.get(field_name)!r}"
                    )
    return problems


def _load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read back the objects named in a seed manifest (python -m tests.remote._seed --keep --out seed.json) "
            "and record the fields that must survive an upgrade, or diff two such recordings with "
            "'diff before.json after.json'. Reads AGNES_RC_URL and AGNES_RC_TOKEN. "
            "Diff exits 1 on a lost or changed object."
        )
    )
    parser.add_argument("--seed", help="seed manifest to read back")
    parser.add_argument("--out", help="where to write the inventory")
    parser.add_argument("diff", nargs="*", metavar="diff before.json after.json")
    args = parser.parse_args(argv)
    if args.diff:
        if args.diff[0] != "diff" or len(args.diff) != 3:
            parser.error("usage: diff before.json after.json")
        problems = diff_inventories(_load(args.diff[1]), _load(args.diff[2]))
        for line in problems:
            print(line)
        print(f"inventory diff: {len(problems)} lost or changed")
        return EXIT_DIFFERENT if problems else EXIT_SAME
    if not args.seed or not args.out:
        parser.error("--seed and --out are required")
    cfg = load_config()
    if not cfg.configured or cfg.base_url is None:
        print(f"inventory: {MISSING_ENV_REASON}", file=sys.stderr)
        return EXIT_UNUSABLE
    with RemoteClient(cfg.base_url, cfg.admin_token, cfg.http_timeout_s, label="admin") as admin:
        try:
            inventory = read_inventory(admin, _load(args.seed))
        except InventoryError as exc:
            print(f"inventory: {exc}", file=sys.stderr)
            return EXIT_UNUSABLE
    Path(args.out).write_text(json.dumps(inventory, indent=2, sort_keys=True), encoding="utf-8")
    return EXIT_SAME


if __name__ == "__main__":
    sys.exit(main())
