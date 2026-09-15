"""app.cursor — opaque offset cursors for paged reads (task-2-review Minor 11:
this module was previously exercised only indirectly)."""

import pytest

from app.cursor import decode_cursor, encode_cursor


def test_round_trip():
    for n in (0, 1, 2, 50, 12345):
        assert decode_cursor(encode_cursor(n)) == n


def test_none_or_empty_decodes_to_zero():
    assert decode_cursor(None) == 0
    assert decode_cursor("") == 0


def test_negative_offset_on_encode_raises():
    with pytest.raises(ValueError):
        encode_cursor(-1)


def test_garbage_input_raises():
    with pytest.raises(ValueError):
        decode_cursor("not-a-cursor")


def test_unpadded_base64_is_accepted():
    # encode_cursor strips '=' padding on purpose (a shorter, URL-clean
    # value) — the decoder must re-pad and still succeed, not merely
    # tolerate padded input.
    cursor = encode_cursor(7)
    assert "=" not in cursor
    assert decode_cursor(cursor) == 7


def test_wrong_prefix_raises():
    import base64

    junk = base64.urlsafe_b64encode(b"x:7").decode().rstrip("=")
    with pytest.raises(ValueError):
        decode_cursor(junk)
