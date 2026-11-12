import base64
import binascii
import json
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from src.wallet.networks import Network, network_for_caip2, network_for_v1_name
from src.wallet.refusals import Refusal, WalletRefused

SCHEME_EXACT = "exact"
MAX_UINT256 = 2**256 - 1
MAX_AMOUNT_DIGITS = 78
SHOWN_OFFERS = 3
_PRINTABLE_TOKEN = re.compile(r"[A-Za-z0-9:._-]{1,64}")


@dataclass(frozen=True)
class PaymentRequirement:
    version: int
    scheme: str
    network: str
    asset: str
    pay_to: str
    amount: int
    max_timeout_s: int
    resource: str
    extra: Mapping[str, Any] = field(default_factory=dict)
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False)
    raw_resource: Any = field(default=None, compare=False)


@dataclass(frozen=True)
class TransferAuthorization:
    from_addr: str
    to: str
    value: int
    valid_after: int
    valid_before: int
    nonce: str


@dataclass(frozen=True)
class MerchantClaim:
    success: bool
    tx_hash: str | None
    network: str | None
    payer: str | None
    error: str | None


def _header(headers: Mapping[str, str], name: str) -> str | None:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


def _decode_b64_json(raw: str) -> Any:
    try:
        return json.loads(base64.b64decode(raw.strip(), validate=True))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None


def _unsupported(detail: str) -> WalletRefused:
    return WalletRefused(Refusal.unsupported_terms, detail)


def _positive_int(raw: Any) -> int:
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit():
        raise _unsupported("amount must be a positive integer string")
    if len(raw) > MAX_AMOUNT_DIGITS:
        raise _unsupported("amount is out of range")
    value = int(raw)
    if value <= 0:
        raise _unsupported("amount must be positive")
    if value > MAX_UINT256:
        raise _unsupported("amount is out of range")
    if raw != str(value):
        raise _unsupported("amount must be a canonical integer string")
    return value


def _resource_url(raw: Any) -> str:
    if isinstance(raw, Mapping):
        raw = raw.get("url")
    return raw if isinstance(raw, str) else ""


def _timeout(raw: Any) -> int:
    if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
        return raw
    return 60


def _normalize_network(name: Any) -> str:
    if not isinstance(name, str):
        raise _unsupported("network missing")
    known = network_for_v1_name(name)
    return known.caip2 if known is not None else name


def _requirement(version: int, item: Any, resource: str, raw_resource: Any = None) -> PaymentRequirement:
    if not isinstance(item, Mapping):
        raise _unsupported("malformed accepts entry")
    amount_raw = item.get("amount") if version == 2 else item.get("maxAmountRequired")
    extra = item.get("extra")
    asset = item.get("asset")
    pay_to = item.get("payTo")
    scheme = item.get("scheme")
    if not all(isinstance(v, str) and v for v in (asset, pay_to, scheme)):
        raise _unsupported("requirement is missing scheme, asset or payTo")
    return PaymentRequirement(
        version=version,
        scheme=scheme,
        network=_normalize_network(item.get("network")),
        asset=asset.lower(),
        pay_to=pay_to.lower(),
        amount=_positive_int(amount_raw),
        max_timeout_s=_timeout(item.get("maxTimeoutSeconds")),
        resource=resource or _resource_url(item.get("resource")),
        extra=dict(extra) if isinstance(extra, Mapping) else {},
        raw=dict(item),
        raw_resource=raw_resource,
    )


def parse_payment_required(headers: Mapping[str, str], body: bytes) -> list[PaymentRequirement]:
    header = _header(headers, "PAYMENT-REQUIRED")
    if header:
        doc = _decode_b64_json(header)
        version = 2
    else:
        try:
            doc = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            doc = None
        version = 1
    if not isinstance(doc, Mapping) or not isinstance(doc.get("accepts"), list):
        raise _unsupported("no x402 payment requirements in the response")
    if doc.get("x402Version") not in (None, version):
        raise _unsupported("unsupported x402 version")
    raw_resource = doc.get("resource") if version == 2 else None
    top_resource = _resource_url(raw_resource)
    reqs = [_requirement(version, item, top_resource, raw_resource) for item in doc["accepts"]]
    if not reqs:
        raise _unsupported("empty accepts list")
    return reqs


def select_requirement(reqs: list[PaymentRequirement], network: Network) -> PaymentRequirement:
    for r in reqs:
        if r.scheme == SCHEME_EXACT and r.network == network.caip2 and r.asset.lower() == network.usdc.lower():
            return r
    raise _unsupported(
        f"wallet pays {SCHEME_EXACT} USDC on {network.label} ({network.caip2}); merchant offered: {offered_terms(reqs)}"
    )


def _printable(value: str, fallback: str) -> str:
    return value if _PRINTABLE_TOKEN.fullmatch(value) else fallback


