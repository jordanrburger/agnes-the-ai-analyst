import itertools
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import httpx
from eth_abi import decode, encode
from eth_abi.exceptions import DecodingError
from eth_utils import keccak

from src.net.ssrf_safe_client import build_client
from src.repositories import system_secrets_repo
from src.wallet.networks import BASE_SEPOLIA
from src.wallet.refusals import Refusal, WalletRefused


class ChainUnavailable(Exception):
    pass


class ChainRangeRefused(ChainUnavailable):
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
_NOT_RANGE_PHRASES = ("rate limit", "rate-limit", "rate limited", "quota", "capacity", "too many requests")
_MESSAGE_SCAN_CHARS = 300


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

    def _call(self, method: str, params: list[Any], *, ranged: bool = False) -> Any:
        payload = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params}
        client = (
            httpx.Client(transport=self._transport, timeout=15.0)
            if self._transport
            else build_client(timeout=15.0, follow_redirects=False, https_only=True)
        )
        try:
            with client:
                response = client.post(self._rpc_url, json=payload)
        except httpx.HTTPError as exc:
            raise ChainUnavailable(f"{method}: {type(exc).__name__}") from None
        body = _json_body(response)
        if ranged and _range_refused(response.status_code, body):
            raise ChainRangeRefused(f"{method}: range refused") from None
        if response.is_error:
            raise ChainUnavailable(f"{method}: HTTPStatusError") from None
        if body is None:
            raise ChainUnavailable(f"{method}: JSONDecodeError") from None
        if not isinstance(body, dict) or body.get("error") is not None:
            raise ChainUnavailable(f"{method}: rpc error") from None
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
