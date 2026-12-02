from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException

logger = logging.getLogger(__name__)


def attached_knowledge_names(user_id: str, reachable: set[str]) -> dict[str, str]:
    from app.api.agents_builder_shared import _KNOWLEDGE_ITEM_TYPES, _decode
    from src.repositories import agents_repo, data_packages_repo, file_corpora_repo, memory_domains_repo

    try:
        repo = agents_repo()
        owned = repo.list_for_user(user_id)
        scope = repo.get_scope_for_agents([r["id"] for r in owned]) if owned else {}
    except Exception:
        logger.warning("agents page: could not read attached knowledge", exc_info=True)
        return {}
    attached: set[str] = set()
    for row in owned:
        attached.update(str(k) for k in _decode(row.get("knowledge"), []) or [])
        attached.update(
            str(i["item_id"]) for i in scope.get(row["id"], []) if i.get("item_type") in _KNOWLEDGE_ITEM_TYPES
        )
    names: dict[str, str] = {}
    for item_id in sorted(attached - reachable):
        for factory in (data_packages_repo, memory_domains_repo, file_corpora_repo):
            try:
                found = factory().get(item_id)
            except Exception:
                found = None
            if found:
                names[item_id] = str(found.get("name") or found.get("title") or item_id)
                break
    return names


def agent_template_prefill(template_id: str | None, user: dict) -> dict | None:
    template_id = (template_id or "").strip()
    if not template_id:
        return None
    from app.api.agents_builder_shared import _template_prefill

    try:
        return {"id": template_id, "fields": _template_prefill(template_id, user)}
    except HTTPException as exc:
        reason = {
            "template_not_found": "it is not available to you.",
            "entity_not_found": "it is not available to you.",
            "template_has_no_content": "it has no instructions yet.",
        }.get(str(exc.detail), "it could not be read.")
        return {"id": template_id, "error": reason}
    except Exception:
        logger.warning("agents page: template %s could not be read for prefill", template_id, exc_info=True)
        return {"id": template_id, "error": "it could not be read."}


def wallet_spending(user_id: str) -> dict[str, Any] | None:
    from app.switches import switch_value

    if not switch_value("wallet"):
        return None
    from src.repositories import RequiresPostgresBackend, wallet_repo
    from src.wallet.limits import day_bounds, month_bounds
    from src.wallet.units import atomic_to_usd

    try:
        repo = wallet_repo()
        allowance = repo.get_allowance(user_id)
        now = datetime.now(UTC)
        day_start, day_end = day_bounds(now)
        month_start, month_end = month_bounds(now)
        today = repo.usage_for(funding_user_id=user_id, since=day_start, until=day_end)
        month = repo.usage_for(funding_user_id=user_id, since=month_start, until=month_end)
    except RequiresPostgresBackend:
        return {"allowance": None, "available": False}
    except Exception:
        logger.warning("agents page: wallet allowance read failed for %s", user_id, exc_info=True)
        return {"allowance": None, "available": True}
    if allowance is None:
        return {"allowance": None, "available": True}
    return {
        "available": True,
        "allowance": {
            "daily_usd": atomic_to_usd(allowance["daily_atomic"]),
            "monthly_usd": atomic_to_usd(allowance["monthly_atomic"]),
            "frozen": bool(allowance["frozen"]),
            "spent_today_usd": atomic_to_usd(today.settled + today.outstanding),
            "spent_month_usd": atomic_to_usd(month.settled + month.outstanding),
        },
    }


def daily_spend_limit(app: Any, email: str) -> dict[str, Any] | None:
    raw_cap = getattr(getattr(app.state, "chat_config", None), "daily_anthropic_spend_usd", None)
    try:
        cap = float(raw_cap)
    except (TypeError, ValueError):
        return None
    if cap <= 0:
        return {"daily_cap_usd": 0.0, "spent_today_usd": None, "limit_reached": False, "as_of": None}
    spent: float | None = None
    as_of = datetime.now(UTC)
    repo = getattr(app.state, "chat_repo", None)
    if repo is not None and email:
        from app.chat import manager as chat_manager

        try:
            spent = chat_manager.daily_spend_usd(repo, email)
        except Exception:
            logger.warning("agents page: daily spend read failed for %s", email, exc_info=True)
    if email:
        from app.chat.config import daily_topup_usd

        cap += daily_topup_usd(email)
    if spent is None:
        return {"daily_cap_usd": cap, "spent_today_usd": None, "limit_reached": None, "as_of": None}
    return {
        "daily_cap_usd": cap,
        "spent_today_usd": round(spent, 2),
        "limit_reached": spent >= cap,
        "as_of": as_of.isoformat(timespec="seconds"),
    }
