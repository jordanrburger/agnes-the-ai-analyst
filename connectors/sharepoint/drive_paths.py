from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

DRIVE_ROOT_PREFIX_RE = re.compile(r"^/drives/[^/]+/root:?")


def drive_relative_path(parent_reference: dict[str, Any], name: str) -> str:
    parent = str(parent_reference.get("path") or "")
    rel = DRIVE_ROOT_PREFIX_RE.sub("", parent).strip("/")
    return f"{rel}/{name}".strip("/") if rel else name.strip("/")


def nested_under(path: str, root: str) -> bool:
    return bool(path) and (path == root or path.startswith(root + "/"))


def under_prefix(path: str, prefixes: Sequence[str]) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes)


def scope_kind(source_scope_id: str) -> str:
    if "," in source_scope_id:
        return "site"
    if source_scope_id.startswith("b!"):
        return "drive"
    return "folder"


ITEM_REL_PATH_SELECT = "id,name,parentReference,root"


def item_rel_path_endpoint(drive_id: str, item_id: str) -> str:
    return f"/drives/{drive_id}/items/{item_id}"


class ItemPathUnavailable(ValueError):
    pass


def item_rel_path_from_body(body: dict[str, Any]) -> str:
    parent = body.get("parentReference") or {}
    if body.get("root") is not None or not parent.get("path"):
        raise ItemPathUnavailable(
            f"Graph returned no drive-relative parent path for item {body.get('id')!r}"
        )
    return drive_relative_path(parent, str(body.get("name") or ""))
