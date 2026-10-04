import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from src.net.ssrf_safe_client import build_client
from src.wallet.networks import Network
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.units import usd_to_atomic
from src.wallet.x402 import PaymentRequirement

MANIFEST_PATHS = ("/.well-known/x402", "/agent.json")
MANIFEST_MAX_BYTES = 256 * 1024
MANIFEST_TIMEOUT_S = 5.0


def canonical_origin(url: str) -> str:
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, TypeError, UnicodeError) as exc:
        raise ValueError("url must be an https url without credentials") from exc
    host = parsed.raw_host.decode("ascii").rstrip(".").lower()
    if parsed.scheme != "https" or not host or parsed.userinfo:
        raise ValueError("url must be an https url without credentials")
    if ":" in host:
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port is not None else ""
    return f"https://{host}{port}"


@dataclass(frozen=True)
class ManifestFacts:
    pay_to: str | None
    operator: str | None
    display_name: str | None
    max_per_call_atomic: int | None


def _read_capped(response: httpx.Response) -> bytes | None:
    body = bytearray()
    for chunk in response.iter_bytes():
        body.extend(chunk)
        if len(body) > MANIFEST_MAX_BYTES:
            return None
    return bytes(body)


def _fetch_one(client: httpx.Client, url: str) -> dict | None:
    try:
        with client.stream("GET", url, headers={"Accept": "application/json"}) as response:
            if response.status_code != 200:
                return None
            body = _read_capped(response)
    except Exception:  # noqa: BLE001
        return None
    if body is None:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def fetch_manifest(origin: str) -> dict | None:
    base = origin.rstrip("/")
    try:
        client = build_client(timeout=MANIFEST_TIMEOUT_S, follow_redirects=False, https_only=True)
    except Exception:  # noqa: BLE001
        return None
    with client:
        for path in MANIFEST_PATHS:
            manifest = _fetch_one(client, base + path)
            if manifest is not None:
                return manifest
    return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _usd_atomic(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return usd_to_atomic(Decimal(str(value)))
    except (InvalidOperation, ValueError):
        return None


def _max_tool_price(tools: Any) -> int | None:
    if not isinstance(tools, dict):
        return None
    prices = [
        price
        for tool in tools.values()
        if isinstance(tool, dict)
        for price in [_usd_atomic(tool.get("price_usd"))]
        if price is not None
    ]
    return max(prices) if prices else None


def manifest_facts(manifest: dict, network: Network) -> ManifestFacts:
    payment = manifest.get("payment")
    payment = payment if isinstance(payment, dict) else {}
    declared_network = payment.get("network")
    pay_to = _text(payment.get("payTo")) or _text(payment.get("pay_to"))
    if declared_network not in (None, network.caip2, network.key):
        pay_to = None
    max_call = _usd_atomic(payment.get("max_per_call_usd"))
    if max_call is None:
        max_call = _max_tool_price(manifest.get("tools"))
    return ManifestFacts(
        pay_to=pay_to,
        operator=_text(manifest.get("operator")),
        display_name=_text(manifest.get("service")),
        max_per_call_atomic=max_call,
    )


def check_payee(req: PaymentRequirement, facts: ManifestFacts) -> None:
    if facts.pay_to and facts.pay_to.lower() != req.pay_to.lower():
        raise WalletRefused(Refusal.payee_mismatch, "payee differs from the merchant manifest")
