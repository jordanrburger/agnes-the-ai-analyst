from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl

from app.instance_config import get_instance_brand_short, with_brand
from src.chat_admin_policy import CATEGORY_DESCRIPTIONS
from src.secret_masking import HIDDEN_FIELD_VALUE, is_credential_key, mask_credential_fields, mask_url_credentials

logger = logging.getLogger(__name__)

MAX_BODY_PREVIEW_BYTES = 16384
MAX_QUERY_PAIRS = 50
MAX_FIELD_CHARS = 200

CATEGORY_LABELS: dict[str, str] = {
    "data_apps": "data apps",
    "tables": "tables",
    "jobs_routine": "routine jobs",
    "knowledge": "knowledge",
    "semantic": "semantic layer",
    "other_peoples_content": "other people's content",
    "ownership_transfers": "ownership transfers",
    "authority_graph": "groups and access",
    "accounts": "accounts",
    "secrets_and_sign_in": "secrets and sign-in",
    "instance_config": "instance settings",
    "audit_trail": "audit trail",
    "deletes_and_purges": "deletes and purges",
    "other_admin": "other admin changes",
}

SECRET_CATEGORY_KEYS = frozenset(
    {
        "value",
        "key",
        "secret",
        "credentials",
        "private_key",
        "client_secret",
        "pat",
        "token",
        "password",
        "passphrase",
        "api_key",
        "apikey",
        "bearer",
        "authorization",
    }
)
SECRET_ROUTE_WORDS = ("key", "token", "secret", "password", "credential", "passphrase")
SECRET_ROUTES = frozenset(
    {
        "PUT /api/admin/ops-export/token",
    }
)
_PLACEHOLDER_RE = re.compile(r"\{[^}]*\}")

POLICY_LINE = "Your administrator asks for confirmation for this kind of change."
OWN_REACH_LINE = "This change would widen what this chat itself can reach."
CHECK_FAILED_LINE = "{brand} could not check this change against the conversation, so it asks first."
BODY_UNPARSED_LINE = "{brand} could not read the body of this request, so it asks first."
AUTHORITY_LINE = "This needs your admin rights."
NOTHING_CHANGES_LINE = "Nothing changes until you run it."

SOURCE_KIND_PHRASES: dict[str, str] = {
    "web": "a web page",
    "mail": "an email",
    "search": "a web search",
    "connector": "a connector",
    "bash": "a command",
    "unknown": "an unclassified source",
    "cap": "an earlier read",
}


def category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category) or CATEGORY_DESCRIPTIONS.get(category) or category.replace("_", " ")


def _clip(value: Any, limit: int = MAX_FIELD_CHARS) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _json_body(held: Any) -> Any:
    if not held.body:
        return None
    try:
        return json.loads(held.body)
    except (ValueError, UnicodeDecodeError):
        return None


def _describe_data_app(held: Any) -> str | None:
    body = _json_body(held)
    if not isinstance(body, dict) or not body.get("name") or not body.get("slug"):
        return None
    return f'Create the data app "{_clip(body["name"])}" ({_clip(body["slug"])}).'


def _describe_register_table(held: Any) -> str | None:
    body = _json_body(held)
    if not isinstance(body, dict):
        return None
    ident = body.get("id") or body.get("name")
    return f"Register the table {_clip(ident)}." if ident else None


def _person_label(user_id: str) -> str | None:
    from src import repositories

    person = repositories.users_repo().get_by_id(user_id)
    if not person:
        return None
    name = person.get("name")
    email = person.get("email")
    if name and email:
        return f"{_clip(name)} ({_clip(email)})"
    return _clip(email or name) if (email or name) else None


def _describe_transfer(held: Any) -> str | None:
    from src import repositories

    body = _json_body(held)
    agent_id = (held.path_params or {}).get("agent_id")
    if not isinstance(body, dict) or not agent_id or not body.get("new_owner_user_id"):
        return None
    agent = repositories.agents_repo().get_by_id(agent_id)
    new_owner = _person_label(str(body["new_owner_user_id"]))
    if not agent or not agent.get("name") or not new_owner:
        return None
    return f'Move the agent "{_clip(agent["name"])}" to {new_owner}.'


DESCRIBERS: dict[str, Callable[[Any], str | None]] = {
    "POST /api/data-apps": _describe_data_app,
    "POST /api/admin/register-table": _describe_register_table,
    "POST /api/admin/agents/{agent_id}/transfer-ownership": _describe_transfer,
}


def _summary(held: Any, route_template: str) -> str:
    describer = DESCRIBERS.get(route_template)
    if describer is not None:
        try:
            text = describer(held)
        except Exception:
            logger.warning("admin change describer failed for %s", route_template, exc_info=True)
            text = None
        if text:
            return text
    return f"Make an admin change: {route_template}"


def _count_fields(value: Any) -> int:
    if isinstance(value, dict):
        return len(value)
    if isinstance(value, list):
        return len(value)
    return 1


