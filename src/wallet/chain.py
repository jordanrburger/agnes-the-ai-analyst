import itertools
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx
from eth_abi import decode, encode
from eth_abi.exceptions import DecodingError
from eth_utils import keccak

from src.net.ssrf_safe_client import build_client
from src.repositories import system_secrets_repo
from src.wallet.networks import BASE_SEPOLIA
from src.wallet.refusals import Refusal, WalletRefused

REQUEST_TIMEOUT_S = 15.0
DISPLAY_CHARS = 320
DETAIL_CHARS = 200


class ChainUnavailable(Exception):
    def __init__(
        self,
        message: str = "",
        *,
        method: str | None = None,
        http_status: int | None = None,
        rpc_code: int | None = None,
        detail: str | None = None,
    ):
        self.method = method
        self.http_status = http_status
        self.rpc_code = rpc_code
        self.detail = detail
        super().__init__(message or self._compose())

    def _compose(self) -> str:
        parts = []
        if self.http_status is not None:
            parts.append(f"HTTP {self.http_status}")
        if self.rpc_code is not None:
            parts.append(f"RPC {self.rpc_code}")
        if self.detail:
            parts.append(self.detail)
        text = "; ".join(parts)
        if self.method:
            text = f"{self.method}: {text}" if text else self.method
        return text[:DISPLAY_CHARS]

    @property
    def display(self) -> str:
        return str(self)[:DISPLAY_CHARS]


class ChainRangeRefused(ChainUnavailable):
    pass


class ChainBudgetExhausted(ChainUnavailable):
    pass


class ChainRateLimited(ChainUnavailable):
    pass


@dataclass(frozen=True)
class Block:
    number: int
    hash: str
    parent_hash: str
    timestamp: int


@dataclass(frozen=True)
class ChainEvent:
    kind: str
    counterparty: str | None
    amount_atomic: int | None
    nonce: str | None
    tx_hash: str
    log_index: int
    block_number: int
    block_hash: str
    block_time: datetime | None = None


def _selector(signature: str) -> str:
    return "0x" + keccak(text=signature)[:4].hex()


def _topic(signature: str) -> str:
    return "0x" + keccak(text=signature).hex()


TRANSFER_TOPIC = _topic("Transfer(address,address,uint256)")
AUTHORIZATION_USED_TOPIC = _topic("AuthorizationUsed(address,bytes32)")
AUTHORIZATION_CANCELED_TOPIC = _topic("AuthorizationCanceled(address,bytes32)")

_NAME = _selector("name()")
_VERSION = _selector("version()")
_BALANCE_OF = _selector("balanceOf(address)")


def _pad_address(address: str) -> str:
    return "0x" + "00" * 12 + address[2:].lower()


def _topic_address(topic: str) -> str:
    return "0x" + topic[-40:]


_MALFORMED = (KeyError, IndexError, TypeError, ValueError, AttributeError, DecodingError)


def _hex_bytes(value: str) -> bytes:
    return bytes.fromhex(value.removeprefix("0x"))


def _hex_int(value: Any) -> int:
    if not isinstance(value, str):
        raise TypeError("expected a hex string")
    return int(value, 16)


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("expected a string")
    return value


_RANGE_PHRASES = (
    "block range",
    "limited to a",
    "range too large",
    "range is too large",
    "query returned more than",
    "more than 10000 results",
    "exceed max results",
)
_NOT_RANGE_PHRASES = (
    "rate limit",
    "rate-limit",
    "rate limited",
    "quota",
    "capacity",
    "too many requests",
    "request limit reached",
)
_RATE_LIMIT_PHRASES = (
    "rate limit",
    "rate-limit",
    "rate limited",
    "too many requests",
    "request limit reached",
    "quota",
)
_MESSAGE_SCAN_CHARS = 300
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://\S*")
_CREDENTIALS = re.compile(r"\S+:\S+@\S+")
_QUERY = re.compile(r"\?\S*")
_SECRET_ASSIGNMENT = re.compile(r"[\w-]*(?:key|token|secret|password|auth)[\w-]*=\S*", re.IGNORECASE)
_TOKEN = re.compile(r"[A-Za-z0-9_\-+/=]{20,}")
_REDACTED = "[redacted]"
_MAX_UNQUOTE_ROUNDS = 5


