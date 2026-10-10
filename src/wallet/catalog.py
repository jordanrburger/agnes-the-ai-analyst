from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.instance_config import get_value
from src.net.ssrf_safe_client import build_client
from src.wallet.networks import Network, network_for_caip2, network_for_v1_name
from src.wallet.storable import storable_json, storable_text

logger = logging.getLogger(__name__)

DEFAULT_DISCOVERY_URL = "https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources"
PAGE_SIZE = 1000
MAX_PAGES = 200
RUN_DEADLINE_S = 15 * 60
PAGE_TIMEOUT_S = 20.0
MAX_PAGE_BYTES = 20 * 1024 * 1024
MAX_RAW_BYTES = 16 * 1024
MAX_DESCRIPTION_CHARS = 4000
MAX_RESOURCE_CHARS = 2048
MAX_AMOUNT_CHARS = 78
CATALOG_SYNC_INTERVAL = timedelta(hours=1)


class CatalogError(Exception):
    pass


@dataclass(frozen=True)
class SyncReport:
    status: str
    pages: int
    items: int
    stored: int
    removed: int
    error: str | None = None


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def catalog_freshness(status: dict[str, Any] | None, now: datetime) -> tuple[bool, int]:
    interval = CATALOG_SYNC_INTERVAL
    last_success = (status or {}).get("last_success_at")
    stale = last_success is None or _utc(now) - _utc(last_success) > 2 * interval
    return stale, int(interval.total_seconds())


def _client() -> httpx.Client:
    return build_client(timeout=PAGE_TIMEOUT_S, follow_redirects=False, https_only=True)


def catalog_url() -> str:
    configured = get_value("wallet", "discovery_url", default=DEFAULT_DISCOVERY_URL)
    return configured.strip() if isinstance(configured, str) and configured.strip() else DEFAULT_DISCOVERY_URL


def _read_capped(response: httpx.Response, deadline: float | None = None) -> bytes:
    body = bytearray()
    for chunk in response.iter_bytes():
        if deadline is not None and time.monotonic() >= deadline:
            raise CatalogError("catalog sync passed its run deadline")
        body.extend(chunk)
        if len(body) > MAX_PAGE_BYTES:
            raise CatalogError("catalog page too large")
    return bytes(body)


def fetch_page(
    client: httpx.Client, url: str, offset: int, deadline: float | None = None
) -> tuple[list[Any], int | None]:
    params = {"type": "http", "limit": str(PAGE_SIZE), "offset": str(offset)}
    try:
        with client.stream("GET", url, params=params, headers={"Accept": "application/json"}) as response:
            if response.status_code != 200:
                raise CatalogError(f"catalog answered {response.status_code}")
            body = _read_capped(response, deadline)
    except httpx.HTTPError as exc:
        raise CatalogError(type(exc).__name__) from None
    try:
        data = json.loads(body)
    except ValueError:
        raise CatalogError("catalog is not JSON") from None
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise CatalogError("catalog has no items")
    pagination = data.get("pagination")
    total = pagination.get("total") if isinstance(pagination, dict) else None
    total = total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else None
    return items, total


def _atomic(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, str | int):
        return None
    text = str(value).strip()
    if len(text) > MAX_AMOUNT_CHARS or not (text.isascii() and text.isdigit()):
        return None
    amount = int(text)
    return amount if 0 < amount < 2**63 else None


def _text(value: Any) -> str | None:
    return storable_text(value) if isinstance(value, str) else None


def _method(item: dict) -> str:
    info: Any = item.get("extensions")
    for key in ("bazaar", "info", "input", "method"):
        info = info.get(key) if isinstance(info, dict) else None
    method = _text(info)
    return method.strip().upper()[:16] if method and method.strip() else "GET"


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _network(accept: dict) -> Network | None:
    name = accept.get("network")
    if not isinstance(name, str):
        return None
    return network_for_caip2(name) or network_for_v1_name(name)


