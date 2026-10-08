import json

import httpx
import pytest
from eth_abi import encode
from eth_utils import keccak

from src.wallet import chain as chain_mod
from src.wallet.chain import ChainBudgetExhausted, ChainClient, ChainRangeRefused, ChainRateLimited, ChainUnavailable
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
    assert exc.value.http_status == status
    assert str(exc.value).startswith(f"eth_getLogs: HTTP {status}")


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


RATE_LIMIT_BODY = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32011, "message": "request limit reached"}}


def _client_at(url, status, body):
    def handler(request):
        return httpx.Response(status, json=body)

    return ChainClient(url, transport=httpx.MockTransport(handler))


def _detail_of(message, url="https://rpc.example/v1/SECRETKEY", code=-32011):
    client = _client_at(url, 429, {"error": {"code": code, "message": message}})
    with pytest.raises(ChainRateLimited) as exc:
        client.events(USDC, ME, 1, 2)
    return exc.value


@pytest.mark.parametrize("body", [RATE_LIMIT_BODY, {"code": -32011, "message": "request limit reached"}])
def test_http_429_is_rate_limited_with_status_code_and_message(body):
    with pytest.raises(ChainRateLimited) as exc:
        _client_at("https://rpc.example", 429, body).events(USDC, ME, 1, 2)
    error = exc.value
    assert isinstance(error, ChainUnavailable) and not isinstance(error, ChainRangeRefused)
    assert (error.method, error.http_status, error.rpc_code, error.detail) == (
        "eth_getLogs",
        429,
        -32011,
        "request limit reached",
    )
    assert error.display == "eth_getLogs: HTTP 429; RPC -32011; request limit reached"
    assert str(error) == error.display


def test_http_429_without_a_body_is_rate_limited():
    with pytest.raises(ChainRateLimited) as exc:
        _client_at("https://rpc.example", 429, {}).chain_id()
    assert exc.value.display == "eth_chainId: HTTP 429"
    assert exc.value.rpc_code is None and exc.value.detail is None


@pytest.mark.parametrize(
    "message",
    [
        "Rate limit exceeded",
        "rate-limit hit",
        "request rate limited",
        "Too Many Requests",
        "request limit reached",
        "monthly quota reached",
    ],
)
def test_an_rpc_error_with_a_rate_phrase_is_rate_limited_at_any_status(message):
    with pytest.raises(ChainRateLimited):
        _client_at("https://rpc.example", 200, _rpc_error(-32005, message)).events(USDC, ME, 1, 2)


def test_capacity_alone_is_not_rate_limiting():
    with pytest.raises(ChainUnavailable) as exc:
        _client_at("https://rpc.example", 200, _rpc_error(-32000, "provider at capacity")).events(USDC, ME, 1, 2)
    assert not isinstance(exc.value, ChainRateLimited)


def test_request_limit_reached_is_never_a_range_refusal():
    body = _rpc_error(-32011, "request limit reached for this block range")
    assert chain_mod._range_refused(400, body) is False
    assert chain_mod._range_refused(200, body) is False


def test_a_plain_http_error_carries_status_and_no_message():
    with pytest.raises(ChainUnavailable) as exc:
        _client_at("https://rpc.example", 503, {}).chain_id()
    assert not isinstance(exc.value, ChainRateLimited)
    assert exc.value.display == "eth_chainId: HTTP 503"
    assert exc.value.http_status == 503


def test_an_rpc_error_on_http_200_carries_code_and_message():
    with pytest.raises(ChainUnavailable) as exc:
        _client_at("https://rpc.example", 200, _rpc_error(-32000, "header not found")).chain_id()
    assert exc.value.display == "eth_chainId: HTTP 200; RPC -32000; header not found"


@pytest.mark.parametrize(
    ("message", "leaked"),
    [
        ("bad https://rpc.example/v1/SECRETKEY here", ("SECRETKEY", "rpc.example", "https")),
        ("see https://other.example/v2/abcdef?apikey=zzz9 now", ("other.example", "zzz9", "apikey")),
        ("failed wss://user:hunter2@host.io/x", ("hunter2", "host.io")),
        ("user:hunter2@host.io rejected", ("hunter2", "host.io")),
        ("token 0123456789abcdef0123456789abcdef used", ("0123456789abcdef",)),
        ("key ABCdef0123456789ABCdef0123456789+/= used", ("ABCdef0123456789",)),
        ("retry ?apikey=abcd1234 later", ("abcd1234",)),
        ("api_key=short1 denied", ("short1",)),
    ],
)
def test_the_detail_never_carries_urls_credentials_or_tokens(message, leaked):
    error = _detail_of(message)
    for fragment in leaked:
        assert fragment not in error.display
        assert fragment not in repr(error.args)


