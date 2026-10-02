from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from eth_account import Account
from eth_account.messages import encode_typed_data
from starlette.requests import Request
from starlette.responses import Response

from src.wallet.networks import BASE_SEPOLIA
from tests.wallet.fake_chain import TOKEN_NAME, TOKEN_VERSION

MERCHANT_ORIGIN = "https://merchant.test"
MERCHANT_PAY_TO = "0x209693Bc6afc0C5328bA36FaF03C514EF312287C"
SETTLE_TX = "0x" + "77" * 32


def _b64(doc: Any) -> str:
    return base64.b64encode(json.dumps(doc, separators=(",", ":")).encode()).decode()


def _unb64(raw: str) -> Any:
    return json.loads(base64.b64decode(raw))


@dataclass
class PaidRequest:
    header_name: str
    header_value: str
    nonce: str | None
    payer: str | None
    valid: bool
    reason: str


@dataclass
class FakeMerchant:
    version: int = 2
    price_atomic: int = 250_000
    pay_to: str = MERCHANT_PAY_TO
    asset: str = BASE_SEPOLIA.usdc
    network: str | None = None
    chain_id: int = BASE_SEPOLIA.chain_id
    scheme: str = "exact"
    max_timeout_s: int = 60
    token_name: str = TOKEN_NAME
    token_version: str = TOKEN_VERSION
    body: bytes = b'{"answer": 42}'
    free_paths: set[str] = field(default_factory=lambda: {"/free"})
    redirect_paths: set[str] = field(default_factory=lambda: {"/redirect"})
    paid_script: list[str] = field(default_factory=list)
    manifest: dict[str, Any] | None = None
    requests: list[dict[str, Any]] = field(default_factory=list)
    paid: list[PaidRequest] = field(default_factory=list)
    manifest_fetches: int = 0

    def _network(self) -> str:
        if self.network is not None:
            return self.network
        return BASE_SEPOLIA.caip2 if self.version == 2 else BASE_SEPOLIA.v1_name

    def _accepts(self, resource: str) -> dict[str, Any]:
        item: dict[str, Any] = {
            "scheme": self.scheme,
            "network": self._network(),
            "asset": self.asset,
            "payTo": self.pay_to,
            "maxTimeoutSeconds": self.max_timeout_s,
            "extra": {"name": self.token_name, "version": self.token_version},
        }
        if self.version == 2:
            item["amount"] = str(self.price_atomic)
        else:
            item["maxAmountRequired"] = str(self.price_atomic)
            item["resource"] = resource
        return item

    def _payment_required(self, resource: str, error: str | None = None) -> Response:
        if self.version == 2:
            doc: dict[str, Any] = {
                "x402Version": 2,
                "resource": {"url": resource},
                "accepts": [self._accepts(resource)],
            }
            if error:
                doc["error"] = error
            return Response(b"{}", status_code=402, headers={"PAYMENT-REQUIRED": _b64(doc)})
        doc = {"x402Version": 1, "accepts": [self._accepts(resource)], "error": error or ""}
        return Response(json.dumps(doc).encode(), status_code=402, media_type="application/json")

    def fetch_manifest(self, origin: str) -> dict[str, Any] | None:
        self.manifest_fetches += 1
        return self.manifest if origin == MERCHANT_ORIGIN else None

    def _typed(self, auth: dict[str, Any]) -> dict[str, Any]:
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
                "name": self.token_name,
                "version": self.token_version,
                "chainId": self.chain_id,
                "verifyingContract": self.asset,
            },
            "message": {
                "from": auth["from"],
                "to": auth["to"],
                "value": int(auth["value"]),
                "validAfter": int(auth["validAfter"]),
                "validBefore": int(auth["validBefore"]),
                "nonce": auth["nonce"],
            },
        }

    def _verify(self, name: str, raw: str) -> PaidRequest:
        try:
            doc = _unb64(raw)
            payload = doc["payload"]
            auth = payload["authorization"]
            signature = payload["signature"]
        except (ValueError, KeyError, TypeError):
            return PaidRequest(name, raw, None, None, False, "malformed")
        nonce = auth.get("nonce")
        expected_version = 2 if name.upper() == "PAYMENT-SIGNATURE" else 1
        if doc.get("x402Version") != expected_version or doc.get("x402Version") != self.version:
            return PaidRequest(name, raw, nonce, None, False, "version")
        if self.version == 2:
            accepted = doc.get("accepted") or {}
            if accepted.get("payTo") != self.pay_to or accepted.get("amount") != str(self.price_atomic):
                return PaidRequest(name, raw, nonce, None, False, "accepted mismatch")
        elif doc.get("network") != self._network() or doc.get("scheme") != self.scheme:
            return PaidRequest(name, raw, nonce, None, False, "terms mismatch")
        if auth.get("to", "").lower() != self.pay_to.lower() or int(auth.get("value", 0)) != self.price_atomic:
            return PaidRequest(name, raw, nonce, None, False, "authorization terms")
        if int(auth["validBefore"]) <= int(time.time()):
            return PaidRequest(name, raw, nonce, None, False, "expired")
        try:
            payer = Account.recover_message(encode_typed_data(full_message=self._typed(auth)), signature=signature)
        except Exception:  # noqa: BLE001
            return PaidRequest(name, raw, nonce, None, False, "bad signature")
        if payer.lower() != str(auth["from"]).lower():
            return PaidRequest(name, raw, nonce, payer, False, "signer is not payer")
        return PaidRequest(name, raw, nonce, payer, True, "")

    def _settled(self, paid: PaidRequest, claim: bool) -> Response:
        headers = {"content-type": "application/octet-stream"}
        if claim:
            doc = {"success": True, "transaction": SETTLE_TX, "network": self._network(), "payer": paid.payer}
            headers["PAYMENT-RESPONSE" if self.version == 2 else "X-PAYMENT-RESPONSE"] = _b64(doc)
        return Response(self.body, status_code=200, headers=headers)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        request = Request(scope, receive)
        body = await request.body()
        self.requests.append(
            {
                "method": request.method,
                "path": request.url.path,
                "headers": dict(request.headers),
                "body": body,
            }
        )
        response = self._respond(request)
        await response(scope, receive, send)

    def _respond(self, request: Request) -> Response:
        path = request.url.path
        if path in self.free_paths:
            return Response(self.body, status_code=200)
        if path in self.redirect_paths:
            return Response(b"", status_code=302, headers={"location": "https://elsewhere.test/x"})
        resource = str(request.url)
        name = "PAYMENT-SIGNATURE" if "payment-signature" in request.headers else "X-PAYMENT"
        raw = request.headers.get(name)
        if raw is None:
            return self._payment_required(resource)
        paid = self._verify(name, raw)
        self.paid.append(paid)
        if not paid.valid:
            return self._payment_required(resource, paid.reason)
        outcome = self.paid_script.pop(0) if self.paid_script else "ok"
        if outcome == "timeout":
            raise httpx.ReadTimeout("fake merchant timed out")
        if outcome == "crash":
            raise RuntimeError("fake merchant crash")
        if outcome == "error500":
            return Response(b"boom", status_code=500)
        if outcome == "reject402":
            return self._payment_required(resource, "settlement failed")
        return self._settled(paid, claim=outcome != "ok_no_claim")

    def client(self, timeout: float = 30.0) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self), timeout=timeout, follow_redirects=False)
