import itertools
from dataclasses import dataclass
from typing import Any

import httpx
from eth_abi import decode, encode
from eth_utils import keccak

from src.net.ssrf_safe_client import build_client
from src.repositories import system_secrets_repo
from src.wallet.refusals import Refusal, WalletRefused


class ChainUnavailable(Exception):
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


def _hex_bytes(value: str) -> bytes:
    return bytes.fromhex(value.removeprefix("0x"))


def _block(raw: dict[str, Any]) -> Block:
    return Block(
        number=int(raw["number"], 16),
        hash=raw["hash"],
        parent_hash=raw["parentHash"],
        timestamp=int(raw["timestamp"], 16),
    )


class ChainClient:
    def __init__(self, rpc_url: str, transport: httpx.BaseTransport | None = None):
        self._rpc_url = rpc_url
        self._transport = transport
        self._ids = itertools.count(1)

    def __repr__(self) -> str:
        return "ChainClient()"

    def _call(self, method: str, params: list[Any]) -> Any:
        payload = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params}
        client = (
            httpx.Client(transport=self._transport, timeout=15.0)
            if self._transport
            else build_client(timeout=15.0, follow_redirects=False, https_only=True)
        )
        try:
            with client:
                response = client.post(self._rpc_url, json=payload)
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ChainUnavailable(f"{method}: {type(exc).__name__}") from None
        if not isinstance(body, dict) or body.get("error") is not None:
            raise ChainUnavailable(f"{method}: rpc error")
        return body.get("result")

    def _eth_call(self, to: str, data: str) -> bytes:
        result = self._call("eth_call", [{"to": to, "data": data}, "latest"])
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

    def chain_id(self) -> int:
        return int(self._call("eth_chainId", []), 16)

    def _block_by(self, tag: str) -> Block:
        raw = self._call("eth_getBlockByNumber", [tag, False])
        if not isinstance(raw, dict):
            raise ChainUnavailable("block not found")
        return _block(raw)

    def finalized_block(self) -> Block:
        return self._block_by("finalized")

    def block(self, number: int) -> Block:
        return self._block_by(hex(number))

    def _logs(self, asset: str, topics: list[Any], from_block: int, to_block: int) -> list[dict[str, Any]]:
        result = self._call(
            "eth_getLogs",
            [{"address": asset, "topics": topics, "fromBlock": hex(from_block), "toBlock": hex(to_block)}],
        )
        if not isinstance(result, list):
            raise ChainUnavailable("eth_getLogs: bad result")
        return result

    def events(self, asset: str, address: str, from_block: int, to_block: int) -> list[ChainEvent]:
        padded = _pad_address(address)
        wanted = address.lower()
        found: dict[tuple[str, int], ChainEvent] = {}
        transfer_logs = self._logs(asset, [TRANSFER_TOPIC, None, padded], from_block, to_block)
        transfer_logs += self._logs(asset, [TRANSFER_TOPIC, padded], from_block, to_block)
        for raw in transfer_logs:
            sender = _topic_address(raw["topics"][1])
            recipient = _topic_address(raw["topics"][2])
            outgoing = sender.lower() == wanted
            event = self._event(
                raw,
                "transfer_out" if outgoing else "transfer_in",
                counterparty=recipient if outgoing else sender,
                amount=decode(["uint256"], _hex_bytes(raw["data"]))[0],
            )
            found[(event.tx_hash, event.log_index)] = event
        auth_logs = self._logs(
            asset,
            [[AUTHORIZATION_USED_TOPIC, AUTHORIZATION_CANCELED_TOPIC], padded],
            from_block,
            to_block,
        )
        for raw in auth_logs:
            kind = "authorization_used" if raw["topics"][0] == AUTHORIZATION_USED_TOPIC else "authorization_canceled"
            event = self._event(raw, kind, nonce=raw["topics"][2])
            found[(event.tx_hash, event.log_index)] = event
        return sorted(found.values(), key=lambda e: (e.block_number, e.log_index))

    @staticmethod
    def _event(raw, kind, counterparty=None, amount=None, nonce=None) -> ChainEvent:
        return ChainEvent(
            kind=kind,
            counterparty=counterparty,
            amount_atomic=amount,
            nonce=nonce,
            tx_hash=raw["transactionHash"],
            log_index=int(raw["logIndex"], 16),
            block_number=int(raw["blockNumber"], 16),
            block_hash=raw["blockHash"],
        )

    def receipt_ok(self, tx_hash: str) -> bool:
        receipt = self._call("eth_getTransactionReceipt", [tx_hash])
        return isinstance(receipt, dict) and int(receipt.get("status", "0x0"), 16) == 1


def chain_client() -> ChainClient:
    rpc_url = system_secrets_repo().get("wallet/rpc_url")
    if not rpc_url:
        raise WalletRefused(Refusal.wallet_not_configured, "rpc url is not set")
    return ChainClient(rpc_url)