@pytest.mark.parametrize("segment", ["SECRETKEY", "rpc.example", "v1", "s3cr3t", "user"])
def test_a_message_naming_any_part_of_the_rpc_url_is_dropped(segment):
    error = _detail_of(f"upstream {segment} unreachable", url="https://user:s3cr3t@rpc.example/v1/SECRETKEY?auth=tok")
    assert error.detail is None
    assert error.display == "eth_getLogs: HTTP 429; RPC -32011"


@pytest.mark.parametrize(
    ("message", "url"),
    [
        ("invalid password p@ss.word9", "https://alice:p%40ss.word9@rpc.example/endpoint"),
        ("unknown user al ice", "https://al%20ice:pw@rpc.example/endpoint"),
        ("no project k/ey", "https://rpc.example/v1/k%2Fey"),
        ("bad key a@b", "https://rpc.example/v1/a%2540b"),
    ],
)
def test_a_message_naming_a_percent_decoded_part_of_the_rpc_url_is_dropped(message, url):
    error = _detail_of(message, url=url)
    assert error.detail is None
    assert error.display == "eth_getLogs: HTTP 429; RPC -32011"


def test_control_characters_are_stripped_from_the_detail():
    error = _detail_of("request\x00 limit\nreached\x07\x1b[31m")
    assert error.detail == "request limit reached [31m"


def test_the_detail_and_display_are_capped():
    error = _detail_of("word " * 200)
    assert len(error.detail) <= 200
    assert len(error.display) <= 320


def test_raw_body_and_error_data_never_reach_the_exception():
    body = {"error": {"code": -32011, "message": "request limit reached", "data": "LEAKED-DATA"}, "extra": "LEAKED-X"}
    error = None
    with pytest.raises(ChainRateLimited) as exc:
        _client_at("https://rpc.example", 429, body).events(USDC, ME, 1, 2)
    error = exc.value
    assert "LEAKED" not in repr(error.args) and "LEAKED" not in error.display
    assert error.__cause__ is None


def test_non_string_message_and_boolean_code_are_ignored():
    body = {"error": {"code": True, "message": ["x"]}}
    with pytest.raises(ChainRateLimited) as exc:
        _client_at("https://rpc.example", 429, body).chain_id()
    assert exc.value.rpc_code is None and exc.value.detail is None


BLOCK_TXS = ["0x" + f"{i:02x}" * 32 for i in range(1, 5)]
PARENT = "0x" + "a1" * 32
TRANSFER = topic("Transfer(address,address,uint256)")
USED = topic("AuthorizationUsed(address,bytes32)")
CANCELED = topic("AuthorizationCanceled(address,bytes32)")
AMOUNT = "0x" + encode(["uint256"], [250000]).hex()
THIRD = "0x" + "33" * 20


def rc_header(txs=BLOCK_TXS, number=10, parent=PARENT, **extra):
    return {**block_json(number), "parentHash": parent, "timestamp": hex(1700000010), "transactions": txs, **extra}


def rc_log(tx, topics, data, index, number=10, address=USDC, **extra):
    return {
        "address": address,
        "topics": topics,
        "data": data,
        "transactionHash": tx,
        "logIndex": hex(index),
        "blockNumber": hex(number),
        "blockHash": BLOCK_HASH,
        "removed": False,
        **extra,
    }


def rc_receipt(index, tx, logs=(), status="0x1", number=10, **extra):
    return {
        "transactionHash": tx,
        "transactionIndex": hex(index),
        "blockHash": BLOCK_HASH,
        "blockNumber": hex(number),
        "status": status,
        "logs": list(logs),
        **extra,
    }


def default_receipts():
    tx1, tx2, tx3, tx4 = BLOCK_TXS
    return [
        rc_receipt(
            0,
            tx1,
            [
                rc_log(tx1, [TRANSFER, pad(OTHER), pad(ME)], AMOUNT, 0),
                rc_log(tx1, [TRANSFER, pad(THIRD), pad(OTHER)], AMOUNT, 1),
            ],
        ),
        rc_receipt(
            1,
            tx2,
            [
                rc_log(tx2, [USED, pad(ME), NONCE], "0x", 2),
                rc_log(tx2, [TRANSFER, pad(ME), pad(OTHER)], AMOUNT, 3),
                rc_log(tx2, [CANCELED, pad(ME), NONCE], "0x", 4),
                rc_log(tx2, [TRANSFER, pad(OTHER), pad(ME)], AMOUNT, 5, address="0x" + "99" * 20),
            ],
        ),
        rc_receipt(2, tx3, [rc_log(tx3, [TRANSFER, pad(OTHER), pad(ME)], AMOUNT, 6)], status="0x0"),
        rc_receipt(3, tx4),
    ]