def _rate_limited_message(message: str | None) -> bool:
    if not message:
        return False
    lowered = message[:_MESSAGE_SCAN_CHARS].lower()
    return any(phrase in lowered for phrase in _RATE_LIMIT_PHRASES)


def _rpc_error_fields(body: Any) -> tuple[int | None, str | None]:
    if not isinstance(body, dict):
        return None, None
    source = body.get("error")
    if not isinstance(source, dict):
        source = body if "result" not in body and ("code" in body or "message" in body) else None
    if source is None:
        return None, None
    code = source.get("code")
    message = source.get("message")
    return (
        code if isinstance(code, int) and not isinstance(code, bool) else None,
        message if isinstance(message, str) else None,
    )


def _url_fragments(rpc_url: str) -> list[str]:
    fragments = [rpc_url]
    try:
        parts = urlsplit(rpc_url)
        fragments += [parts.hostname or "", parts.username or "", parts.password or ""]
        fragments += [segment for segment in parts.path.split("/")]
        for key, value in parse_qsl(parts.query, keep_blank_values=True):
            fragments += [key, value]
    except ValueError:
        pass
    fragments += [_fully_unquoted(fragment) for fragment in fragments]
    return [fragment.lower() for fragment in fragments if fragment]


def _fully_unquoted(text: str) -> str:
    for _ in range(_MAX_UNQUOTE_ROUNDS):
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    return text


def _sanitized_message(message: str | None, rpc_url: str) -> str | None:
    if not message:
        return None
    text = _CONTROL_CHARS.sub(" ", message[: _MESSAGE_SCAN_CHARS * 4])
    for pattern in (_URL, _CREDENTIALS, _SECRET_ASSIGNMENT, _QUERY, _TOKEN):
        text = pattern.sub(_REDACTED, text)
    text = " ".join(text.split())
    lowered = text.lower()
    if any(fragment in lowered for fragment in _url_fragments(rpc_url)):
        return None
    return text[:DETAIL_CHARS].strip() or None


def _range_refused(status: int, body: Any) -> bool:
    if status == 413:
        return True
    if status not in (200, 400):
        return False
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return False
    raw = error.get("message")
    message = raw[:_MESSAGE_SCAN_CHARS].lower() if isinstance(raw, str) else ""
    if any(phrase in message for phrase in _NOT_RANGE_PHRASES):
        return False
    return any(phrase in message for phrase in _RANGE_PHRASES)


