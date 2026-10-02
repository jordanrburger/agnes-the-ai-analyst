from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.instance_config import get_value
from src.net.ssrf_safe_client import build_client
from src.wallet.networks import Network
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.units import atomic_to_usd

DEFAULT_DISCOVERY_URL = "https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources"
PAGE_SIZE = 100
MAX_PAGES = 5
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT_S = 5.0
CACHE_TTL_S = 600.0

_cache: dict[str, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()


@dataclass(frozen=True)
class Service:
    resource: str
    description: str
    method: str
    price_usd: str
    pay_to: str
    network: str
    scheme: str


class _CatalogError(Exception):
    pass


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _client() -> httpx.Client:
    return build_client(timeout=TIMEOUT_S, follow_redirects=False, https_only=True)


def _catalog_url() -> str:
    configured = get_value("wallet", "discovery_url", default=DEFAULT_DISCOVERY_URL)
    return configured.strip() if isinstance(configured, str) and configured.strip() else DEFAULT_DISCOVERY_URL


def _read_capped(response: httpx.Response) -> bytes:
    body = bytearray()
    for chunk in response.iter_bytes():
        body.extend(chunk)
        if len(body) > MAX_BYTES:
            raise _CatalogError("catalog page too large")
    return bytes(body)


def _fetch_page(client: httpx.Client, url: str, offset: int) -> list[dict]:
    params = {"type": "http", "limit": str(PAGE_SIZE), "offset": str(offset)}
    try:
        with client.stream("GET", url, params=params, headers={"Accept": "application/json"}) as response:
            if response.status_code != 200:
                raise _CatalogError(f"catalog answered {response.status_code}")
            body = _read_capped(response)
    except httpx.HTTPError as exc:
        raise _CatalogError(type(exc).__name__) from None
    try:
        data = json.loads(body)
    except ValueError:
        raise _CatalogError("catalog is not JSON") from None
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise _CatalogError("catalog has no items")
    return [item for item in items if isinstance(item, dict)]


def _load_catalog(url: str) -> list[dict]:
    items: list[dict] = []
    try:
        with _client() as client:
            for page in range(MAX_PAGES):
                try:
                    batch = _fetch_page(client, url, page * PAGE_SIZE)
                except _CatalogError:
                    if page == 0:
                        raise
                    break
                items.extend(batch)
                if len(batch) < PAGE_SIZE:
                    break
    except _CatalogError as exc:
        raise WalletRefused(Refusal.discovery_unavailable, str(exc)) from None
    except Exception as exc:  # noqa: BLE001
        raise WalletRefused(Refusal.discovery_unavailable, type(exc).__name__) from None
    return items


def _catalog() -> list[dict]:
    url = _catalog_url()
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(url)
        if cached is not None and now - cached[0] < CACHE_TTL_S:
            return cached[1]
    items = _load_catalog(url)
    with _cache_lock:
        _cache[url] = (time.monotonic(), items)
    return items


def _atomic(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, str | int):
        return None
    text = str(value).strip()
    if not text.isdigit():
        return None
    amount = int(text)
    return amount if amount > 0 else None


def _method(item: dict) -> str:
    info: Any = item.get("extensions")
    for key in ("bazaar", "info", "input", "method"):
        info = info.get(key) if isinstance(info, dict) else None
    return info.upper() if isinstance(info, str) and info.strip() else "GET"


def _service(item: dict, network: Network) -> tuple[int, Service] | None:
    resource = item.get("resource")
    if not isinstance(resource, str) or not resource.startswith("https://"):
        return None
    accepts = item.get("accepts")
    best: tuple[int, dict] | None = None
    for accept in accepts if isinstance(accepts, list) else []:
        if not isinstance(accept, dict) or accept.get("scheme") != "exact":
            continue
        if accept.get("network") not in (network.caip2, network.v1_name):
            continue
        asset = accept.get("asset")
        if not isinstance(asset, str) or asset.lower() != network.usdc.lower():
            continue
        pay_to = accept.get("payTo")
        amount = _atomic(accept.get("amount", accept.get("maxAmountRequired")))
        if amount is None or not isinstance(pay_to, str) or not pay_to:
            continue
        if best is None or amount < best[0]:
            best = (amount, accept)
    if best is None:
        return None
    amount, accept = best
    description = item.get("description")
    return amount, Service(
        resource=resource,
        description=description if isinstance(description, str) else "",
        method=_method(item),
        price_usd=atomic_to_usd(amount),
        pay_to=accept["payTo"],
        network=network.caip2,
        scheme="exact",
    )


def _matches(service: Service, words: list[str]) -> bool:
    haystack = f"{service.description} {service.resource}".lower()
    return all(word in haystack for word in words)


def discover(query: str, network: Network, max_price_atomic: int | None, limit: int) -> list[Service]:
    words = (query or "").lower().split()
    found: list[tuple[int, Service]] = []
    for item in _catalog():
        candidate = _service(item, network)
        if candidate is None:
            continue
        amount, service = candidate
        if max_price_atomic is not None and amount > max_price_atomic:
            continue
        if _matches(service, words):
            found.append(candidate)
    found.sort(key=lambda pair: (pair[0], pair[1].resource))
    return [service for _amount, service in found[: max(limit, 0)]]