_DEFAULT = object()


def receipts_client(header=_DEFAULT, receipts=_DEFAULT, calls=None):
    def handler(method, params):
        if calls is not None:
            calls.append((method, params))
        if method == "eth_getBlockByNumber":
            return rc_header() if header is _DEFAULT else header
        assert method == "eth_getBlockReceipts"
        return default_receipts() if receipts is _DEFAULT else receipts

    return rpc_client(handler)


def test_receipt_events_filter_decode_and_date_one_block():
    calls = []
    block, events = receipts_client(calls=calls).receipt_events(USDC, ME, 10, expected_parent=PARENT)
    assert (block.number, block.hash, block.parent_hash) == (10, BLOCK_HASH, PARENT)
    assert [(e.kind, e.tx_hash, e.log_index) for e in events] == [
        ("transfer_in", BLOCK_TXS[0], 0),
        ("authorization_used", BLOCK_TXS[1], 2),
        ("transfer_out", BLOCK_TXS[1], 3),
        ("authorization_canceled", BLOCK_TXS[1], 4),
    ]
    assert events[0].amount_atomic == 250000 and events[0].counterparty.lower() == OTHER
    assert events[1].nonce == NONCE
    assert {e.block_time.timestamp() for e in events} == {1700000010}
    assert {e.block_number for e in events} == {10} and {e.block_hash for e in events} == {BLOCK_HASH}
    assert calls == [("eth_getBlockByNumber", [hex(10), False]), ("eth_getBlockReceipts", [hex(10)])]


def test_receipt_events_equal_the_get_logs_events_for_the_same_logs():
    receipts = default_receipts()
    for receipt in receipts:
        if receipt["status"] == "0x0":
            receipt["logs"] = []
    logs = [entry for receipt in receipts for entry in receipt["logs"]]

    def handler(method, params):
        if method == "eth_getBlockByNumber":
            return rc_header()
        topics = params[0]["topics"]
        if isinstance(topics[0], list):
            return [entry for entry in logs if entry["topics"][0] in topics[0] and entry["topics"][1] == topics[1]]
        out = []
        for entry in logs:
            if entry["address"] != USDC or entry["topics"][0] != topics[0]:
                continue
            if (
                topics[1] is None
                and entry["topics"][2] == topics[2]
                or topics[1] is not None
                and len(topics) == 2
                and entry["topics"][1] == topics[1]
            ):
                out.append(entry)
        return out

    via_logs = rpc_client(handler).events(USDC, ME, 1, 20)
    _, via_receipts = receipts_client().receipt_events(USDC, ME, 10)
    assert via_receipts == via_logs


def test_a_block_without_transactions_has_no_events_and_an_empty_receipt_list_is_valid():
    block, events = receipts_client(header=rc_header(txs=[]), receipts=[]).receipt_events(USDC, ME, 10)
    assert events == [] and block.number == 10


def test_the_asset_address_matches_case_insensitively_and_not_the_transaction_target():
    tx = BLOCK_TXS[0]
    receipts = [
        rc_receipt(
            0, tx, [rc_log(tx, [TRANSFER, pad(OTHER), pad(ME)], AMOUNT, 0, address=USDC.upper().replace("X", "x"))]
        )
    ]
    _, events = receipts_client(header=rc_header(txs=[tx]), receipts=receipts).receipt_events(USDC, ME, 10)
    assert [e.log_index for e in events] == [0]


