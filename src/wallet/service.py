from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol
from urllib.parse import parse_qs, urlsplit

import httpx

from app.coordination import CoordinationUnavailable, coordination
from app.instance_config import get_value
from src.net.ssrf_safe_client import SSRFRejected, build_async_client
from src.wallet import access_adapters
from src.wallet.access_network import credential_scope
from src.wallet.chain import ChainUnavailable
from src.wallet.funding import NO_FUNDING, FundingDecision, resolve_funding
from src.wallet.limits import ReservationSettings, first_violation, month_bounds, per_purchase_checks
from src.wallet.merchants import canonical_origin, check_payee, manifest_facts
from src.wallet.networks import BASE_SEPOLIA, Network, network_for
from src.wallet.refusals import NO_BUDGET_DETAIL, Refusal, WalletRefused
from src.wallet.settings import (
    AuthorizationCeilingInvalid,
    authorization_ceiling_seconds,
    authorization_ceiling_view,
)
from src.wallet.signer import SignerMismatch
from src.wallet.units import atomic_to_usd, usd_to_atomic
from src.wallet.x402 import (
    PaymentRequirement,
    new_authorization,
    parse_merchant_claim,
    parse_payment_required,
    payment_header,
    select_requirement,
    settlement_meta,
)

MAX_REQUEST_BODY = 1024 * 1024
MAX_RESPONSE_BODY = 10 * 1024 * 1024
MAX_PAYMENT_HEADER = 16 * 1024
MAX_SEND_ATTEMPTS = 3
MANIFEST_MAX_AGE = timedelta(days=1)
RECENT_PURCHASES = 10
STRIPPED_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "payment-signature",
        "x-payment",
        "x-payment-response",
        "payment-response",
        "host",
        "content-length",
        "transfer-encoding",
        "connection",
    }
)
MERCHANT_NOTICE_RECIPIENTS = {"grant": "wallet"}
SIGNING_UNAVAILABLE = "signing_unavailable"
SIGN_FAILED = "sign_failed"
SWITCHED_NOTICE = (
    "Your own Spending Mandate for this agent has expired or was revoked; this purchase was paid from"
    " {payer}'s shared budget."
)
ACCESS_MEDIA_TYPES = frozenset({"application/json", "text/plain"})


class MerchantUnreachable(Exception):
    pass


class InvalidPurchaseRequest(ValueError):
    pass


@dataclass(frozen=True)
class Spender:
    agent_id: str
    session_id: str | None
    spender_user_id: str
    funding: FundingDecision | None = field(default=None, compare=False)


@dataclass(frozen=True)
class PurchaseRequest:
    url: str
    method: str
    body: bytes | None
    headers: dict[str, str]
    max_amount_usd: str
    purpose: str
    expected_deliverable: str
    idempotency_key: str
    quote_only: bool = False
    kind: Literal["fetch", "access"] = "fetch"
    access_fingerprint: str | None = None
    access_credential_id: str | None = None
    access_operation_token: str | None = None


@dataclass(frozen=True)
class AccessResponseMeta:
    status: int | None
    media_type: str
    body_length: int
    body_sha256: str | None


class AccessCapture(Protocol):
    def capture(self, purchase_id: str, status: int | None, body: bytes | None) -> None: ...


@dataclass(frozen=True)
class _Access:
    capture: AccessCapture
    credential_id: str
    operation_token: str = field(repr=False)


@dataclass(frozen=True)
class PurchaseQuote:
    amount_usd: str
    merchant: dict[str, Any]
    pay_to: str
    network: str
    asset: str
    resource: str
    funding: dict[str, Any] | None = None


@dataclass(frozen=True)
class PurchaseOutcome:
    paid: bool
    purchase_id: str | None
    amount_usd: str | None
    merchant: dict[str, Any] | None
    status: int | None
    headers: dict[str, str]
    body: bytes | None
    truncated: bool
    state: str | None
    response_available: bool = True
    refusal: Refusal | None = None
    meta: AccessResponseMeta | None = None
    funding: dict[str, Any] | None = None


@dataclass(frozen=True)
class _Prepared:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None
    sha256: str


@dataclass(frozen=True)
class _Response:
    status: int | None
    headers: dict[str, str]
    body: bytes | None
    truncated: bool


_NO_RESPONSE = _Response(None, {}, None, False)


