from collections.abc import Iterator
from typing import Any

CATEGORIES: dict[str, str] = {
    "data_apps": "allow",
    "tables": "allow",
    "jobs_routine": "allow",
    "knowledge": "allow",
    "semantic": "allow",
    "other_peoples_content": "ask",
    "ownership_transfers": "ask",
    "authority_graph": "ask",
    "accounts": "ask",
    "secrets_and_sign_in": "ask",
    "instance_config": "ask",
    "audit_trail": "ask",
    "deletes_and_purges": "ask",
    "other_admin": "ask",
}

CATEGORY_DESCRIPTIONS: dict[str, str] = {
    "data_apps": "creating, changing, starting and stopping hosted data apps",
    "tables": "editing table descriptions and metadata, and syncing tables",
    "jobs_routine": "starting and re-running routine background jobs",
    "knowledge": "corporate memory items, reviews and standing instructions",
    "semantic": "semantic models, certified queries and semantic checks",
    "other_peoples_content": "changing content that belongs to other people",
    "ownership_transfers": "handing the ownership of a resource to another person",
    "authority_graph": "groups, memberships, grants and access policies",
    "accounts": "creating, changing, deactivating and merging people and accounts",
    "secrets_and_sign_in": "vault secrets, tokens and sign-in configuration",
    "instance_config": "instance settings, connectors, sources and schedules",
    "audit_trail": "retention and handling of the audit trail",
    "deletes_and_purges": "deleting or purging data, and destructive maintenance",
    "other_admin": "every other admin write that has no category of its own",
}

POLICIES = ("allow", "ask", "deny")
RANK = {"deny": 0, "ask": 1, "allow": 2}

PROTECTED_CONFIG_KEYS: tuple[tuple[str, ...], ...] = (
    ("chat_admin_policy",),
    ("chat_admin_trust",),
    ("features", "chat_admin_writes"),
    ("features", "chat_admin_reads"),
    ("chat", "broker_admin_reads"),
    ("data_apps", "allow_same_origin"),
    ("auth", "allowed_domain"),
    ("features", "approval_levels"),
)


def _configured_policy(category: str) -> Any:
    from app.instance_config import get_value

    return get_value("chat_admin_policy", category, default=None)


def policy_for(category: str) -> str:
    from app.switches import switch_value

    raw = _configured_policy(category)
    if raw is not None and not (isinstance(raw, str) and raw.strip().lower() in POLICIES):
        return stricter(CATEGORIES[category], "ask")
    value = switch_value(f"chat_admin_policy_{category}")
    if isinstance(value, str) and value in POLICIES:
        return value
    return CATEGORIES[category]


def stricter(a: str, b: str) -> str:
    return a if RANK[a] <= RANK[b] else b


def _leaf_paths(node: Any, prefix: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    if isinstance(node, dict) and node:
        for key, child in node.items():
            yield from _leaf_paths(child, (*prefix, str(key)))
    else:
        yield prefix


def patch_touches_protected(sections: dict) -> bool:
    if not sections:
        return False
    for path in _leaf_paths(sections, ()):
        for protected in PROTECTED_CONFIG_KEYS:
            n = min(len(path), len(protected))
            if path[:n] == protected[:n]:
                return True
    return False