def _offer_text(req: PaymentRequirement) -> str:
    known = network_for_caip2(req.network)
    if known is None:
        where = _printable(req.network, "an unrecognized network")
        asset = "an unrecognized asset"
    else:
        where = f"{known.label} ({known.caip2})"
        asset = "USDC" if req.asset.lower() == known.usdc.lower() else "an unrecognized asset"
    return f"{_printable(req.scheme, 'an unrecognized scheme')} {asset} on {where}"


def offered_terms(reqs: list[PaymentRequirement]) -> str:
    offers = list(dict.fromkeys(_offer_text(r) for r in reqs))
    if not offers:
        return "nothing"
    shown = ", ".join(offers[:SHOWN_OFFERS])
    hidden = len(offers) - SHOWN_OFFERS
    return f"{shown} and {hidden} more" if hidden > 0 else shown


def _signed_payee(req: PaymentRequirement) -> str:
    raw = req.raw.get("payTo")
    return raw if isinstance(raw, str) and raw.lower() == req.pay_to else req.pay_to


def new_authorization(req: PaymentRequirement, from_addr: str, now: int, validity_s: int) -> TransferAuthorization:
    return TransferAuthorization(
        from_addr=from_addr,
        to=_signed_payee(req),
        value=req.amount,
        valid_after=now - 5,
        valid_before=now + min(validity_s, req.max_timeout_s),
        nonce="0x" + secrets.token_hex(32),
    )


def typed_data(auth: TransferAuthorization, token_name: str, token_version: str, network: Network) -> dict[str, Any]:
    return {
        "types": {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
                {"name": "verifyingContract", "type": "address"},
            ],
            "TransferWithAuthorization": [
                {"name": "from", "type": "address"},
                {"name": "to", "type": "address"},
                {"name": "value", "type": "uint256"},
                {"name": "validAfter", "type": "uint256"},
                {"name": "validBefore", "type": "uint256"},
                {"name": "nonce", "type": "bytes32"},
            ],
        },
        "primaryType": "TransferWithAuthorization",
        "domain": {
            "name": token_name,
            "version": token_version,
            "chainId": network.chain_id,
            "verifyingContract": network.usdc,
        },
        "message": {
            "from": auth.from_addr,
            "to": auth.to,
            "value": auth.value,
            "validAfter": auth.valid_after,
            "validBefore": auth.valid_before,
            "nonce": auth.nonce,
        },
    }


def _b64(obj: Any) -> str:
    return base64.b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode()


def payment_header(req: PaymentRequirement, auth: TransferAuthorization, signature: str) -> tuple[str, str]:
    inner = {
        "signature": signature,
        "authorization": {
            "from": auth.from_addr,
            "to": auth.to,
            "value": str(auth.value),
            "validAfter": str(auth.valid_after),
            "validBefore": str(auth.valid_before),
            "nonce": auth.nonce,
        },
    }
    if req.version == 2:
        doc = {"x402Version": 2}
        if req.raw_resource is not None:
            doc["resource"] = req.raw_resource
        doc["accepted"] = dict(req.raw)
        doc["payload"] = inner
        return "PAYMENT-SIGNATURE", _b64(doc)
    known = network_for_caip2(req.network)
    network = known.v1_name if known is not None else req.network
    doc = {"x402Version": 1, "scheme": req.scheme, "network": network, "payload": inner}
    return "X-PAYMENT", _b64(doc)


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def parse_merchant_claim(headers: Mapping[str, str]) -> MerchantClaim | None:
    raw = _header(headers, "PAYMENT-RESPONSE") or _header(headers, "X-PAYMENT-RESPONSE")
    if not raw:
        return None
    doc = _decode_b64_json(raw)
    if not isinstance(doc, Mapping) or not isinstance(doc.get("success"), bool):
        return None
    return MerchantClaim(
        success=doc["success"],
        tx_hash=_opt_str(doc.get("transaction")),
        network=_opt_str(doc.get("network")),
        payer=_opt_str(doc.get("payer")),
        error=_opt_str(doc.get("errorReason")),
    )


_TX_HASH = re.compile(r"0x[0-9a-fA-F]{64}")


@dataclass(frozen=True)
class SettlementMeta:
    success: bool
    tx_hash: str | None
    network: str | None


def _known_network(name: str | None) -> str | None:
    if name is None:
        return None
    if network_for_caip2(name) is None and network_for_v1_name(name) is None:
        return None
    return name


def settlement_meta(headers: Mapping[str, str]) -> SettlementMeta | None:
    claim = parse_merchant_claim(headers)
    if claim is None:
        return None
    tx_hash = claim.tx_hash if claim.tx_hash is not None and _TX_HASH.fullmatch(claim.tx_hash) else None
    return SettlementMeta(success=claim.success, tx_hash=tx_hash, network=_known_network(claim.network))