def _hide_keys(node: Any, keys: frozenset[str]) -> tuple[Any, int]:
    if isinstance(node, dict):
        out: dict[Any, Any] = {}
        hidden = 0
        for key, child in node.items():
            if isinstance(key, str) and key.lower().replace("-", "_") in keys and not isinstance(child, (dict, list)):
                out[key] = HIDDEN_FIELD_VALUE
                hidden += 1
                continue
            masked, count = _hide_keys(child, keys)
            out[key] = masked
            hidden += count
        return out, hidden
    if isinstance(node, list):
        items = [_hide_keys(child, keys) for child in node]
        return [item for item, _ in items], sum(count for _, count in items)
    return node, 0


def _is_secret_route(route_template: str, category: str) -> bool:
    if category == "secrets_and_sign_in" or route_template in SECRET_ROUTES:
        return True
    words = re.split(r"[^a-z0-9]+", _PLACEHOLDER_RE.sub("", route_template).lower())
    return any(word in SECRET_ROUTE_WORDS for word in words)


def _body_preview(held: Any, category: str, route_template: str) -> tuple[str | None, bool, int, int]:
    if not held.body:
        return None, False, 0, 0
    parsed = _json_body(held)
    if parsed is None:
        return None, False, 0, 0
    masked, hidden = mask_credential_fields(parsed)
    if _is_secret_route(route_template, category):
        masked, extra = _hide_keys(masked, SECRET_CATEGORY_KEYS)
        hidden += extra
    text = json.dumps(masked, indent=2, ensure_ascii=False, sort_keys=True)
    raw = text.encode("utf-8")
    truncated = len(raw) > MAX_BODY_PREVIEW_BYTES
    if truncated:
        text = raw[:MAX_BODY_PREVIEW_BYTES].decode("utf-8", errors="ignore")
    return text, truncated, _count_fields(parsed), hidden


def _query_preview(raw_query: str) -> list[list[str]]:
    pairs: list[list[str]] = []
    for name, value in parse_qsl(raw_query or "", keep_blank_values=True)[:MAX_QUERY_PAIRS]:
        if is_credential_key(name):
            pairs.append([_clip(name, 80), HIDDEN_FIELD_VALUE])
            continue
        pairs.append([_clip(name, 80), _clip(mask_url_credentials(value)[0])])
    return pairs


def _source_phrase(kind: str, label: str) -> str:
    phrase = SOURCE_KIND_PHRASES.get(kind, "an outside source")
    return f"{phrase} ({_clip(label, 80)})" if label else phrase


def _time_text(value: Any) -> str:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return ""
    if not isinstance(value, datetime):
        return ""
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc)
    return value.strftime("%H:%M UTC")


def ask_reason_lines(ask_reason: dict | None) -> list[str]:
    if not isinstance(ask_reason, dict):
        return []
    lines: list[str] = []
    if ask_reason.get("policy"):
        lines.append(POLICY_LINE)
    if ask_reason.get("check_failed"):
        lines.append(with_brand(CHECK_FAILED_LINE))
    if ask_reason.get("body_unparsed"):
        lines.append(with_brand(BODY_UNPARSED_LINE))
    taint = ask_reason.get("taint") or []
    if taint:
        sources = ", ".join(
            _source_phrase(str(t.get("source_kind", "")), str(t.get("source_label", ""))) for t in taint
        )
        lines.append(f"This conversation read content from outside {get_instance_brand_short()}: {sources}.")
    shown: set[tuple[str, str]] = set()
    for item in ask_reason.get("outside_values") or []:
        value = _clip(item.get("value", ""))
        origin = _source_phrase(str(item.get("source_kind", "")), str(item.get("source_label", "")))
        if (value, origin) in shown:
            continue
        shown.add((value, origin))
        when = _time_text(item.get("first_seen_at"))
        suffix = f" at {when}" if when else ""
        lines.append(f"{value} first appeared in content from outside {get_instance_brand_short()}: {origin}{suffix}.")
    if ask_reason.get("own_reach"):
        lines.append(OWN_REACH_LINE)
    return lines


def build_preview(
    *,
    held: Any,
    route_template: str,
    category: str,
    ask_reason: dict | None,
    initiator: str,
    tool_name: str | None,
    digest: str,
    expires_at: datetime | None,
    identical_ran_at: datetime | None,
    admin_authority: str | None = None,
    keep_body: bool = True,
) -> dict[str, Any]:
    body, body_truncated, body_fields, hidden_fields = (
        _body_preview(held, category, route_template) if keep_body else (None, False, 0, 0)
    )
    authority = AUTHORITY_LINE
    if admin_authority:
        authority = f"This needs your admin rights ({admin_authority} comes from your admin role)."
    if expires_at is not None:
        authority = f"{authority} {NOTHING_CHANGES_LINE}"
    asked_by = f"the chat's {tool_name} tool" if initiator == "tool" and tool_name else "a command in the chat"
    return {
        "summary": _summary(held, route_template),
        "category": category,
        "category_label": category_label(category),
        "why": ask_reason_lines(ask_reason),
        "authority": authority,
        "asked_by": asked_by,
        "method": held.method,
        "path": held.path,
        "route": route_template,
        "digest": digest,
        "expires_at": expires_at.isoformat() if expires_at is not None else None,
        "query": _query_preview(held.raw_query),
        "body": body,
        "body_truncated": body_truncated,
        "body_fields": body_fields,
        "hidden_fields": hidden_fields,
        "identical_ran_at": identical_ran_at.isoformat() if identical_ran_at is not None else None,
    }