INVALID_BLOCKS = {
    "null_receipts": lambda h, r: (h, None),
    "receipts_not_a_list": lambda h, r: (h, {"a": 1}),
    "empty_with_txs": lambda h, r: (h, []),
    "missing_receipt": lambda h, r: (h, r[:-1]),
    "duplicate_receipt": lambda h, r: (h, r[:-1] + [r[0]]),
    "extra_receipt": lambda h, r: (h, r + [rc_receipt(4, "0x" + "ee" * 32)]),
    "receipt_wrong_tx_hash": lambda h, r: (h, [{**r[0], "transactionHash": "0x" + "ee" * 32}] + r[1:]),
    "receipt_wrong_index": lambda h, r: (h, [{**r[0], "transactionIndex": hex(1)}] + r[1:]),
    "receipt_wrong_block_hash": lambda h, r: (h, [{**r[0], "blockHash": "0x" + "ee" * 32}] + r[1:]),
    "receipt_wrong_block_number": lambda h, r: (h, [{**r[0], "blockNumber": hex(11)}] + r[1:]),
    "log_wrong_block_hash": lambda h, r: (
        h,
        [{**r[0], "logs": [{**r[0]["logs"][0], "blockHash": "0x" + "ee" * 32}]}] + r[1:],
    ),
    "log_wrong_block_number": lambda h, r: (
        h,
        [{**r[0], "logs": [{**r[0]["logs"][0], "blockNumber": hex(11)}]}] + r[1:],
    ),
    "log_wrong_tx_hash": lambda h, r: (
        h,
        [{**r[0], "logs": [{**r[0]["logs"][0], "transactionHash": BLOCK_TXS[1]}]}] + r[1:],
    ),
    "removed_log": lambda h, r: (h, [{**r[0], "logs": [{**r[0]["logs"][0], "removed": True}]}] + r[1:]),
    "malformed_matching_log": lambda h, r: (h, [{**r[0], "logs": [{**r[0]["logs"][0], "data": "0xzz"}]}] + r[1:]),
    "matching_log_without_index": lambda h, r: (
        h,
        [{**r[0], "logs": [{k: v for k, v in r[0]["logs"][0].items() if k != "logIndex"}]}] + r[1:],
    ),
    "missing_status": lambda h, r: (h, [{k: v for k, v in r[0].items() if k != "status"}] + r[1:]),
    "logs_not_a_list": lambda h, r: (h, [{**r[0], "logs": None}] + r[1:]),
    "header_without_tx_list": lambda h, r: ({k: v for k, v in h.items() if k != "transactions"}, r),
    "header_tx_not_strings": lambda h, r: ({**h, "transactions": [{"hash": t} for t in BLOCK_TXS]}, r),
    "header_wrong_number": lambda h, r: ({**h, "number": hex(11)}, r),
}


@pytest.mark.parametrize("name", sorted(INVALID_BLOCKS))
def test_an_inconsistent_block_is_refused(name):
    header, receipts = INVALID_BLOCKS[name](rc_header(), default_receipts())
    client = receipts_client(header=header, receipts=receipts)
    with pytest.raises(ChainUnavailable):
        client.receipt_events(USDC, ME, 10, expected_parent=PARENT)


def test_a_parent_hash_that_does_not_link_to_the_previous_block_is_refused():
    with pytest.raises(ChainUnavailable) as exc:
        receipts_client().receipt_events(USDC, ME, 10, expected_parent="0x" + "ee" * 32)
    assert "parent" in str(exc.value)


def test_a_log_of_another_contract_never_malforms_a_block():
    tx = BLOCK_TXS[0]
    receipts = [rc_receipt(0, tx, [rc_log(tx, ["0x"], "0x", 0, address="0x" + "99" * 20)])]
    _, events = receipts_client(header=rc_header(txs=[tx]), receipts=receipts).receipt_events(USDC, ME, 10)
    assert events == []


def test_the_request_timeout_is_bounded_by_the_caller():
    seen = []

    def handler(request):
        seen.append(request.extensions["timeout"])
        body = json.loads(request.content)
        result = rc_header(txs=[]) if body["method"] == "eth_getBlockByNumber" else []
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    client = ChainClient("https://rpc.example", transport=httpx.MockTransport(handler))
    client.receipt_events(USDC, ME, 10, remaining=lambda: 2.5)
    assert {t["read"] for t in seen} == {2.5}


def test_the_receipts_request_gets_only_the_time_left_after_the_header():
    seen = []
    left = iter([5.0, 1.0])

    def handler(request):
        seen.append(request.extensions["timeout"]["read"])
        body = json.loads(request.content)
        result = rc_header(txs=[]) if body["method"] == "eth_getBlockByNumber" else []
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    client = ChainClient("https://rpc.example", transport=httpx.MockTransport(handler))
    client.receipt_events(USDC, ME, 10, remaining=lambda: next(left))
    assert seen == [5.0, 1.0]


def test_no_receipts_request_starts_once_the_budget_is_spent():
    seen = []
    left = iter([5.0, 0.0])

    def handler(request):
        body = json.loads(request.content)
        seen.append(body["method"])
        result = rc_header(txs=[]) if body["method"] == "eth_getBlockByNumber" else []
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    client = ChainClient("https://rpc.example", transport=httpx.MockTransport(handler))
    with pytest.raises(ChainBudgetExhausted):
        client.receipt_events(USDC, ME, 10, remaining=lambda: next(left))
    assert seen == ["eth_getBlockByNumber"]


def test_a_range_refusal_keeps_the_providers_answer():
    with pytest.raises(ChainRangeRefused) as exc:
        _logs_client(400, _rpc_error(-32600, "You can make eth_getLogs requests with up to a 10 block range.")).events(
            USDC, ME, 1, 2000
        )
    assert exc.value.rpc_code == -32600
    assert "10 block range" in exc.value.display
