import base64
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from src.wallet.cursor import InvalidCursor, decode_cursor, encode_cursor, filters_hash

AT = datetime(2026, 10, 4, 12, 30, 1, 123456, tzinfo=UTC)


def test_cursor_round_trip():
    fh = filters_hash({"user_id": "u1"})
    token = encode_cursor("reserved_at", "desc", fh, AT, "p-1")
    assert "=" not in token
    assert decode_cursor(token, sort="reserved_at", order="desc", filters_hash=fh) == (AT, "p-1")
    amount = encode_cursor("amount", "asc", fh, 1_500_000, "p-2")
    assert decode_cursor(amount, sort="amount", order="asc", filters_hash=fh) == (1_500_000, "p-2")


def test_cursor_keeps_timezone_offset_exact():
    other = datetime(2026, 10, 4, 14, 30, tzinfo=timezone(timedelta(hours=2)))
    fh = filters_hash({})
    token = encode_cursor("reserved_at", "desc", fh, other, "x")
    value, _ = decode_cursor(token, sort="reserved_at", order="desc", filters_hash=fh)
    assert value == other


def test_cursor_bound_to_filters():
    token = encode_cursor("reserved_at", "desc", filters_hash({"user_id": "u1"}), AT, "p-1")
    with pytest.raises(InvalidCursor):
        decode_cursor(token, sort="reserved_at", order="desc", filters_hash=filters_hash({"user_id": "u2"}))


def test_cursor_bound_to_sort_and_order():
    fh = filters_hash({})
    token = encode_cursor("reserved_at", "desc", fh, AT, "p-1")
    with pytest.raises(InvalidCursor):
        decode_cursor(token, sort="reserved_at", order="asc", filters_hash=fh)
    with pytest.raises(InvalidCursor):
        decode_cursor(token, sort="amount", order="desc", filters_hash=fh)


def _raw(payload) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not base64 !!",
        "x" * 2000,
        base64.urlsafe_b64encode(b"\xff\xfe").decode(),
        _raw({"a": 1}),
        _raw([]),
        _raw([2, "reserved_at", "desc", "FH", ["dt", AT.isoformat()], "p"]),
        _raw([1, "reserved_at", "desc", "FH", ["dt", "yesterday"], "p"]),
        _raw([1, "reserved_at", "desc", "FH", ["dt", "2026-10-04T12:00:00"], "p"]),
        _raw([1, "reserved_at", "desc", "FH", ["int", True], "p"]),
        _raw([1, "reserved_at", "desc", "FH", ["int", "5"], "p"]),
        _raw([1, "reserved_at", "desc", "FH", ["float", 1.5], "p"]),
        _raw([1, "reserved_at", "desc", "FH", ["dt", AT.isoformat()], ""]),
        _raw([1, "reserved_at", "desc", "FH", ["dt", AT.isoformat()], 7]),
        _raw([1, "reserved_at", "desc", "FH", ["dt", AT.isoformat()], "p" * 300]),
        _raw([1, "reserved_at", "desc", "FH", ["dt", AT.isoformat()], "p", "extra"]),
        _raw([1, "reserved_at", "desc", "FH", ["int", 5], "p"]),
    ],
)
def test_malformed_cursor_rejected(token):
    with pytest.raises(InvalidCursor) as exc:
        decode_cursor(token, sort="reserved_at", order="desc", filters_hash="FH")
    assert exc.value.code == "invalid_cursor"


def test_amount_cursor_with_time_value_rejected():
    token = _raw([1, "amount", "desc", "FH", ["dt", AT.isoformat()], "p"])
    with pytest.raises(InvalidCursor) as exc:
        decode_cursor(token, sort="amount", order="desc", filters_hash="FH")
    assert exc.value.code == "invalid_cursor"


def test_unknown_sort_rejected():
    token = _raw([1, "name", "desc", "FH", ["int", 5], "p"])
    with pytest.raises(InvalidCursor):
        decode_cursor(token, sort="name", order="desc", filters_hash="FH")
    with pytest.raises(TypeError):
        encode_cursor("name", "desc", "FH", 5, "p")


def test_occurred_at_and_created_at_sort_on_time():
    token = encode_cursor("occurred_at", "asc", "FH", AT, "j")
    assert decode_cursor(token, sort="occurred_at", order="asc", filters_hash="FH") == (AT, "j")
    token = encode_cursor("created_at", "desc", "FH", AT, "m")
    assert decode_cursor(token, sort="created_at", order="desc", filters_hash="FH") == (AT, "m")


def test_valid_raw_cursor_accepted():
    token = _raw([1, "reserved_at", "desc", "FH", ["dt", AT.isoformat()], "p"])
    assert decode_cursor(token, sort="reserved_at", order="desc", filters_hash="FH") == (AT, "p")


def test_encode_rejects_unsupported_value():
    with pytest.raises(TypeError):
        encode_cursor("amount", "desc", "FH", 1.5, "p")
    with pytest.raises(TypeError):
        encode_cursor("amount", "desc", "FH", AT, "p")
    with pytest.raises(TypeError):
        encode_cursor("reserved_at", "desc", "FH", 5, "p")
    with pytest.raises(TypeError):
        encode_cursor("reserved_at", "desc", "FH", AT.replace(tzinfo=None), "p")


def test_filters_hash_is_canonical():
    a = filters_hash({"user_id": "u1", "states": ("signed", "reserved"), "since": AT})
    b = filters_hash({"since": AT, "states": ["reserved", "signed"], "user_id": "u1"})
    assert a == b
    assert filters_hash({"user_id": "u1", "agent_id": None, "states": ()}) == filters_hash({"user_id": "u1"})
    assert filters_hash({"user_id": "u1"}) != filters_hash({"user_id": "u2"})
    assert filters_hash({"user_id": "u1"}) != filters_hash({"agent_id": "u1"})
