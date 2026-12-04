from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._seed import CLEANUP_OK_STATUSES, Seeder, SeedError

SERVER_CONFIG_PATH = "/api/admin/server-config"
OVERLAY_PATH = "/api/admin/server-config/overlay"

ConfigPath = tuple[str, ...]


def dotted(path: ConfigPath) -> str:
    return ".".join(path)


def nested(path: ConfigPath, value: Any) -> dict[str, Any]:
    body: Any = value
    for key in reversed(path):
        body = {key: body}
    return body


def post_sections(admin: RemoteClient, sections: dict[str, Any], *, confirm_danger: bool = False) -> httpx.Response:
    payload: dict[str, Any] = {"sections": sections}
    if confirm_danger:
        payload["confirm_danger"] = True
    return admin.post(SERVER_CONFIG_PATH, json=payload)


def server_config(admin: RemoteClient) -> dict[str, Any]:
    response = admin.get(SERVER_CONFIG_PATH)
    if response.status_code != 200:
        pytest.fail(f"cannot read server config; {brief(response)}", pytrace=False)
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


def feature_flags(admin: RemoteClient) -> dict[str, dict[str, Any]]:
    rows = server_config(admin).get("feature_flags") or []
    return {str(row.get("name")): row for row in rows if isinstance(row, dict)}


def agent_chat_setup_on(admin: RemoteClient) -> bool:
    return (feature_flags(admin).get("agent_chat_setup") or {}).get("effective") is True


def known_field(admin: RemoteClient, section: str, field: str) -> dict[str, Any]:
    fields = (server_config(admin).get("known_fields") or {}).get(section) or {}
    entry = fields.get(field)
    return entry if isinstance(entry, dict) else {}


def overlay_leaf(admin: RemoteClient, path: ConfigPath) -> tuple[bool, Any]:
    response = admin.get(OVERLAY_PATH)
    if response.status_code != 200:
        pytest.fail(f"cannot read the server-config overlay; {brief(response)}", pytrace=False)
    body = json_or_none(response) or {}
    if dotted(path) in (body.get("omitted_keys") or []):
        pytest.skip(f"overlay export omits {dotted(path)}; its prior value cannot be restored exactly")
    node: Any = body.get("sections") or {}
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return False, None
        node = node[key]
    return True, node


def merged_leaf(admin: RemoteClient, path: ConfigPath) -> Any:
    node: Any = server_config(admin).get("sections") or {}
    for key in path:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def skip_unless_restorable(admin: RemoteClient, path: ConfigPath) -> tuple[bool, Any]:
    present, value = overlay_leaf(admin, path)
    if not present and merged_leaf(admin, path) is not None:
        pytest.skip(
            f"{dotted(path)} is set below the overlay (static instance.yaml); restoring it would leave a null "
            "overlay leaf that masks that value (C7-005)"
        )
    return present, value


def restore_leaf(admin: RemoteClient, path: ConfigPath, present: bool, value: Any) -> httpx.Response:
    return post_sections(admin, nested(path, value if present else None), confirm_danger=True)


def restore_mismatch(
    admin: RemoteClient, path: ConfigPath, present: bool, value: Any, merged_before: Any
) -> str | None:
    now_present, now_value = overlay_leaf(admin, path)
    if now_value != value:
        return f"{dotted(path)}: value differs: overlay holds {now_value!r} after restore, expected {value!r}"
    if not present or now_present:
        return None
    merged_after = merged_leaf(admin, path)
    if merged_after == merged_before:
        return None
    return (
        f"{dotted(path)}: was a null leaf, now absent, "
        f"and merged value changed from {merged_before!r} to {merged_after!r}"
    )


@contextmanager
def preserved(admin: RemoteClient, *paths: ConfigPath) -> Iterator[dict[ConfigPath, tuple[bool, Any]]]:
    snapshot = {path: skip_unless_restorable(admin, path) for path in paths}
    merged_before = {path: merged_leaf(admin, path) for path in paths}
    try:
        yield snapshot
    finally:
        failures = []
        for path, (present, value) in snapshot.items():
            response = restore_leaf(admin, path, present, value)
            if response.status_code != 200:
                failures.append(f"{dotted(path)}: {brief(response)}")
                continue
            mismatch = restore_mismatch(admin, path, present, value, merged_before[path])
            if mismatch:
                failures.append(mismatch)
        if failures:
            pytest.fail("server config NOT restored: " + "; ".join(failures), pytrace=False)


def delete_action(client: RemoteClient, path: str) -> Callable[[], None]:
    def run() -> None:
        response = client.delete(path)
        if response.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(response))

    return run


def track(seeder: Seeder, label: str, client: RemoteClient, path: str) -> None:
    seeder.register_cleanup(label, delete_action(client, path))


def revoke_token(admin: RemoteClient, token_id: str) -> None:
    response = admin.delete(f"/auth/admin/tokens/{token_id}")
    if response.status_code not in CLEANUP_OK_STATUSES:
        pytest.fail(f"minted token {token_id} could not be revoked; {brief(response)}", pytrace=False)


def padded(prefix: str, length: int, fill: str) -> str:
    if len(prefix) >= length:
        raise ValueError(f"resource prefix is {len(prefix)} chars, too long for a {length}-char boundary value")
    return prefix + fill * (length - len(prefix))
