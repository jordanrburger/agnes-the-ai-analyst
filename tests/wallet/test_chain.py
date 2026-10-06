import json

import httpx
import pytest
from eth_abi import encode
from eth_utils import keccak

from src.wallet import chain as chain_mod
from src.wallet.chain import ChainClient, ChainRangeRefused, ChainUnavailable
from src.wallet.networks import BASE_SEPOLIA
from src.wallet.refusals import Refusal, WalletRefused

ME = "0x" + "11" * 20
OTHER = "0x" + "22" * 20
USDC = BASE_SEPOLIA.usdc
TX = "0x" + "aa" * 32
BLOCK_HASH = "0x" + "bb" * 32
NONCE = "0x" + "cc" * 32


def topic(sig):
    return "0x" + keccak(text=sig).hex()


def pad(addr):
    return "0x" + "00" * 12 + addr[2:]


def rpc_client(handler):
    def wrapper(request):
        body = json.loads(request.content)
        result = handler(body["method"], body["params"])
        if isinstance(result, Exception):
            return httpx.Response(
                200, json={"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32000, "message": "boom"}}
            )
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    return ChainClient("https://rpc.example", transport=httpx.MockTransport(wrapper))


def block_json(number=10):
    return {
        "number": hex(number),
        "hash": BLOCK_HASH,
        "parentHash": "0x" + "dd" * 32,
        "timestamp": hex(1700000000),
    }


def test_token_domain_decodes():
    def handler(method, params):
        assert method == "eth_call"
        selector = params[0]["data"]
        if selector == "0x" + keccak(text="name()")[:4].hex():
            return "0x" + encode(["string"], ["USDC"]).hex()
        if selector == "0x" + keccak(text="version()")[:4].hex():
            return "0x" + encode(["string"], ["2"]).hex()
        raise AssertionError(selector)

    assert rpc_client(handler).token_domain(USDC) == ("USDC", "2")


def test_balance_of_and_chain_id():
    def handler(method, params):
        if method == "eth_chainId":
            return hex(84532)
        assert params[0]["data"].startswith("0x70a08231")
        return "0x" + encode(["uint256"], [1234567]).hex()

    client = rpc_client(handler)
    assert client.chain_id() == 84532
    assert client.balance_of(USDC, ME) == 1234567


def test_finalized_block_uses_finalized_tag():
    seen = {}

    def handler(method, params):
        seen["method"], seen["params"] = method, params
        return block_json(77)

    block = rpc_client(handler).finalized_block()
    assert seen["method"] == "eth_getBlockByNumber"
    assert seen["params"][0] == "finalized"
    assert (block.number, block.hash, block.timestamp) == (77, BLOCK_HASH, 1700000000)
    assert block.parent_hash == "0x" + "dd" * 32


def test_block_by_number():
    def handler(method, params):
        assert params[0] == hex(5)
        return block_json(5)

    assert rpc_client(handler).block(5).number == 5


def log(topics, data, index):
    return {
        "address": USDC,
        "topics": topics,
        "data": data,
        "transactionHash": TX,
        "logIndex": hex(index),
        "blockNumber": hex(10),
        "blockHash": BLOCK_HASH,
    }


def test_events_decode_all_four_kinds_with_log_index():
    transfer = topic("Transfer(address,address,uint256)")
    used = topic("AuthorizationUsed(address,bytes32)")
    canceled = topic("AuthorizationCanceled(address,bytes32)")
    amount = "0x" + encode(["uint256"], [250000]).hex()
    logs_in = [log([transfer, pad(OTHER), pad(ME)], amount, 1)]
    logs_out = [log([transfer, pad(ME), pad(OTHER)], amount, 2)]
    logs_auth = [
        log([used, pad(ME), NONCE], "0x", 3),
        log([canceled, pad(ME), NONCE], "0x", 4),
    ]

    def handler(method, params):
        if method == "eth_getBlockByNumber":
            return block_json(int(params[0], 16))
        assert method == "eth_getLogs"
        topics = params[0]["topics"]
        assert params[0]["address"] == USDC
        assert params[0]["fromBlock"] == hex(1) and params[0]["toBlock"] == hex(20)
        if topics[0] == transfer and topics[1] is None:
            return logs_in
        if topics[0] == transfer:
            return logs_out
        return logs_auth

    events = rpc_client(handler).events(USDC, ME, 1, 20)
    by_index = {e.log_index: e for e in events}
    assert by_index[1].kind == "transfer_in"
    assert by_index[1].counterparty.lower() == OTHER
    assert by_index[1].amount_atomic == 250000
    assert by_index[2].kind == "transfer_out"
    assert by_index[2].counterparty.lower() == OTHER
    assert by_index[3].kind == "authorization_used"
    assert by_index[3].nonce == NONCE and by_index[3].counterparty is None
    assert by_index[4].kind == "authorization_canceled"
    assert by_index[4].tx_hash == TX
    assert by_index[4].block_number == 10
    assert by_index[4].block_hash == BLOCK_HASH


def test_events_carry_block_time_with_one_lookup_per_block():
    from datetime import UTC, datetime

    transfer = topic("Transfer(address,address,uint256)")
    amount = "0x" + encode(["uint256"], [1]).hex()
    first = log([transfer, pad(OTHER), pad(ME)], amount, 1)
    second = {**log([transfer, pad(OTHER), pad(ME)], amount, 2), "blockNumber": hex(12)}
    third = log([transfer, pad(OTHER), pad(ME)], amount, 3)
    looked_up: list[int] = []

    def handler(method, params):
        if method == "eth_getBlockByNumber":
            number = int(params[0], 16)
            looked_up.append(number)
            return {**block_json(number), "timestamp": hex(1700000000 + number)}
        topics = params[0]["topics"]
        if topics[0] == transfer and topics[1] is None:
            return [first, second, third]
        return []

    events = rpc_client(handler).events(USDC, ME, 1, 20)

    assert sorted(looked_up) == [10, 12]
    times = {e.log_index: e.block_time for e in events}
    assert times[1] == times[3] == datetime.fromtimestamp(1700000010, UTC)
    assert times[2] == datetime.fromtimestamp(1700000012, UTC)


def _transfer_logs(blocks):
    transfer = topic("Transfer(address,address,uint256)")
    amount = "0x" + encode(["uint256"], [1]).hex()
    return [
        {**log([transfer, pad(OTHER), pad(ME)], amount, i), "blockNumber": hex(n), "blockHash": "0x" + f"{n:064x}"}
        for i, n in enumerate(blocks)
    ]


def _dating_client(logs, looked_up, hashes=None):
    transfer = topic("Transfer(address,address,uint256)")

    def handler(method, params):
        if method == "eth_getBlockByNumber":
            number = int(params[0], 16)
            looked_up.append(number)
            block_hash = (hashes or {}).get(number, "0x" + f"{number:064x}")
            return {**block_json(number), "hash": block_hash, "timestamp": hex(1700000000 + number)}
        topics = params[0]["topics"]
        return logs if topics[0] == transfer and topics[1] is None else []

    return rpc_client(handler)


def test_events_refuse_a_block_whose_hash_differs_from_the_log():
    client = _dating_client(_transfer_logs([10]), [], hashes={10: "0x" + "ee" * 32})
    _unavailable(lambda: client.events(USDC, ME, 1, 20))


def test_events_date_at_most_max_blocks_and_drop_later_blocks():
    looked_up: list[int] = []
    client = _dating_client(_transfer_logs([10, 11, 11, 12, 13]), looked_up)

    events = client.events(USDC, ME, 1, 20, max_blocks=2)

    assert sorted(set(looked_up)) == [10, 11]
    assert [e.block_number for e in events] == [10, 11, 11]


def test_block_times_are_cached_per_client():
    looked_up: list[int] = []
    client = _dating_client(_transfer_logs([10]), looked_up)
    client.events(USDC, ME, 1, 20)
    client.events(USDC, ME, 1, 20)
    assert looked_up == [10]


def test_receipt_ok():
    assert rpc_client(lambda m, p: {"status": "0x1"}).receipt_ok(TX) is True
    assert rpc_client(lambda m, p: {"status": "0x0"}).receipt_ok(TX) is False
    assert rpc_client(lambda m, p: None).receipt_ok(TX) is False


def test_rpc_error_raises_chain_unavailable():
    with pytest.raises(ChainUnavailable):
        rpc_client(lambda m, p: RuntimeError()).chain_id()


def test_transport_error_raises_chain_unavailable():
    def boom(request):
        raise httpx.ConnectError("down")

    with pytest.raises(ChainUnavailable):
        ChainClient("https://rpc.example", transport=httpx.MockTransport(boom)).chain_id()


class FakeVault:
    def __init__(self, rows):
        self.rows = rows

    def get(self, key):
        return self.rows.get(key)


def test_chain_client_missing_rpc_url_is_not_configured(monkeypatch):
    monkeypatch.setattr(chain_mod, "system_secrets_repo", lambda: FakeVault({}))
    with pytest.raises(WalletRefused) as exc:
        chain_mod.chain_client("base-sepolia")
    assert exc.value.code == Refusal.wallet_not_configured


def test_chain_client_reads_the_row_of_its_network(monkeypatch):
    rows = {
        "wallet/rpc_url/base": "https://mainnet.example",
        "wallet/rpc_url/base-sepolia": "https://sepolia.example",
    }
    monkeypatch.setattr(chain_mod, "system_secrets_repo", lambda: FakeVault(rows))
    assert chain_mod.chain_client("base")._rpc_url == "https://mainnet.example"
    assert chain_mod.chain_client("base-sepolia")._rpc_url == "https://sepolia.example"


def test_legacy_rpc_row_serves_only_base_sepolia(monkeypatch):
    monkeypatch.setattr(
        chain_mod, "system_secrets_repo", lambda: FakeVault({"wallet/rpc_url": "https://legacy.example"})
    )
    assert chain_mod.chain_client("base-sepolia")._rpc_url == "https://legacy.example"
    with pytest.raises(WalletRefused) as exc:
        chain_mod.chain_client("base")
    assert exc.value.code == Refusal.wallet_not_configured


def test_http_error_does_not_leak_rpc_url():
    def unauthorized(request):
        return httpx.Response(401, json={})

    client = ChainClient("https://rpc.example/v1/SECRETKEY", transport=httpx.MockTransport(unauthorized))
    with pytest.raises(ChainUnavailable) as exc:
        client.chain_id()
    assert "SECRETKEY" not in str(exc.value)
    assert exc.value.__cause__ is None
    assert exc.value.__suppress_context__ is True
    assert "SECRETKEY" not in repr(client)


def _unavailable(fn):
    with pytest.raises(ChainUnavailable) as exc:
        fn()
    assert "rpc.example" not in str(exc.value)
    return exc.value


@pytest.mark.parametrize("result", [None, "zz", 7, {"a": 1}])
def test_malformed_chain_id_is_chain_unavailable(result):
    _unavailable(lambda: rpc_client(lambda m, p: result).chain_id())


@pytest.mark.parametrize(
    "raw",
    [
        {"number": hex(10)},
        {**block_json(), "timestamp": None},
        {**block_json(), "number": "not hex"},
        {**block_json(), "hash": 5},
    ],
)
def test_malformed_block_is_chain_unavailable(raw):
    _unavailable(lambda: rpc_client(lambda m, p: raw).finalized_block())


@pytest.mark.parametrize(
    "bad",
    [
        "not a log",
        {"topics": []},
        {"topics": [topic("Transfer(address,address,uint256)"), pad(OTHER)], "data": "0x"},
        {
            "topics": [topic("Transfer(address,address,uint256)"), pad(OTHER), pad(ME)],
            "data": "0xzz",
            "transactionHash": TX,
            "logIndex": hex(1),
            "blockNumber": hex(10),
            "blockHash": BLOCK_HASH,
        },
        {
            "topics": [topic("Transfer(address,address,uint256)"), pad(OTHER), pad(ME)],
            "data": "0x" + encode(["uint256"], [1]).hex(),
            "transactionHash": TX,
            "blockNumber": hex(10),
            "blockHash": BLOCK_HASH,
        },
    ],
)
def test_malformed_logs_are_chain_unavailable(bad):
    def handler(method, params):
        topics = params[0]["topics"]
        return [bad] if topics[0] == topic("Transfer(address,address,uint256)") and topics[1] is None else []

    _unavailable(lambda: rpc_client(handler).events(USDC, ME, 1, 20))


def test_malformed_auth_log_is_chain_unavailable():
    def handler(method, params):
        if isinstance(params[0]["topics"][0], list):
            return [log([topic("AuthorizationUsed(address,bytes32)"), pad(ME)], "0x", 3)]
        return []

    _unavailable(lambda: rpc_client(handler).events(USDC, ME, 1, 20))


def test_malformed_receipt_status_is_chain_unavailable():
    _unavailable(lambda: rpc_client(lambda m, p: {"status": "garbage"}).receipt_ok(TX))


def test_authorization_topic_comparison_is_case_insensitive():
    used = "0x" + keccak(text="AuthorizationUsed(address,bytes32)").hex().upper()

    def handler(method, params):
        if method == "eth_getBlockByNumber":
            return block_json(int(params[0], 16))
        if isinstance(params[0]["topics"][0], list):
            return [log([used, pad(ME), NONCE], "0x", 3)]
        return []

    events = rpc_client(handler).events(USDC, ME, 1, 20)
    assert [e.kind for e in events] == ["authorization_used"]


def _logs_client(status, body):
    def handler(request):
        return httpx.Response(status, json=body)

    return ChainClient("https://rpc.example/v1/SECRETKEY", transport=httpx.MockTransport(handler))


def _rpc_error(code, message):
    return {"jsonrpc": "2.0", "id": 1, "error": {"code": code, "message": message}}


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (413, _rpc_error(-32614, "eth_getLogs is limited to a 500 range")),
        (413, {}),
        (400, _rpc_error(-32600, "You can make eth_getLogs requests with up to a 10 block range.")),
        (200, _rpc_error(-32614, "eth_getLogs is limited to a 10,000 range")),
        (200, _rpc_error(-32602, "eth_getLogs and eth_newFilter are limited to a 10,000 blocks range")),
        (200, _rpc_error(-32005, "query returned more than 10000 results")),
    ],
)
def test_a_provider_range_refusal_is_chain_range_refused(status, body):
    with pytest.raises(ChainRangeRefused) as exc:
        _logs_client(status, body).events(USDC, ME, 1, 2000)
    assert "SECRETKEY" not in str(exc.value)
    assert str(exc.value) == "eth_getLogs: range refused"


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (500, _rpc_error(-32614, "eth_getLogs is limited to a 500 range")),
        (503, {}),
        (429, _rpc_error(-32005, "too many requests")),
        (429, _rpc_error(-32614, "eth_getLogs is limited to a 500 range")),
        (200, _rpc_error(-32005, "daily request count exceeded, request rate limited")),
        (200, _rpc_error(-32005, "limit exceeded: monthly quota reached")),
        (200, _rpc_error(-32600, "invalid request")),
        (200, _rpc_error(-32602, "invalid params")),
        (200, _rpc_error(-32000, "boom")),
        (401, _rpc_error(-32600, "unauthorized: block range access denied")),
        (200, _rpc_error(-32602, "fromBlock is out of range")),
        (403, {}),
    ],
)
def test_other_provider_failures_are_not_range_refusals(status, body):
    with pytest.raises(ChainUnavailable) as exc:
        _logs_client(status, body).events(USDC, ME, 1, 2000)
    assert not isinstance(exc.value, ChainRangeRefused)


def test_a_range_refusal_outside_get_logs_is_plain_unavailable():
    with pytest.raises(ChainUnavailable) as exc:
        _logs_client(413, {}).chain_id()
    assert not isinstance(exc.value, ChainRangeRefused)


def test_a_huge_error_message_is_not_scanned_whole():
    body = _rpc_error(-32000, "x" * 1_000_000 + " range")
    with pytest.raises(ChainUnavailable) as exc:
        _logs_client(400, body).events(USDC, ME, 1, 2000)
    assert not isinstance(exc.value, ChainRangeRefused)