def _json_body(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _block(raw: dict[str, Any]) -> Block:
    try:
        return Block(
            number=_hex_int(raw["number"]),
            hash=_text(raw["hash"]),
            parent_hash=_text(raw["parentHash"]),
            timestamp=_hex_int(raw["timestamp"]),
        )
    except _MALFORMED:
        raise ChainUnavailable("block malformed") from None


class ChainClient:
    def __init__(self, rpc_url: str, transport: httpx.BaseTransport | None = None):
        self._rpc_url = rpc_url
        self._transport = transport
        self._ids = itertools.count(1)
        self._dated_blocks: dict[int, Block] = {}

    def __repr__(self) -> str:
        return "ChainClient()"

    def _call(self, method: str, params: list[Any], *, ranged: bool = False, timeout: float = REQUEST_TIMEOUT_S) -> Any:
        payload = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params}
        client = (
            httpx.Client(transport=self._transport, timeout=timeout)
            if self._transport
            else build_client(timeout=timeout, follow_redirects=False, https_only=True)
        )
        try:
            with client:
                response = client.post(self._rpc_url, json=payload)
        except httpx.HTTPError as exc:
            raise ChainUnavailable(f"{method}: {type(exc).__name__}") from None
        body = _json_body(response)
        status = response.status_code
        rpc_code, raw_message = _rpc_error_fields(body)

        def failure(kind: type[ChainUnavailable]) -> ChainUnavailable:
            return kind(
                method=method,
                http_status=status,
                rpc_code=rpc_code,
                detail=_sanitized_message(raw_message, self._rpc_url),
            )

        if status == 429 or _rate_limited_message(raw_message):
            raise failure(ChainRateLimited) from None
        if ranged and _range_refused(status, body):
            raise failure(ChainRangeRefused) from None
        if response.is_error:
            raise failure(ChainUnavailable) from None
        if body is None:
            raise ChainUnavailable(f"{method}: JSONDecodeError") from None
        if not isinstance(body, dict):
            raise ChainUnavailable(f"{method}: rpc error") from None
        top_level_error = "result" not in body and (rpc_code is not None or raw_message is not None)
        if body.get("error") is not None or top_level_error:
            raise failure(ChainUnavailable) from None
        return body.get("result")

    def _eth_call(self, to: str, data: str, block: str = "latest") -> bytes:
        result = self._call("eth_call", [{"to": to, "data": data}, block])
        if not isinstance(result, str):
            raise ChainUnavailable("eth_call: empty result")
        return _hex_bytes(result)

    def token_domain(self, asset: str) -> tuple[str, str]:
        try:
            name = decode(["string"], self._eth_call(asset, _NAME))[0]
            version = decode(["string"], self._eth_call(asset, _VERSION))[0]
        except ChainUnavailable:
            raise
        except Exception as exc:
            raise ChainUnavailable("token domain undecodable") from exc
        return name, version

    def balance_of(self, asset: str, address: str) -> int:
        data = _BALANCE_OF + encode(["address"], [address]).hex()
        try:
            return decode(["uint256"], self._eth_call(asset, data))[0]
        except ChainUnavailable:
            raise
        except Exception as exc:
            raise ChainUnavailable("balance undecodable") from exc

    def balance_at(self, asset: str, address: str, block_number: int) -> int:
        data = _BALANCE_OF + encode(["address"], [address]).hex()
        try:
            return decode(["uint256"], self._eth_call(asset, data, hex(block_number)))[0]
        except ChainUnavailable:
            raise
        except Exception as exc:
            raise ChainUnavailable("balance undecodable") from exc

    def chain_id(self) -> int:
        result = self._call("eth_chainId", [])
        try:
            return _hex_int(result)
        except _MALFORMED:
            raise ChainUnavailable("eth_chainId: malformed result") from None

    def _block_by(self, tag: str) -> Block:
        raw = self._call("eth_getBlockByNumber", [tag, False])
        if not isinstance(raw, dict):
            raise ChainUnavailable("block not found")
        return _block(raw)

    def finalized_block(self) -> Block:
        return self._block_by("finalized")

    def latest_block(self) -> Block:
        return self._block_by("latest")

    def block(self, number: int) -> Block:
        return self._block_by(hex(number))

    def _logs(self, asset: str, topics: list[Any], from_block: int, to_block: int) -> list[dict[str, Any]]:
        result = self._call(
            "eth_getLogs",
            [{"address": asset, "topics": topics, "fromBlock": hex(from_block), "toBlock": hex(to_block)}],
            ranged=True,
        )
        if not isinstance(result, list):
            raise ChainUnavailable("eth_getLogs: bad result")
        return result

    def events(
        self, asset: str, address: str, from_block: int, to_block: int, *, max_blocks: int | None = None
    ) -> list[ChainEvent]:
        padded = _pad_address(address)
        wanted = address.lower()
        found: dict[tuple[str, int], ChainEvent] = {}
        transfer_logs = self._logs(asset, [TRANSFER_TOPIC, None, padded], from_block, to_block)
        transfer_logs += self._logs(asset, [TRANSFER_TOPIC, padded], from_block, to_block)
        auth_logs = self._logs(
            asset,
            [[AUTHORIZATION_USED_TOPIC, AUTHORIZATION_CANCELED_TOPIC], padded],
            from_block,
            to_block,
        )
        try:
            for raw in transfer_logs:
                event = self._transfer_event(raw, wanted)
                found[(event.tx_hash, event.log_index)] = event
            for raw in auth_logs:
                event = self._auth_event(raw)
                found[(event.tx_hash, event.log_index)] = event
        except _MALFORMED:
            raise ChainUnavailable("eth_getLogs: malformed log") from None
        numbers = sorted({e.block_number for e in found.values()})[:max_blocks]
        times = {n: self._block_time(n, found.values()) for n in numbers}
        dated = (replace(e, block_time=times[e.block_number]) for e in found.values() if e.block_number in times)
        return sorted(dated, key=lambda e: (e.block_number, e.log_index))

    def receipt_events(
        self,
        asset: str,
        address: str,
        number: int,
        *,
        expected_parent: str | None = None,
        remaining: Callable[[], float] | None = None,
    ) -> tuple[Block, list[ChainEvent]]:
        def timeout() -> float:
            if remaining is None:
                return REQUEST_TIMEOUT_S
            left = remaining()
            if left <= 0:
                raise ChainBudgetExhausted(f"block {number}: receipt budget exhausted")
            return min(REQUEST_TIMEOUT_S, left)

        raw = self._call("eth_getBlockByNumber", [hex(number), False], timeout=timeout())
        if not isinstance(raw, dict):
            raise ChainUnavailable(f"block {number} not found")
        block = _block(raw)
        if block.number != number:
            raise ChainUnavailable(f"block {number}: provider answered block {block.number}")
        if expected_parent is not None and block.parent_hash.lower() != expected_parent.lower():
            raise ChainUnavailable(f"block {number}: parent hash does not link to the previous block")
        transactions = raw.get("transactions")
        if not isinstance(transactions, list) or not all(isinstance(tx, str) for tx in transactions):
            raise ChainUnavailable(f"block {number}: transaction list malformed")
        receipts = self._call("eth_getBlockReceipts", [hex(number)], timeout=timeout())
        if not isinstance(receipts, list):
            raise ChainUnavailable(f"block {number}: receipts missing")
        try:
            events = self._block_events(asset, address, block, transactions, receipts)
        except _MALFORMED:
            raise ChainUnavailable(f"block {number}: receipts malformed") from None
        return block, events

    @classmethod
    def _block_events(
        cls, asset: str, address: str, block: Block, transactions: list[str], receipts: list[Any]
    ) -> list[ChainEvent]:
        if len(receipts) != len(transactions):
            raise ChainUnavailable(
                f"block {block.number}: {len(receipts)} receipts for {len(transactions)} transactions"
            )
        seen: set[int] = set()
        padded = _pad_address(address)
        wanted = address.lower()
        timestamp = datetime.fromtimestamp(block.timestamp, UTC)
        found: dict[tuple[str, int], ChainEvent] = {}
        for receipt in receipts:
            index = _hex_int(receipt["transactionIndex"])
            tx_hash = _text(receipt["transactionHash"])
            if index in seen or not 0 <= index < len(transactions) or transactions[index].lower() != tx_hash.lower():
                raise ChainUnavailable(f"block {block.number}: receipt does not match its transaction")
            seen.add(index)
            if (
                _text(receipt["blockHash"]).lower() != block.hash.lower()
                or _hex_int(receipt["blockNumber"]) != block.number
            ):
                raise ChainUnavailable(f"block {block.number}: receipt belongs to another block")
            succeeded = _hex_int(receipt["status"]) == 1
            logs = receipt["logs"]
            if not isinstance(logs, list):
                raise TypeError("logs must be a list")
            for raw in logs:
                if (
                    _text(raw["blockHash"]).lower() != block.hash.lower()
                    or _hex_int(raw["blockNumber"]) != block.number
                    or _text(raw["transactionHash"]).lower() != tx_hash.lower()
                ):
                    raise ChainUnavailable(f"block {block.number}: log disagrees with its receipt")
                if raw.get("removed"):
                    raise ChainUnavailable(f"block {block.number}: log was removed")
                if not succeeded or _text(raw["address"]).lower() != asset.lower():
                    continue
                event = cls._matching_event(raw, padded, wanted)
                if event is not None:
                    found[(event.tx_hash, event.log_index)] = replace(event, block_time=timestamp)
        return sorted(found.values(), key=lambda e: (e.block_number, e.log_index))

    @classmethod
    def _matching_event(cls, raw: dict[str, Any], padded: str, wanted: str) -> ChainEvent | None:
        topics = raw["topics"]
        if not topics:
            return None
        first = _text(topics[0]).lower()
        second = _text(topics[1]).lower() if len(topics) > 1 else None
        third = _text(topics[2]).lower() if len(topics) > 2 else None
        if first == TRANSFER_TOPIC and (second == padded or third == padded):
            return cls._transfer_event(raw, wanted)
        if first in (AUTHORIZATION_USED_TOPIC, AUTHORIZATION_CANCELED_TOPIC) and second == padded:
            return cls._auth_event(raw)
        return None

    def _block_time(self, number: int, events: Iterable[ChainEvent]) -> datetime:
        block = self._dated_blocks.get(number)
        if block is None:
            block = self.block(number)
        if any(e.block_number == number and e.block_hash.lower() != block.hash.lower() for e in events):
            raise ChainUnavailable(f"block {number} hash differs from its logs")
        self._dated_blocks[number] = block
        return datetime.fromtimestamp(block.timestamp, UTC)

    @classmethod
    def _transfer_event(cls, raw: dict[str, Any], wanted: str) -> ChainEvent:
        sender = _topic_address(_text(raw["topics"][1]))
        recipient = _topic_address(_text(raw["topics"][2]))
        outgoing = sender.lower() == wanted
        return cls._event(
            raw,
            "transfer_out" if outgoing else "transfer_in",
            counterparty=recipient if outgoing else sender,
            amount=decode(["uint256"], _hex_bytes(_text(raw["data"])))[0],
        )

    @classmethod
    def _auth_event(cls, raw: dict[str, Any]) -> ChainEvent:
        used = _text(raw["topics"][0]).lower() == AUTHORIZATION_USED_TOPIC
        return cls._event(
            raw, "authorization_used" if used else "authorization_canceled", nonce=_text(raw["topics"][2])
        )

    @staticmethod
    def _event(raw, kind, counterparty=None, amount=None, nonce=None) -> ChainEvent:
        return ChainEvent(
            kind=kind,
            counterparty=counterparty,
            amount_atomic=amount,
            nonce=nonce,
            tx_hash=_text(raw["transactionHash"]),
            log_index=_hex_int(raw["logIndex"]),
            block_number=_hex_int(raw["blockNumber"]),
            block_hash=_text(raw["blockHash"]),
        )

    def receipt_ok(self, tx_hash: str) -> bool:
        receipt = self._call("eth_getTransactionReceipt", [tx_hash])
        if not isinstance(receipt, dict):
            return False
        try:
            return _hex_int(receipt.get("status", "0x0")) == 1
        except _MALFORMED:
            raise ChainUnavailable("eth_getTransactionReceipt: malformed status") from None


LEGACY_RPC_SECRET = "wallet/rpc_url"


def rpc_secret(network: str) -> str:
    return f"{LEGACY_RPC_SECRET}/{network}"


def _rpc_secret_names(network: str) -> tuple[str, ...]:
    if network == BASE_SEPOLIA.key:
        return rpc_secret(network), LEGACY_RPC_SECRET
    return (rpc_secret(network),)


def rpc_url_set(network: str) -> bool:
    secrets = system_secrets_repo()
    return any(secrets.has(name) for name in _rpc_secret_names(network))


def chain_client(network: str) -> ChainClient:
    secrets = system_secrets_repo()
    rpc_url = next((url for url in map(secrets.get, _rpc_secret_names(network)) if url), None)
    if not rpc_url:
        raise WalletRefused(Refusal.wallet_not_configured, f"rpc url for {network} is not set")
    return ChainClient(rpc_url)