def _fingerprint(method: str, url: str, headers: dict[str, str], body: bytes | None) -> str:
    doc = {
        "method": method,
        "url": url,
        "headers": sorted([k, v] for k, v in headers.items()),
        "body": base64.b64encode(body or b"").decode(),
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def access_fingerprint(
    *,
    adapter: str,
    amount_atomic: int,
    renew_access_id: str | None,
    share_everyone: bool,
    group_ids: Iterable[str],
) -> str:
    doc = {
        "kind": "access",
        "adapter": adapter,
        "amount_atomic": amount_atomic,
        "renew_access_id": renew_access_id,
        "share_everyone": share_everyone,
        "group_ids": sorted(set(group_ids)),
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def funding_view(decision: FundingDecision, repo: Any) -> dict[str, Any]:
    view: dict[str, Any] = {"source": decision.source}
    if decision.source == "shared" and decision.payer_user_id:
        view["payer_name"] = repo.person_label(decision.payer_user_id)
    if decision.switched_from is not None:
        view["switched_from"] = decision.switched_from
        view["notice"] = SWITCHED_NOTICE.format(payer=view.get("payer_name") or "the agent owner")
    return view


def stored_funding_view(row: dict[str, Any], repo: Any) -> dict[str, Any]:
    shared = row["spent_by_user_id"] != row["funding_user_id"]
    view: dict[str, Any] = {"source": "shared" if shared else "own"}
    if shared:
        view["payer_name"] = repo.person_label(row["funding_user_id"])
    return view


def _media_type(headers: dict[str, str]) -> str:
    value = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return value if value in ACCESS_MEDIA_TYPES else "other"


def _access_meta(response: _Response) -> AccessResponseMeta:
    body = response.body
    return AccessResponseMeta(
        status=response.status,
        media_type=_media_type(response.headers),
        body_length=len(body) if body is not None else 0,
        body_sha256=hashlib.sha256(body).hexdigest() if body is not None else None,
    )


def _check_access_fields(req: PurchaseRequest, capture: AccessCapture | None) -> None:
    linked = (req.access_fingerprint, req.access_credential_id, req.access_operation_token)
    if req.kind == "access":
        if not _is_exact_purchase_url(req.url):
            raise InvalidPurchaseRequest("an access purchase goes to an Access Adapter purchase URL")
        if req.quote_only:
            return
        if not all(linked):
            raise InvalidPurchaseRequest("an access purchase needs its fingerprint, credential and operation token")
        if capture is None:
            raise InvalidPurchaseRequest("an access purchase needs a capture")
        return
    if req.kind != "fetch" or any(linked) or capture is not None:
        raise InvalidPurchaseRequest("only an access purchase carries access fields or a capture")


def _is_exact_purchase_url(url: str) -> bool:
    amounts = parse_qs(urlsplit(url).query).get("amount", [])
    if len(amounts) != 1 or not (amounts[0].isascii() and amounts[0].isdigit()):
        return False
    atomic = int(amounts[0]) * access_adapters.ATOMIC_PER_USD
    for adapter in access_adapters.ADAPTERS.values():
        try:
            if adapter.purchase_url(atomic) == url:
                return True
        except WalletRefused:
            continue
    return False


def _adapter_for_url(url: str) -> access_adapters.AccessAdapter | None:
    return next((a for a in access_adapters.ADAPTERS.values() if a.matches_purchase_url(url)), None)


def validate_purchase_request(req: PurchaseRequest) -> int | None:
    method = req.method.strip().upper()
    if not method.isalpha():
        raise InvalidPurchaseRequest("method must be an HTTP method name")
    try:
        canonical_origin(req.url)
        return _caller_cap(req)
    except ValueError as exc:
        raise InvalidPurchaseRequest(str(exc)) from None


def _caller_cap(req: PurchaseRequest) -> int | None:
    raw = (req.max_amount_usd or "").strip()
    if req.quote_only and (not raw or _is_zero(raw)):
        return None
    if not raw:
        raise ValueError("max_amount_usd is required to buy; only a quote_only call may omit it")
    return usd_to_atomic(raw)


def _is_zero(raw: str) -> bool:
    try:
        return Decimal(raw) == 0
    except InvalidOperation:
        return False


def _prepare(req: PurchaseRequest) -> _Prepared:
    validate_purchase_request(req)
    method = req.method.strip().upper()
    body = req.body or None
    if body is not None and len(body) > MAX_REQUEST_BODY:
        raise WalletRefused(Refusal.request_too_large, "request body exceeds 1 MB")
    headers = {k.strip().lower(): str(v) for k, v in (req.headers or {}).items()}
    headers = {k: v for k, v in headers.items() if k and k not in STRIPPED_HEADERS}
    return _Prepared(method, req.url, headers, body, _fingerprint(method, req.url, headers, body))


def _stored_request(row: dict[str, Any]) -> _Prepared:
    body = row["request_body"]
    return _Prepared(
        row["method"],
        row["url"],
        dict(row["request_headers"] or {}),
        bytes(body) if body is not None else None,
        row["request_sha256"],
    )


def _retryable(status: int) -> bool:
    return status == 402 or status >= 500


def _delivered(status: int | None) -> bool:
    return status is not None and 200 <= status < 300


def _refusal_of(row: dict[str, Any] | None) -> Refusal:
    if row is None:
        return Refusal.purchase_in_flight
    try:
        return Refusal(row["refusal"])
    except ValueError:
        return Refusal.purchase_released if row["state"] == "released" else Refusal.purchase_in_flight


def _released_unsigned(row: dict[str, Any]) -> WalletRefused:
    reason = f" ({row['refusal']})" if row.get("refusal") else ""
    return WalletRefused(
        Refusal.purchase_released,
        f"this purchase was released before payment{reason}; retry with a new idempotency key",
    )


def _merchant_view(merchant: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": merchant["id"],
        "origin": merchant["origin"],
        "pay_to": merchant["pay_to"],
        "display_name": merchant.get("display_name"),
        "status": merchant.get("status"),
    }


def _manifest_refetch_seconds() -> int:
    return int(get_value("wallet", "manifest_refetch_seconds", default=60))


def _claim_manifest_refetch(merchant_id: str, interval_s: int) -> bool:
    try:
        return coordination().incr(f"wallet:manifest_refetch:{merchant_id}", ttl_s=interval_s) == 1
    except CoordinationUnavailable:
        return False


def _reservation_settings() -> ReservationSettings:
    return ReservationSettings(
        duplicate_window_s=int(get_value("wallet", "duplicate_window_seconds", default=600)),
        max_purchase_atomic=usd_to_atomic(str(get_value("wallet", "max_purchase_usd", default="5"))),
        reserved_lease_s=int(get_value("wallet", "reserved_lease_seconds", default=60)),
    )


def _check_per_purchase_caps(
    requirement: PaymentRequirement, mandate: dict[str, Any], merchant: dict[str, Any] | None
) -> None:
    checks = per_purchase_checks(mandate, merchant, _reservation_settings().max_purchase_atomic)
    violation = first_violation(requirement.amount, checks)
    if violation is not None:
        raise WalletRefused(violation)


def _request_timeout() -> float:
    return float(get_value("wallet", "request_timeout_seconds", default=30))


def _status_network(wallet: dict[str, Any] | None) -> dict[str, str | None]:
    key = wallet["network"] if wallet is not None else get_value("wallet", "network", default=BASE_SEPOLIA.key)
    try:
        network = network_for(str(key or BASE_SEPOLIA.key))
    except ValueError:
        return {"network": None, "network_caip2": None, "network_label": None, "funds": None}
    return {
        "network": network.key,
        "network_caip2": network.caip2,
        "network_label": network.label,
        "funds": network.funds,
    }


async def _send(client: httpx.AsyncClient, prepared: _Prepared, payment: tuple[str, str] | None) -> _Response:
    headers = dict(prepared.headers)
    if payment is not None:
        headers[payment[0]] = payment[1]
    async with client.stream(prepared.method, prepared.url, headers=headers, content=prepared.body) as response:
        body = bytearray()
        truncated = False
        async for chunk in response.aiter_bytes():
            room = MAX_RESPONSE_BODY - len(body)
            if len(chunk) > room:
                body.extend(chunk[:room])
                truncated = True
                break
            body.extend(chunk)
        return _Response(
            response.status_code,
            {k.lower(): v for k, v in response.headers.items()},
            bytes(body),
            truncated,
        )


def _default_http_client(timeout: float) -> httpx.AsyncClient:
    return build_async_client(https_only=True, follow_redirects=False, timeout=timeout)


def _default_spending_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("wallet"))


def _default_turn_reader(session_id: str) -> Any:
    from app.chat.turn_context import read_turn

    return read_turn(session_id)


class WalletService:
    def __init__(
        self,
        *,
        repo: Any = None,
        http_client_factory: Callable[[float], httpx.AsyncClient] | None = None,
        chain: Any = None,
        signer: Any = None,
        manifest_fetcher: Callable[[str], dict | None] | None = None,
        intent_check: Callable[..., None] | None = None,
        spending_enabled: Callable[[], bool] | None = None,
        turn_reader: Callable[[str], Any] | None = None,
        clock: Callable[[], datetime] | None = None,
        access_repo: Any = None,
    ):
        self._repo_override = repo
        self._access_repo_override = access_repo
        self._http = http_client_factory or _default_http_client
        self._chain_override = chain
        self._signer_override = signer
        self._manifest_fetcher = manifest_fetcher
        self._intent_check = intent_check
        self._spending_enabled = spending_enabled or _default_spending_enabled
        self._turn_reader = turn_reader or _default_turn_reader
        self._clock = clock or (lambda: datetime.now(UTC))

    def _repo(self) -> Any:
        if self._repo_override is not None:
            return self._repo_override
        from src.repositories import wallet_repo

        return wallet_repo()

    def spending_enabled(self) -> bool:
        return bool(self._spending_enabled())

    def _access_repo(self) -> Any:
        if self._access_repo_override is not None:
            return self._access_repo_override
        from src.repositories import wallet_access_repo

        return wallet_access_repo()

    async def _hold(self, access: _Access) -> None:
        lease_s = int(access_adapters.access_setting("access_operation_lease_seconds"))
        held = await asyncio.to_thread(
            self._access_repo().renew_lease, access.credential_id, access.operation_token, lease_s
        )
        if not held:
            raise WalletRefused(Refusal.access_operation_lost)

    def _chain(self, network: Network) -> Any:
        if self._chain_override is not None:
            return self._chain_override
        from src.wallet import chain

        return chain.chain_client(network.key)

    def _signer(self) -> Any:
        if self._signer_override is not None:
            return self._signer_override
        from src.wallet.signer import operating_signer

        return operating_signer()

    def _fetch_manifest(self, origin: str) -> dict | None:
        if self._manifest_fetcher is not None:
            return self._manifest_fetcher(origin)
        from src.wallet.merchants import fetch_manifest

        return fetch_manifest(origin)

    def _check_intent(self, *args: Any, **kwargs: Any) -> None:
        if self._intent_check is not None:
            self._intent_check(*args, **kwargs)
            return
        from src.wallet.intent import check_intent

        check_intent(*args, **kwargs)

    def _turn_id(self, spender: Spender, started: datetime) -> str | None:
        if not spender.session_id:
            return None
        from app.chat.turn_context import started_no_later_than

        turn = self._turn_reader(spender.session_id)
        if turn is None or not started_no_later_than(turn, started):
            return None
        return turn.turn_id

    async def purchase(
        self, spender: Spender, req: PurchaseRequest, capture: AccessCapture | None = None
    ) -> PurchaseOutcome | PurchaseQuote:
        _check_access_fields(req, capture)
        if req.kind == "access":
            access = None
            if capture is not None and req.access_credential_id and req.access_operation_token:
                access = _Access(capture, req.access_credential_id, req.access_operation_token)
            with credential_scope():
                return await self._purchase(spender, req, access)
        if access_adapters.is_adapter_purchase_url(req.url):
            raise WalletRefused(Refusal.use_buy_access)
        return await self._purchase(spender, req, None)

    async def _purchase(
        self, spender: Spender, req: PurchaseRequest, access: _Access | None
    ) -> PurchaseOutcome | PurchaseQuote:
        started = self._clock()
        prepared = _prepare(req)
        if req.access_fingerprint is not None:
            prepared = replace(prepared, sha256=req.access_fingerprint)
        repo = self._repo()
        if not req.quote_only:
            existing = await asyncio.to_thread(repo.get_purchase_by_key, spender.spender_user_id, req.idempotency_key)
            if existing is not None:
                return await self._replay(repo, spender, existing, prepared, req.kind, access)
        if not self._spending_enabled():
            raise WalletRefused(Refusal.wallet_disabled)
        wallet = await asyncio.to_thread(repo.get_active_wallet)
        if wallet is None:
            raise WalletRefused(Refusal.wallet_not_configured)
        if wallet["status"] != "active":
            raise WalletRefused(Refusal.wallet_frozen)
        if wallet["scan_halted_reason"]:
            raise WalletRefused(Refusal.wallet_halted)
        if spender.funding is not None:
            decision = await asyncio.to_thread(self._pinned_decision, repo, spender, started)
        else:
            decision = await asyncio.to_thread(
                resolve_funding, repo, spender.agent_id, spender.session_id, spender.spender_user_id, started
            )
        mandate = decision.mandate
        if mandate is None:
            raise WalletRefused(Refusal.no_active_mandate, NO_BUDGET_DETAIL)
        payer_user_id = str(decision.payer_user_id)
        funding = funding_view(decision, repo)
        max_atomic = validate_purchase_request(req)
        network = network_for(wallet["network"])
        async with self._http(_request_timeout()) as client:
            try:
                first = await _send(client, prepared, None)
            except (httpx.TransportError, SSRFRejected) as exc:
                raise MerchantUnreachable(type(exc).__name__) from None
            if first.status != 402:
                if req.kind == "access":
                    raise WalletRefused(Refusal.access_not_offered)
                return PurchaseOutcome(
                    paid=False,
                    purchase_id=None,
                    amount_usd=None,
                    merchant=None,
                    status=first.status,
                    headers=first.headers,
                    body=first.body,
                    truncated=first.truncated,
                    state=None,
                    funding=funding,
                )
            requirement = self._requirement(first, network, max_atomic)
            if req.quote_only and req.kind == "access":
                return replace(await self._access_quote(repo, requirement, prepared.url, mandate), funding=funding)
            merchant = await self._known_merchant(repo, spender, requirement, prepared.url, network, started)
            merchant = await self._refetch_over_published_max(repo, merchant, requirement, network, started)
            if req.quote_only:
                _check_per_purchase_caps(requirement, mandate, merchant)
                return PurchaseQuote(
                    amount_usd=atomic_to_usd(requirement.amount),
                    merchant=_merchant_view(merchant),
                    pay_to=requirement.pay_to,
                    network=requirement.network,
                    asset=requirement.asset,
                    resource=requirement.resource or prepared.url,
                    funding=funding,
                )
            turn_id = self._turn_id(spender, started)
            await asyncio.to_thread(
                self._check_intent,
                mandate["task"],
                req.purpose,
                req.expected_deliverable,
                merchant,
                requirement,
                prepared.url,
                context={
                    "agent_id": spender.agent_id,
                    "user_id": spender.spender_user_id,
                    "session_id": spender.session_id,
                    "turn_id": turn_id,
                },
            )
            if decision.shared:
                await self._require_runnable(spender)
            access_fields: dict[str, Any] = {}
            access_fence: dict[str, Any] = {}
            if req.kind == "access":
                access_fields = {"kind": "access", "access_credential_id": req.access_credential_id}
                access_fence = {"access_operation_token": req.access_operation_token}
            row, created = await asyncio.to_thread(
                repo.reserve_purchase,
                wallet_id=wallet["id"],
                mandate_id=mandate["id"],
                merchant_id=merchant["id"],
                funding_user_id=payer_user_id,
                spent_by_user_id=spender.spender_user_id,
                idempotency_key=req.idempotency_key,
                amount=requirement.amount,
                fields={
                    "method": prepared.method,
                    "url": prepared.url,
                    "request_headers": prepared.headers,
                    "request_body": prepared.body,
                    "request_sha256": prepared.sha256,
                    "purpose": req.purpose,
                    "expected_deliverable": req.expected_deliverable,
                    "agent_id": spender.agent_id,
                    "session_id": spender.session_id,
                    "turn_id": turn_id,
                    "wallet_id": wallet["id"],
                    **access_fields,
                },
                now=self._clock(),
                settings=_reservation_settings(),
                expected_mandate_revision=mandate["revision"],
                **access_fence,
            )
            if not created:
                return await self._replay(repo, spender, row, prepared, req.kind, access)
            signed = await self._sign(repo, row, requirement, network, access_fence)
            if signed is None:
                current = await asyncio.to_thread(repo.get_purchase, row["id"])
                if current is not None and current["state"] == "signed":
                    return await self._replay(repo, spender, current, prepared, req.kind, access)
                refusal = _refusal_of(current)
                if current is not None and refusal is Refusal.purchase_released:
                    raise _released_unsigned(current)
                raise WalletRefused(refusal)
            header, valid_before = signed
            delivered = await self._deliver(
                repo, client, row, prepared, header, valid_before, _merchant_view(merchant), access
            )
            return replace(delivered, funding=funding)

    @staticmethod
    def _pinned_decision(repo: Any, spender: Spender, now: datetime) -> FundingDecision:
        pinned = spender.funding
        assert pinned is not None and pinned.mandate is not None
        fresh = repo.get_mandate(pinned.mandate["id"])
        if (
            fresh is None
            or fresh["status"] != "active"
            or fresh["expires_at"] <= now
            or fresh["agent_id"] != spender.agent_id
            or fresh["funding_user_id"] != pinned.payer_user_id
        ):
            return NO_FUNDING
        return replace(pinned, mandate=fresh)

    async def _require_runnable(self, spender: Spender) -> None:
        from src.wallet.runnable import can_run_agent

        if not await asyncio.to_thread(can_run_agent, spender.spender_user_id, spender.agent_id):
            raise WalletRefused(Refusal.no_active_mandate, NO_BUDGET_DETAIL)

    async def _refetch_over_published_max(
        self,
        repo: Any,
        merchant: dict[str, Any],
        requirement: PaymentRequirement,
        network: Network,
        now: datetime,
    ) -> dict[str, Any]:
        published_max = merchant.get("published_max_atomic")
        if published_max is None or requirement.amount <= published_max:
            return merchant
        interval_s = _manifest_refetch_seconds()
        if interval_s <= 0:
            return merchant
        fetched_at = merchant.get("manifest_fetched_at")
        if fetched_at is not None and fetched_at > now - timedelta(seconds=interval_s):
            return merchant
        if not await asyncio.to_thread(_claim_manifest_refetch, merchant["id"], interval_s):
            current = await asyncio.to_thread(repo.get_merchant, merchant["id"])
            return current or merchant
        manifest = await asyncio.to_thread(self._fetch_manifest, merchant["origin"])
        if manifest is None:
            return merchant
        facts = manifest_facts(manifest, network)
        check_payee(requirement, facts)
        if facts.max_per_call_atomic is None:
            return merchant
        await asyncio.to_thread(repo.record_manifest, merchant["id"], manifest, facts, now)
        return {
            **merchant,
            "manifest": manifest,
            "manifest_fetched_at": now,
            "display_name": facts.display_name,
            "operator_claim": facts.operator,
            "published_max_atomic": facts.max_per_call_atomic,
        }

    async def _access_quote(
        self, repo: Any, requirement: PaymentRequirement, url: str, mandate: dict[str, Any]
    ) -> PurchaseQuote:
        origin = canonical_origin(url)
        if await asyncio.to_thread(repo.origin_blocked, origin):
            raise WalletRefused(Refusal.merchant_blocked)
        _check_per_purchase_caps(requirement, mandate, None)
        return PurchaseQuote(
            amount_usd=atomic_to_usd(requirement.amount),
            merchant={"id": None, "origin": origin, "pay_to": requirement.pay_to, "display_name": None, "status": None},
            pay_to=requirement.pay_to,
            network=requirement.network,
            asset=requirement.asset,
            resource=requirement.resource or url,
        )

    def _requirement(self, first: _Response, network: Network, max_atomic: int | None) -> PaymentRequirement:
        if len(first.headers.get("payment-required", "")) > MAX_PAYMENT_HEADER:
            raise WalletRefused(Refusal.unsupported_terms, "payment terms header is too large")
        if first.truncated:
            raise WalletRefused(Refusal.unsupported_terms, "payment terms body is too large")
        requirement = select_requirement(parse_payment_required(first.headers, first.body or b""), network)
        if max_atomic is not None and requirement.amount > max_atomic:
            raise WalletRefused(Refusal.over_max_amount, f"the merchant asks {atomic_to_usd(requirement.amount)} USD")
        return requirement

    async def _known_merchant(
        self,
        repo: Any,
        spender: Spender,
        requirement: PaymentRequirement,
        url: str,
        network: Network,
        now: datetime,
    ) -> dict[str, Any]:
        origin = canonical_origin(url)
        merchant, new = await asyncio.to_thread(
            repo.upsert_merchant, origin, requirement.pay_to, network.key, spender.agent_id
        )
        if new:
            await asyncio.to_thread(
                repo.enqueue_notice,
                f"merchant.new:{merchant['id']}",
                "merchant.new",
                MERCHANT_NOTICE_RECIPIENTS,
                {
                    "merchant_id": merchant["id"],
                    "origin": origin,
                    "pay_to": requirement.pay_to,
                    "agent_id": spender.agent_id,
                },
            )
        if merchant["status"] == "blocked" or await asyncio.to_thread(repo.origin_blocked, origin):
            raise WalletRefused(Refusal.merchant_blocked)
        fetched_at = merchant.get("manifest_fetched_at")
        if new or fetched_at is None or fetched_at < now - MANIFEST_MAX_AGE:
            manifest = await asyncio.to_thread(self._fetch_manifest, origin)
            if manifest is not None or merchant.get("manifest") is None:
                facts = manifest_facts(manifest, network) if manifest is not None else None
                refreshed = await asyncio.to_thread(repo.record_manifest, merchant["id"], manifest, facts, now)
                merchant = refreshed or merchant
        stored = merchant.get("manifest")
        if isinstance(stored, dict):
            check_payee(requirement, manifest_facts(stored, network))
        return merchant

    async def _sign(
        self,
        repo: Any,
        row: dict[str, Any],
        requirement: PaymentRequirement,
        network: Network,
        access_fence: dict[str, Any],
    ) -> tuple[tuple[str, str], datetime] | None:
        try:
            try:
                validity = authorization_ceiling_seconds()
            except AuthorizationCeilingInvalid as exc:
                raise WalletRefused(Refusal.authorization_ceiling_invalid, str(exc)) from None
            chain = self._chain(network)
            on_chain = await asyncio.to_thread(chain.chain_id)
            if on_chain != network.chain_id:
                raise WalletRefused(Refusal.chain_unavailable, f"the {network.key} RPC points at chain {on_chain}")
            signer = self._signer()
            token_name, token_version = await asyncio.to_thread(chain.token_domain, requirement.asset)
            auth = new_authorization(requirement, signer.address, int(self._clock().timestamp()), validity)
            signature = await asyncio.to_thread(signer.sign_authorization, auth, token_name, token_version, network)
        except WalletRefused as exc:
            if exc.code in (Refusal.chain_unavailable, Refusal.authorization_ceiling_invalid):
                await asyncio.to_thread(repo.mark_released, row["id"], exc.code.value)
            else:
                await asyncio.to_thread(repo.mark_refused, row["id"], exc.code)
            raise
        except ChainUnavailable:
            await asyncio.to_thread(repo.mark_released, row["id"], Refusal.chain_unavailable.value)
            raise
        except SignerMismatch:
            await asyncio.to_thread(repo.mark_released, row["id"], SIGNING_UNAVAILABLE)
            raise
        header = payment_header(requirement, auth, signature)
        if len(header[1]) > MAX_PAYMENT_HEADER:
            await asyncio.to_thread(repo.mark_refused, row["id"], Refusal.unsupported_terms)
            raise WalletRefused(Refusal.unsupported_terms, "payment header would be too large")
        if row["spent_by_user_id"] != row["funding_user_id"]:
            from src.wallet.runnable import can_run_agent

            if not await asyncio.to_thread(can_run_agent, row["spent_by_user_id"], row["agent_id"]):
                await asyncio.to_thread(repo.mark_released, row["id"], Refusal.no_active_mandate.value)
                raise WalletRefused(Refusal.no_active_mandate, NO_BUDGET_DETAIL)
        valid_before = datetime.fromtimestamp(auth.valid_before, UTC)
        authorization = {
            "from": auth.from_addr,
            "to": auth.to,
            "value": str(auth.value),
            "valid_after": auth.valid_after,
            "valid_before": auth.valid_before,
            "nonce": auth.nonce,
            "signature": signature,
            "header_name": header[0],
            "header_value": header[1],
        }
        try:
            ok = await asyncio.to_thread(
                lambda: repo.mark_signed(
                    row["id"],
                    signer.address,
                    authorization,
                    auth.nonce,
                    valid_before,
                    now=self._clock(),
                    **access_fence,
                )
            )
        except Exception:
            await asyncio.to_thread(repo.release_if_reserved, row["id"], SIGN_FAILED)
            raise
        if not ok:
            return None
        return header, valid_before

    async def _deliver(
        self,
        repo: Any,
        client: httpx.AsyncClient,
        row: dict[str, Any],
        prepared: _Prepared,
        header: tuple[str, str],
        valid_before: datetime,
        merchant: dict[str, Any],
        access: _Access | None = None,
    ) -> PurchaseOutcome:
        last = _NO_RESPONSE
        attempts = 0
        halted: Refusal | None = None
        while attempts < MAX_SEND_ATTEMPTS and self._clock() < valid_before:
            halted = await asyncio.to_thread(self._send_refusal, repo, row)
            if halted is not None:
                break
            attempts += 1
            if access is not None:
                await self._hold(access)
            try:
                last = await _send(client, prepared, header)
            except (httpx.TransportError, SSRFRejected):
                last = _NO_RESPONSE
            await self._persist(repo, row["id"], last, access)
            if last.status is not None and not _retryable(last.status):
                break
        if access is not None:
            return self._access_outcome(row, merchant, last, "signed", halted)
        return PurchaseOutcome(
            paid=True,
            purchase_id=row["id"],
            amount_usd=atomic_to_usd(row["amount_atomic"]),
            merchant=merchant,
            status=last.status,
            headers=last.headers,
            body=last.body,
            truncated=last.truncated,
            state="signed",
            refusal=halted,
        )

    async def _persist(self, repo: Any, purchase_id: str, response: _Response, access: _Access | None) -> None:
        if access is None:
            await asyncio.to_thread(self._record, repo, purchase_id, response)
            return
        await asyncio.to_thread(access.capture.capture, purchase_id, response.status, response.body)
        await self._hold(access)
        await asyncio.to_thread(self._record_access, repo, purchase_id, response)

    def _record_access(self, repo: Any, purchase_id: str, response: _Response) -> None:
        meta = _access_meta(response)
        claim = settlement_meta(response.headers) if response.headers else None
        repo.record_send(
            purchase_id,
            response.status,
            None,
            None,
            meta.body_sha256,
            response.truncated,
            asdict(claim) if claim is not None else None,
            response_size=meta.body_length if response.body is not None else None,
            now=self._clock(),
        )

    @staticmethod
    def _access_outcome(
        row: dict[str, Any],
        merchant: dict[str, Any],
        response: _Response,
        state: str,
        refusal: Refusal | None,
    ) -> PurchaseOutcome:
        return PurchaseOutcome(
            paid=True,
            purchase_id=row["id"],
            amount_usd=atomic_to_usd(row["amount_atomic"]),
            merchant=merchant,
            status=response.status,
            headers={},
            body=None,
            truncated=response.truncated,
            state=state,
            response_available=response.status is not None,
            refusal=refusal,
            meta=_access_meta(response),
        )

    def _record(self, repo: Any, purchase_id: str, response: _Response) -> None:
        claim = parse_merchant_claim(response.headers) if response.headers else None
        repo.record_send(
            purchase_id,
            response.status,
            response.headers or None,
            response.body,
            hashlib.sha256(response.body).hexdigest() if response.body is not None else None,
            response.truncated,
            asdict(claim) if claim is not None else None,
            now=self._clock(),
        )

    async def _replay(
        self,
        repo: Any,
        spender: Spender,
        row: dict[str, Any],
        prepared: _Prepared,
        kind: str = "fetch",
        access: _Access | None = None,
    ) -> PurchaseOutcome:
        if row["kind"] != kind:
            raise WalletRefused(Refusal.idempotency_conflict)
        if access is not None and row["access_credential_id"] != access.credential_id:
            raise WalletRefused(Refusal.idempotency_conflict)
        if row["request_sha256"] != prepared.sha256 or row["agent_id"] != spender.agent_id:
            raise WalletRefused(Refusal.idempotency_conflict)
        state = row["state"]
        if state == "reserved":
            raise WalletRefused(Refusal.purchase_in_flight)
        if state == "refused":
            raise WalletRefused(_refusal_of(row))
        if state == "released" and row["authorization"] is None:
            raise _released_unsigned(row)
        merchant = {"id": row["merchant_id"], "origin": canonical_origin(row["url"])}
        authorization = row["authorization"] or {}
        funding = await asyncio.to_thread(stored_funding_view, row, repo)
        if (
            state == "signed"
            and not _delivered(row["response_status"])
            and row["valid_before"] is not None
            and self._clock() < row["valid_before"]
        ):
            halted = await asyncio.to_thread(self._send_refusal, repo, row)
            if halted is not None:
                return replace(self._stored_outcome(row, merchant), refusal=halted, funding=funding)
            header = (authorization["header_name"], authorization["header_value"])
            async with self._http(_request_timeout()) as client:
                delivered = await self._deliver(
                    repo, client, row, _stored_request(row), header, row["valid_before"], merchant, access
                )
            return replace(delivered, funding=funding)
        return replace(self._stored_outcome(row, merchant), funding=funding)

    async def redeliver(self, purchase_id: str, capture: AccessCapture, *, operation_token: str) -> PurchaseOutcome:
        with credential_scope():
            repo = self._repo()
            row = await self._access_row(repo, purchase_id)
            access = _Access(capture, row["access_credential_id"], operation_token)
            merchant = {"id": row["merchant_id"], "origin": canonical_origin(row["url"])}
            if (
                row["state"] != "signed"
                or _delivered(row["response_status"])
                or row["valid_before"] is None
                or self._clock() >= row["valid_before"]
            ):
                return self._stored_outcome(row, merchant)
            halted = await asyncio.to_thread(self._send_refusal, repo, row)
            if halted is not None:
                return replace(self._stored_outcome(row, merchant), refusal=halted)
            authorization = row["authorization"] or {}
            header = (authorization["header_name"], authorization["header_value"])
            async with self._http(_request_timeout()) as client:
                return await self._deliver(
                    repo, client, row, _stored_request(row), header, row["valid_before"], merchant, access
                )

    async def redeliver_settled(
        self, purchase_id: str, capture: AccessCapture, *, operation_token: str
    ) -> PurchaseOutcome:
        with credential_scope():
            repo = self._repo()
            row = await self._access_row(repo, purchase_id)
            access = _Access(capture, row["access_credential_id"], operation_token)
            merchant = {"id": row["merchant_id"], "origin": canonical_origin(row["url"])}
            adapter = _adapter_for_url(row["url"])
            authorization = row["authorization"] or {}
            if (
                row["state"] != "settled"
                or _delivered(row["response_status"])
                or adapter is None
                or not adapter.settled_replay
                or not authorization.get("header_name")
            ):
                return self._stored_outcome(row, merchant)
            await self._hold(access)
            if not await asyncio.to_thread(repo.claim_settled_resend, row["id"]):
                return self._stored_outcome(row, merchant)
            header = (authorization["header_name"], authorization["header_value"])
            async with self._http(_request_timeout()) as client:
                try:
                    response = await _send(client, _stored_request(row), header)
                except (httpx.TransportError, SSRFRejected):
                    response = _NO_RESPONSE
                await self._persist(repo, row["id"], response, access)
            return self._access_outcome(row, merchant, response, "settled", None)

    async def _access_row(self, repo: Any, purchase_id: str) -> dict[str, Any]:
        row = await asyncio.to_thread(repo.get_purchase, purchase_id)
        if row is None or row["kind"] != "access":
            raise InvalidPurchaseRequest("not an access purchase")
        return row

    def _send_refusal(self, repo: Any, row: dict[str, Any]) -> Refusal | None:
        if not self._spending_enabled():
            return Refusal.wallet_disabled
        refusal: Refusal | None = repo.send_authority_refusal(row["id"], self._clock())
        return refusal

    @staticmethod
    def _stored_outcome(row: dict[str, Any], merchant: dict[str, Any]) -> PurchaseOutcome:
        if row["kind"] == "access":
            return PurchaseOutcome(
                paid=row["state"] in ("signed", "settled"),
                purchase_id=row["id"],
                amount_usd=atomic_to_usd(row["amount_atomic"]),
                merchant=merchant,
                status=row["response_status"],
                headers={},
                body=None,
                truncated=bool(row["response_truncated"]),
                state=row["state"],
                response_available=row["response_status"] is not None,
                meta=AccessResponseMeta(
                    status=row["response_status"],
                    media_type="other",
                    body_length=row["response_size"] or 0,
                    body_sha256=row["response_sha256"],
                ),
            )
        body = row["response_body"]
        available = body is not None
        return PurchaseOutcome(
            paid=row["state"] in ("signed", "settled"),
            purchase_id=row["id"],
            amount_usd=atomic_to_usd(row["amount_atomic"]),
            merchant=merchant,
            status=row["response_status"] if available else None,
            headers=dict(row["response_headers"] or {}) if available else {},
            body=bytes(body) if available else None,
            truncated=bool(row["response_truncated"]) if available else False,
            state=row["state"],
            response_available=available,
        )

    async def status(self, spender: Spender) -> dict[str, Any]:
        return await asyncio.to_thread(self._status, spender)

    def _status(self, spender: Spender) -> dict[str, Any]:
        repo = self._repo()
        now = self._clock()
        network = _status_network(repo.get_active_wallet())
        decision = resolve_funding(repo, spender.agent_id, spender.session_id, spender.spender_user_id, now)
        mandate = decision.mandate
        ceiling = authorization_ceiling_view()
        funding = funding_view(decision, repo)
        if mandate is None:
            return {
                **network,
                **ceiling,
                "funding": funding,
                "mandate_id": None,
                "task": None,
                "remaining_usd": "0",
                "outstanding_usd": "0",
                "recent": [],
            }
        if decision.shared:
            return {
                **network,
                **ceiling,
                "funding": funding,
                "mandate_id": None,
                "task": mandate["task"],
                "remaining_usd": None,
                "outstanding_usd": None,
                "recent": self._recent(repo, mandate["id"], spender.spender_user_id),
            }
        since, until = month_bounds(now) if mandate["period"] == "monthly" else (None, None)
        usage = repo.usage_for(mandate_id=mandate["id"], since=since, until=until)
        remaining = max(mandate["amount_atomic"] - usage.settled - usage.outstanding, 0)
        return {
            **network,
            **ceiling,
            "funding": funding,
            "mandate_id": mandate["id"],
            "task": mandate["task"],
            "remaining_usd": atomic_to_usd(remaining),
            "outstanding_usd": atomic_to_usd(usage.outstanding),
            "recent": self._recent(repo, mandate["id"], None),
        }

    @staticmethod
    def _recent(repo: Any, mandate_id: str, spent_by_user_id: str | None) -> list[dict[str, Any]]:
        return [
            {
                "purchase_id": r["id"],
                "state": r["state"],
                "amount_usd": atomic_to_usd(r["amount_atomic"]),
                "url": r["url"],
                "merchant_id": r["merchant_id"],
                "reserved_at": r["reserved_at"].isoformat(),
                "refusal": r["refusal"],
            }
            for r in repo.recent_purchases(mandate_id, RECENT_PURCHASES, spent_by_user_id=spent_by_user_id)
        ]