def _raw(accept: dict, item: dict) -> str:
    extensions = item.get("extensions")
    bazaar = extensions.get("bazaar") if isinstance(extensions, dict) else None
    for candidate in ({"accept": accept, "bazaar": bazaar}, {"accept": accept}):
        text = json.dumps(storable_json(candidate))
        if len(text.encode()) <= MAX_RAW_BYTES:
            return text
    return "{}"


def catalog_rows(item: Any) -> list[dict[str, Any]]:
    if not isinstance(item, dict):
        return []
    resource = _text(item.get("resource"))
    if resource is None or not resource.startswith("https://") or len(resource) > MAX_RESOURCE_CHARS:
        return []
    accepts = item.get("accepts")
    best: dict[str, tuple[int, Network, dict]] = {}
    for accept in accepts if isinstance(accepts, list) else []:
        if not isinstance(accept, dict) or accept.get("scheme") != "exact":
            continue
        network = _network(accept)
        if network is None:
            continue
        asset = accept.get("asset")
        if not isinstance(asset, str) or asset.lower() != network.usdc.lower():
            continue
        pay_to = _text(accept.get("payTo"))
        amount = _atomic(accept.get("amount", accept.get("maxAmountRequired")))
        if amount is None or not pay_to:
            continue
        current = best.get(network.caip2)
        if current is None or amount < current[0]:
            best[network.caip2] = (amount, network, {**accept, "payTo": pay_to})
    description = (_text(item.get("description")) or "")[:MAX_DESCRIPTION_CHARS]
    method = _method(item)
    last_updated = _timestamp(item.get("lastUpdated"))
    rows = []
    for amount, network, accept in best.values():
        timeout = accept.get("maxTimeoutSeconds")
        rows.append(
            {
                "resource": resource,
                "method": method,
                "network": network.caip2,
                "description": description,
                "asset": network.usdc,
                "pay_to": accept["payTo"][:128],
                "scheme": "exact",
                "amount_atomic": amount,
                "max_timeout_s": timeout if isinstance(timeout, int) and 0 < timeout < 2**31 else None,
                "last_updated": last_updated,
                "raw": _raw(accept, item),
            }
        )
    return rows


def _safe_rows(item: Any) -> list[dict[str, Any]]:
    try:
        return catalog_rows(item)
    except (ValueError, TypeError, OverflowError):
        return []


def _fail(repo: Any, at: datetime, error: str, pages: int, items: int) -> SyncReport:
    logger.warning("wallet-catalog-sync: %s", error)
    try:
        repo.fail_x402_sync(at, error)
    except Exception:
        logger.exception("wallet-catalog-sync: could not record the failure")
    return SyncReport(status="failed", pages=pages, items=items, stored=0, removed=0, error=error)


def sync_catalog(repo: Any, now: datetime) -> SyncReport:
    url = catalog_url()
    pages = items_seen = 0
    complete = False
    deadline = time.monotonic() + RUN_DEADLINE_S
    try:
        with _client() as client:
            offset = 0
            while pages < MAX_PAGES:
                if time.monotonic() >= deadline:
                    return _fail(repo, now, "catalog sync passed its run deadline", pages, items_seen)
                items, total = fetch_page(client, url, offset, deadline)
                pages += 1
                rows = [row for item in items for row in _safe_rows(item)]
                repo.upsert_x402_services(rows, now)
                items_seen += len(items)
                offset += len(items)
                if total is not None and offset >= total:
                    complete = True
                    break
                if not items or (total is None and len(items) < PAGE_SIZE):
                    complete = total is None
                    break
    except CatalogError as exc:
        return _fail(repo, now, str(exc), pages, items_seen)
    except Exception as exc:  # noqa: BLE001
        return _fail(repo, now, type(exc).__name__, pages, items_seen)
    if not complete:
        return _fail(repo, now, "catalog not read to the end", pages, items_seen)
    if items_seen == 0:
        return _fail(repo, now, "catalog returned no items", pages, items_seen)
    removed, stored = repo.finish_x402_sync(now, now)
    return SyncReport(status="ok", pages=pages, items=items_seen, stored=stored, removed=removed)
